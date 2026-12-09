# -*- coding: utf-8 -*-
"""可移植测试夹具：合成 FLAC / MP3 / OGG 与 QMC 加密文件构造。

不依赖任何真实歌曲样本；全部数据在内存或临时目录中生成。
"""

import base64
import os
import struct
import sys
from zlib import compress

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from qmc_core import (V1_STATIC_KEY, _transform, make_simple_key,
                      tea_cbc_encrypt)


def make_flac(seed=b'\x11', seconds=1):
    """最小合法 FLAC：fLaC + STREAMINFO(34B, last 块) + 伪音频帧数据。

    结构校验只读元数据块；伪帧数据用于字节级还原对比。
    """
    sr, ch, bits, total = 44100, 2, 16, 44100 * seconds
    si = struct.pack('>HH', 4096, 4096) + b'\x00' * 6
    b = bytearray(8)
    b[0] = (sr >> 12) & 0xFF
    b[1] = (sr >> 4) & 0xFF
    b[2] = ((sr & 0xF) << 4) | ((ch - 1) << 1) | (((bits - 1) >> 4) & 1)
    b[3] = (((bits - 1) & 0xF) << 4) | ((total >> 32) & 0xF)
    b[4:8] = (total & 0xFFFFFFFF).to_bytes(4, 'big')
    si += bytes(b) + seed * 16  # 非零音频 MD5
    payload = bytes((i * 31 + 7) & 0xFF for i in range(8192))
    return b'fLaC' + bytes([0x80]) + len(si).to_bytes(3, 'big') + si + payload


def make_mp3(frames=16):
    """若干连续合法 MPEG1 Layer3 帧（128kbps/44100Hz，帧长 417/418）。"""
    out = bytearray()
    for i in range(frames):
        hdr = 0xFFFB9000  # sync+MPEG1+L3+128k+44.1k，无 padding → 帧长恒 417
        out += hdr.to_bytes(4, 'big')
        out += bytes((i * 17 + j) & 0xFF for j in range(413))
    return bytes(out)


def make_ogg_vorbis():
    """OggS 首页 + Vorbis 识别头（结构校验只嗅探魔数，够 check_audio 用）。"""
    ident = b'\x01vorbis' + struct.pack('<I', 0) + b'\x02' + \
        struct.pack('<Q', 44100) + struct.pack('<iii', 0, 128000, 0) + \
        struct.pack('<Q', 0) + b'\x01' + b'\x01'
    page = b'OggS' + b'\x00\x02' + b'\x00' * 8 + struct.pack('<I', 1) + \
        b'\x00' * 4 + b'\x00' * 4 + bytes([1, len(ident)]) + ident
    return page + b'\x00' * 256


def ekey_wrap(master_key):
    """构造 EncV1 ekey：base64( key[:8] + TEA(key[8:]) )（真实格式）。"""
    header = master_key[:8]
    tea_key = bytearray()
    for sk, hk in zip(make_simple_key(), header):
        tea_key.append(sk)
        tea_key.append(hk)
    body = tea_cbc_encrypt(master_key[8:], bytes(tea_key), bytes([0xA5] * 10))
    return base64.b64encode(header + body).decode('ascii')


def enc_v1(audio):
    return _transform(audio, 0, V1_STATIC_KEY)


def enc_v2(audio, master_key):
    """加密音频 + PcV1Legacy footer（内嵌 ekey）。"""
    from qmc_core import make_qmc2_cipher
    ek = ekey_wrap(master_key).encode('ascii')
    return make_qmc2_cipher(master_key).decrypt(audio, 0) + \
        ek + len(ek).to_bytes(4, 'little')


def make_musicex_footer(song_id=403778, mid='002MXZNu1GToOk',
                        filename='M800002MXZNu1GToOk.mflac', size=0xC0):
    """构造 musicex footer：song_id + 2*u32 + mid[60] + filename[100] + u32，
    尾部 size(u32) + version(u32) + b'musicex\\x00'。字符串 UTF-16LE 零结尾。"""
    inner = bytearray(size - 0x10)
    inner[0:4] = song_id.to_bytes(4, 'little')
    mb = mid.encode('utf-16-le')
    fb = filename.encode('utf-16-le')
    assert len(mb) < 60 and len(fb) < 100
    inner[12:12 + len(mb)] = mb
    inner[72:72 + len(fb)] = fb
    return bytes(inner) + size.to_bytes(4, 'little') + \
        (1).to_bytes(4, 'little') + b'musicex\x00'


def encrypt_qrc(xml_text, key):
    """QRC 自加密（测试往返用）：zlib → 补零到 8 的倍数 → 3DES 加密 → hex。"""
    import tripledes
    comp = compress(xml_text.encode('utf-8'))
    pad = (-len(comp)) % 8
    comp_padded = comp + b'\x00' * pad
    sched = tripledes.tripledes_key_setup(key, tripledes.ENCRYPT)
    out = bytearray()
    for i in range(0, len(comp_padded), 8):
        out += tripledes.tripledes_crypt(bytearray(comp_padded[i:i + 8]), sched)
    return out.hex()