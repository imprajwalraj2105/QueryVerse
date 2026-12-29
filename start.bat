@echo off
rem Double-click to start QueryVerse. The first run sets everything up.
setlocal
cd /d "%~dp0"
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=python"
if exist .venv\Scripts\python.exe goto packages
if not defined PY (
  echo QueryVerse needs Python 3.10 or newer. Install it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH", then run this again.
  goto fail
)
echo Setting up QueryVerse...
%PY% -m venv .venv || goto fail
:packages
fc /b requirements.txt .venv\installed.txt >nul 2>&1
if not errorlevel 1 goto run
echo Installing packages. This takes a minute or two the first time...
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || goto fail
copy /y requirements.txt .venv\installed.txt >nul
:run
.venv\Scripts\python.exe -m app
if errorlevel 1 goto fail
exit /b 0
:fail
echo.
echo QueryVerse didn't start. The reason is above.
if not defined QUERYVERSE_NO_BROWSER pause
exit /b 1
