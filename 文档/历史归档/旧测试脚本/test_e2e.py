# -*- coding: utf-8 -*-
"""端到端实测：凭据提取 → ekey 获取 → 解密样本 → FLAC 校验。输出做脱敏处理。"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ekey_fetch
import ekey_store
import batch


def mask(s, keep=6):
    if not s:
        return '(空)'
    return s[:keep] + '…(共%d字符)' % len(s)


print('== 1. 凭据提取 ==')
try:
    uin = ekey_fetch.read_uin()
    print('uin:', mask(uin))
    authst = ekey_fetch.get_authst_from_cookie_files()
    if authst:
        print('authst 来源: SetCookie 数据文件,', mask(authst))
    else:
        pids = ekey_fetch.find_qqmusic_pids()
        print('SetCookie 无凭据, 目标进程:', pids)
        for pid, name in pids:
            authst = ekey_fetch.scan_process_for_authst(pid)
            if authst:
                print('authst 来源: %s(PID %d) 内存,' % (name, pid), mask(authst))
                break
    if not authst:
        print('!! 未获取到 authst')
        sys.exit(1)
except ekey_fetch.EkeyFetchError as e:
    print('凭据获取失败:', e)
    sys.exit(1)

print()
print('== 2. 样本 musicex footer 解析 ==')
samples = [
    r'<项目目录>\样本文件\样本B.mflac',
    r'<项目目录>\样本文件\样本A.mflac',
]
for s in samples:
    with open(s, 'rb') as f:
        f.seek(max(0, os.path.getsize(s) - 1024))
        info = ekey_fetch.parse_musicex_footer(f.read(1024))
    print(os.path.basename(s))
    print('   song_id=%s  mid=%s  filename=%s' % (
        info['song_id'], info['media_mid'], info['filename']))

print()
print('== 3. 请求 ekey 并解密 ==')
out_dir = r'<项目目录>\测试输出'
summary = batch.run_batch(
    samples, out_dir,
    auto_fetch=True, overwrite=True,
    on_file_start=lambda i, n, p: print('[%d/%d] %s' % (i + 1, n, os.path.basename(p))),
    on_progress=lambda done, total: None,
    on_file_done=lambda i, n, r: print('   -> %s | %s | %s' % (r['status'], r['info'], r['err'])),
    log=print)

print()
print('== 汇总 ==  成功:%d 警告:%d 需密钥:%d 失败:%d' % (
    summary['ok'], summary['warn'], summary['needkey'], summary['fail']))
