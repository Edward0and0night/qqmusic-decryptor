# -*- coding: utf-8 -*-
"""批量解密编排：扫描 → 逐文件解密（含 musicex 取密钥）→ 校验 → 汇总。"""

import os
import threading
from concurrent.futures import ThreadPoolExecutor

from qmc_core import (ALL_EXTENSIONS, DecryptError, decrypt_file_streaming,
                       parse_footer, FooterParseError)
import ekey_fetch
import ekey_store
import flac_check
import lyrics

_TARGETS_LOCK = threading.Lock()


def _replace_fail_reason(exc, target):
    """把 os.replace 覆盖失败的 OSError 归类为用户可读的原因。

    Windows 上「文件被播放器锁定」与「无写权限」常同为 WinError 5，
    无法可靠区分，因此只对能确定的情形给出具体文案：
      - WinError 32/33（共享/锁定冲突）→ 正被其他程序使用
      - 目标带只读属性（os.access 在 Windows 上即检查该属性）→ 只读
      - 其余 PermissionError / WinError 5 → 两种可能并列提示，不硬猜
    """
    win = getattr(exc, 'winerror', None)
    if win in (32, 33):
        return '目标文件正被其他程序使用（可能正在播放）'
    if isinstance(exc, PermissionError) or win == 5:
        try:
            if os.path.exists(target) and not os.access(target, os.W_OK):
                return '目标文件为只读，无法覆盖'
        except OSError:
            pass
        return '无法覆盖目标文件（可能正在播放，或缺少写入权限）'
    return '覆盖目标文件失败（%s）' % (getattr(exc, 'strerror', None) or exc)
_RESERVED = {}       # 在途占位名→源文件（qmc_core 选名时登记，发布时消费）
_BASE_CLAIMED = {}   # 基名→首个发布它的源文件（覆盖语义先到先得）
_BATCH_ACTIVE = False  # run_batch 执行中标志（独立调用不登记基名所有权）


def collect_files(inputs):
    """把输入（文件/目录）展开成待处理文件列表（按已知扩展名过滤，绝对路径去重）。"""
    seen = set()
    files = []
    for p in inputs:
        p = os.path.abspath(p)
        found = []
        if os.path.isdir(p):
            for root, _dirs, names in os.walk(p):
                for n in sorted(names):
                    ext = os.path.splitext(n)[1].lstrip('.').lower()
                    if ext in ALL_EXTENSIONS:
                        found.append(os.path.join(root, n))
        elif os.path.isfile(p):
            found.append(p)
        for f in found:
            key = os.path.normcase(os.path.abspath(f))
            if key not in seen:
                seen.add(key)
                files.append(f)
    return files


def _classify(path):
    """读取文件尾部并解析 footer；无法解析时返回 None。"""
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        f.seek(max(0, size - 1024))
        tail = f.read(1024)
    try:
        footer = parse_footer(tail)
    except FooterParseError:
        footer = None
    return footer


def process_file(path, output_dir, auto_fetch=True, overwrite=False,
                 embed_lyrics=False, progress_cb=None, cancel=None, log=None,
                 overwrite_targets=None, manual_ekey=None, key_db=None,
                 try_all_keys=False, file_index=0):
    """解密单个文件。返回结果 dict。不抛异常（失败也返回 dict）。

    embed_lyrics=True 时，解密成功并校验通过后尝试嵌入歌词：
      来源 1：与源文件/输出同目录的同名 .lrc；
      来源 2：musicex footer 的 songmid → QQ音乐在线取词（需凭据）。
    歌词失败只记日志，不影响解密结果的状态。

    overwrite_targets：run_batch 传入的 dict，记录本次批处理中已被覆盖过的
    目标路径 → 来源文件。不同源文件撞同一目标时拒绝二次覆盖（防止不同目录
    的同名歌曲互相顶掉输出），该文件保留自动序号名并记 warn。

    manual_ekey：用户手动提供的 EKey（内嵌密钥优先，其次手动/密钥库）。
    key_db / try_all_keys：本机密钥库（player_process_db）查找与逐一试解。
    file_index：并发批处理中的文件序号，随 progress_cb 第三参回传。
    """
    name = os.path.basename(path)
    stem = os.path.splitext(name)[0]
    result = {'input': path, 'name': name, 'status': 'fail',
              'output': None, 'info': '', 'err': ''}

    def note(msg):
        if log:
            log('  · ' + msg)

    try:
        if cancel is not None and cancel.is_set():
            result['err'] = '已取消'
            return result

        footer = _classify(path)
        ekey_override = None
        lyric_mid = None
        lyric_song_id = None

        if footer is not None and footer.ftype == 'STag':
            # 无公开离线方案，但用户手动拿到密钥/密钥库命中时仍可解
            if not (manual_ekey or key_db):
                result['err'] = ('STag 格式（安卓新版）未内嵌密钥且暂无公开离线解密方案；'
                                 '若已获得该歌密钥，可在「高级选项」手动填入 EKey 重试')
                return result

        if footer is not None and footer.ftype == 'PcV2MusicEx':
            # 新版 PC musicex：文件里没有 ekey，需要缓存/在线获取。
            # 元数据直接取自 _classify 已解析的 footer（单一解析器，不重读文件）
            info = {'media_mid': footer.extra.get('mid') or '',
                    'filename': footer.extra.get('media_filename') or '',
                    'song_id': footer.extra.get('song_id', 0)}
            if not info['media_mid'] or not info['filename']:
                result['err'] = 'musicex footer 中未能提取 media_mid / filename'
                return result
            api_name = ekey_fetch.api_filename_for(path, info)
            lyric_mid = info['media_mid']
            lyric_song_id = info.get('song_id')
            ekey_override = ekey_store.get(api_name, info['media_mid'])
            if ekey_override:
                note('使用本地密钥缓存（%s）' % api_name)
            elif manual_ekey:
                ekey_override = manual_ekey
                note('使用手动提供的 EKey')
            else:
                if not auto_fetch:
                    result['status'] = 'needkey'
                    result['err'] = ('musicex 新格式未内嵌密钥（密钥需向 QQ音乐服务器申请）。'
                                     '请启动并登录 QQ音乐客户端后勾选“自动获取密钥”重试；'
                                     '注意该登录账号需拥有这首歌的会员权限，否则服务器'
                                     '会拒绝发密钥（104003/104005）。'
                                     '也可手动粘贴 ekey。（资源文件名: %s）' % api_name)
                    return result
                note('正在从 QQ音乐服务器获取密钥 (%s) ...' % api_name)
                try:
                    ekey_override = ekey_fetch.fetch_ekey_for_file(
                        path, verbose=True, cancel=cancel)
                    ekey_store.put(ekey_override, api_name, info['media_mid'])
                    note('密钥获取成功（已缓存，之后无需客户端运行）')
                except ekey_fetch.EkeyFetchError as e:
                    result['err'] = '获取密钥失败：%s' % e
                    return result

        out_dir = output_dir or os.path.dirname(path)
        os.makedirs(out_dir, exist_ok=True)

        def _prog(done, total):
            if progress_cb:
                progress_cb(done, total, file_index)

        out_path, ext, dec_log = decrypt_file_streaming(
            path, out_dir, ekey_override=ekey_override or manual_ekey,
            key_db=key_db, try_all_keys=try_all_keys,
            progress_cb=_prog if progress_cb else None, cancel=cancel)

        for line in dec_log:
            note(line)

        # 先校验，再决定覆盖：校验不过 → 删除输出并按失败处理，绝不保留乱码、
        # 也绝不用乱码顶掉输出目录里已有的旧文件
        with open(out_path, 'rb') as f:
            head = f.read(1 << 20)
        ok, info_str = flac_check.check_audio(head)
        if not ok or ext == 'bin':
            try:
                os.remove(out_path)
            except OSError:
                pass
            result['status'] = 'fail'
            result['err'] = '解密结果无法识别为有效音频（密钥不匹配或文件损坏），输出已丢弃'
            return result

        # 校验通过后才执行覆盖语义；目标被占用（如正在播放）时保留序号文件并提示
        collided = False
        if overwrite:
            plain = os.path.join(out_dir, stem + '.' + ext)
            plain_key = os.path.normcase(os.path.abspath(plain))
            targets = overwrite_targets if overwrite_targets is not None else {}
            me = os.path.abspath(path)
            with _TARGETS_LOCK:  # 并发批处理下目标占用表需互斥
                # 并发安全发布：选名与 .part 占位已在 qmc_core 内持同一把锁
                # 完成并登记 _RESERVED；此处消费登记、执行覆盖语义。
                # 基名所有权在选名阶段已先到先得登记（_BASE_CLAIMED），
                # 此处只消费：占有者可覆盖发布，其余保留序号名。
                cur = os.path.abspath(str(out_path))
                _RESERVED.pop(os.path.normcase(cur), None)
                owner = _BASE_CLAIMED.get(plain_key)
                if cur != os.path.abspath(plain) and owner == me:
                    try:
                        os.replace(cur, plain)
                        out_path = plain
                    except OSError as e:
                        note('%s，本次输出保留为: %s'
                             % (_replace_fail_reason(e, plain),
                                os.path.basename(out_path)))
                elif cur != os.path.abspath(plain):
                    collided = True
                    note('基名已被其他文件占用，本次保留为: %s'
                         % os.path.basename(out_path))
                targets[os.path.normcase(os.path.abspath(str(out_path)))] = me

        result['status'] = 'warn' if collided else 'ok'
        result['output'] = out_path
        result['info'] = info_str

        # 歌词嵌入（可选）：解密成功后执行，失败只记日志，不影响解密结果
        if embed_lyrics:
            if ext not in ('flac', 'ogg', 'oga', 'mp3'):
                note('歌词嵌入暂只支持 FLAC/OGG/MP3，跳过')
            else:
                try:
                    lrc = None
                    found = lyrics.find_local_lrc(stem, os.path.dirname(path),
                                                  out_dir)
                    if found:
                        lrc = found[1]
                        note('歌词来源: 本地 %s' % os.path.basename(found[0]))
                    elif lyric_mid:
                        note('正在从 QQ音乐在线获取歌词 ...')
                        tags = lyrics.read_flac_tags(out_path)
                        got = lyrics.fetch_lyric_online(
                            lyric_mid, song_id=lyric_song_id,
                            duration_ms=tags.get('duration_ms'), tags=tags,
                            cancel=cancel)
                        if got is None:
                            note('服务器无此歌歌词（可能为纯音乐）')
                        else:
                            lrc, inst = got
                            if inst:
                                note('该歌为纯音乐提示，跳过嵌入')
                                lrc = None
                    else:
                        note('无本地 .lrc 且文件无 songmid 信息，无法在线取词')
                    if lrc:
                        fields = lyrics.embed_lyrics(out_path, lrc)
                        note('歌词已嵌入: %s' % '+'.join(fields))
                        result['info'] += '  歌词✓'
                except Exception as e:  # noqa: BLE001
                    note('歌词嵌入失败: %s' % e)

        return result

    except DecryptError as e:
        result['err'] = str(e)
        return result
    except Exception as e:
        import traceback
        result['err'] = '异常: %s\n%s' % (e, traceback.format_exc())
        return result


def run_batch(inputs, output_dir=None, auto_fetch=True, overwrite=False,
              embed_lyrics=False,
              on_file_start=None, on_file_done=None, on_progress=None,
              cancel=None, log=None, manual_ekey=None, key_db=None,
              try_all_keys=False, jobs=1):
    """批量执行。返回汇总 dict。所有回调在工作线程中被调用。

    jobs>1 时并发解密（线程池）；on_progress 回调签名统一为
    (done_bytes, total_bytes, file_index)，results 按输入顺序排列。
    """
    files = collect_files(inputs)
    summary = {'total': len(files), 'ok': 0, 'warn': 0, 'skip': 0,
               'needkey': 0, 'fail': 0, 'results': []}

    if not files:
        if log:
            log('未找到任何受支持的 QQ音乐加密文件')
        return summary

    overwrite_targets = {}  # 本批已覆盖的目标 → 来源文件（防同名互相顶掉）
    global _BATCH_ACTIVE
    with _TARGETS_LOCK:     # 每批清空全局选名登记，防跨批/跨目录串扰
        _RESERVED.clear()
        _BASE_CLAIMED.clear()
        _BATCH_ACTIVE = True

    try:
        return _run_files(files, summary, output_dir, auto_fetch, overwrite,
                          embed_lyrics, on_file_start, on_file_done, on_progress,
                          cancel, log, manual_ekey, key_db, try_all_keys,
                          jobs, overwrite_targets)
    finally:
        with _TARGETS_LOCK:     # 批结束清表：不留跨批状态，独立调用亦不受影响
            _RESERVED.clear()
            _BASE_CLAIMED.clear()
            _BATCH_ACTIVE = False


def _run_files(files, summary, output_dir, auto_fetch, overwrite,
               embed_lyrics, on_file_start, on_file_done, on_progress,
               cancel, log, manual_ekey, key_db, try_all_keys,
               jobs, overwrite_targets):
    """run_batch 的实际执行体（拆出以便用 try/finally 保证清表）。"""

    def _one(i, path):
        if cancel is not None and cancel.is_set():
            return i, {'input': path, 'name': os.path.basename(path),
                       'status': 'fail', 'output': None, 'info': '',
                       'err': '已取消'}
        if on_file_start:
            on_file_start(i, len(files), path)
        res = process_file(path, output_dir, auto_fetch=auto_fetch,
                           overwrite=overwrite, embed_lyrics=embed_lyrics,
                           progress_cb=on_progress, cancel=cancel, log=log,
                           overwrite_targets=overwrite_targets,
                           manual_ekey=manual_ekey, key_db=key_db,
                           try_all_keys=try_all_keys, file_index=i)
        if on_file_done:
            on_file_done(i, len(files), res)
        return i, res

    jobs = max(1, min(int(jobs or 1), 8))
    if jobs == 1 or len(files) == 1:
        results = []
        for i, path in enumerate(files):
            if cancel is not None and cancel.is_set():
                if log:
                    log('已取消：处理到第 %d/%d 个文件' % (i, len(files)))
                break
            results.append(_one(i, path)[1])
    else:
        results = [None] * len(files)
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            for i, res in pool.map(_one, range(len(files)), files):
                results[i] = res
        results = [r for r in results if r is not None]

    for res in results:
        summary['results'].append(res)
        key = res['status']
        if key in ('ok', 'warn', 'needkey', 'skip'):
            summary[key] += 1
        else:
            summary['fail'] += 1

    return summary
