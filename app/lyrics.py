# -*- coding: utf-8 -*-
"""歌词获取与嵌入模块。

歌词来源优先级：
  1. 本地配对：与源文件同目录（或输出目录）的同名 .lrc
  2. QQ音乐在线：用 musicex footer 的 media_mid / song_id 调
     music.musichallSong.PlayLyricInfo.GetPlayLyricInfo，凭据复用 ekey_fetch
     的提取机制；返回 QRC（hex），用 LDDC 的 3DES 实现解密后转 LRC

嵌入：FLAC → VorbisComment（LYRICS=带时间轴 LRC，UNSYNCEDLYRICS=纯文本）；
     OGG → 同样是 VorbisComment；
     MP3 → ID3 SYLT（逐行同步歌词）+ USLT（纯文本）。
     mutagen 只增改元数据块/标签，音频帧不动（音频位级不变，
     FLAC STREAMINFO 的音频 MD5 不受影响）。

QRC 解密/格式解析依据（GPL-3.0，署名见 tripledes.py 与下方注释）：
  https://github.com/chenmozhijin/LDDC  LDDC/core/decryptor/__init__.py、
  LDDC/core/parser/qrc.py

仅供个人对自己已下载歌曲补全歌词使用。
"""

import html
import os
import re
from base64 import b64encode
from zlib import decompress

import tripledes  # 本目录收录的 LDDC 3DES 实现（GPL-3.0）

QRC_KEY = b"!@#)(*$%123ZXC!@!@#)(NHL"

# LDDC QrcType.CLOUD：hex 字符串 → 逐 8 字节 3DES 解密 → zlib 解压 → QRC XML
def qrc_decrypt_hex(encrypted_hex):
    """解密 QQ音乐歌词接口返回的 QRC（hex 字符串），返回 QRC XML 文本。"""
    encrypted = bytearray.fromhex(encrypted_hex)
    schedule = tripledes.tripledes_key_setup(QRC_KEY, tripledes.DECRYPT)
    data = bytearray()
    for i in range(0, len(encrypted) - 7, 8):
        # 只传当前 8 字节块（crypt 仅读前 8 字节；整段切片会 O(n²) 复制）
        data += tripledes.tripledes_crypt(encrypted[i:i + 8], schedule)
    return decompress(data).decode('utf-8', 'replace')


# ---------------------------------------------------------------- QRC → LRC

_QRC_CONTENT_RE = re.compile(r'<Lyric_1 LyricType="1" LyricContent="(?P<content>.*?)"/>',
                             re.DOTALL)
_LINE_RE = re.compile(r'^\[(\d+),(\d+)\](.*)$')
_TAG_RE = re.compile(r'^\[(\w+):([^\]]*)\]$')
_WORD_TIME_RE = re.compile(r'\(\d+,\d+\)')
_PLAIN_INST = ('此歌曲为没有填词的纯音乐，请您欣赏', '纯音乐，请欣赏')


def _fmt_lrc_time(ms):
    """毫秒 → [mm:ss.xx]（LRC 常规 2 位百分秒）。"""
    ms = max(0, int(ms))
    total_cs = (ms + 5) // 10          # 四舍五入到百分秒
    s, cs = divmod(total_cs, 100)
    m, s = divmod(s, 60)
    return '[%02d:%02d.%02d]' % (m, s, cs)


def _strip_word_times(text):
    """剥离 QRC 逐字时间戳 (start,dur)。

    行内 ≥2 个标记 → 全部剥离（正常歌词行）；仅 1 个标记时，只在行首（间奏）
    或行尾（单字词）剥离——行中间的孤立 "(123,456)" 更可能是歌词正文
    （如"坐标 (123,456) 末尾"），保留原样。
    """
    marks = list(_WORD_TIME_RE.finditer(text))
    if len(marks) >= 2:
        return _WORD_TIME_RE.sub('', text)
    if len(marks) == 1:
        if marks[0].start() == 0 or marks[0].end() == len(text):
            return _WORD_TIME_RE.sub('', text)
    return text


def qrc_to_lrc(qrc_xml):
    """从 QRC XML 提取行级歌词，返回 (tags_dict, lrc文本, 是否纯音乐)。"""
    match = _QRC_CONTENT_RE.search(qrc_xml)
    if not match:
        return None
    tags = {}
    lines = []
    for raw in match.group('content').splitlines():
        line = raw.strip()
        if not line:
            continue
        tag = _TAG_RE.match(line)
        if tag:
            tags[tag.group(1)] = html.unescape(tag.group(2))
            continue
        lm = _LINE_RE.match(line)
        if not lm:
            continue
        start_ms = int(lm.group(1))
        text = _strip_word_times(html.unescape(lm.group(3)))
        text = text.replace('\r', '').strip()
        lines.append((start_ms, text))
    lines.sort(key=lambda x: x[0])

    inst = bool(lines) and all(not t for _, t in lines) or \
        any(t in _PLAIN_INST for _, t in lines)
    body = []
    for start_ms, text in lines:
        body.append(_fmt_lrc_time(start_ms) + text)
    lrc = ''
    if 'ti' in tags:
        lrc += '[ti:%s]\n' % tags['ti']
    if 'ar' in tags:
        lrc += '[ar:%s]\n' % tags['ar']
    if 'al' in tags:
        lrc += '[al:%s]\n' % tags['al']
    lrc += '[by:QQ音乐解密助手 歌词补全]\n'
    lrc += '\n'.join(body)
    return tags, lrc, inst


def lrc_to_plain(lrc_text):
    """去掉时间轴得到纯文本（用于 UNSYNCEDLYRICS）。"""
    out = []
    for line in lrc_text.splitlines():
        s = re.sub(r'^\[\d+:\d+\.\d+\]', '', line).strip()
        if s.startswith('[') and s.endswith(']'):
            continue  # 标签行
        out.append(s)
    return '\n'.join(s for s in out if s)


# ---------------------------------------------------------------- 在线取词

class LyricError(Exception):
    pass


def _b64(s):
    return b64encode(s.encode('utf-8')).decode('ascii')


def fetch_lyric_online(songmid, song_id=None, duration_ms=None, tags=None,
                       verbose=False, cancel=None):
    """在线获取歌词，返回 (lrc_text, 纯音乐?)/None(无歌词)。

    两级请求：
      1. 精简参数（songMID + songID），历史通用形式；
      2. LDDC 完整参数（albumName/songName/singerName 取自 FLAC 自身标签，
         interval 取自音频时长）——精简参数被拒时兜底。
    请求统一走 ekey_fetch._post_musicu；网络类失败（HTTPError/URLError/超时）
    在其中被映射为 EkeyFetchError，此处再映射为 LyricError：精简级捕获后
    降级，完整级上抛（由 batch 记日志，不影响解密状态）。
    """
    import ekey_fetch

    def _check_cancel():
        if cancel is not None and cancel.is_set():
            raise LyricError('已取消')

    timeout = 15
    _check_cancel()
    uin, authst, _src = ekey_fetch.get_credentials(verbose=verbose, cancel=cancel)
    comm = {
        'authst': authst,
        'ct': ekey_fetch.CT_ID,
        'cv': ekey_fetch.CV_ID,
        'uin': uin,
        'tmeLoginType': '3',
    }

    def request(param):
        _check_cancel()
        try:
            payload = ekey_fetch._post_musicu(
                comm, 'music.musichallSong.PlayLyricInfo',
                'GetPlayLyricInfo', param, timeout=timeout)
        except ekey_fetch.EkeyFetchError as e:
            raise LyricError(str(e)) from e
        if payload.get('code', -1) != 0:
            raise LyricError('API code=%s' % payload.get('code'))
        req1 = payload.get('req_1') or {}
        if req1.get('code', -1) != 0:
            raise LyricError('API req_1 code=%s' % req1.get('code'))
        return req1.get('data') or {}

    # ---- 1. 精简参数：任何失败（网络/接口）都降级到完整参数 ----
    mini = {'songMID': songmid, 'qrc': 1, 'crypt': 1, 'trans': 1}
    if song_id:
        mini['songID'] = int(song_id)
    data = None
    try:
        data = request(mini)
    except LyricError:
        data = None

    # ---- 2. LDDC 完整参数兜底（失败上抛）----
    lyric_hex = (data or {}).get('lyric') or ''
    if not lyric_hex:
        full = {
            'crypt': 1, 'ct': 19, 'cv': 2111,
            'qrc': 1, 'qrc_t': 0, 'lrc_t': 0,
            'roma': 0, 'roma_t': 0, 'trans': 1, 'trans_t': 0,
            'type': 0,
            'songMID': songmid,
            'songName': _b64((tags or {}).get('title') or ''),
            'singerName': _b64((tags or {}).get('artist') or ''),
            'albumName': _b64((tags or {}).get('album') or ''),
        }
        if song_id:
            full['songID'] = int(song_id)
        if duration_ms:
            full['interval'] = max(1, int(duration_ms / 1000))
        data = request(full)
        lyric_hex = data.get('lyric') or ''

    if not lyric_hex:
        return None  # 无歌词（纯音乐或未收录）

    qrc_xml = qrc_decrypt_hex(lyric_hex)
    parsed = qrc_to_lrc(qrc_xml)
    if not parsed:
        raise LyricError('QRC 解密后无法解析')
    _tags, lrc, inst = parsed
    return lrc, inst


# ---------------------------------------------------------------- 嵌入

def lrc_to_sylt(lrc_text):
    """LRC → SYLT 事件列表 [(文本, 毫秒), ...]（跳过标签行与空行）。"""
    events = []
    for line in lrc_text.splitlines():
        m = re.match(r'^\[(\d+):(\d+(?:\.\d+)?)\](.*)$', line)
        if not m:
            continue
        text = m.group(3).strip()
        if not text:
            continue
        ms = int(m.group(1)) * 60000 + int(float(m.group(2)) * 1000)
        events.append((text, ms))
    events.sort(key=lambda x: x[1])
    return events


def embed_lyrics(path, lrc_text):
    """把歌词嵌入 FLAC/OGG 的 VorbisComment 或 MP3 的 ID3。返回字段名列表。

    FLAC/OGG：LYRICS（带时间轴）+ UNSYNCEDLYRICS（纯文本），仅元数据块重排；
    MP3：SYLT（逐行同步歌词，foobar2000/MusicBee 可滚动显示）+ USLT（纯文本）。
    音频帧均不被改动，音频位级保持一致。
    """
    ext = os.path.splitext(str(path))[1].lower()
    lrc_text = lrc_text.lstrip('\ufeff')
    plain = lrc_to_plain(lrc_text)
    if ext == '.flac':
        from mutagen.flac import FLAC
        f = FLAC(str(path))
        f['LYRICS'] = lrc_text
        f['UNSYNCEDLYRICS'] = plain
        f.save()
    elif ext in ('.ogg', '.oga'):
        f = _open_ogg(str(path))
        f['LYRICS'] = [lrc_text]
        f['UNSYNCEDLYRICS'] = [plain]
        f.save()
    elif ext == '.mp3':
        from mutagen.mp3 import MP3
        from mutagen.id3 import USLT, SYLT
        f = MP3(str(path))
        if f.tags is None:
            f.add_tags()
        f.tags.setall('USLT', [USLT(encoding=3, lang='chi',
                                    desc='Lyrics', text=plain)])
        events = lrc_to_sylt(lrc_text)
        if events:
            f.tags.setall('SYLT', [SYLT(encoding=3, lang='chi', format=2,
                                        type=1, desc='Synced', text=events)])
        else:
            f.tags.delall('SYLT')
        f.save(v2_version=3)
        return ['USLT', 'SYLT'] if events else ['USLT']
    else:
        raise LyricError('该格式暂不支持歌词嵌入: %s' % ext)
    return ['LYRICS', 'UNSYNCEDLYRICS']


def _open_ogg(path):
    """按实际编码打开 OGG 容器（Vorbis / Opus / FLAC-in-Ogg 各有解析器）。"""
    with open(path, 'rb') as f:
        head = f.read(200)
    if b'OpusHead' in head:
        from mutagen.oggopus import OggOpus
        return OggOpus(path)
    if b'\x7fFLAC' in head:
        from mutagen.oggflac import OggFLAC
        return OggFLAC(path)
    from mutagen.oggvorbis import OggVorbis
    return OggVorbis(path)


def read_flac_tags(path):
    """读取 FLAC/OGG/MP3 自身标签（title/artist/album），供 API 兜底参数用。"""
    try:
        ext = os.path.splitext(str(path))[1].lower()
        if ext == '.flac':
            from mutagen.flac import FLAC
            f = FLAC(str(path))
        elif ext in ('.ogg', '.oga'):
            f = _open_ogg(str(path))
        elif ext == '.mp3':
            from mutagen.mp3 import MP3
            f = MP3(str(path))
            t = f.tags or {}

            def _id3(key):
                frame = t.get(key)
                return str(frame.text[0]) if frame is not None and frame.text else ''

            return {'title': _id3('TIT2'), 'artist': _id3('TPE1'),
                    'album': _id3('TALB'),
                    'duration_ms': int(f.info.length * 1000)}
        else:
            return {}
        return {
            'title': (f.get('title') or [''])[0],
            'artist': (f.get('artist') or [''])[0],
            'album': (f.get('album') or [''])[0],
            'duration_ms': int(f.info.length * 1000),
        }
    except Exception:
        return {}


def _decode_text(data):
    """歌词文本解码：BOM 探测 → UTF-8 → GB18030（国内 .lrc 常见编码）→ 替换。

    历史下载的 .lrc 多为 GBK/GB18030，按 UTF-8 强读会得到乱码歌词
    （第四轮验收后恢复样例时发现并修复）。
    """
    if data[:3] == b'\xef\xbb\xbf':
        return data.decode('utf-8-sig')
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return data.decode('utf-16')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        pass
    try:
        return data.decode('gb18030')
    except UnicodeDecodeError:
        return data.decode('utf-8', 'replace')


def find_local_lrc(stem, *dirs):
    """按歌名找本地 .lrc，返回 (路径, 文本) 或 None。"""
    for d in dirs:
        if not d:
            continue
        p = os.path.join(d, stem + '.lrc')
        if os.path.exists(p):
            try:
                with open(p, 'rb') as f:
                    return p, _decode_text(f.read())
            except OSError:
                continue
    return None
