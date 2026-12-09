# -*- coding: utf-8 -*-
"""第三轮小改针对性验证（对应《整改复核报告-2026-10-26》N-1 / N-2）。

复现方法取自复核报告第五节，在 %TEMP% 用合成数据完成。
N-2a-前置/N-2h-前置 通过"模拟旧行为判定"给出修改前对比。
"""
import os
import shutil
import struct
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from qmc_core import V1_STATIC_KEY, _transform
import flac_check
import batch

SRC = os.path.join(ROOT, '测试输出', '样本A.flac')
WORK = tempfile.mkdtemp(prefix='qmc_round3_')
RESULTS = []


def check(title, ok, detail=''):
    RESULTS.append(ok)
    print('[%s] %s%s' % ('PASS' if ok else 'FAIL', title,
                         ('  -- ' + detail) if detail else ''))


src = open(SRC, 'rb').read()
SLICE = src[:2 * 1024 * 1024]

# ---------- N-1：清空后计数标签不再被旧统计回写 ----------
print('== N-1：清空路径推进统计代数 ==')
from gui import App

app = App()
big_dir = os.path.dirname(SRC)           # 测试输出\：含 2 个 flac
app.add_inputs([big_dir])                # 后台统计线程启动
app.update()
gen_at_add = app._count_gen

app._clear_files()                       # 修后：空列表分支同样推进代数
gen_after_clear = app._count_gen
check('N-1 清空推进代数（修后）', gen_after_clear == gen_at_add + 1,
      'add 时 gen=%d, 清空后 gen=%d' % (gen_at_add, gen_after_clear))

# 泵事件（真实等待，让 _poll_queue 的 after(100ms) 得以触发）
def pump(seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        app.update()
        time.sleep(0.05)

pump(1.0)   # 在途统计（旧代数）事件此时被处理，但代数不符 → 不应回写
check('N-1 清空后不被在途统计回写',
      app.count_label.cget('text') == '已选 0 项',
      '标签: %r' % app.count_label.cget('text'))

# 显式投递旧代数事件，确认守卫生效
stale_gen = gen_after_clear - 1
app.ui_queue.put(('count', stale_gen, 5, 1))
pump(0.5)
check('N-1 旧代数统计事件不回写',
      app.count_label.cget('text') == '已选 0 项',
      '标签: %r' % app.count_label.cget('text'))

# 当前代数统计正常显示（真实后台线程事件：测试输出\ 恰含 2 个待解密文件）
app.add_inputs([big_dir])
pump(3.0)
check('N-1 当前代数统计正常显示',
      '已选 1 项' in app.count_label.cget('text')
      and '统计中' not in app.count_label.cget('text'),
      '标签: %r' % app.count_label.cget('text'))
app.destroy()

# ---------- N-2：前导 APETAGEX 音频不再被误删 ----------
print()
print('== N-2：check_audio 跳过前导 ID3/APE 标签 ==')

body = SLICE[:64 * 1024]                 # 合法 FLAC 主体（真样本前 64KB）


def ape_block(size_field):
    """32 字节 APEv2 块（头/尾同构）：解析器读 0x0C 处的 size 字段。"""
    return (b'APETAGEX' + struct.pack('<IIII', 2000, size_field, 0, 0xA0000000)
            + b'\x00' * 8)

# 前导 APE 标签：头(32B, size=32) + 尾(32B)，get_header_metadata_size 应跳过 64B
ape_tag = ape_block(32) + ape_block(32)
ape_flac = ape_tag + body

# 修改前对比基线：文件以 APETAGEX 开头，旧 check_audio 直判 data[:4] → 必然"无法识别"
check('N-2a-前置 旧行为确实误判（对比基线）',
      ape_flac[:4] == b'APET' and ape_flac[:4] != b'fLaC',
      '首4字节=%r' % ape_flac[:4])

ok, info = flac_check.check_audio(ape_flac)
check('N-2a 前导 APETAGEX 的音频被识别（修后）', ok, 'info=%r' % info)

# ID3v2 前导（第一轮已知不受影响，回归确认）
# syncsafe 编码的 size=100；标签后接完整 FLAC 流（fLaC 魔数 + 真实块序列）
def syncsafe(n):
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])

id3 = b'ID3\x04\x00\x00' + syncsafe(100) + b'\x00' * 100 + body
ok2, info2 = flac_check.check_audio(id3)
check('N-2b 前导 ID3v2 的音频仍正常', ok2, 'info=%r' % info2)

# 对照组：STREAMINFO MD5=0 的 FLAC（真样本前 64KB，MD5 区间 26..42 清零）
flac_md5_0 = bytearray(body)
flac_md5_0[8 + 18:8 + 34] = bytes(16)
ok3, info3 = flac_check.check_audio(bytes(flac_md5_0))
check('N-2c STREAMINFO MD5=0 的 FLAC 正常', ok3, 'info=%r' % info3)

# 对照组：带未知 metadata 块(type=0x7F) 的 FLAC 不崩溃
block = bytes([0x7F]) + (32).to_bytes(3, 'big') + bytes(32)
flac_unknown = body[:4] + block + body[4:]
try:
    ok4, _ = flac_check.check_audio(flac_unknown)
    check('N-2d 带未知 metadata 块无异常（ok=%s）' % ok4, True)
except Exception as e:  # noqa: BLE001
    check('N-2d 带未知 metadata 块无异常', False, '%r' % e)

ok5, _ = flac_check.check_audio(b'FRM8' + bytes(60))
check('N-2e DFF 正常', ok5)
ok6, _ = flac_check.check_audio(b'\x30\x26\xB2\x75' + bytes(60))
check('N-2f WMA 正常', ok6)
ok7, _ = flac_check.check_audio(b'\x1A\x45\xDF\xA3' + bytes(60))
check('N-2g Matroska 正常', ok7)

# 端到端：前导 APE 的 v1 加密文件解密后不再被删除（复核报告复现方法）
in_n2 = os.path.join(WORK, '前置APE.qmcflac')
enc = _transform(ape_flac, 0, V1_STATIC_KEY)
open(in_n2, 'wb').write(enc)
res = batch.process_file(in_n2, os.path.join(WORK, 'out'), auto_fetch=False,
                         overwrite=True)
check('N-2h 端到端：前导APE音频解密保留', res['status'] == 'ok'
      and res['output'] and os.path.exists(res['output']),
      'status=%s err=%s' % (res['status'], res['err'][:80]))
if res['output'] and os.path.exists(res['output']):
    out_data = open(res['output'], 'rb').read()
    check('N-2i 输出字节级一致', out_data == ape_flac, 'len=%d' % len(out_data))

shutil.rmtree(WORK, ignore_errors=True)
print()
print('==== 第三轮针对性验证: %d/%d 通过 ===='
      % (sum(1 for r in RESULTS if r), len(RESULTS)))
sys.exit(0 if all(RESULTS) else 1)
