# -*- coding: utf-8 -*-
"""ekey 本地缓存：取过的密钥存成 JSON，之后解密同一首歌不再依赖客户端运行。

并发语义：
  * 进程内按文件 mtime/size 缓存整份数据，get 命中时零磁盘 IO；
  * put 持跨进程锁文件（O_EXCL 创建）做 read-modify-write，写前重读合并，
    GUI 与 CLI 双进程同时写不再互相丢更新；锁超时则降级直写（尽力而为）。
"""

import json
import os
import threading
import time

_LOCK = threading.Lock()
_mem = {'sig': None, 'data': {}}   # 进程内缓存：sig=(mtime_ns, size)

_LOCK_TIMEOUT = 5.0
_LOCK_STALE = 30.0


def _store_path():
    base = os.path.join(os.environ.get('LOCALAPPDATA')
                        or os.path.expanduser('~'), 'QQMusicDecryptor')
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, 'ekey_cache.json')


def _load():
    """读缓存；文件未变化时直接返回进程内副本（调用方不得修改返回值）。"""
    path = _store_path()
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    if sig is not None and sig == _mem['sig']:
        return _mem['data']
    data = {}
    if sig is not None:
        try:
            with open(path, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            pass
    _mem['sig'] = sig
    _mem['data'] = data
    return data


def _save(data):
    # tmp 名带 pid：避免 GUI 与 CLI 双进程同时写缓存时互相踩踏
    tmp = '%s.%d.tmp' % (_store_path(), os.getpid())
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _store_path())
    try:
        st = os.stat(_store_path())
        _mem['sig'] = (st.st_mtime_ns, st.st_size)
        _mem['data'] = data
    except OSError:
        _mem['sig'] = None


class _FileLock:
    """跨进程互斥：O_EXCL 创建锁文件；超时或发现陈旧锁（>30s）则放行。"""

    def __init__(self, path):
        self.path = path + '.lock'
        self.held = False

    def __enter__(self):
        deadline = time.monotonic() + _LOCK_TIMEOUT
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                self.held = True
                return self
            except FileExistsError:
                try:
                    if time.time() - os.stat(self.path).st_mtime > _LOCK_STALE:
                        os.remove(self.path)  # 持锁进程已崩溃留下的陈旧锁
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    return self  # 降级：不加锁直写（尽力而为，不阻断取密钥）
                time.sleep(0.05)

    def __exit__(self, *exc):
        if self.held:
            try:
                os.remove(self.path)
            except OSError:
                pass
        return False


def get(*keys):
    """按任意候选键（资源文件名 / media_mid）查缓存，命中返回 ekey。

    缓存文件可能被外部改写/损坏（值不是 dict），一律视为未命中而不抛异常。
    """
    with _LOCK:
        data = _load()
        for k in keys:
            if not k:
                continue
            entry = data.get(str(k))
            if isinstance(entry, dict) and entry.get('ekey'):
                return entry['ekey']
    return None


_MAX_ENTRIES = 5000


def _evict(data):
    """超过容量上限时按写入时间淘汰最旧条目（别名共享同一 entry 对象）。"""
    if len(data) <= _MAX_ENTRIES:
        return data
    seen = {}
    for k, v in data.items():
        if isinstance(v, dict):
            seen.setdefault(id(v), (v.get('time', ''), []))[1].append(k)
    groups = sorted(seen.values(), key=lambda g: g[0])
    drop = len(data) - _MAX_ENTRIES
    for _t, ks in groups:
        if drop <= 0:
            break
        for k in ks:
            data.pop(k, None)
            drop -= 1
    return data


def put(ekey, *keys):
    """写入缓存，keys 为该密钥的全部别名。持跨进程锁重读合并后落盘。"""
    if not ekey or not any(keys):
        return
    with _LOCK:
        with _FileLock(_store_path()):
            _mem['sig'] = None  # 强制重读：合并其他进程刚写入的条目
            data = dict(_load())
            entry = {'ekey': ekey, 'time': time.strftime('%Y-%m-%d %H:%M:%S')}
            for k in keys:
                if k:
                    data[str(k)] = entry
            _save(_evict(data))