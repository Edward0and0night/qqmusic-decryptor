# 旧测试脚本（已停用）

> ⚠ **本目录脚本不可直接运行**，仅作历史参考。

这些是 2026-10 开发期的实测脚本，全部依赖当时开发机上的
`样本文件\`、`测试输出\` 目录或真实 QQ音乐凭据/联网环境，这些目录在
当前工作区已不存在。

**当前回归请用**：`python app/run_tests.py`（61 项，合成数据、离线可跑）

## 各脚本原本的用途

| 脚本 | 原用途 | 现覆盖情况 |
|---|---|---|
| test_lossless.py | v1 / v2-Map / v2-RC4 三种加密逐字节无损对比 | ✅ 已由 `TestBatchE2E` 覆盖（合成夹具） |
| test_final.py | 真实样本 + 缓存密钥端到端 | ✅ 已由 `TestBatchE2E` 覆盖 |
| test_e2e.py | 凭据提取 → 在线取密钥 → 解密全链路 | ⚠ 需真实凭据，无法离线覆盖 |
| test_online_smoke.py / test_online_lyrics.py | 在线 API 实测 | ⚠ 需联网与账号，无法离线覆盖 |
| test_gui_smoke.py | GUI 构建冒烟 | ✅ 已由 `TestCoverageGaps` 的 App 构建用例覆盖 |
| test_lyrics.py | QRC 解析、嵌入无损、网络失败 mock | ✅ 已由 `TestLyrics` + `TestMp3Lyrics` 覆盖 |
| test_review_fixes.py | 取消残留、乱码即弃、缓存容错等 | ✅ 已由对应用例覆盖 |
| test_round3_fixes.py | 统计代数、check_audio 标签跳过 | ✅ 已由 `TestCoverageGaps` 覆盖 |
| verify_lyric_samples.py | 检查输出 FLAC 的歌词标签 | ✅ 已由 `TestLyrics.test_embed_flac_audio_unchanged` 覆盖 |

需要重新做在线验证时，可按上表思路基于 `app/tests/fixtures.py` 的夹具
重写，而不是直接跑这些脚本（它们的硬编码路径已失效）。
