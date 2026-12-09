# 参考代码索引

> 本目录存放算法移植与实现时的上游参考源码，**仅供溯源与后续维护对照**，
> 不参与构建、不被程序导入。

## 算法来源对应关系

| 本目录文件 | 上游项目 | 许可 | 用于 |
|---|---|---|---|
| `qmc_decrypt_ref.py` | [HowenXu/qmc-decrypt](https://github.com/HowenXu/qmc-decrypt) | GPL-3.0 | `app/qmc_core.py` 的主要移植底稿 |
| `qmc_crypto.c` / `qmc_crypto.h` | unlock-music 系 C 实现 | MIT | V1/V2 流密码交叉验证 |
| `qmc_crypto.rs` / `qmc_decode.rs` / `main.rs` | [unlock-music](https://github.com/unlock-music) Rust 实现 | MIT | 官方算法与测试向量（自检向量来源） |
| `LDDC/` | [chenmozhijin/LDDC](https://github.com/chenmozhijin/LDDC) | GPL-3.0-only | `app/tripledes.py` 原样收录；`app/lyrics.py` 的 QRC 解密/解析依据 |
| `ownlight/` | [ownlight6/qmc-decoder](https://github.com/ownlight6/qmc-decoder) | GPL-3.0 | `app/ekey_fetch.py` 的凭据提取与 GetEVkey 方案移植底稿 |

## 维护提示

- 若腾讯更换加密方案，优先对照 `ownlight/`（musicex/凭据）与 unlock-music
  （算法本体）的上游更新，再同步到 `app/`。
- 收录代码均为 GPL-3.0 或 MIT；分发本工具时的许可义务见根目录 `NOTICE.md`。
- 研究期抓取的 GitHub API JSON 元数据（仓库树、搜索响应等）已于 2026-11-28
  清理，需要时重新查询上游即可。
