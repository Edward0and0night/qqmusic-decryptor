# -*- coding: utf-8 -*-
"""生成 PyInstaller 的 Windows 版本资源文件（VSVersionInfo）。

版本号从 app/gui.py 的 APP_VERSION 读取，避免 exe 属性里的版本与界面
版本号脱节（打包脚本每次调用本脚本重新生成，天然同步）。

用法（由 build_exe.bat 自动调用）：
  python tools/make_version_info.py build/version_info.txt
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

COMPANY = 'QQMusicDecryptor (open source)'
PRODUCT = 'QQ音乐解密助手'
DESCRIPTION = 'QQ音乐加密文件无损还原工具'
COPYRIGHT = 'GPL-3.0 · 无担保 · 完整源码随程序提供'
# 0804 = 简体中文, 04B0 = Unicode(1200)
LANG_TABLE = '080404B0'
TRANSLATION = (2052, 1200)


def read_app_version():
    path = os.path.join(ROOT, 'app', 'gui.py')
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            m = re.match(r"""APP_VERSION\s*=\s*['"]([\d.]+)['"]""", line.strip())
            if m:
                return m.group(1)
    raise SystemExit('未能在 app/gui.py 中找到 APP_VERSION')


def to_tuple(version, size=4):
    parts = []
    for seg in version.split('.'):
        try:
            parts.append(int(seg))
        except ValueError:
            parts.append(0)
    parts = (parts + [0] * size)[:size]
    return tuple(parts)


def render(version):
    v = to_tuple(version)
    vs = '(' + ', '.join(str(n) for n in v) + ')'
    fields = [
        ('CompanyName', COMPANY),
        ('FileDescription', DESCRIPTION),
        ('FileVersion', version),
        ('InternalName', PRODUCT),
        ('LegalCopyright', COPYRIGHT),
        ('OriginalFilename', 'QQ音乐解密助手.exe'),
        ('ProductName', PRODUCT),
        ('ProductVersion', version),
    ]
    strings = '\n'.join(
        "        StringStruct(%s, %s)," % (
            _py_repr(k), _py_repr(val))
        for k, val in fields
    )
    return (
        '# 本文件由 tools/make_version_info.py 自动生成，请勿手工编辑。\n'
        'VSVersionInfo(\n'
        '  ffi=FixedFileInfo(\n'
        '    filevers=%s,\n'
        '    prodvers=%s,\n'
        '    mask=0x3f,\n'
        '    flags=0x0,\n'
        '    OS=0x40004,\n'
        '    fileType=0x1,\n'
        '    subtype=0x0,\n'
        '    date=(0, 0)\n'
        '  ),\n'
        '  kids=[\n'
        '    StringFileInfo([\n'
        '      StringTable(%s, [\n'
        '%s\n'
        '      ])\n'
        '    ]),\n'
        '    VarFileInfo([VarStruct(%s, [%d, %d])])\n'
        '  ]\n'
        ')\n'
        % (vs, vs, _py_repr(LANG_TABLE), strings,
           _py_repr('Translation'), TRANSLATION[0], TRANSLATION[1])
    )


def _py_repr(s):
    """输出 u'...' 形式（PyInstaller 的版本资源按 Python 源码解析）。"""
    return 'u' + repr(s)


def main(argv):
    if len(argv) < 2:
        raise SystemExit('用法: python tools/make_version_info.py <输出路径>')
    out = argv[1]
    version = read_app_version()
    text = render(version)
    d = os.path.dirname(os.path.abspath(out))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text)
    print('[version] %s -> %s (v%s)' % (out, os.path.abspath(out), version))


if __name__ == '__main__':
    main(sys.argv)