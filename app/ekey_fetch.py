# -*- coding: utf-8 -*-
"""
musicex 文件 ekey 自动获取模块
==============================

新版 QQ音乐 PC 端（musicex 格式）不再把 ekey 内嵌在文件里，需要：
  1. 解析 musicex footer 拿到 media_mid / 资源文件名
  2. 从本机 QQ音乐客户端提取登录凭据（uin + authst）
     - 优先读 %APPDATA%\\Tencent\\QQMusic\\SetCookie.dat / _SetCookie.dat
     - 否则扫描运行中的 QQMusic.exe / WeChatAppEx.exe / qmbrowser.exe 进程内存
  3. 调用 music.vkey.GetEVkey API 换取 ekey

移植自 ownlight6/qmc-decoder 的 src/ekey_fetch.rs（GPL-3.0），
内存扫描的 MEMORY_BASIC_INFORMATION 结构已包含 Windows 10 1803+ 的
PartitionId 字段（缺失会导致所有内存区域被跳过）。

仅供个人对自己已下载歌曲做格式转换使用。
"""

import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import struct
import threading
import time
import urllib.request
import urllib.error

# ---------------------------------------------------------------- 常量

API_URL = 'https://u.y.qq.com/cgi-bin/musicu.fcg'
USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36')
PLATFORM = '27'          # 27 = Windows PC, 20 = macOS
CT_ID = '19'
CV_ID = '1859'
GUID = '10000'

MEDIA_EXTS = ('.mgg', '.mgg0', '.mgg1', '.mggl', '.mflac', '.mflac0', '.mflach')


class EkeyFetchError(Exception):
    """ekey 获取失败（带人类可读的原因）。"""


# ---------------------------------------------------------------- musicex footer

def parse_musicex_footer(data):
    """解析文件尾部的 musicex footer（统一委托 qmc_core.parse_footer）。

    返回 dict(song_id, media_mid, filename, footer_size)；
    不是 musicex 文件时返回 None。字段口径与解密路径完全一致，
    避免两套解析器对同一文件给出不一致的元数据。
    """
    from qmc_core import parse_footer, FooterParseError
    try:
        footer = parse_footer(data)
    except FooterParseError as e:
        raise EkeyFetchError('musicex footer 解析失败: %s' % e)
    if footer is None or footer.ftype != 'PcV2MusicEx':
        return None
    media_mid = footer.extra.get('mid') or ''
    filename = footer.extra.get('media_filename') or ''
    if not media_mid or not filename:
        raise EkeyFetchError('musicex footer 中未能提取 media_mid / filename')
    return {
        'song_id': footer.extra.get('song_id', 0),
        'media_mid': media_mid,
        'filename': filename,
        'footer_size': footer.size,
    }


def api_filename_for(path, info):
    """API 需要带扩展名的资源文件名；footer 里的 filename 通常已带。"""
    name = info['filename']
    if not any(name.lower().endswith(e) for e in MEDIA_EXTS):
        ext = os.path.splitext(str(path))[1].lower() or '.mgg'
        name = name + ext
    return name


# ---------------------------------------------------------------- 凭据提取

def _qqmusic_dir():
    appdata = os.environ.get('APPDATA')
    if not appdata:
        raise EkeyFetchError('未找到 APPDATA 环境变量')
    return os.path.join(appdata, 'Tencent', 'QQMusic')


def read_uin():
    """从 QQMusicServiceConfig.ini 读取 QQ 号（uin）。"""
    path = os.path.join(_qqmusic_dir(), 'QQMusicServiceConfig.ini')
    if not os.path.exists(path):
        raise EkeyFetchError('未找到 QQ音乐配置: %s（是否已安装 QQ音乐？）' % path)
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
    except OSError as e:
        raise EkeyFetchError('读取 QQ音乐配置失败: %s' % e)
    for line in content.splitlines():
        t = line.strip()
        for prefix in ('Uin=', 'uin=', 'UIN='):
            if t.startswith(prefix):
                val = t[len(prefix):].strip()
                if val and val != '0':
                    return val
    raise EkeyFetchError('QQMusicServiceConfig.ini 中没有 Uin=（客户端可能未登录）')


_B64_JSON_RE = re.compile(rb'"authst"\s*:\s*"([A-Za-z0-9+/=_\-]{10,})"')


def _authst_from_json_pattern(data):
    """在数据中找 "authst":"..." JSON 键值对（最可靠的特征）。"""
    best = None
    for m in _B64_JSON_RE.finditer(data):
        tok = m.group(1)
        if best is None or len(tok) > len(best):
            best = tok
    if best is not None:
        try:
            return best.decode('ascii')
        except UnicodeDecodeError:
            return None
    return None


_B64_CHARS = set(b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=')


def _best_padded_b64(data):
    """兜底：找最长且带 = 结尾的 base64 串（authst 通常带 padding）。"""
    best = None
    start = None
    for i, b in enumerate(data):
        if b in _B64_CHARS:
            if start is None:
                start = i
        else:
            if start is not None:
                run = data[start:i]
                if len(run) >= 30 and run.endswith(b'=') and len(set(run)) > 4:
                    if best is None or len(run) > len(best):
                        best = run
                start = None
    if start is not None:
        run = data[start:]
        if len(run) >= 30 and run.endswith(b'=') and len(set(run)) > 4:
            if best is None or len(run) > len(best):
                best = run
    if best is None:
        return None
    try:
        return best.decode('ascii')
    except UnicodeDecodeError:
        return None


def get_authst_from_cookie_files():
    """优先方案：从 SetCookie.dat / _SetCookie.dat 提取 authst（无需客户端运行）。"""
    base = _qqmusic_dir()
    for name in ('SetCookie.dat', '_SetCookie.dat'):
        path = os.path.join(base, name)
        if not os.path.exists(path):
            continue
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError:
            continue
        authst = _authst_from_json_pattern(data) or _best_padded_b64(data)
        if authst:
            return authst
    return None


# ---- 进程内存扫描（ctypes 版 VirtualQueryEx / ReadProcessMemory） ----

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
TH32CS_SNAPPROCESS = 0x0002
MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
MEM_IMAGE = 0x1000000
PAGE_GUARD = 0x100
PAGE_READABLE = (0x02 | 0x04 | 0x08 | 0x20 | 0x40)  # RO|RW|WC|XR|RWX
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

TARGET_PROCESSES = ('qqmusic.exe', 'wechatappex.exe', 'qmbrowser.exe')


class MBI(ctypes.Structure):
    """MEMORY_BASIC_INFORMATION（含 Win10 1803+ 的 PartitionId，字段顺序关键）。"""
    _fields_ = [
        ('BaseAddress', ctypes.c_void_p),
        ('AllocationBase', ctypes.c_void_p),
        ('AllocationProtect', wt.DWORD),
        ('PartitionId', wt.WORD),      # Win10 1803+，缺失会错位
        ('RegionSize', ctypes.c_size_t),
        ('State', wt.DWORD),
        ('Protect', wt.DWORD),
        ('Type', wt.DWORD),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ('dwSize', wt.DWORD),
        ('cntUsage', wt.DWORD),
        ('th32ProcessID', wt.DWORD),
        ('th32DefaultHeapID', ctypes.POINTER(wt.ULONG)),
        ('th32ModuleID', wt.DWORD),
        ('cntThreads', wt.DWORD),
        ('th32ParentProcessID', wt.DWORD),
        ('pcPriClassBase', ctypes.c_long),
        ('dwFlags', wt.DWORD),
        ('szExeFile', wt.WCHAR * 260),
    ]


_k32 = None  # 延迟初始化：非 Windows 平台 import 本模块不再崩溃（离线解密可用）


def _get_k32():
    """首次调用时绑定 kernel32 API；非 Windows 平台抛可操作的错误。"""
    global _k32
    if _k32 is not None:
        return _k32
    if os.name != 'nt':
        raise EkeyFetchError(
            '进程凭据提取仅支持 Windows；其他平台请使用内嵌密钥的文件，'
            '或手动提供 ekey。')
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    k.Process32FirstW.restype = wt.BOOL
    k.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    k.Process32NextW.restype = wt.BOOL
    k.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.VirtualQueryEx.restype = ctypes.c_size_t
    k.VirtualQueryEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                 ctypes.POINTER(MBI), ctypes.c_size_t]
    k.ReadProcessMemory.restype = wt.BOOL
    k.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    _k32 = k
    return k


def find_qqmusic_pids():
    """枚举进程，返回目标进程 [(pid, exe_name), ...]。"""
    k32 = _get_k32()
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (None, INVALID_HANDLE_VALUE):
        return []
    pids = []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    ok = k32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        name = entry.szExeFile or ''
        if name.lower() in TARGET_PROCESSES:
            pids.append((entry.th32ProcessID, name))
        ok = k32.Process32NextW(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    return pids


CHUNK = 1 << 20  # 1MB


def _mask_uin(uin):
    """凭据脱敏：仅保留前 3 位 + 长度。"""
    return '%s…(共%d位)' % (uin[:3], len(uin))


def _mask_secret(s):
    return '%s…(共%d字符)' % (s[:3], len(s))


def scan_process_for_authst(pid, cancel=None, deadline=None):
    """扫描单个进程内存，找 "authst":"..." 模式。找到返回字符串，否则 None。

    - 先只走 VirtualQueryEx 收集可读区域（不读内存，很快），再按
      MEM_PRIVATE（堆/栈，authst 实际所在）→ MEM_IMAGE 的顺序分两遍读；
    - cancel（threading.Event）与 deadline（time.monotonic 时刻）随时中止；
    - 相邻读取块之间保留 1024 字节重叠，避免超长 authst 恰好横跨 1MB 边界漏检。
    """
    k32 = _get_k32()
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return None

    def _aborted():
        if cancel is not None and cancel.is_set():
            return True
        return deadline is not None and time.monotonic() > deadline

    try:
        mask = (1 << (struct.calcsize('P') * 8)) - 1
        regions = []
        addr = 0
        while True:
            mbi = MBI()
            ret = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                                     ctypes.sizeof(MBI))
            if not ret:
                break
            if (mbi.State == MEM_COMMIT
                    and not (mbi.Protect & PAGE_GUARD)
                    and (mbi.Protect & PAGE_READABLE)
                    and mbi.RegionSize > 0
                    and mbi.Type in (MEM_PRIVATE, MEM_IMAGE)):
                regions.append((addr, mbi.RegionSize, mbi.Type))
            addr = (addr + mbi.RegionSize) & mask
            if addr == 0:
                break

        for wanted_type in (MEM_PRIVATE, MEM_IMAGE):
            if _aborted():
                return None
            for base, size, rtype in regions:
                if rtype != wanted_type:
                    continue
                if _aborted():
                    return None
                offset = 0
                carry = b''
                while offset < size:
                    if _aborted():
                        return None
                    n = min(CHUNK, size - offset)
                    buf = ctypes.create_string_buffer(n)
                    read = ctypes.c_size_t(0)
                    if k32.ReadProcessMemory(h, ctypes.c_void_p((base + offset) & mask),
                                             buf, n, ctypes.byref(read)) and read.value:
                        data = carry + buf.raw[:read.value]
                        hit = _authst_from_json_pattern(data)
                        if hit:
                            return hit
                        carry = data[-1024:]
                    else:
                        carry = b''
                        break  # 该区域此位置起不可读，跳到下一区域
                    offset += n
    finally:
        k32.CloseHandle(h)
    return None


# 凭据进程内缓存：一次批处理只提取一次（内存扫描每文件最多 90s×N 的问题）。
# 服务器拒绝（104005）时由 invalidate_credentials() 失效后重取。
_CRED_TTL = 30 * 60
_cred_lock = threading.Lock()
_extract_lock = threading.Lock()
_cred_cache = {}   # force_memory -> (uin, authst, source, monotonic时刻)


def invalidate_credentials():
    """凭据被服务器拒绝时调用，下次 get_credentials 强制重新提取。"""
    with _cred_lock:
        _cred_cache.clear()


def get_credentials(verbose=False, cancel=None, deadline=None, force_memory=False):
    """返回 (uin, authst, source)。source 为 'cookie' 或 'memory'。

    结果在进程内缓存 _CRED_TTL 秒（批量解密/取词共用，避免逐文件重复扫描）；
    获取失败抛 EkeyFetchError，带可操作提示。
    """
    with _cred_lock:
        hit = _cred_cache.get(force_memory)
        if hit and time.monotonic() - hit[3] < _CRED_TTL:
            return hit[0], hit[1], hit[2]
    # 提取过程串行化：并发批处理下多个线程不重复扫描内存/读 cookie
    with _extract_lock:
        with _cred_lock:
            hit = _cred_cache.get(force_memory)
            if hit and time.monotonic() - hit[3] < _CRED_TTL:
                return hit[0], hit[1], hit[2]
        return _extract_credentials(verbose, cancel, deadline, force_memory)


def _extract_credentials(verbose, cancel, deadline, force_memory):
    uin = read_uin()
    if not force_memory:
        authst = get_authst_from_cookie_files()
        if authst:
            if verbose:
                print('[i] 已从 SetCookie 数据文件提取凭据 (uin=%s, authst=%s)'
                      % (_mask_uin(uin), _mask_secret(authst)))
            with _cred_lock:
                _cred_cache[False] = (uin, authst, 'cookie', time.monotonic())
            return uin, authst, 'cookie'
    pids = find_qqmusic_pids()
    if not pids:
        raise EkeyFetchError(
            '未找到可用凭据：请启动 QQ音乐客户端并登录后重试'
            '（authst 需要从运行中的客户端内存提取）。')
    for pid, name in pids:
        if cancel is not None and cancel.is_set():
            raise EkeyFetchError('已取消')
        authst = scan_process_for_authst(pid, cancel=cancel, deadline=deadline)
        if authst:
            if verbose:
                print('[i] 已从 %s (PID %d) 内存提取凭据 (authst=%s)'
                      % (name, pid, _mask_secret(authst)))
            with _cred_lock:
                _cred_cache[True] = (uin, authst, 'memory', time.monotonic())
            return uin, authst, 'memory'
    if cancel is not None and cancel.is_set():
        raise EkeyFetchError('已取消')
    raise EkeyFetchError(
        '在 QQ音乐进程内存中未找到 authst。请确认：\n'
        '  1. QQ音乐客户端已启动并登录\n'
        '  2. 必要时以管理员身份运行本工具')


# ---------------------------------------------------------------- API

def _post_musicu(comm, module, method, param, timeout=15):
    """musicu.fcg 通用 JSON 请求（GetEVkey / GetPlayLyricInfo 共用）。

    瞬时网络失败（超时/连接错误/HTTP 5xx）退避 0.5s 重试一次；
    HTTP 4xx 与业务错误码不重试（重试无意义）。
    """
    body = json.dumps({
        'comm': comm,
        'req_1': {
            'module': module,
            'method': method,
            'param': param,
        },
    }).encode('utf-8')
    last_err = None
    for attempt in range(2):
        req = urllib.request.Request(
            API_URL, data=body, method='POST',
            headers={
                'Content-Type': 'application/json',
                'User-Agent': USER_AGENT,
                'Referer': 'https://y.qq.com/',
            })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode('utf-8', 'replace'))
        except urllib.error.HTTPError as e:
            if e.code >= 500 and attempt == 0:
                last_err = EkeyFetchError('QQ音乐 API HTTP %s' % e.code)
                time.sleep(0.5)
                continue
            raise EkeyFetchError('QQ音乐 API HTTP %s' % e.code)
        except (urllib.error.URLError, OSError, ValueError) as e:
            if attempt == 0:
                last_err = EkeyFetchError('网络错误: %s' % e)
                time.sleep(0.5)
                continue
            raise EkeyFetchError('网络错误: %s' % e)
    raise last_err


def call_get_evkey_api(uin, authst, filename, songmid, login_type='3', timeout=15):
    """调用 music.vkey.GetEVkey 获取 ekey。失败抛 EkeyFetchError。"""
    comm = {
        'authst': authst,
        'ct': CT_ID,
        'cv': CV_ID,
        'uin': uin,
        'tmeLoginType': login_type,
    }
    param = {
        'filename': [filename],
        'guid': GUID,
        'songmid': [songmid],
        'songtype': [1],
        'uin': uin,
        'loginflag': 1,
        'platform': PLATFORM,
        'ctx': 1,
    }
    payload = _post_musicu(comm, 'music.vkey.GetEVkey', 'CgiGetEVkey',
                           param, timeout=timeout)

    req1 = payload.get('req_1') or {}
    if req1.get('code', -1) != 0:
        raise EkeyFetchError('QQ音乐 API 返回错误码 %s' % req1.get('code'))
    d = req1.get('data') or {}
    infos = d.get('midurlinfo') or []
    if not infos:
        raise EkeyFetchError('API 响应缺少 midurlinfo（可能登录已过期）')
    info = infos[0]
    result = info.get('result', -1)
    ekey = (info.get('ekey') or '').strip()
    if result != 0 or not ekey:
        hint = {
            104003: '该歌曲需要会员权限（或区域不可用）',
            104005: '登录已过期（重新打开 QQ音乐客户端再试）或需要会员权限',
        }.get(result, '可能需要会员权限或登录已过期')
        raise EkeyFetchError('API 未返回 ekey (result=%s)：%s' % (result, hint))
    return ekey


def _try_evkey(uin, authst, api_name, songmid):
    """用一组凭据请求 ekey；'3'(微信)/'1'(QQ) 各试一次。"""
    last_err = None
    for login_type in ('3', '1'):
        try:
            return call_get_evkey_api(uin, authst, api_name, songmid,
                                      login_type=login_type)
        except EkeyFetchError as e:
            last_err = e
            if '104003' in str(e):
                break  # 权限问题，换登录类型无意义
    raise last_err


def fetch_ekey_for_file(path, verbose=False, cancel=None, scan_seconds=90):
    """完整链路：解析 footer → 取凭据 → 调 API → 返回 ekey。

    scan_seconds 为本机凭据扫描（进程内存）的总时长上限，超时按未找到处理。
    """
    with open(path, 'rb') as f:
        f.seek(max(0, os.path.getsize(path) - 1024))
        tail = f.read(1024)
    info = parse_musicex_footer(tail)
    if info is None:
        raise EkeyFetchError('该文件不是 musicex 格式（无需在线取密钥）')
    api_name = api_filename_for(path, info)
    deadline = time.monotonic() + scan_seconds
    uin, authst, source = get_credentials(verbose=verbose, cancel=cancel,
                                          deadline=deadline)
    try:
        return _try_evkey(uin, authst, api_name, info['media_mid'])
    except EkeyFetchError as e:
        # 问题7缓解：SetCookie 兜底提取的凭据可能抓错（如 qqmusic_key），
        # 表现为服务器返回登录类错误 104005；此时回退进程内存扫描的真实凭据再试一次。
        if '104005' in str(e):
            invalidate_credentials()  # 被拒凭据不得继续供后续文件复用
            if source == 'cookie':
                if verbose:
                    print('[i] SetCookie 凭据被服务器拒绝(104005)，'
                          '回退进程内存扫描凭据重试 ...')
                uin, authst, source = get_credentials(
                    verbose=verbose, cancel=cancel, deadline=deadline,
                    force_memory=True)
                return _try_evkey(uin, authst, api_name, info['media_mid'])
        raise
