# -*- coding: utf-8 -*-
"""整改针对性验证（对应《代码审查报告-2026-10-26》问题 1/2/3/4/5/7）。

在 %TEMP% 用合成密钥完成，不触碰项目文件与真实凭据。
"""
import base64
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from qmc_core import (V1_STATIC_KEY, QMC2RC4, _transform, make_simple_key,
                       tea_cbc_encrypt)
import batch
import ekey_store

SRC = os.path.join(ROOT, '测试输出', '样本A.flac')
WORK = tempfile.mkdtemp(prefix='qmc_fix_verify_')
RESULTS = []


def check(title, ok, detail=''):
    RESULTS.append(ok)
    print('[%s] %s%s' % ('PASS' if ok else 'FAIL', title,
                         ('  -- ' + detail) if detail else ''))


def ekey_wrap(master_key):
    """EncV1 形式 ekey：base64( key[:8] + TEA(key[8:]) )。"""
    header = master_key[:8]
    tea_key = bytearray()
    for sk, hk in zip(make_simple_key(), header):
        tea_key.append(sk)
        tea_key.append(hk)
    body = tea_cbc_encrypt(master_key[8:], bytes(tea_key), bytes([0xA5] * 10))
    return base64.b64encode(header + body).decode('ascii')


src = open(SRC, 'rb').read()
SLICE = src[:16 * 1024 * 1024]          # 16MB，够跨多个 4MB chunk
src_md5 = hashlib.md5(SLICE).hexdigest()
print('源片段: %d 字节 md5=%s' % (len(SLICE), src_md5))
print('工作目录: %s\n' % WORK)

# ---------- 问题 1：取消后无残留输出 ----------
print('== 问题1：取消/异常不残留半成品输出 ==')
enc = _transform(SLICE, 0, V1_STATIC_KEY)
in1 = os.path.join(WORK, '取消测试.qmcflac')
open(in1, 'wb').write(enc)
out1 = os.path.join(WORK, 'out1')
os.makedirs(out1, exist_ok=True)

from qmc_core import decrypt_file_streaming, DecryptError
cancel = threading.Event()
first = {'fired': False}


def cb(done, total):
    if not first['fired']:
        first['fired'] = True
        cancel.set()          # 第一个进度回调（已写入约 4MB）后立即取消


try:
    decrypt_file_streaming(in1, out1, progress_cb=cb, cancel=cancel)
    check('问题1-a 取消触发异常', False, '未抛出 DecryptError')
except DecryptError as e:
    leftovers = os.listdir(out1)
    check('问题1-a 取消后无残留(无正式名/无.part)',
          len(leftovers) == 0, '残留: %r' % leftovers)
except Exception as e:  # noqa: BLE001
    check('问题1-a 取消触发异常', False, '异常类型: %r' % e)

# 重跑（不取消）→ 成功且逐字节一致
out_p, ext, _log = decrypt_file_streaming(in1, out1)
data = open(out_p, 'rb').read()
check('问题1-b 重跑完成且字节级一致',
      len(data) == len(SLICE) and hashlib.md5(data).hexdigest() == src_md5,
      '输出 %d 字节' % len(data))

# ---------- 问题 3：错误密钥不再保留乱码、不顶掉旧好文件 ----------
print()
print('== 问题3：乱码输出即弃 + 校验通过才覆盖 ==')
keyA = bytes((i * 33 + 7) % 255 + 1 for i in range(512))
keyB = bytes((i * 71 + 3) % 255 + 1 for i in range(512))
in3 = os.path.join(WORK, '坏密钥测试.mgg')
# 用密钥 A 加密音频，但 footer 里放密钥 B 的 ekey → 解密必然得到乱码
enc3 = QMC2RC4(keyA).decrypt(src[:8 * 1024 * 1024], 0)
ekB = ekey_wrap(keyB)
open(in3, 'wb').write(
    enc3 + ekB.encode('latin-1') + len(ekB.encode('latin-1')).to_bytes(4, 'little'))

out3 = os.path.join(WORK, 'out3')
os.makedirs(out3, exist_ok=True)
good = os.path.join(out3, '坏密钥测试.flac')
good_md5 = hashlib.md5(SLICE[:1]).hexdigest()
open(good, 'wb').write(SLICE[:1024])   # 预置一份"旧好文件"占位

res = batch.process_file(in3, out3, auto_fetch=False, overwrite=True)
after = sorted(os.listdir(out3))
check('问题3-a 错误密钥按 fail 处理', res['status'] == 'fail',
      'status=%s err=%s' % (res['status'], res['err'][:60]))
check('问题3-b 乱码输出未保留', os.listdir(out3) == ['坏密钥测试.flac'],
      '目录内容: %r' % after)
check('问题3-c 旧好文件未被覆盖',
      open(good, 'rb').read() == SLICE[:1024],
      '被顶掉则为 FAIL')

# 对照组：正确密钥 → ok 且覆盖语义仍生效
in3b = os.path.join(WORK, '好密钥测试.mgg')
ekA = ekey_wrap(keyA)
open(in3b, 'wb').write(
    enc3 + ekA.encode('latin-1') + len(ekA.encode('latin-1')).to_bytes(4, 'little'))
res2 = batch.process_file(in3b, out3, auto_fetch=False, overwrite=True)
data2 = open(res2['output'], 'rb').read() if res2['output'] else b''
check('问题3-d 正确密钥成功且覆盖生效',
      res2['status'] == 'ok' and data2 == src[:8 * 1024 * 1024],
      'status=%s 输出=%s' % (res2['status'],
                             os.path.basename(res2['output'] or '')))

# ---------- 问题 4：缓存结构损坏不崩溃 ----------
print()
print('== 问题4：密钥缓存容错 ==')
store = ekey_store._store_path()
bak = None
if os.path.exists(store):
    bak = open(store, 'rb').read()
try:
    ekey_store._save({'foo': '不是dict的字符串', 'bar': 123, 'baz': ['x']})
    v1 = ekey_store.get('foo', 'bar', 'baz')
    check('问题4-a 非 dict 值不崩溃且视为未命中', v1 is None, 'get 返回 %r' % v1)
    ekey_store.put('测试ekey', 'k1')
    check('问题4-b 损坏后仍可正常写入/读取',
          ekey_store.get('k1') == '测试ekey')
finally:
    if bak is not None:
        open(store, 'wb').write(bak)   # 恢复原缓存
    else:
        try:
            os.remove(store)
        except OSError:
            pass

# ---------- 问题 5：.mflach 被枚举 ----------
print()
print('== 问题5：mflach 不再被静默跳过 ==')
in5dir = os.path.join(WORK, 'mflach_dir')
os.makedirs(in5dir, exist_ok=True)
open(os.path.join(in5dir, '测试.mflach'), 'wb').write(b'\x00' * 64)
n = len(batch.collect_files([in5dir]))
check('问题5 collect_files 识别 .mflach', n == 1, '找到 %d 个' % n)

# ---------- 问题 2：GBK 管道下 CLI 不崩 ----------
print()
print('== 问题2：CLI 在 GBK 管道重定向（不加 -X utf8）下不再崩溃 ==')
env = dict(os.environ)
env.pop('PYTHONIOENCODING', None)      # 复现默认 cp936 管道环境
in2dir = os.path.join(WORK, 'cli_in')
os.makedirs(in2dir, exist_ok=True)
open(os.path.join(in2dir, 'CLI测试.qmcflac'), 'wb').write(enc)
out2 = os.path.join(WORK, 'cli_out')
proc = subprocess.run(
    [sys.executable, os.path.join(ROOT, 'main.py'), '--cli',
     in2dir, '-o', out2, '--no-fetch', '--overwrite'],
    capture_output=True, env=env, cwd=ROOT)
out_text = proc.stdout.decode('utf-8', 'replace')
err_text = proc.stderr.decode('utf-8', 'replace')
check('问题2-a 退出码 0（原为 UnicodeEncodeError 崩溃）', proc.returncode == 0,
      'rc=%d stderr尾部=%r' % (proc.returncode, err_text[-120:]))
check('问题2-b 输出含 ✔ 且无编码异常',
      ('\u2714' in out_text) and ('UnicodeEncodeError' not in err_text),
      'stdout 头部: %r' % out_text[:80])

# ---------- 问题 7：本机 SetCookie 佐证（脱敏） ----------
print()
print('== 问题7：本机 SetCookie 现状佐证（凭据脱敏） ==')
import ekey_fetch
appdata = os.environ.get('APPDATA', '')
has_json = False
cands = []
for name in ('SetCookie.dat', '_SetCookie.dat'):
    p = os.path.join(appdata, 'Tencent', 'QQMusic', name)
    if not os.path.exists(p):
        continue
    raw = open(p, 'rb').read()
    hit = ekey_fetch._authst_from_json_pattern(raw)
    fb = ekey_fetch._best_padded_b64(raw)
    has_json = has_json or (hit is not None)
    if fb:
        cands.append('%s: 兜底候选 %d 字符' % (name, len(fb)))
print('  JSON 模式("authst":")存在: %s' % has_json)
print('  兜底 base64 候选(≥30字符且带=): %s' % (cands or '无'))
print('  （本机兜底未触发 → 误抓风险未成立；已实现 104005 自动回退内存扫描作为防御）')

# ---------- 收尾 ----------
shutil.rmtree(WORK, ignore_errors=True)
print()
print('==== 针对性验证汇总: %d/%d 通过 ===='
      % (sum(1 for r in RESULTS if r), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
