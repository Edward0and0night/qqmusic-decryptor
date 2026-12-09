# 许可与第三方代码声明

本项目整体按 **GPL-3.0** 分发（见 [LICENSE](LICENSE)）——因收录了下列
GPL-3.0 代码，组合作品须以 GPL-3.0 兼容许可分发。分发本工具（含打包 exe）
时应随附 LICENSE 与本文件，并提供对应源码（本目录即是）。

| 收录文件 | 上游 | 许可 |
|---|---|---|
| `app/qmc_core.py` | [HowenXu/qmc-decrypt](https://github.com/HowenXu/qmc-decrypt)（算法 1:1 移植自 [unlock-music](https://github.com/unlock-music) 官方 Rust 实现，MIT） | GPL-3.0 |
| `app/tripledes.py` | [chenmozhijin/LDDC](https://github.com/chenmozhijin/LDDC) `core/decryptor/tripledes.py`（原样收录，仅 memoize 改 lru_cache） | GPL-3.0-only |
| `app/ekey_fetch.py` | [ownlight6/qmc-decoder](https://github.com/ownlight6/qmc-decoder) `src/ekey_fetch.rs` 的 Python 移植 | GPL-3.0 |
| `app/lyrics.py`（QRC 解密/解析部分） | LDDC `core/decryptor/__init__.py`、`core/parser/qrc.py` 的思路与常量 | GPL-3.0 |

其余模块（batch / gui / ekey_store / flac_check / main 等）为本项目原创，
同样以 GPL-3.0 分发。

运行依赖（pip 安装，非收录）：customtkinter（MIT）、tkinterdnd2（MIT）、
mutagen（GPL-2.0-or-later）、PyInstaller（GPL-2.0-or-later + 引导器例外）。

> 本工具仅供个人对自己已下载歌曲做格式转换，请勿传播解密后的文件。