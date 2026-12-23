@echo off
chcp 65001 >nul
title 教学视频批量水印工具（使用期间请勿关闭此窗口）
setlocal
cd /d "%~dp0"

echo ========================================================
echo   教学视频批量水印工具 - 正在检查运行环境...
echo ========================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [首次启动] 正在初始化 Python 环境，请稍候...
    where py >nul 2>nul
    if %errorlevel%==0 (
        py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if errorlevel 1 (
        echo.
        echo [错误] 未检测到 Python 3，请先安装 Python 3.9+ 并勾选 "Add Python to PATH"。
        pause
        exit /b 1
    )
)

rem 检查核心依赖是否完整（防止首次安装中断后无法启动）
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, PIL, multipart" >nul 2>nul
if errorlevel 1 (
    echo [环境准备] 正在安装程序依赖，请稍候...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo 清华源安装失败，正在尝试默认源重试...
        ".venv\Scripts\python.exe" -m pip install -r requirements.txt
        if errorlevel 1 (
            echo.
            echo [错误] 依赖安装失败，请检查网络连接后重新双击本脚本。
            pause
            exit /b 1
        )
    )
)

if not exist "bin\ffmpeg.exe" (
    where ffmpeg >nul 2>nul
    if errorlevel 1 (
        echo.
        echo [错误] 未检测到 FFmpeg！
        echo 请将 ffmpeg.exe 和 ffprobe.exe 放入本程序目录下的 bin\ 文件夹，或安装 FFmpeg 到系统 PATH。
        echo.
        pause
        exit /b 1
    )
)

echo 正在启动服务并自动打开浏览器页面...
echo.
".venv\Scripts\python.exe" run.py
if errorlevel 1 (
    echo.
    echo [提示] 程序异常退出，请将上方提示截图反馈给技术同事。
    pause
)
endlocal
