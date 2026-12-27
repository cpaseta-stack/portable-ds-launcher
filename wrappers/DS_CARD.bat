@echo off
REM Portable kit root = directory containing this .bat. Avoids .pyc/__pycache__.
setlocal
set "SCRIPT_DIR=%~dp0."
set "PYTHONDONTWRITEBYTECODE=1"
where portable-ds-launcher >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    portable-ds-launcher --root "%SCRIPT_DIR%" %*
    exit /b %ERRORLEVEL%
)
where py >nul 2>nul || goto usepython
py -3 -c "import portable_ds_launcher" >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    py -3 -m portable_ds_launcher --root "%SCRIPT_DIR%" %*
    exit /b %ERRORLEVEL%
)
cd /d "%SCRIPT_DIR%"
py -3 launcher.py %*
exit /b %ERRORLEVEL%
:usepython
python -c "import portable_ds_launcher" >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    python -m portable_ds_launcher --root "%SCRIPT_DIR%" %*
    exit /b %ERRORLEVEL%
)
cd /d "%SCRIPT_DIR%"
python launcher.py %*
exit /b %ERRORLEVEL%
