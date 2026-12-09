# QQ音乐解密助手

把以前用 QQ音乐下载的**加密音频文件**逐字节还原为通用格式（FLAC / OGG / MP3 等）。

解密是**逐字节流密码反演**，全程不重编码，音质与原文件完全一致；歌曲标签、封面原样保留。

> **个人自用工具**。仅用于对自己已下载的歌曲做格式转换，请勿传播解密后的文件。

---

## 这个工具能做什么 / 不能做什么

QQ音乐的加密文件分**两代**，密钥所在位置完全不同。这是使用前必须先分清的事。

### 第一代：密钥在文件里（完全离线）

`.qmcflac` `.qmc0` `.qmc2` `.qmc3` `.qmc4` `.qmc6` `.qmc8` `.qmcogg`
`.mflac` `.mflac0` `.mflach` `.mgg` `.mgg0` `.mgg1` `.mggl` `.mmp4`
`.tkm` `.bkc*`（及全部 16 进制扩展名）

文件尾部内嵌加密后的主密钥，程序解出来直接用。

- **不需要账号**、**不需要联网**、**不需要 QQ音乐客户端**
- 双击 exe、拖入文件、点开始，即可完成

### 第二代：`musicex` 新版（密钥不在文件里）

2023 年后 QQ音乐 PC 端下载的文件（`.mflac` / `.mgg` 尾部带 `musicex` 标记）**不再内嵌密钥**，
文件里只有歌曲身份标识（`media_mid`）。解密密钥需要向 QQ音乐服务器请求。

这意味着：

- 首次解密某首歌，需要**本机 QQ音乐客户端正在运行且已登录**（微信 / QQ 账号均可）
- 请求的账号**必须有这首歌的会员权限**——服务器只向有播放权的账号发密钥
- 服务器可能返回 `104003`（无会员权限 / 区域不可用）或 `104005`（登录已过期 / 需会员），
  这些情况本工具无法解决，只能等账号恢复权限后再试
- **密钥取到一次即永久缓存**（`%LOCALAPPDATA%\QQMusicDecryptor\ekey_cache.json`），
  之后解密同一首歌不再需要客户端运行，可完全离线

> 关键点：权限检查的是**账号**，不是"你有没有下载文件"。
> 文件已经在本地，但密钥的发放条件是"该账号有权播放这首歌"。

### 已知不支持

- **安卓 STag 新版加密**：无公开离线解密方案。程序会明确报错而不会卡死；
  若你已通过其他途径拿到该歌密钥，可在「高级选项 → 手动 EKey」中填入解密。

---

## 快速使用

1. 运行 `QQMusicDecryptor.exe`（Release 页下载名；本地打包产物名为 `QQ音乐解密助手.exe`），或 `python main.py`
2. 把音乐**文件或文件夹拖进窗口**（或点「选择文件夹」）
3. 选输出位置——默认输出到源文件所在文件夹，**源文件永远保留不动**
4. 点 **▶ 开始解密**，等进度条走完

界面支持：

- 深浅色主题一键切换，设置自动记忆
- 并发解密（界面可选 1–4 个文件同时处理；命令行 `-j` 上限 8）
- 嵌入歌词（优先取同名 `.lrc`，其次 QQ音乐在线取词；支持 FLAC / OGG / MP3）
- 失败项一键重试、完成后直接打开输出目录

---

## 命令行模式

```
python main.py --cli 音乐文件夹 -o 输出文件夹
python main.py --cli 音乐文件夹 --lyrics              # 解密并嵌入歌词
python main.py --cli --no-fetch 音乐文件夹            # 禁止联网获取密钥
python main.py --cli 文件 --ekey <key>                # 手动指定 EKey
python main.py --cli 目录 --ekey-db player_process_db --try-all-keys
python main.py --cli 目录 -j 4                        # 4 个文件并发（命令行上限 8）
python main.py --selftest                             # 算法自检（18 项官方向量）
```

---

## 构建

需要 Python 3.12 与依赖：

```
pip install -r requirements.txt
```

重新生成图标（可选）：

```
python tools/make_icon.py
```

打包单文件 exe：

```
build_exe.bat
```

产出 `QQ音乐解密助手.exe` 于项目根目录。打包中间产物（`build/`）可随意删除。

### 运行测试

```
python app/run_tests.py
```

可移植回归套件（65 项；合成数据、离线、任何机器可跑）。若未安装 GUI 依赖
（`customtkinter` / `tkinterdnd2`），涉及界面与主题的用例会**自动跳过**，
只跑算法与批处理部分。

---

## 目录结构

```
QQMusicDecryptor.exe   成品程序（不进仓库，见 Release 页下载）
main.py                入口（GUI / CLI / 自检）
build_exe.bat          重新打包 exe
assets/app.ico         应用图标
tools/make_icon.py     图标生成脚本
tools/make_version_info.py  生成 exe 版本资源（版本号取自 app/gui.py）
app/qmc_core.py        解密算法核心（移植自 unlock-music 官方 Rust 实现）
app/ekey_fetch.py      musicex 新版密钥自动获取（凭据提取 + GetEVkey API）
app/ekey_store.py      密钥本地缓存
app/flac_check.py      解密结果结构校验
app/batch.py           批量编排（并发 / 覆盖保护 / 汇总）
app/lyrics.py          歌词获取与嵌入（QRC 解密 / API / mutagen）
app/tripledes.py       3DES 实现（收录自 LDDC）
app/gui.py             图形界面
app/theme.py           暖白设计系统（色板 / 圆角 / 间距 / 字体令牌）
app/settings.py        设置记忆
app/tests/             可移植回归套件
app/run_tests.py       测试入口（python app/run_tests.py）
使用说明.md            面向使用者的详细说明（歌词 / 各版本功能 / 常见问题）
requirements.txt       运行与打包依赖
LICENSE                GPL-3.0 全文
NOTICE.md              第三方代码与许可声明
参考代码/              上游参考源码（含 README 索引，仅供溯源对照）
文档/                  开发记录与问题清单
```

---

## 许可

本项目整体按 **GPL-3.0** 分发（见 [LICENSE](LICENSE)）——因为收录了下列 GPL-3.0 代码，
组合作品必须以 GPL-3.0 兼容许可分发。分发本工具（含打包 exe）时应随附
`LICENSE` 与 `NOTICE.md`，并提供对应源码（本仓库即是）。

| 文件 | 上游 | 许可 |
|---|---|---|
| `app/qmc_core.py` | [HowenXu/qmc-decrypt](https://github.com/HowenXu/qmc-decrypt)（算法 1:1 移植自 [unlock-music](https://github.com/unlock-music) 官方 Rust 实现，MIT） | GPL-3.0 |
| `app/tripledes.py` | [chenmozhijin/LDDC](https://github.com/chenmozhijin/LDDC)（原样收录，仅将 memoize 换为 lru_cache） | GPL-3.0-only |
| `app/ekey_fetch.py` | [ownlight6/qmc-decoder](https://github.com/ownlight6/qmc-decoder)（凭据提取与 GetEVkey 方案 Python 移植） | GPL-3.0 |
| `app/lyrics.py`（QRC 部分） | LDDC 的思路与常量 | GPL-3.0 |

其余模块（`main` / `batch` / `gui` / `theme` / `settings` / `ekey_store` / `flac_check`）
为本项目原创，同样以 GPL-3.0 分发。

**无担保**：本程序按"现状"提供，不附带任何明示或暗示的担保，包括但不限于
适销性与特定用途适用性。使用本程序造成的任何后果由使用者自行承担。

运行依赖（pip 安装，非收录代码）：`customtkinter`（MIT）、`tkinterdnd2`（MIT）、
`mutagen`（GPL-2.0-or-later）、`PyInstaller`（GPL-2.0-or-later + 引导器例外）。