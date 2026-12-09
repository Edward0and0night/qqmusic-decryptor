# -*- coding: utf-8 -*-
"""解密结果校验：识别音频格式并解析 FLAC STREAMINFO（采样率/位深/时长）。

无损性的依据：QMC 加密是逐字节流密码，解密 = 字节级还原原始文件，全程
不重编码；FLAC 的 STREAMINFO 内含编码器写入的原始音频 MD5，可进一步佐证。
"""

import struct

from qmc_core import NeedMoreHeader, get_header_metadata_size, _scan_for_mp3


def check_audio(data):
    """检查解密结果。返回 (ok, info字符串)。与 qmc_core 的识别范围对齐。"""
    if len(data) < 16:
        return False, '数据过短'
    # 跳过前导 ID3v2 / APEv2 / ID3v1 标签后再判定魔数，与 qmc_core 的
    # detect_audio_type 保持一致（否则前导 APETAGEX 的合法音频会被误判）
    try:
        offset = get_header_metadata_size(data, 0)
    except NeedMoreHeader:
        offset = 0  # 标签声称的长度超出样本，保守按头部开始处判定
    data = data[offset:]
    if len(data) < 16:
        # 剩余不足（如全是标签的超短样本），按原数据判定避免误删
        return False, '数据过短'
    if data[:4] == b'fLaC':
        return _check_flac(data)
    if data[:4] == b'OggS':
        codec = _check_ogg(data)
        if codec:
            return True, 'OGG (%s)' % codec
        return True, 'OGG'
    # AAC 的帧同步(0xFFF0)是 MP3 同步(0xFFE0)的子集，必须先判 AAC
    magic = int.from_bytes(data[:4], 'big')
    if (magic & 0xFFF60000) == 0xFFF00000:
        return True, 'AAC'
    # MP3 与 qmc_core 同标准：≥3 个连续合法帧（单个同步字会被乱码偶然骗过）；
    # ID3 前导已被 get_header_metadata_size 跳过，走到这里仍是 ID3 说明
    # 标签长度超出样本，保守放行（与 qmc_core 的 NeedMoreHeader 语义一致）
    if data[:3] == b'ID3' or _scan_for_mp3(data) >= 3:
        return True, 'MP3'
    if data[:4] == b'RIFF':
        return True, 'WAV'
    if len(data) > 12 and data[4:8] == b'ftyp':
        return True, 'M4A/MP4'
    if data[:4] == b'MAC ':
        return True, 'APE'
    if data[:4] == b'FRM8':
        return True, 'DSD (DFF)'
    if data[:4] == b'\x30\x26\xB2\x75':
        return True, 'WMA'
    if data[:4] == b'\x1A\x45\xDF\xA3':
        return True, 'Matroska (MKA/WebM)'
    return False, '无法识别的音频数据'


def flac_audio_md5(data):
    """读取 FLAC STREAMINFO 中的音频 MD5（hex 字符串）。

    STREAMINFO 恒为第一个元数据块：魔数(4) + 块头(4) + 34B body，
    MD5 位于 body[18:34]，即文件偏移 26..42——嵌入歌词等元数据操作
    不会移动该位置。非 FLAC 或数据不足时返回 None。
    """
    if len(data) < 42 or data[:4] != b'fLaC':
        return None
    return data[26:42].hex()


def _check_flac(data):
    """解析 FLAC 元数据块，读取 STREAMINFO。"""
    try:
        pos = 4
        last = False
        streaminfo = None
        pics = 0
        vorbis_comment = False
        while not last and pos + 4 <= len(data):
            head = data[pos]
            last = bool(head & 0x80)
            btype = head & 0x7F
            blen = int.from_bytes(data[pos + 1:pos + 4], 'big')
            body = data[pos + 4:pos + 4 + blen]
            if btype == 0 and len(body) >= 34:
                streaminfo = body
            elif btype == 4:
                vorbis_comment = True
            elif btype == 6:
                pics += 1
            pos += 4 + blen
        if streaminfo is None:
            return False, 'FLAC（缺少 STREAMINFO）'
        # STREAMINFO: u16 min_bs, u16 max_bs, 24bit min_fs, 24bit max_fs,
        #             20bit 采样率, 3bit 声道-1, 5bit 位深-1, 36bit 总采样数, 128bit MD5
        _min_bs, _max_bs = struct.unpack('>HH', streaminfo[:4])
        b = streaminfo[10:18]
        sr_hz = (b[0] << 12) | (b[1] << 4) | (b[2] >> 4)
        ch = ((b[2] >> 1) & 0x07) + 1
        bits = (((b[2] & 0x01) << 4) | (b[3] >> 4)) + 1
        total = ((b[3] & 0x0F) << 32) | int.from_bytes(b[4:8], 'big')
        md5 = streaminfo[18:34]
        dur = total / sr_hz if sr_hz else 0
        md5_hex = md5.hex()
        md5_note = ('MD5=%s' % md5_hex) if md5 != b'\x00' * 16 else 'MD5=空'
        extra = []
        if vorbis_comment:
            extra.append('标签✓')
        if pics:
            extra.append('封面×%d' % pics)
        return True, ('FLAC  %dHz / %dbit / %dch  %d:%02d  %s%s'
                      % (sr_hz, bits, ch, int(dur // 60), int(dur % 60),
                         md5_note, ('  ' + ' '.join(extra)) if extra else ''))
    except Exception as e:
        return False, 'FLAC 解析异常: %s' % e


def _check_ogg(data):
    """从 OggS 首页识别编码（vorbis / opus / flac-in-ogg）。"""
    for magic, name in ((b'\x01vorbis', 'Vorbis'), (b'OpusHead', 'Opus'),
                        (b'\x7fFLAC', 'FLAC')):
        if magic in data[:200]:
            return name
    return None
