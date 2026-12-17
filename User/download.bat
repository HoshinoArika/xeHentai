@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0.." || exit /b 1
set "PROGRAM_DIR=%CD%"
set "USER_DIR=%PROGRAM_DIR%\User"
set "PYTHONDONTWRITEBYTECODE=1"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

title xeHentai Python Batch Downloader


REM ============================================================
REM Script Version
REM ============================================================

set "SCRIPT_VERSION=PYTHON-CMD-2026-09-05-v1+USER-LAYOUT-20261215"


REM ============================================================
REM Configuration
REM ============================================================

REM Edit config.py for download, naming, checks, logging and cleanup.
REM This launcher handles self-tests, batch and single-URL runs, colors and results.
REM Imported variables are for display and control flow. Do not override user settings here.
set "CONFIG_FILE=%USER_DIR%\config.py"

REM Use the project venv or ask py for the installed Python executable.
set "PYTHON=%PROGRAM_DIR%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" for /f "delims=" %%P in ('py -c "import sys; print(sys.executable)" 2^>nul') do set "PYTHON=%%P"
set "XEH=%PROGRAM_DIR%\xeH.py"
if not exist "%PYTHON%" (
    echo [ERROR] Python executable not found.
    pause
    popd
    exit /b 1
)
if not exist "%XEH%" (
    echo [ERROR] xeH.py not found.
    pause
    popd
    exit /b 1
)

REM Load one settings snapshot for all URLs. The bridge contains data only.
set "CONFIG_BRIDGE=%USER_DIR%\.xeh-launcher-%RANDOM%-%RANDOM%.env"
"%PYTHON%" -u "%XEH%" --config "%CONFIG_FILE%" --prepare-launcher "%CONFIG_BRIDGE%"
if errorlevel 1 (
    echo [ERROR] Configuration validation or run preparation failed. See the terminal above.
    if exist "%CONFIG_BRIDGE%" del /q "%CONFIG_BRIDGE%" >nul 2>&1
    pause
    popd
    exit /b 1
)
for /f "usebackq tokens=1,* delims==" %%A in ("%CONFIG_BRIDGE%") do set "%%A=%%B"
del /q "%CONFIG_BRIDGE%" >nul 2>&1

set "URL_COUNT=0"
set "CURRENT_INDEX=0"
set "FAILED_COUNT=0"
set "PENDING_COUNT=0"
set "SKIPPED_COUNT=0"
set "STOP_BATCH="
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
    echo Fill in User\cookie.txt and User\urls.txt, then run User\download.bat again.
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
echo   "%COOKIE_FILE%"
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
echo   "%PYTHON%"
echo.

echo xeHentai:
echo   "%XEH%"
echo.

echo Proxy:
echo   "%PROXY%"
echo.

echo URL File:
echo   "%URL_FILE%"
echo.

echo Output:
echo   "%OUTPUT_DIR%"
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
echo   Native log from config: "%NATIVE_LOG%"
echo   Optional mirror from config: "%CONFIG_LOG_MIRROR%"
echo   Per-task capture: "%RUN_LOG%"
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
    if defined STOP_BATCH (
        >>"%RUN_DIR%\pending_urls.txt" echo %%U
        set /a PENDING_COUNT+=1
    ) else (
        call :DOWNLOAD_ONE "%%U"
    )
)


REM ============================================================
REM Summary
REM ============================================================

:SUMMARY

set /a SUCCESS_COUNT=URL_COUNT-FAILED_COUNT-PENDING_COUNT-SKIPPED_COUNT

echo.
echo ============================================================
echo Download Summary
echo ============================================================
echo.

echo Total:
echo   %URL_COUNT%
echo.

if not "%PENDING_COUNT%"=="0" echo Pending: %PENDING_COUNT% ^(see pending_urls.txt^)
if not "%SKIPPED_COUNT%"=="0" echo Skipped ^(pending deletion^): %SKIPPED_COUNT%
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
REM Use this run's config.py snapshot for paths, background checks and logging.
REM In single-URL mode Python skips the URL list and disables background checks.
>>"%SCRIPT_LOG%" echo ----- xeHentai Task Log -----

"%PYTHON%" -u "%XEH%" ^
--run-directory "%RUN_DIR%" ^
"%THIS_URL%"

set "XEH_EXIT=%ERRORLEVEL%"
set "TASK_FAILED=0"
if "%XEH_EXIT%"=="3" set "STOP_BATCH=3"
if "%XEH_EXIT%"=="130" set "STOP_BATCH=130"
if defined STOP_BATCH (
    if not exist "%FAILED_FILE%" type nul >"%FAILED_FILE%"
    set /a PENDING_COUNT+=1
    exit /b
)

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

    REM Native records already mirror live to SCRIPT_LOG, including legacy per-URL mode.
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

if /i "%HAS_PENDING_DIR%"=="True" if exist "%BATCH_RESULT_FILE%" (
    "%PYTHON%" -c "import json,sys; sys.exit(0 if json.load(open(sys.argv[1],encoding='utf-8')).get('skipped') else 1)" "%BATCH_RESULT_FILE%"
    if not errorlevel 1 (
        set /a SKIPPED_COUNT+=1
        echo [SKIPPED] Pending deletion
        >>"%SCRIPT_LOG%" echo [SKIPPED] %THIS_URL%
        exit /b
    )
)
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
--run-directory "%RUN_DIR%"

set "XEH_EXIT=%ERRORLEVEL%"
set "FAILED_COUNT=%URL_COUNT%"
if exist "%BATCH_RESULT_FILE%" (
    "%PYTHON%" -c "import json,sys; from pathlib import Path; d=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); Path(sys.argv[2]).write_text(''.join(u+'\n' for u in d['failed_urls']),encoding='utf-8'); print(d['failed'],d.get('pending',0),d.get('skipped',0))" "%BATCH_RESULT_FILE%" "%FAILED_FILE%" >"%RUN_LOG%.counts"
    if errorlevel 1 (
        call :FATAL "Cannot read batch result; consult terminal and task log"
    ) else (
        for /f "usebackq tokens=1,2,3" %%A in ("%RUN_LOG%.counts") do (
            set "FAILED_COUNT=%%A"
            set "PENDING_COUNT=%%B"
            set "SKIPPED_COUNT=%%C"
        )
        if "%XEH_EXIT%"=="3" set "STOP_BATCH=3"
        if "%XEH_EXIT%"=="130" set "STOP_BATCH=130"
    )
    del /q "%RUN_LOG%.counts" >nul 2>&1
) else (
    call :FATAL "Downloader stopped before producing a batch result; consult terminal"
    >>"%SCRIPT_LOG%" echo [ERROR] Batch result missing. ExitCode=%XEH_EXIT%
    "%PYTHON%" -c "import sys; from pathlib import Path; p=Path(sys.argv[1]); Path(sys.argv[2]).write_text(''.join(u.strip()+'\n' for u in p.read_text(encoding='utf-8-sig').splitlines() if u.strip() and not u.lstrip().startswith('#')),encoding='utf-8')" "%URL_FILE%" "%FAILED_FILE%"
)
if not defined STOP_BATCH if not "%XEH_EXIT%"=="0" if "%FAILED_COUNT%"=="0" call :FATAL "Downloader returned a nonzero exit code"
REM Native launcher context already appended each record live; do not duplicate the batch log.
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
) else if defined STOP_BATCH (
    echo Result:
    echo   PAUSED - rerun to resume. Pending list: "%RUN_DIR%\pending_urls.txt"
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

REM Return failure to callers when any gallery failed.
set "FINAL_EXIT=0"
if "%FATAL_ERROR%"=="1" set "FINAL_EXIT=1"
if not "%FAILED_COUNT%"=="0" set "FINAL_EXIT=1"
if defined STOP_BATCH set "FINAL_EXIT=1"
if "%STOP_BATCH%"=="3" set "FINAL_EXIT=3"
REM Close the run and rotate only program history, leaving galleries untouched.
if defined RUN_DIR "%PYTHON%" -u "%XEH%" --finish-launcher "%RUN_DIR%" --run-exit-code %FINAL_EXIT%
echo ============================================================
echo Press any key to exit.
echo ============================================================
echo.

pause >nul

popd
endlocal & exit /b %FINAL_EXIT%
