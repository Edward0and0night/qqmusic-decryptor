# -*- coding: utf-8 -*-
"""统一测试入口。

  python app/run_tests.py     可移植套件（合成数据、离线、任何机器可跑）

全部用例都在 app/tests/ 下，不依赖真实歌曲样本、联网或 QQ音乐客户端。
历史上的实测脚本（需样本/凭据）已归档到
`文档/历史归档/旧测试脚本/`，仅作参考，不再纳入回归。
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    suite = os.path.join(HERE, 'tests', 'test_portable.py')
    return subprocess.call([sys.executable, '-I', suite])


if __name__ == '__main__':
    sys.exit(main())
