@echo off
REM 简版参考；主启动脚本仍是完整版 download.bat。所有参数统一在 config.py。
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
py -u xeH.py --config "%~dp0config.py" --auto-update off
set "RESULT=%ERRORLEVEL%"
echo.
echo Exit code: %RESULT%
pause
exit /b %RESULT%
