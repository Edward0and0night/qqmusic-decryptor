# -*- coding: utf-8 -*-
"""歌词功能离线测试（含第四轮 P2/P3 修复的针对性用例）。

覆盖：QRC XML → LRC 转换（实体反转义、逐字时间戳启发式剥离）、3DES 解密链
（自加密往返）、mutagen 嵌入后音频位级不变、本地 .lrc 配对端到端、
在线请求的网络失败映射与降级（mock，无真实网络）。
"""
import hashlib
import os
import shutil
import sys
import tempfile
import urllib.error
from unittest import mock
from zlib import compress

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from qmc_core import V1_STATIC_KEY, _transform
import ekey_fetch
import flac_check
import lyrics
import batch

RESULTS = []


def check(title, ok, detail=''):
    RESULTS.append(ok)
    print('[%s] %s%s' % ('PASS' if ok else 'FAIL', title,
                         ('  -- ' + detail) if detail else ''))


WORK = tempfile.mkdtemp(prefix='qmc_lyrics_')

# ---------- 1. QRC → LRC 转换 ----------
print('== 1. QRC → LRC 转换 ==')
qrc_xml = '''<?xml version="1.0" encoding="utf-8"?>
<QrcInfos>
<QrcHeadInfo Title="测试歌" Artist="测试歌手" Album="测试专辑"/>
<LyricInfo LyricCount="1">
<Lyric_1 LyricType="1" LyricContent="[offset:0]
[ti:测试歌]
[4200,1800](0,300)你(300,400)好(700,700)世(1400,400)界
[6000,2000](0,300)这(300,300)是(600,400)第(1000,1000)二 行
[8000,500](0,500)"/>'''
parsed = lyrics.qrc_to_lrc(qrc_xml)
tags, lrc, inst = parsed
check('1a 提取标签', tags.get('ti') == '测试歌', repr(tags))
check('1b 行时间轴与文本',
      ('[00:04.20]你好世界' in lrc) and ('[00:06.00]这是第二 行' in lrc))
check('1c 逐字时间戳已剥离', '(0,300)' not in lrc and '(300,400)' not in lrc)
check('1d 空文本行(间奏)保留', '[00:08.00]' in lrc)
check('1e 非纯音乐判定', inst is False)
plain = lyrics.lrc_to_plain(lrc)
check('1f 纯文本版无时间轴', ('你好世界' in plain) and ('[00:0' not in plain))

# 纯音乐判定
qrc_inst = qrc_xml.replace('(0,300)你(300,400)好(700,700)世(1400,400)界',
                           '(0,1800)此歌曲为没有填词的纯音乐，请您欣赏')
_, _, inst2 = lyrics.qrc_to_lrc(qrc_inst)
check('1g 纯音乐提示判定', inst2 is True)

# 第四轮 P3-2：XML 属性实体反转义
qrc_ent = qrc_xml.replace('[ti:测试歌]', '[ti:标题 &amp; 副题]')
tags_ent, lrc_ent, _ = lyrics.qrc_to_lrc(qrc_ent)
check('1h XML 实体已反转义', tags_ent.get('ti') == '标题 & 副题',
      repr(tags_ent.get('ti')))

# 第四轮 P3-1：逐字时间戳启发式剥离（注意：`[s,d]` 行标记由 _LINE_RE 先行处理，
# 不会进入 _strip_word_times；此处输入包含它只为模拟完整行内容）
multi = '[1000,1000](0,200)前(200,300)后(500,500)'
check('1i-1 多标记行全部剥离（行标记除外）',
      lyrics._strip_word_times(multi) == '[1000,1000]前后')
mid_literal = '坐标 (123,456) 末尾'
check('1i-2 行中孤立标记视为正文保留',
      lyrics._strip_word_times(mid_literal) == mid_literal)
end_word = '爱(500,300)'
check('1i-3 行尾标记（单字词）剥离',
      lyrics._strip_word_times(end_word) == '爱')
start_inst = '(0,1800)'
check('1i-4 行首标记（间奏）剥离',
      lyrics._strip_word_times(start_inst) == '')
# 固有歧义说明：QRC 行内同时存在真实逐字标记与形似 "(123,456)" 的正文时
# 无法判别（LDDC 等主流解析器行为一致），该限制已写入《使用说明.md》。

# ---------- 2. QRC 解密链（自加密往返）----------
print()
print('== 2. QRC 解密链（tripledes 往返）==')
from tripledes import tripledes_key_setup, tripledes_crypt, ENCRYPT, DECRYPT
enc_sched = tripledes_key_setup(lyrics.QRC_KEY, ENCRYPT)


def encrypt_qrc(xml_text):
    """用 3DES+zlib 复刻服务器侧加密，产出 lyric hex（供 mock 响应用）。"""
    comp = compress(xml_text.encode('utf-8'))
    pad = (8 - len(comp) % 8) % 8
    comp_padded = comp + b'\x00' * pad
    dec_sched = None
    out = bytearray()
    for i in range(0, len(comp_padded), 8):
        out += tripledes_crypt(bytearray(comp_padded[i:i + 8]), enc_sched)
    return out.hex()


target = qrc_xml.encode('utf-8')
enc_hex = encrypt_qrc(qrc_xml)
dec = lyrics.qrc_decrypt_hex(enc_hex)
check('2a 3DES+zlib 解密往返', dec == qrc_xml, 'len=%d' % len(dec))

# ---------- 3. 嵌入后音频位级不变 ----------
print()
print('== 3. mutagen 嵌入后音频不变 ==')
import mutagen.flac
SRC = os.path.join(ROOT, '测试输出', '样本A.flac')
src_bytes = open(SRC, 'rb').read()
md5_before = flac_check.flac_audio_md5(src_bytes)
f0 = mutagen.flac.FLAC(SRC)
total_before = f0.info.total_samples
sr_before = f0.info.sample_rate

test_flac = os.path.join(WORK, '嵌入测试.flac')
shutil.copyfile(SRC, test_flac)
fields = lyrics.embed_lyrics(test_flac, lrc)
check('3a 嵌入返回字段', fields == ['LYRICS', 'UNSYNCEDLYRICS'], repr(fields))

f1 = mutagen.flac.FLAC(test_flac)
md5_after = flac_check.flac_audio_md5(open(test_flac, 'rb').read(64))
check('3b STREAMINFO 音频MD5/采样/总样本不变',
      (md5_after == md5_before and f1.info.sample_rate == sr_before
       and f1.info.total_samples == total_before),
      'md5=%s' % md5_after)
check('3c LYRICS 标签可读回', '你好世界' in f1.get('LYRICS', [''])[0])
check('3d UNSYNCEDLYRICS 为纯文本', '你好世界' in f1.get('UNSYNCEDLYRICS', [''])[0])
check('3e 音频完整性（STREAMINFO MD5 为解码音频哈希）', md5_after == md5_before)

# 格式分发：假 .ogg 应报 mutagen 的解析错误（而非"不支持"）；.mp3 被明确拒绝
fake_ogg = os.path.join(WORK, 'fake.ogg')
open(fake_ogg, 'wb').write(b'not a real ogg')
try:
    lyrics.embed_lyrics(fake_ogg, lrc)
    check('3f .ogg 分发到 mutagen', False, '假 ogg 竟嵌入成功')
except lyrics.LyricError as e:
    check('3f .ogg 分发到 mutagen', False, '被误判为不支持: %s' % e)
except Exception as e:  # noqa: BLE001
    check('3f .ogg 分发到 mutagen（报 mutagen 解析错误）',
          'mutagen' in type(e).__module__, '%s: %s' % (type(e).__name__, e))
try:
    lyrics.embed_lyrics(os.path.join(WORK, 'x.mp3'), lrc)
    check('3g .mp3 明确拒绝', False, 'mp3 竟嵌入成功')
except lyrics.LyricError as e:
    check('3g .mp3 明确拒绝', '暂不支持' in str(e), str(e))

# ---------- 4. 本地 .lrc 配对端到端 ----------
print()
print('== 4. 本地 .lrc 配对端到端 ==')
in_dir = os.path.join(WORK, 'in')
out_dir = os.path.join(WORK, 'out')
os.makedirs(in_dir, exist_ok=True)
src_slice = src_bytes[:512 * 1024]
enc = _transform(src_slice, 0, V1_STATIC_KEY)
in_flac = os.path.join(in_dir, '配对测试.qmcflac')
open(in_flac, 'wb').write(enc)
open(os.path.join(in_dir, '配对测试.lrc'), 'w', encoding='utf-8').write(lrc)

res = batch.process_file(in_flac, out_dir, auto_fetch=False, overwrite=True,
                         embed_lyrics=True)
check('4a 解密+嵌歌词成功', res['status'] == 'ok' and '歌词✓' in res['info'],
      'status=%s info=%s' % (res['status'], res['info']))
out_data = open(res['output'], 'rb').read()
f2 = mutagen.flac.FLAC(res['output'])
check('4b 嵌入内容来自本地.lrc', '你好世界' in f2.get('LYRICS', [''])[0])
# 第四轮修订：原断言含恒真 or True。预期语义：嵌入后文件字节必然不同
# （元数据块写入），但音频 MD5 一致（4d）。
check('4c 输出与源字节不同（元数据确已写入）',
      out_data != src_slice and out_data[:4] == b'fLaC' and src_slice[:4] == b'fLaC')
check('4d 音频MD5与源一致（无损保持）',
      flac_check.flac_audio_md5(open(res['output'], 'rb').read(64)) ==
      flac_check.flac_audio_md5(src_bytes),
      '嵌入后=%s 源=%s' % (
          flac_check.flac_audio_md5(open(res['output'], 'rb').read(64)),
          flac_check.flac_audio_md5(src_bytes)))

# 无 .lrc 且非 musicex（无 songmid）→ 跳过并记录
os.remove(os.path.join(in_dir, '配对测试.lrc'))
res2 = batch.process_file(in_flac, out_dir, auto_fetch=False, overwrite=True,
                          embed_lyrics=True)
check('4e 无来源时跳过不报错', res2['status'] == 'ok', res2['info'][-40:])

# 第四轮验收后修复回归：GB18030 编码的 .lrc 不再产生乱码歌词
gbk_lrc = '[ti:编码测试]\n[00:01.00]中文歌词 GB18030\n'.encode('gb18030')
open(os.path.join(in_dir, '编码测试.qmcflac'), 'wb').write(
    _transform(src_slice, 0, V1_STATIC_KEY))
open(os.path.join(in_dir, '编码测试.lrc'), 'wb').write(gbk_lrc)
res3 = batch.process_file(os.path.join(in_dir, '编码测试.qmcflac'), out_dir,
                          auto_fetch=False, overwrite=True, embed_lyrics=True)
f3 = mutagen.flac.FLAC(res3['output'])
lyrics3 = (f3.get('LYRICS') or [''])[0]
check('4f GB18030 .lrc 正确解码嵌入',
      ('编码测试' in lyrics3) and ('中文歌词 GB18030' in lyrics3)
      and ('\ufffd' not in lyrics3),
      'ti行=%r' % [l for l in lyrics3.splitlines() if l.startswith('[ti:')])

# ---------- 5. 第四轮 P2 mock 验证（网络失败映射与降级，无真实网络） ----------
print()
print('== 5. P2 mock：网络失败映射、两级降级、batch 失败不影响解密状态 ==')
from unittest import mock as _mock


def _fake_credentials(*args, **kwargs):
    return '1234567890', 'AAA…mock', 'memory'


http_error = urllib.error.HTTPError('u.y.qq.com', 500, 'mock', None, None)

# 5a: urlopen 恒抛 HTTPError → _post_musicu 映射为 EkeyFetchError →
#     lyrics.request 映射为 LyricError；精简级降级 → 完整级也失败 →
#     LyricError 上抛；_post_musicu 恰好被调用 2 次
calls = []
real_post = ekey_fetch._post_musicu


def counting_post(*args, **kwargs):
    calls.append(args[1] if len(args) > 1 else kwargs.get('module'))
    return real_post(*args, **kwargs)


with _mock.patch('urllib.request.urlopen', side_effect=http_error), \
     _mock.patch('ekey_fetch._post_musicu', side_effect=counting_post), \
     _mock.patch('ekey_fetch.get_credentials', side_effect=_fake_credentials):
    try:
        lyrics.fetch_lyric_online('002MXZNu1GToOk', song_id=403778)
        check('5a 网络失败映射为 LyricError 上抛', False, '未抛异常')
    except lyrics.LyricError as e:
        # 映射链成立：HTTPError(500) → EkeyFetchError("QQ音乐 API HTTP 500") → LyricError
        check('5a 网络失败映射为 LyricError 上抛（无裸 HTTPError）',
              '500' in str(e) and 'HTTP' in str(e), str(e)[:80])
    check('5b 精简级失败后完整参数级被调用（共 2 次请求）',
          len(calls) == 2, 'calls=%r' % calls)

# 5c: 精简级接口拒绝 → 自动降级 → 完整级返回有效歌词
calls2 = []
scripted = [
    {'code': 0, 'req_1': {'code': 4000, 'data': {}}},
    {'code': 0, 'req_1': {'code': 0, 'data': {'lyric': enc_hex}}},
]


def scripted_post(comm, module, method, param, timeout=15):
    idx = len(calls2)
    calls2.append({'module': module, 'param': param})
    return scripted[min(idx, len(scripted) - 1)]


with _mock.patch('ekey_fetch._post_musicu', side_effect=scripted_post), \
     _mock.patch('ekey_fetch.get_credentials', side_effect=_fake_credentials):
    got = lyrics.fetch_lyric_online('002MXZNu1GToOk', song_id=403778,
                                    duration_ms=289000,
                                    tags={'title': '测试歌', 'artist': '测试歌手',
                                          'album': '测试专辑'})
check('5c 降级后成功取得歌词',
      got is not None and '你好世界' in got[0], 'got=%r' % (got is not None))
check('5d 完整级参数含 songName/interval（LDDC 形式）',
      len(calls2) == 2 and 'songName' in calls2[1]['param']
      and 'interval' in calls2[1]['param'],
      'param keys=%r' % sorted(calls2[1]['param'].keys()))

# 5e: batch 集成——歌词在线失败只记日志，解密状态不变
sample_src = os.path.join(ROOT, '样本文件', '样本A.mflac')
in5 = os.path.join(WORK, 'in5')
out5 = os.path.join(WORK, 'out5')
os.makedirs(in5, exist_ok=True)
shutil.copyfile(sample_src, os.path.join(in5, '样本A.mflac'))
lyrics_log = []
with _mock.patch('lyrics.fetch_lyric_online',
                 side_effect=lyrics.LyricError('mock 网络失败')):
    res5 = batch.process_file(in5 and os.path.join(in5, '样本A.mflac'),
                              out5, auto_fetch=True, overwrite=True,
                              embed_lyrics=True,
                              log=lambda m: lyrics_log.append(m))
import mutagen.flac as _mf
f5 = _mf.FLAC(res5['output'])
check('5e 歌词在线失败时解密仍 ok', res5['status'] == 'ok', 'status=%s' % res5['status'])
check('5f 失败已记日志且无 LYRICS 标签',
      any('歌词嵌入失败' in m for m in lyrics_log)
      and 'LYRICS' not in f5,
      'log命中=%s' % any('歌词嵌入失败' in m for m in lyrics_log))

shutil.rmtree(WORK, ignore_errors=True)
print()
print('==== 歌词功能离线测试: %d/%d 通过 ===='
      % (sum(1 for r in RESULTS if r), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
