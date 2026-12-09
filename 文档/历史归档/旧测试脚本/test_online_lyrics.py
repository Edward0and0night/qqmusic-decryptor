# -*- coding: utf-8 -*-
"""在线歌词获取实测（已授权）：样本复制到 %TEMP%（不带 .lrc）→ 强制在线取词。"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import mutagen.flac
import batch

SAMPLES = os.path.join(ROOT, '样本文件')
WORK = tempfile.mkdtemp(prefix='qmc_lyrics_online_')
in_dir = os.path.join(WORK, 'in')
out_dir = os.path.join(WORK, 'out')
os.makedirs(in_dir, exist_ok=True)

# 只复制 .mflac（不带 .lrc），强制走在线路径
n = 0
for f in os.listdir(SAMPLES):
    if f.lower().endswith('.mflac'):
        shutil.copyfile(os.path.join(SAMPLES, f), os.path.join(in_dir, f))
        n += 1
print('已复制 %d 个 .mflac（不带 .lrc）到 %s' % (n, in_dir))

summary = batch.run_batch(
    [in_dir], out_dir, auto_fetch=True, overwrite=True, embed_lyrics=True,
    on_file_done=lambda i, t, r: print('[%d/%d] %s -> %s | %s'
                                       % (i + 1, t, r['name'], r['status'], r['info'])),
    log=print)

ok = True
for res in summary['results']:
    out = res['output']
    if not out or not os.path.exists(out):
        print('✖ %s 无输出' % res['name'])
        ok = False
        continue
    f = mutagen.flac.FLAC(out)
    lrc = (f.get('LYRICS') or [''])[0]
    has = '你好' in lrc or len(lrc) > 50
    preview = [l for l in lrc.splitlines() if l.startswith('[') and 'by:' not in l][:4]
    print('--- %s ---' % os.path.basename(out))
    for l in preview:
        print('   ', l)
    print('   歌词总行数: %d' % len(lrc.splitlines()))
    if not has:
        ok = False
        print('   ✖ 未取得有效歌词')

shutil.rmtree(WORK, ignore_errors=True)
print()
print('在线歌词实测%s' % ('通过 ✔' if ok else '未完全通过 ✖'))
sys.exit(0 if ok else 1)
