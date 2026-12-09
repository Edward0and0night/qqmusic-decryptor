# -*- coding: utf-8 -*-
"""QQ音乐解密助手 —— 入口。

用法：
  双击/无参数        启动图形界面
  main.py 文件/目录…  启动图形界面并预填（支持把文件拖到 exe 图标上）
  main.py --cli …    命令行批量解密
  main.py --selftest 算法自检（官方测试向量）
"""

import os
import sys


def main():
    args = sys.argv[1:]
    here = os.path.dirname(os.path.abspath(__file__))
    app_dir = os.path.join(here, 'app')
    for p in (app_dir, here):
        if p not in sys.path:
            sys.path.insert(0, p)

    if '--selftest' in args:
        import qmc_core
        return 0 if qmc_core.run_self_test() else 1

    if '--cli' in args:
        args.remove('--cli')
        return _run_cli(args)

    from gui import run_gui
    run_gui(args or None)
    return 0


def _run_cli(args):
    import argparse
    import batch

    # 三种输出环境兼容：
    #   a) GBK 控制台/重定向管道 → 重配置为 UTF-8（无效字符替换，不再 UnicodeEncodeError）
    #   b) --windowed exe（stdout 为 None）→ 日志改写到文件
    #   c) 打印本身失败也不得中断批处理
    log_file = None
    if sys.stdout is None:
        log_dir = os.path.join(os.environ.get('LOCALAPPDATA')
                               or os.path.expanduser('~'), 'QQMusicDecryptor')
        try:
            os.makedirs(log_dir, exist_ok=True)
            log_file = open(os.path.join(log_dir, 'cli_last_run.log'),
                            'w', encoding='utf-8')
        except OSError:
            log_file = None
    else:
        for name in ('stdout', 'stderr'):
            stream = getattr(sys, name, None)
            if stream is not None and hasattr(stream, 'reconfigure'):
                try:
                    stream.reconfigure(encoding='utf-8', errors='replace')
                except Exception:
                    pass

    def log(msg):
        try:
            if log_file is not None:
                log_file.write(msg + '\n')
                log_file.flush()
            else:
                print(msg, flush=True)
        except Exception:
            pass

    parser = argparse.ArgumentParser(description='QQ音乐解密助手（命令行模式）')
    parser.add_argument('input', nargs='+', help='加密文件或目录')
    parser.add_argument('-o', '--output-dir', default=None, help='输出目录（默认与源文件同目录）')
    parser.add_argument('--no-fetch', action='store_true', help='禁止联网自动获取密钥')
    parser.add_argument('--lyrics', action='store_true',
                        help='嵌入歌词到 FLAC/OGG/MP3（优先同名 .lrc，其次在线取词）')
    parser.add_argument('--overwrite', action='store_true', help='覆盖已存在的输出文件')
    parser.add_argument('--ekey', default=None, help='手动指定 EKey（无内嵌密钥的文件）')
    parser.add_argument('--ekey-db', default=None, metavar='DB',
                        help='本机密钥库 player_process_db，按文件名/MID 查找 EKey')
    parser.add_argument('--try-all-keys', action='store_true',
                        help='配合 --ekey-db：找不到时用库中全部密钥逐一试解')
    parser.add_argument('-j', '--jobs', type=int, default=1,
                        help='并发解密文件数（1-8，默认 1）')
    ns = parser.parse_args(args)

    summary = batch.run_batch(
        ns.input, ns.output_dir,
        auto_fetch=not ns.no_fetch, overwrite=ns.overwrite,
        embed_lyrics=ns.lyrics,
        manual_ekey=ns.ekey, key_db=ns.ekey_db, try_all_keys=ns.try_all_keys,
        jobs=ns.jobs,
        on_file_start=lambda i, n, p: log('[%d/%d] %s' % (i + 1, n, os.path.basename(p))),
        on_file_done=lambda i, n, r: log('  %s %s%s%s' % (
            '✔' if r['status'] in ('ok', 'warn') else '✖',
            r['name'],
            '  → ' + str(r['output']) if r['output'] else '',
            '  ' + r['err'].splitlines()[0] if r['err'] else '')),
        on_progress=None, cancel=None, log=log)

    ok = summary['ok'] + summary['warn']
    log('----')
    log('完成：%d 个文件 → 成功 %d · 需密钥 %d · 失败 %d'
        % (summary['total'], ok, summary['needkey'], summary['fail']))
    for res in summary['results']:
        if res['status'] == 'needkey' and res['err']:
            log('🔑 %s：%s' % (res['name'], res['err']))
    if log_file is not None:
        try:
            log_file.close()
        except OSError:
            pass
    return 0 if summary['fail'] == 0 and summary['needkey'] == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
