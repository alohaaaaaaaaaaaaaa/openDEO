@echo off
setlocal
set "ROOT=%~dp0openDEOData"
set "PYTHONHOME="
set "PYTHONPATH=%ROOT%\packages"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONSAFEPATH=1"
set "PATH=%ROOT%\tools;%PATH%"
set "DATA=%LOCALAPPDATA%\openDEO"
if not exist "%DATA%\projects\" if not exist "%DATA%\.env" if exist "%ROOT%\previous-library.txt" (
    for /f "delims=" %%D in ('findstr /r /x "[A-Za-z0-9][A-Za-z0-9]*" "%ROOT%\previous-library.txt"') do (
        if exist "%LOCALAPPDATA%\%%D\projects\" set "DATA=%LOCALAPPDATA%\%%D"
        if exist "%LOCALAPPDATA%\%%D\.env" set "DATA=%LOCALAPPDATA%\%%D"
    )
)
if not exist "%DATA%" mkdir "%DATA%" || exit /b 1
cd /d "%DATA%" || exit /b 1
"%ROOT%\runtime\python.exe" -u -m va.cli studio --port 0 --root projects
if errorlevel 1 pause
