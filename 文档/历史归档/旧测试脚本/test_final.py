# -*- coding: utf-8 -*-
"""最终回归：用缓存的密钥对真实样本做完整解密（无需客户端运行）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import batch

out = r'<项目目录>\测试输出'
summary = batch.run_batch(
    [r'<项目目录>\样本文件'], out,
    auto_fetch=True, overwrite=True,
    on_file_start=lambda i, n, p: print('[%d/%d] %s' % (i + 1, n, os.path.basename(p))),
    on_file_done=lambda i, n, r: print('   -> %s | %s' % (r['status'], r['info'])),
    log=print)

print()
print('汇总: 成功 %d, 警告 %d, 需密钥 %d, 失败 %d'
      % (summary['ok'], summary['warn'], summary['needkey'], summary['fail']))
sys.exit(0 if summary['ok'] + summary['warn'] == summary['total'] else 1)
