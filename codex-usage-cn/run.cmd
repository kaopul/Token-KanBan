@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ENTRY=%~dp0scripts\usage.py"
set "MODE=--account --open"
if /i "%~1"=="--install" (
  set "ENTRY=%~dp0..\tools\install.py"
  set "MODE="
)
if not exist "%ENTRY%" (
  echo Missing files. Extract the entire ZIP and try again.
  exit /b 1
)
pushd "%SystemRoot%\System32" || exit /b 1
set "BUNDLED=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%BUNDLED%" (
  "%BUNDLED%" -I -B -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
  if not errorlevel 1 goto bundled
)
py -3 -I -B -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
if not errorlevel 1 goto launcher
python -I -B -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>&1
if not errorlevel 1 goto python
echo Python 3.10 or newer is needed. See https://www.python.org/downloads/windows/
popd
if defined MODE pause
exit /b 1
:bundled
"%BUNDLED%" -I -B "%ENTRY%" %MODE%
goto finish
:launcher
py -3 -I -B "%ENTRY%" %MODE%
goto finish
:python
python -I -B "%ENTRY%" %MODE%
:finish
set "RESULT=%errorlevel%"
popd
if defined MODE if not "%RESULT%"=="0" pause
exit /b %RESULT%
