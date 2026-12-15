@echo off
REM Reference only. Use User\download.bat for full startup and config.py for settings.
setlocal
pushd "%~dp0.." || exit /b 1
set "PYTHONDONTWRITEBYTECODE=1"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "CONFIG_FILE=%CD%\User\config.py"
if not exist "%CONFIG_FILE%" if exist "%CD%\config.py" set "CONFIG_FILE=%CD%\config.py"
if not exist "%CONFIG_FILE%" (
    echo Run User\download.bat first to initialize your configuration.
    popd
    pause
    exit /b 1
)
py -u xeH.py --config "%CONFIG_FILE%"
set "RESULT=%ERRORLEVEL%"
echo.
echo Exit code: %RESULT%
pause
popd
exit /b %RESULT%
