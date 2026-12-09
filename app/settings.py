# -*- coding: utf-8 -*-
"""GUI 设置记忆：输出位置/开关状态/主题/密钥库路径存 JSON，下次启动恢复。

与 ekey_cache 同目录（%LOCALAPPDATA%\\QQMusicDecryptor）。损坏/缺失一律
回退默认值，绝不因设置文件问题阻断启动。手动 EKey 属一次性输入，不记忆。
"""

import json
import os

DEFAULTS = {
    'appearance': 'light',
    'out_mode': 'source',
    'out_dir': '',
    'auto_fetch': True,
    'embed_lyrics': True,
    'overwrite': False,
    'key_db': '',
    'try_all_keys': False,
    'jobs': 1,
    'geometry': '',
    'schema': 2,        # 配置结构版本：1 = v1.3 及更早（默认深色）
}

# 当前配置结构版本。v1.4 起默认外观改为暖白（light），需把仍停留在
# schema 1 的老用户迁移过来，否则升级后看不到新主题。
SCHEMA = 2


def _path():
    base = os.path.join(os.environ.get('LOCALAPPDATA')
                        or os.path.expanduser('~'), 'QQMusicDecryptor')
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, 'settings.json')


def load():
    data = dict(DEFAULTS)
    try:
        with open(_path(), 'r', encoding='utf-8') as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            for k in DEFAULTS:
                if k in saved and isinstance(saved[k], type(DEFAULTS[k])):
                    data[k] = saved[k]
            # schema 1 → 2 迁移：老配置从未有 schema 键，其 appearance
            # 只可能是 v1.3 的深色默认值（或用户主动选的深色）。
            # 迁移策略：统一切到新的暖白默认，用户仍可一键切回深色。
            if saved.get('schema', 1) < SCHEMA:
                data['appearance'] = DEFAULTS['appearance']
    except (OSError, ValueError):
        pass
    if data['appearance'] not in ('dark', 'light', 'system'):
        data['appearance'] = 'light'
    if data['out_mode'] not in ('source', 'custom'):
        data['out_mode'] = 'source'
    # geometry 形如 900x920 或 900x920+100+50，非法值回退默认
    import re
    if not re.fullmatch(r'\d+x\d+(?:[+-]\d+[+-]\d+)?', data['geometry'] or ''):
        data['geometry'] = ''
    return data


def save(values):
    """合并写入（只接受已知键，类型不符的忽略）。"""
    data = load()
    for k, v in values.items():
        if k in DEFAULTS and isinstance(v, type(DEFAULTS[k])):
            data[k] = v
    tmp = '%s.%d.tmp' % (_path(), os.getpid())
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _path())
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass