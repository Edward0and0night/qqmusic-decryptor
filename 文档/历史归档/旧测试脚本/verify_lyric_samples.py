# -*- coding: utf-8 -*-
"""验证 测试输出 歌词样例，结果写 UTF-8 文件（规避控制台编码）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mutagen.flac import FLAC

OUT = os.path.join(os.path.dirname(HERE), '测试输出')
lines_out = []
ok = True
for name in ('样本A.flac', '样本B.flac'):
    p = os.path.join(OUT, name)
    f = FLAC(p)
    lrc = (f.get('LYRICS') or [''])[0]
    ti = ''
    for line in lrc.splitlines():
        if line.startswith('[ti:'):
            ti = line[4:].rstrip(']')
            break
    n = len(lrc.splitlines())
    has_unsync = 'UNSYNCEDLYRICS' in f
    lines_out.append('%s  LYRICS行数=%d  [ti:]=%s  UNSYNCEDLYRICS=%s'
                     % (name, n, ti, has_unsync))
    ok = ok and n > 20 and has_unsync
lines_out.append('歌词样例恢复' + (' ✔' if ok else ' ✖'))
open(os.path.join(HERE, 'verify_result.txt'), 'w',
     encoding='utf-8').write('\n'.join(lines_out))
sys.exit(0 if ok else 1)
