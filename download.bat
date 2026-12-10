@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

title xeHentai Python Batch Downloader


REM ============================================================
REM Script Version
REM ============================================================

set "SCRIPT_VERSION=PYTHON-CMD-2026-09-05-v1+BACKGROUND-20261210"


REM ============================================================
REM Configuration
REM ============================================================

REM Prefer local venv; otherwise resolve the installed Python using py
set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" for /f "delims=" %%P in ('py -c "import sys; print(sys.executable)" 2^>nul') do set "PYTHON=%%P"

REM xeHentai source entry
set "XEH=%~dp0xeH.py"

REM URL list
set "URL_FILE=%~dp0urls.txt"

REM Cookie file
set "COOKIE_FILE=%~dp0cookie.txt"

REM Download directory
REM SMB shares: use Windows UNC paths, for example:
set "OUTPUT_DIR=\\server\share\downloads\GalleryDownload\"
REM Previous download directory (preserved; inactive):
REM set "OUTPUT_DIR=\\server\share\Comics\GalleryDownload"
rem set "OUTPUT_DIR=%~dp0temp_downloads"

REM Proxy
REM Use the SAME proxy type that worked in your successful test.
set "PROXY=socks5h://127.0.0.1:1080"

REM Download threads
set "THREADS=5"

REM Timeout
set "TIMEOUT=30"

REM Japanese title
set "JPN_TITLE=True"

REM ============================================================
REM 图片文件名配置：只控制图片文件，不改变画廊文件夹名称。
REM ============================================================

REM 旧版兼容配置。已指定下面的 IMAGE_FILENAME_MODE 时，以新配置为准。
set "RENAME_ORIGINAL=False"

REM 图片文件名规则：新下载图片按此命名；已有图片也以此作为检查目标。
REM page              = 补零页码，例如 000010.webp
REM original          = 原文件名，例如 picture.webp；不保证名称排序对应画廊页序
REM id-index-original = 作品ID_补零页码_原文件名，例如 9000050_000010_picture.webp
REM 原文件名沿用下载器记录；非法字符会清理，超长按后面的长度配置处理。
REM 本脚本使用 id-index-original；程序未指定规则时仍兼容旧版 RENAME_ORIGINAL 行为。
set "IMAGE_FILENAME_MODE=id-index-original"

REM 页码最少位数：6 表示 000001、000002、000010；不足位数在前面补 0。
REM 使用画廊真实页码，不是下载完成顺序；总页数位数更大时整画廊统一扩宽。
REM 推荐保持 6。此配置不控制作品 ID 的位数，也不改变原文件名中的数字。
set "IMAGE_PAGE_NUMBER_DIGITS=6"

REM 是否检查已有图片的文件名：True=检查，False=不检查且不自动改已有名称。
REM 只检查文件名是否符合上面的规则；图片内容完整性仍按 VERIFY_LEVEL 校验。
REM 程序默认 False；你的自定义脚本在这里开启为 True。
REM 关闭后仍复用有效已有图片，不会仅因为名称不同而重新下载。
set "CHECK_EXISTING_IMAGE_FILENAMES=True"

REM 是否自动重命名已有图片：仅上面的文件名检查为 True 时生效。
REM True=检查后实际改名；False=只报告待改名数量，不改已有文件。
REM 此开关不控制新下载图片；新图片始终按 IMAGE_FILENAME_MODE 命名。
REM 只迁移内容校验通过、页码映射明确的图片；不猜顺序、不覆盖不明文件。
REM 程序默认 True；你的脚本也开启。重启时会先恢复上次未完成的改名事务。
REM 常用组合：检查 False=保留已有名称；检查 True + 自动改名 False=只检查。
REM 当前组合：检查 True + 自动改名 True=检查并迁移已有图片。
set "AUTO_RENAME_EXISTING_IMAGES=True"

REM False = keep folder
REM True  = ZIP after download
set "ARCHIVE=False"

REM Keep downloaded encoding; no conversion
set "IMAGE_FORMAT=original"

REM Original title first; fill missing creators and append separately boxed metadata.
REM Suffix example: [9000067] [DJ] [43p]
REM Program default remains {title}; these are this launcher's custom settings.
set "GALLERY_NAME={title_enriched} {compact_meta}"
set "GALLERY_NAME_CONFLICT=error"
set "NAME_LIST_SEPARATOR=、"
set "NAME_MAX_VALUES=0"
set "NAME_ALIASES_FILE=%~dp0naming_aliases.json"
REM Limits include UTF-8 bytes per name and UTF-16 units per full path.
set "NAME_TRUNCATE=True"
set "NAME_TRUNCATE_MODE=keep-id"
set "DIR_NAME_MAX_UTF8_BYTES=240"
set "FILE_NAME_MAX_UTF8_BYTES=240"
set "PATH_MAX_UTF16_UNITS=240"
REM Verification settings, independent of download THREADS.
REM serial requires VERIFY_CORES=1; parallel accepts available logical CPUs.
set "VERIFY_MODE=parallel"
set "VERIFY_CORES=32"
set "VERIFY_LEVEL=full"
set "VERIFY_ORIGINALS=False"
REM Reuse one original xeH process and its check pool for all URLs.
REM False retains the original per-URL subprocess mode.
set "BATCH_REUSE=True"

REM 后台预检查：当前画廊下载时，提前读取后续链接信息并检查已有目录、图片和命名。
REM True=开启；False=关闭，恢复原串行准备流程。程序默认关闭，你的脚本开启。
REM 后台不下载图片、不改名、不修复；轮到该画廊时再复用检查结果并执行必要操作。
REM 链接不可用或本地目录不存在时跳过图片检查；访问异常不会被当成目录不存在。
REM 需要 BATCH_REUSE=True；旧逐 URL 子进程模式保留原行为并关闭后台预检查。
set "BACKGROUND_PRECHECK_ENABLED=True"

REM 最多提前准备几个后续画廊，范围 1～32；推荐 3，避免无限读取 SMB 和占用内存。
REM CPU、读取线程及预读取 RAM 与前台共用现有 VERIFY 配置，前台校验优先。
REM 后台详细日志独立保存为 background_precheck.log，不混入当前画廊的终端输出。
set "BACKGROUND_PRECHECK_LOOKAHEAD=3"
REM Ordered gallery blocks; keep detailed diagnostics in files by default.
set "SEQUENTIAL_GALLERIES=True"
set "CONSOLE_DETAILS=False"
REM Optional historical warning/error replay, with original timestamps and colors.
set "REPLAY_DIAGNOSTICS=False"
REM RAM budget in MiB, allocated on demand; 2048 MiB = 2 GiB. No image staging to disk.
REM Covers in-flight compressed inputs, not total process memory or decoded pixels.
REM Reader concurrency is independent of decoder cores.
set "VERIFY_IO_THREADS=8"
set "VERIFY_PREFETCH_MIB=2048"
set "VERIFY_PIPELINE=True"



REM ============================================================
REM Internal Files
REM ============================================================

REM 内部计算有效开关：保留旧逐 URL 模式，不跨进程启动额外下载入口。
set "BACKGROUND_PRECHECK_EFFECTIVE=%BACKGROUND_PRECHECK_ENABLED%"
if /i "%BATCH_REUSE%"=="False" set "BACKGROUND_PRECHECK_EFFECTIVE=False"
set "BACKGROUND_PRECHECK_LOG=%~dp0background_precheck.log"
set "SCRIPT_LOG=%~dp0download_script.log"
set "RUN_LOG=%~dp0current_run.log"
set "FAILED_FILE=%~dp0failed_urls.txt"
set "DEBUG_HTML=%~dp0debug.htm"
set "BATCH_RESULT_FILE=%~dp0batch_result.json"

set "URL_COUNT=0"
set "CURRENT_INDEX=0"
set "FAILED_COUNT=0"
set "FATAL_ERROR=0"


REM ============================================================
REM Header
REM ============================================================

echo.
echo ============================================================
echo xeHentai Python Batch Downloader
echo Script Version: %SCRIPT_VERSION%
echo ============================================================
echo.


>>"%SCRIPT_LOG%" echo.
>>"%SCRIPT_LOG%" echo ============================================================
>>"%SCRIPT_LOG%" echo NEW RUN
>>"%SCRIPT_LOG%" echo Script Version: %SCRIPT_VERSION%
>>"%SCRIPT_LOG%" echo Date: %DATE%
>>"%SCRIPT_LOG%" echo Time: %TIME%
>>"%SCRIPT_LOG%" echo ============================================================


REM ============================================================
REM Check Python
REM ============================================================

if not exist "%PYTHON%" (
    call :FATAL "Python executable not found; check py installation"
    echo.
    echo Expected:
    echo   "%PYTHON%"
    goto :FINISH
)

echo [OK] Python interpreter found.


REM ============================================================
REM Check xeH.py
REM ============================================================

if not exist "%XEH%" (
    call :FATAL "xeH.py not found"
    echo.
    echo Expected:
    echo   "%XEH%"
    goto :FINISH
)

echo [OK] xeH.py found.


REM ============================================================
REM Test Version
REM ============================================================

echo.
echo Testing xeHentai...
echo.

"%PYTHON%" "%XEH%" --version

if errorlevel 1 (
    call :FATAL "xeHentai source test failed"
    goto :FINISH
)


REM ============================================================
REM Check urls.txt
REM ============================================================

if not exist "%URL_FILE%" (
    type nul >"%URL_FILE%"

    call :FATAL "urls.txt not found"

    echo.
    echo An empty urls.txt has been created.
    echo Add one Gallery URL per line.
    echo.

    goto :FINISH
)


REM ============================================================
REM Check cookie.txt
REM ============================================================

if not exist "%COOKIE_FILE%" (
    type nul >"%COOKIE_FILE%"

    call :FATAL "cookie.txt not found"

    echo.
    echo Put your Cookie on ONE line:
    echo.
    echo ipb_member_id=XXXXX; ipb_pass_hash=XXXXX; igneous=XXXXX
    echo.

    goto :FINISH
)


for %%A in ("%COOKIE_FILE%") do set "COOKIE_SIZE=%%~zA"

if "%COOKIE_SIZE%"=="0" (
    call :FATAL "cookie.txt is empty"
    goto :FINISH
)


REM ============================================================
REM Cookie Debug
REM ============================================================

echo.
echo ============================================================
echo Cookie Debug
echo ============================================================
echo.

echo Cookie file:
echo   %COOKIE_FILE%
echo.

echo Cookie file size:
echo   %COOKIE_SIZE% bytes
echo.


set "COOKIE_BAD="

findstr /I /C:"ipb_member_id=" "%COOKIE_FILE%" >nul 2>&1
if errorlevel 1 (
    echo [MISSING] ipb_member_id
    set "COOKIE_BAD=1"
) else (
    echo [OK]      ipb_member_id
)

findstr /I /C:"ipb_pass_hash=" "%COOKIE_FILE%" >nul 2>&1
if errorlevel 1 (
    echo [MISSING] ipb_pass_hash
    set "COOKIE_BAD=1"
) else (
    echo [OK]      ipb_pass_hash
)

findstr /I /C:"igneous=" "%COOKIE_FILE%" >nul 2>&1
if errorlevel 1 (
    echo [MISSING] igneous
    set "COOKIE_BAD=1"
) else (
    echo [OK]      igneous
)

if defined COOKIE_BAD (
    call :FATAL "Required Cookie fields are missing"
    goto :FINISH
)


REM ============================================================
REM Load Cookie
REM ============================================================

set "COOKIE="
set /p "COOKIE="<"%COOKIE_FILE%"

if not defined COOKIE (
    call :FATAL "Failed to read cookie.txt"
    goto :FINISH
)


REM ============================================================
REM Create Download Directory
REM ============================================================

if not exist "%OUTPUT_DIR%" (
    mkdir "%OUTPUT_DIR%" >>"%SCRIPT_LOG%" 2>&1
)

if not exist "%OUTPUT_DIR%" (
    call :FATAL "Failed to create Downloads directory"
    goto :FINISH
)


REM ============================================================
REM Clear Previous Failed List
REM ============================================================

if exist "%FAILED_FILE%" (
    del /q "%FAILED_FILE%" >nul 2>&1
)


REM ============================================================
REM Configuration
REM ============================================================

echo.
echo ============================================================
echo Configuration
echo ============================================================
echo.

echo Python:
echo   %PYTHON%
echo.

echo xeHentai:
echo   %XEH%
echo.

echo Proxy:
echo   %PROXY%
echo.

echo URL File:
echo   %URL_FILE%
echo.

echo Output:
echo   %OUTPUT_DIR%
echo.

echo Threads:
echo   %THREADS%
echo.

echo Timeout:
echo   %TIMEOUT%
echo.

echo Archive:
echo   %ARCHIVE%
echo.
echo Verification:
echo   %VERIFY_LEVEL%, %VERIFY_MODE%, %VERIFY_CORES% cores, %VERIFY_PREFETCH_MIB% MiB RAM input budget
echo.
echo Log View:
echo   Ordered galleries: %SEQUENTIAL_GALLERIES%
echo   Background precheck: %BACKGROUND_PRECHECK_EFFECTIVE%  Lookahead: %BACKGROUND_PRECHECK_LOOKAHEAD%
echo   Background log: "%BACKGROUND_PRECHECK_LOG%"
if /i "%BATCH_REUSE%"=="False" if /i "%BACKGROUND_PRECHECK_ENABLED%"=="True" echo   Background precheck disabled in legacy per-URL mode.
echo   Console details: %CONSOLE_DETAILS%
echo   Historical replay: %REPLAY_DIAGNOSTICS%
echo.


REM ============================================================
REM Count URLs
REM ============================================================

for /f "usebackq delims= eol=#" %%U in ("%URL_FILE%") do (
    call :COUNT_URL
)

if "%URL_COUNT%"=="0" (
    call :FATAL "urls.txt contains no URLs"
    goto :FINISH
)

echo Found %URL_COUNT% URL(s).
echo.


REM ============================================================
REM Start Downloads
REM ============================================================

echo ============================================================
echo Starting Downloads
echo ============================================================

if /i "%BATCH_REUSE%"=="True" (
    call :DOWNLOAD_BATCH
    goto :SUMMARY
)

for /f "usebackq delims= eol=#" %%U in ("%URL_FILE%") do (
    call :DOWNLOAD_ONE "%%U"
)


REM ============================================================
REM Summary
REM ============================================================

:SUMMARY

set /a SUCCESS_COUNT=URL_COUNT-FAILED_COUNT

echo.
echo ============================================================
echo Download Summary
echo ============================================================
echo.

echo Total:
echo   %URL_COUNT%
echo.

echo Successful:
echo   %SUCCESS_COUNT%
echo.

echo Failed:
echo   %FAILED_COUNT%
echo.


if exist "%FAILED_FILE%" (
    echo Failed URLs:
    echo.
    type "%FAILED_FILE%"
    echo.
    echo Saved to:
    echo   "%FAILED_FILE%"
    echo.
)

goto :FINISH



REM ============================================================
REM Count URL
REM ============================================================

:COUNT_URL

set /a URL_COUNT+=1
exit /b



REM ============================================================
REM Download One Gallery
REM ============================================================

:DOWNLOAD_ONE

set "THIS_URL=%~1"
set /a CURRENT_INDEX+=1

echo.
echo.
echo ============================================================
echo [DOWNLOAD %CURRENT_INDEX%/%URL_COUNT%]
echo.
echo %THIS_URL%
echo.
echo ============================================================
echo.


>>"%SCRIPT_LOG%" echo.
>>"%SCRIPT_LOG%" echo ------------------------------------------------------------
>>"%SCRIPT_LOG%" echo DOWNLOAD %CURRENT_INDEX%/%URL_COUNT%
>>"%SCRIPT_LOG%" echo URL: %THIS_URL%
>>"%SCRIPT_LOG%" echo Date: %DATE% %TIME%
>>"%SCRIPT_LOG%" echo ------------------------------------------------------------


REM Remove previous per-task log/debug

if exist "%RUN_LOG%" (
    del /q "%RUN_LOG%" >nul 2>&1
)

if exist "%DEBUG_HTML%" (
    del /q "%DEBUG_HTML%" >nul 2>&1
)


REM ============================================================
REM Run xeHentai Source
REM ============================================================
REM Boolean CLI parsing is fixed; ARCHIVE=False now works.
REM Append a dot component so a trailing backslash cannot escape the closing quote.

"%PYTHON%" -u "%XEH%" ^
--cookie-file "%COOKIE_FILE%" ^
-p "%PROXY%" ^
--proxy-image ^
-d "%OUTPUT_DIR%\." ^
-j %JPN_TITLE% ^
-r %RENAME_ORIGINAL% ^
--image-name-mode %IMAGE_FILENAME_MODE% --image-index-width %IMAGE_PAGE_NUMBER_DIGITS% ^
--check-image-names %CHECK_EXISTING_IMAGE_FILENAMES% --rename-existing-images %AUTO_RENAME_EXISTING_IMAGES% ^
-a %ARCHIVE% ^
--image-format %IMAGE_FORMAT% ^
--gallery-name "%GALLERY_NAME%" --gallery-name-conflict %GALLERY_NAME_CONFLICT% ^
--name-list-separator "%NAME_LIST_SEPARATOR%" --name-max-values %NAME_MAX_VALUES% --name-aliases-file "%NAME_ALIASES_FILE%" ^
--name-truncate %NAME_TRUNCATE% --name-truncate-mode %NAME_TRUNCATE_MODE% ^
--dir-name-max-utf8-bytes %DIR_NAME_MAX_UTF8_BYTES% --file-name-max-utf8-bytes %FILE_NAME_MAX_UTF8_BYTES% --path-max-utf16-units %PATH_MAX_UTF16_UNITS% ^
--verify-images True ^
--verify-mode %VERIFY_MODE% --verify-cores %VERIFY_CORES% --verify-level %VERIFY_LEVEL% --verify-originals %VERIFY_ORIGINALS% ^
--verify-io-threads %VERIFY_IO_THREADS% --verify-prefetch-mib %VERIFY_PREFETCH_MIB% --verify-pipeline %VERIFY_PIPELINE% ^
--sequential-galleries %SEQUENTIAL_GALLERIES% --console-details %CONSOLE_DETAILS% ^
--background-precheck-enabled %BACKGROUND_PRECHECK_EFFECTIVE% --background-precheck-lookahead %BACKGROUND_PRECHECK_LOOKAHEAD% --background-precheck-log "%BACKGROUND_PRECHECK_LOG%" ^
-t %THREADS% ^
--timeout %TIMEOUT% ^
--auto-update off ^
-l "%RUN_LOG%" ^
"%THIS_URL%"

set "XEH_EXIT=%ERRORLEVEL%"
set "TASK_FAILED=0"

REM Startup errors (for example argument parsing) can occur before the logger opens.
if not "%XEH_EXIT%"=="0" if not exist "%RUN_LOG%" (
    echo [ERROR] xeHentai exited before creating the task log. See the terminal error above.
    >>"%SCRIPT_LOG%" echo [ERROR] xeHentai exited before log creation. ExitCode=%XEH_EXIT%
    >>"%SCRIPT_LOG%" echo OutputDirectory="%OUTPUT_DIR%"
)


REM ============================================================
REM Check Exit Code
REM ============================================================

if not "%XEH_EXIT%"=="0" (
    set "TASK_FAILED=1"
)


REM ============================================================
REM Check xeHentai Log
REM ============================================================

if exist "%RUN_LOG%" (

    findstr /C:"ERROR -" "%RUN_LOG%" >nul 2>&1

    if not errorlevel 1 (
        set "TASK_FAILED=1"
    )

    >>"%SCRIPT_LOG%" echo.
    >>"%SCRIPT_LOG%" echo ----- xeHentai Task Log -----
    type "%RUN_LOG%" >>"%SCRIPT_LOG%"
    >>"%SCRIPT_LOG%" echo ----- End xeHentai Task Log -----
)


if "%TASK_FAILED%"=="1" (
    goto :DOWNLOAD_FAILED
)

goto :DOWNLOAD_SUCCESS



REM ============================================================
REM Failed
REM ============================================================

:DOWNLOAD_FAILED

set /a FAILED_COUNT+=1

echo.
echo ============================================================
echo [FAILED]
echo.
echo %THIS_URL%
echo.
echo ============================================================
echo.

>>"%FAILED_FILE%" echo %THIS_URL%

>>"%SCRIPT_LOG%" echo [FAILED] %THIS_URL%
>>"%SCRIPT_LOG%" echo ExitCode=%XEH_EXIT%


if /i "%REPLAY_DIAGNOSTICS%"=="True" if exist "%RUN_LOG%" (
    "%PYTHON%" -u "%XEH%" --replay-log "%RUN_LOG%"
)
echo Detailed diagnostics are saved in the task log above.


if exist "%DEBUG_HTML%" (
    echo debug.htm generated:
    echo.
    echo   "%DEBUG_HTML%"
    echo.
)

exit /b



REM ============================================================
REM Success
REM ============================================================

:DOWNLOAD_SUCCESS

echo.
echo ============================================================
echo [DONE]
echo.
echo %THIS_URL%
echo.
echo ============================================================
echo.

>>"%SCRIPT_LOG%" echo [DONE] %THIS_URL%

exit /b



REM ============================================================
REM Fatal Error
REM ============================================================


:DOWNLOAD_BATCH

if exist "%RUN_LOG%" del /q "%RUN_LOG%" >nul 2>&1
if exist "%BATCH_RESULT_FILE%" del /q "%BATCH_RESULT_FILE%" >nul 2>&1
echo Running %URL_COUNT% URL(s) in one original xeH process; per-task progress follows.

"%PYTHON%" -u "%XEH%" ^
--cookie-file "%COOKIE_FILE%" ^
-p "%PROXY%" ^
--proxy-image ^
-d "%OUTPUT_DIR%\." ^
-j %JPN_TITLE% ^
-r %RENAME_ORIGINAL% ^
--image-name-mode %IMAGE_FILENAME_MODE% --image-index-width %IMAGE_PAGE_NUMBER_DIGITS% ^
--check-image-names %CHECK_EXISTING_IMAGE_FILENAMES% --rename-existing-images %AUTO_RENAME_EXISTING_IMAGES% ^
-a %ARCHIVE% ^
--image-format %IMAGE_FORMAT% ^
--gallery-name "%GALLERY_NAME%" --gallery-name-conflict %GALLERY_NAME_CONFLICT% ^
--name-list-separator "%NAME_LIST_SEPARATOR%" --name-max-values %NAME_MAX_VALUES% --name-aliases-file "%NAME_ALIASES_FILE%" ^
--name-truncate %NAME_TRUNCATE% --name-truncate-mode %NAME_TRUNCATE_MODE% ^
--dir-name-max-utf8-bytes %DIR_NAME_MAX_UTF8_BYTES% --file-name-max-utf8-bytes %FILE_NAME_MAX_UTF8_BYTES% --path-max-utf16-units %PATH_MAX_UTF16_UNITS% ^
--verify-images True ^
--verify-mode %VERIFY_MODE% --verify-cores %VERIFY_CORES% --verify-level %VERIFY_LEVEL% --verify-originals %VERIFY_ORIGINALS% ^
--verify-io-threads %VERIFY_IO_THREADS% --verify-prefetch-mib %VERIFY_PREFETCH_MIB% --verify-pipeline %VERIFY_PIPELINE% ^
--sequential-galleries %SEQUENTIAL_GALLERIES% --console-details %CONSOLE_DETAILS% ^
--background-precheck-enabled %BACKGROUND_PRECHECK_EFFECTIVE% --background-precheck-lookahead %BACKGROUND_PRECHECK_LOOKAHEAD% --background-precheck-log "%BACKGROUND_PRECHECK_LOG%" ^
-t %THREADS% ^
--timeout %TIMEOUT% ^
--auto-update off ^
-l "%RUN_LOG%" ^
--urls-file "%URL_FILE%" --batch-progress --batch-result-file "%BATCH_RESULT_FILE%" --log-mirror "%SCRIPT_LOG%"

set "XEH_EXIT=%ERRORLEVEL%"
set "FAILED_COUNT=%URL_COUNT%"
if exist "%BATCH_RESULT_FILE%" (
    "%PYTHON%" -c "import json,sys; from pathlib import Path; d=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); Path(sys.argv[2]).write_text(''.join(u+'\n' for u in d['failed_urls']),encoding='utf-8'); print(d['failed'])" "%BATCH_RESULT_FILE%" "%FAILED_FILE%" >"%RUN_LOG%.counts"
    if errorlevel 1 (
        call :FATAL "Cannot read batch result; consult terminal and task log"
    ) else (
        set /p FAILED_COUNT=<"%RUN_LOG%.counts"
    )
    del /q "%RUN_LOG%.counts" >nul 2>&1
) else (
    call :FATAL "Downloader stopped before producing a batch result; consult terminal"
    >>"%SCRIPT_LOG%" echo [ERROR] Batch result missing. ExitCode=%XEH_EXIT%
    "%PYTHON%" -c "import sys; from pathlib import Path; p=Path(sys.argv[1]); Path(sys.argv[2]).write_text(''.join(u.strip()+'\n' for u in p.read_text(encoding='utf-8-sig').splitlines() if u.strip() and not u.lstrip().startswith('#')),encoding='utf-8')" "%URL_FILE%" "%FAILED_FILE%"
)
if not "%XEH_EXIT%"=="0" if "%FAILED_COUNT%"=="0" call :FATAL "Downloader returned a nonzero exit code"
REM Native --log-mirror already appended each record live; do not duplicate the batch log.
>>"%SCRIPT_LOG%" echo [BATCH] Completed. ExitCode=%XEH_EXIT% Failed=%FAILED_COUNT%
if not "%FAILED_COUNT%"=="0" (
    echo [FAILED] %FAILED_COUNT% tasks; see failed URL list and task log.
    if /i "%REPLAY_DIAGNOSTICS%"=="True" if exist "%RUN_LOG%" (
        "%PYTHON%" -u "%XEH%" --replay-log "%RUN_LOG%"
    )
    echo Detailed diagnostics: "%RUN_LOG%"

)
exit /b

:FATAL

set "FATAL_ERROR=1"

echo.
echo ============================================================
echo [FATAL ERROR]
echo ============================================================
echo.
echo %~1
echo.

>>"%SCRIPT_LOG%" echo.
>>"%SCRIPT_LOG%" echo [FATAL ERROR]
>>"%SCRIPT_LOG%" echo Date: %DATE% %TIME%
>>"%SCRIPT_LOG%" echo Message: %~1

exit /b



REM ============================================================
REM Finish
REM ============================================================

:FINISH

echo.
echo.
echo ============================================================
echo Script Finished
echo ============================================================
echo.

if "%FATAL_ERROR%"=="1" (
    echo Result:
    echo   STOPPED BECAUSE OF AN ERROR
) else if not "%FAILED_COUNT%"=="0" (
    echo Result:
    echo   FINISHED WITH FAILED TASKS
) else (
    echo Result:
    echo   FINISHED
)

echo.

echo Downloads:
echo   "%OUTPUT_DIR%"
echo.

echo Script Log:
echo   "%SCRIPT_LOG%"
echo.

if exist "%FAILED_FILE%" (
    echo Failed URLs:
    echo   "%FAILED_FILE%"
    echo.
)

echo ============================================================
echo Press any key to exit.
echo ============================================================
echo.

pause >nul

REM Return failure to callers when any gallery failed.
set "FINAL_EXIT=0"
if "%FATAL_ERROR%"=="1" set "FINAL_EXIT=1"
if not "%FAILED_COUNT%"=="0" set "FINAL_EXIT=1"
endlocal & exit /b %FINAL_EXIT%
