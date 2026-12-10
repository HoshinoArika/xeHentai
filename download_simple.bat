@echo off
REM Optional simplified reference. Main launcher: download.bat
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
REM Previous download directory (preserved; inactive):
REM set "OUTPUT_DIR=\\server\share\Comics\GalleryDownload"
set "OUTPUT_DIR=%~dp0temp_downloads"
set "PROXY=socks5h://127.0.0.1:1080"
set "FORMAT=original"
REM Reference defaults preserve original image naming and do not migrate existing files.
set "IMAGE_NAME_MODE=page"
set "IMAGE_INDEX_WIDTH=6"
set "CHECK_IMAGE_NAMES=False"
set "RENAME_EXISTING_IMAGES=True"
REM Verification settings, independent of download THREADS.
REM serial requires VERIFY_CORES=1; parallel accepts available logical CPUs.
set "VERIFY_MODE=parallel"
set "VERIFY_CORES=8"
set "VERIFY_LEVEL=full"
set "VERIFY_ORIGINALS=False"
set "VERIFY_IO_THREADS=8"
REM RAM input budget in MiB, on demand; not total process memory.
set "VERIFY_PREFETCH_MIB=512"
set "VERIFY_PIPELINE=True"
set "SEQUENTIAL_GALLERIES=True"
set "CONSOLE_DETAILS=False"

REM -a False: keep folders; do not create ZIP.
py -u xeH.py -d "%OUTPUT_DIR%\." --urls-file "%~dp0urls.txt" --cookie-file "%~dp0cookie.txt" -p "%PROXY%" --proxy-image --verify-mode %VERIFY_MODE% --verify-cores %VERIFY_CORES% --verify-level %VERIFY_LEVEL% --verify-originals %VERIFY_ORIGINALS% --verify-io-threads %VERIFY_IO_THREADS% --verify-prefetch-mib %VERIFY_PREFETCH_MIB% --verify-pipeline %VERIFY_PIPELINE% --sequential-galleries %SEQUENTIAL_GALLERIES% --console-details %CONSOLE_DETAILS% --image-name-mode %IMAGE_NAME_MODE% --image-index-width %IMAGE_INDEX_WIDTH% --check-image-names %CHECK_IMAGE_NAMES% --rename-existing-images %RENAME_EXISTING_IMAGES% --image-format "%FORMAT%" -a False -r False --auto-update off --timeout 30
set "RESULT=%ERRORLEVEL%"
echo.
echo Exit code: %RESULT%  (0=all galleries verified, 1=failed or unconfirmed)
pause
exit /b %RESULT%
