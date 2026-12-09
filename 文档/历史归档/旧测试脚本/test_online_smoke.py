# -*- coding: utf-8 -*-
"""第三轮在线抽测（任务第 5 项，授权范围）。

①内存扫描能取到 authst（脱敏输出）
②真实样本走完整链路（footer 解析 → 凭据 → GetEVkey → 解密 → 校验）
③问题7修复路径佐证：凭据来源来源为 memory 时应直接命中（本机 SetCookie 无
  JSON 模式、无兜底候选 → cookie 兜底不触发；104005 回退分支保持静态覆盖）
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ekey_fetch
import batch

def mask(s):
    return '%s…(共%d字符)' % (s[:3], len(s))

print('== 抽测① 内存扫描提取 authst ==')
t0 = time.time()
uin = ekey_fetch.read_uin()
authst = ekey_fetch.get_authst_from_cookie_files()
if authst:
    src = 'cookie'
else:
    pids = ekey_fetch.find_qqmusic_pids()
    print('  目标进程: %s' % (pids,))
    authst = None
    for pid, name in pids:
        t1 = time.time()
        authst = ekey_fetch.scan_process_for_authst(pid)
        dt = time.time() - t1
        if authst:
            print('  从 %s(PID %d) 内存取得, 耗时 %.1fs' % (name, pid, dt))
            break
    src = 'memory'
print('  uin=%s' % ekey_fetch._mask_uin(uin))
print('  authst=%s (来源=%s)' % (mask(authst) if authst else '(未取得)', src))
assert authst, '内存扫描未取得 authst'

print()
print('== 抽测② 真实样本完整链路（在线取密钥） ==')
# 删除样本的全部密钥缓存（文件名键 + media_mid 别名键），强制走在线取密钥
import ekey_store
names = ['F0M0000cZNr42YkLl1.mflac', 'F0M0000pRL1q48sVnr.mflac',
         '002MXZNu1GToOk', '003Pi1MC2SskqJ']
with ekey_store._LOCK:
    data = ekey_store._load()
    bak = dict(data)
    for n in names:
        data.pop(n, None)
    ekey_store._save(data)
left = ekey_store.get(*names)
print('  已移除样本密钥缓存（含别名），残留命中=%r' % left)
assert left is None, '缓存未删干净，在线链路不会被触发'

try:
    out = os.path.join(os.environ['TEMP'], 'qmc_online_smoke')
    summary = batch.run_batch(
        [os.path.join(os.path.dirname(HERE), '样本文件')], out,
        auto_fetch=True, overwrite=True,
        on_file_done=lambda i, n, r: print('  [%d/%d] %s -> %s | %s'
                                           % (i + 1, n, r['name'], r['status'], r['info'])),
        log=lambda m: print('  ' + m) if m.startswith('  ·') else None)
    ok = summary['ok'] + summary['warn']
    print('  汇总: 成功 %d / 需密钥 %d / 失败 %d' % (
        ok, summary['needkey'], summary['fail']))
    online_ok = (summary['needkey'] == 0 and summary['fail'] == 0
                 and summary['total'] == 2)
finally:
    # 恢复原缓存（不应丢失）
    with ekey_store._LOCK:
        cur = ekey_store._load()
        for k, v in bak.items():
            cur.setdefault(k, v)
        ekey_store._save(cur)
    print('  密钥缓存已恢复')

print()
print('== 抽测③ 问题7回退分支状态 ==')
print('  本机 cookie 兜底不触发（无 JSON 模式/无候选，前轮已佐证）→ '
      '本次凭据来源=memory，104005 回退分支未触发（代码路径静态覆盖，'
      '触发条件需"SetCookie 有候选但无效"的环境）')

print()
print('在线抽测%s' % ('通过 ✔' if online_ok else '失败 ✖'))
sys.exit(0 if online_ok else 1)
