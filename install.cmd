@echo off
setlocal EnableExtensions DisableDelayedExpansion
if not exist "%~dp0tools\install.py" goto missing
if not exist "%~dp0codex-usage-cn\run.cmd" goto missing
call "%~dp0codex-usage-cn\run.cmd" --install
set "RESULT=%errorlevel%"
echo.
pause
exit /b %RESULT%
:missing
echo Extract the entire ZIP into a folder before running install.cmd.
pause
exit /b 1
