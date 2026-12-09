@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === 检查打包依赖 ===
python -c "import PyInstaller, customtkinter, tkinterdnd2, mutagen" 2>nul
if errorlevel 1 (
  echo 缺少依赖，请先执行: pip install -r requirements.txt
  pause
  exit /b 1
)
if not exist "%~dp0assets\app.ico" (
  echo 图标缺失，正在生成...
  python "%~dp0tools\make_icon.py"
)

echo === 生成版本资源（版本号取自 app/gui.py 的 APP_VERSION） ===
python "%~dp0tools\make_version_info.py" "%~dp0build\version_info.txt"
if errorlevel 1 (
  echo 版本资源生成失败。
  pause
  exit /b 1
)

echo === 正在打包 QQ音乐解密助手.exe（输出到本目录） ===
rem 注意：--specpath build 会让 --icon / --add-data 的相对路径解析到
rem build\ 下，因此这些路径一律用绝对路径（%~dp0 即脚本所在目录）。
rem 内嵌 LICENSE 与 NOTICE.md：GPL-3.0 分发要求随程序提供许可与第三方
rem 声明，GUI「关于」对话框在运行时从 _MEIPASS 读取这两份文件。
pyinstaller --noconfirm --clean --onefile --windowed ^
  --distpath . --workpath build --specpath build ^
  --name "QQ音乐解密助手" --paths app ^
  --icon "%~dp0assets\app.ico" ^
  --version-file "%~dp0build\version_info.txt" ^
  --add-data "%~dp0assets\app.ico;." ^
  --add-data "%~dp0LICENSE;." ^
  --add-data "%~dp0NOTICE.md;." ^
  --collect-all customtkinter --collect-all tkinterdnd2 ^
  main.py
if errorlevel 1 (
  echo 打包失败，请检查上方错误信息。
  pause
  exit /b 1
)
echo.
echo 打包完成: %~dp0QQ音乐解密助手.exe
pause