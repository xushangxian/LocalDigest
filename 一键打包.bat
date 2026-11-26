@echo off
setlocal EnableExtensions
title LocalDigest 一键打包
chcp 936 >nul 2>&1
cd /d "%~dp0"

echo.
echo  ============================================================
echo   LocalDigest 一键打包
echo  ============================================================
echo.

rem ---------- 1. 定位 Python ----------
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo  [错误] 未找到可用的 Python。
    echo         请确认项目目录下有 .venv，或已安装 Python 并加入 PATH。
    echo.
    pause
    exit /b 1
)

set "NAMEFILE=%TEMP%\localdigest_release_name.txt"
"%PY%" -c "import sys;print(sys.version.split()[0])" > "%TEMP%\localdigest_pyver.txt" 2>nul
set /p PYVER=<"%TEMP%\localdigest_pyver.txt"
del "%TEMP%\localdigest_pyver.txt" >nul 2>&1
"%PY%" -c "from localdigest import __version__;print(__version__)" > "%TEMP%\localdigest_ver.txt" 2>nul
set /p VER=<"%TEMP%\localdigest_ver.txt"
del "%TEMP%\localdigest_ver.txt" >nul 2>&1
echo  Python 版本: %PYVER%
echo  Python 路径: %PY%
echo  当前应用版本: v%VER%
echo.

rem ---------- 2. 确保 PyInstaller ----------
"%PY%" -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo  [提示] 未检测到 PyInstaller，正在自动安装（清华源）...
    "%PY%" -m pip install pyinstaller -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo  [错误] PyInstaller 安装失败，请检查网络后重试。
        pause
        exit /b 1
    )
)

rem ---------- 3. 预览本次产物名 ----------
"%PY%" tools\build_release.py --name-only > "%NAMEFILE%" 2>nul
set /p REL=<"%NAMEFILE%"
del "%NAMEFILE%" >nul 2>&1
if "%REL%"=="" (
    echo  [错误] 无法读取产物名，请确认 tools\build_release.py 存在。
    pause
    exit /b 1
)
echo  本次产物目录: dist\%REL%
echo.

rem ---------- 4. 开始打包 ----------
echo  正在打包，首次约需 3-10 分钟，请耐心等待...
echo  ------------------------------------------------------------
"%PY%" tools\build_release.py
set "BUILD_RC=%errorlevel%"
echo  ------------------------------------------------------------
echo.

if not "%BUILD_RC%"=="0" (
    echo  [错误] 打包失败（退出码 %BUILD_RC%）。
    echo         请把上方输出截图发给开发者。
    echo.
    pause
    exit /b %BUILD_RC%
)

rem ---------- 5. 附带排障文档（方便拷给别人） ----------
set "OUT=%CD%\dist\%REL%"
if exist "打包与移植说明.md"           copy /y "打包与移植说明.md"           "%OUT%\打包与移植说明.md"           >nul 2>&1
if exist "排障交接-跨机取钥与账号名.md"  copy /y "排障交接-跨机取钥与账号名.md"  "%OUT%\排障交接-跨机取钥与账号名.md"  >nul 2>&1
if exist "LocalDigest跨机测试文档.md"  copy /y "LocalDigest跨机测试文档.md"  "%OUT%\LocalDigest跨机测试文档.md"  >nul 2>&1

rem ---------- 6. 完成 ----------
echo  ============================================================
echo   打包完成！
echo.
echo   产物目录: %OUT%
echo   主程序:   %OUT%\LocalDigest.exe
echo.
echo   提醒：拷贝给别人时请带走整个产物文件夹，
echo         LocalDigest.exe 与 _internal 目录缺一不可。
echo  ============================================================
echo.
set "OPEN=y"
set /p "OPEN=现在打开产物文件夹？[Y/n]: "
if /i not "%OPEN%"=="n" explorer "%OUT%"
exit /b 0
