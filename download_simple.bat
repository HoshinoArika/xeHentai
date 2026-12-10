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
REM 图片命名参考：page=补零页码；original=原名；id-index-original=作品ID_页码_原名。
REM 新图片按此规则命名，已有图片也以此为检查目标；完整版采用 id-index-original。
set "IMAGE_FILENAME_MODE=page"
REM 页码最少位数，6 对应 000001；使用画廊真实页码，总页数位数更大时统一扩宽。
set "IMAGE_PAGE_NUMBER_DIGITS=6"
REM 是否检查已有文件名；此简版默认关闭，完整版用户配置开启。与内容校验独立。
set "CHECK_EXISTING_IMAGE_FILENAMES=False"
REM 仅文件名检查开启时生效：True=自动改名，False=只报告；不控制新图片的命名。
set "AUTO_RENAME_EXISTING_IMAGES=True"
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
REM 后台预检查参考：简版默认关闭；True 时下载与后续画廊只读检查并行。
REM 预检查窗口最多准备几个后续画廊；后台日志与前台分开，资源共用 VERIFY 配置。
set "BACKGROUND_PRECHECK_ENABLED=False"
set "BACKGROUND_PRECHECK_LOOKAHEAD=3"
set "SEQUENTIAL_GALLERIES=True"
set "CONSOLE_DETAILS=False"

REM -a False: keep folders; do not create ZIP.
py -u xeH.py -d "%OUTPUT_DIR%\." --urls-file "%~dp0urls.txt" --cookie-file "%~dp0cookie.txt" -p "%PROXY%" --proxy-image --verify-mode %VERIFY_MODE% --verify-cores %VERIFY_CORES% --verify-level %VERIFY_LEVEL% --verify-originals %VERIFY_ORIGINALS% --verify-io-threads %VERIFY_IO_THREADS% --verify-prefetch-mib %VERIFY_PREFETCH_MIB% --verify-pipeline %VERIFY_PIPELINE% --background-precheck-enabled %BACKGROUND_PRECHECK_ENABLED% --background-precheck-lookahead %BACKGROUND_PRECHECK_LOOKAHEAD% --sequential-galleries %SEQUENTIAL_GALLERIES% --console-details %CONSOLE_DETAILS% --image-name-mode %IMAGE_FILENAME_MODE% --image-index-width %IMAGE_PAGE_NUMBER_DIGITS% --check-image-names %CHECK_EXISTING_IMAGE_FILENAMES% --rename-existing-images %AUTO_RENAME_EXISTING_IMAGES% --image-format "%FORMAT%" -a False -r False --auto-update off --timeout 30
set "RESULT=%ERRORLEVEL%"
echo.
echo Exit code: %RESULT%  (0=all galleries verified, 1=failed or unconfirmed)
pause
exit /b %RESULT%
