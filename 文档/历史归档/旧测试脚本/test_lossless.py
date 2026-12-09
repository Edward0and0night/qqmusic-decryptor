# -*- coding: utf-8 -*-
"""无损性验证：用已知密钥构造 v1 / v2-Map / v2-RC4 三种加密文件，
走 batch 完整流程解密，与源音频做逐字节对比。"""
import base64
import os
import shutil
import sys
import hashlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from qmc_core import (V1_STATIC_KEY, QMC2Map, QMC2RC4, tea_cbc_encrypt,
                       make_simple_key, _transform)
import batch

SRC = r'<项目目录>\测试输出\样本A.flac'
OUT = r'<项目目录>\虚拟测试'
OUTDIR = os.path.join(OUT, '解密输出')
shutil.rmtree(OUTDIR, ignore_errors=True)
os.makedirs(OUT, exist_ok=True)

src = open(SRC, 'rb').read()
src_md5 = hashlib.md5(src).hexdigest()
print('源文件: %d 字节, md5=%s' % (len(src), src_md5))


def ekey_wrap(master_key):
    """构造 EncV1 形式的 ekey：ekey = base64( key[:8] + TEA(key[8:]) )。

    真实格式中 header 就是主密钥的前 8 字节（明文），解密时与 TEA 解出的
    body 拼回完整密钥。
    """
    header = master_key[:8]
    tea_key = bytearray()
    for sk, hk in zip(make_simple_key(), header):
        tea_key.append(sk)
        tea_key.append(hk)
    body = tea_cbc_encrypt(master_key[8:], bytes(tea_key), bytes([0xA5] * 10))
    return base64.b64encode(header + body).decode('ascii')


def xor_full(data, gen):
    return bytes(b ^ next(gen) for b in data)


# ---- 1. v1 静态密钥 (.qmcflac) ----
enc1 = _transform(src, 0, V1_STATIC_KEY)
p1 = os.path.join(OUT, '无损测试一.qmcflac')
open(p1, 'wb').write(enc1)

# ---- 2. v2 Map (短密钥, .mflac 尾部含 ekey) ----
key2 = bytes((i * 37 + 11) % 251 for i in range(120))          # 120 字节 → Map
cipher2 = QMC2Map(key2)
enc2 = cipher2.decrypt(src, 0)                                  # XOR 对称
ek2 = ekey_wrap(key2)
p2 = os.path.join(OUT, '无损测试二.mflac')
open(p2, 'wb').write(enc2 + ek2.encode('latin-1') + len(ek2.encode('latin-1')).to_bytes(4, 'little'))

# ---- 3. v2 RC4 (长密钥, .mgg 尾部含 ekey) ----
key3 = bytes((i * 91 + 5) % 255 + 1 for i in range(512))        # 512 字节 → RC4
cipher3 = QMC2RC4(key3)
enc3 = cipher3.decrypt(src, 0)
ek3 = ekey_wrap(key3)
p3 = os.path.join(OUT, '无损测试三.mgg')
open(p3, 'wb').write(enc3 + ek3.encode('latin-1') + len(ek3.encode('latin-1')).to_bytes(4, 'little'))

print('已生成 3 个模拟加密文件\n')


def gen_bytes(x):
    return iter(x)


summary = batch.run_batch(
    [OUT], OUTDIR, auto_fetch=False, overwrite=True,
    on_file_start=lambda i, n, p: print('[%d/%d] %s' % (i + 1, n, os.path.basename(p))),
    on_file_done=lambda i, n, r: print('   -> %s | %s | %s' % (r['status'], r['output'], r['info'])),
    log=lambda m: print('  ' + m) if m.startswith('  ·') else None)

print()
print('== 逐字节对比 ==')
cases = [
    ('无损测试一.flac', 'v1 静态密钥'),
    ('无损测试二.flac', 'v2 Map 密码'),
    ('无损测试三.flac', 'v2 RC4 密码'),
]
all_ok = True
for fname, label in cases:
    p = os.path.join(OUTDIR, fname)
    if not os.path.exists(p):
        print('%-12s ✖ 输出缺失' % label)
        all_ok = False
        continue
    out = open(p, 'rb').read()
    same = out == src
    print('%-12s %s  (%d 字节, md5=%s)' % (
        label, '✔ 与源文件完全一致' if same else '✖ 不一致!', len(out),
        hashlib.md5(out).hexdigest()))
    all_ok = all_ok and same

print()
print('结论：' + ('全部字节级一致，无损性验证通过 ✔' if all_ok else '存在差异 ✖'))
sys.exit(0 if all_ok else 1)
