@echo off
rem Double-click to start QueryVerse. The first run sets everything up.
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto packages

echo Setting up QueryVerse...
set "FOUND="
for %%V in (3.13 3.12 3.11 3.10 3.14 3) do if not exist .venv\ready.txt call :try py -%%V
if not exist .venv\ready.txt call :try python
if exist .venv\ready.txt goto packages
if defined FOUND (
  echo Python is installed, but its package installer doesn't work on this computer.
  echo Install a different Python version, 3.10 or newer, from https://www.python.org/downloads/ and run this again.
) else (
  echo QueryVerse needs Python 3.10 or newer. Install it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH", then run this again.
)
goto fail

:packages
fc /b requirements.txt .venv\installed.txt >nul 2>&1
if not errorlevel 1 goto run
echo Installing packages. This takes a minute or two the first time...
call :install || call :install || goto fail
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

:install
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt
exit /b %errorlevel%

rem Make .venv with this Python and keep it only if its package installer loads.
:try
%* -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 || exit /b 1
set "FOUND=1"
%* -m venv .venv >nul 2>&1
.venv\Scripts\python.exe -m pip install --help >nul 2>&1
if errorlevel 1 (
  rmdir /s /q .venv >nul 2>&1
  exit /b 1
)
echo ok> .venv\ready.txt
exit /b 0
