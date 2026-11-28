@echo off
setlocal DisableDelayedExpansion
set "fable_mode=desktop"
if /i "%~1"=="web" set "fable_mode=web"
if /i "%~1"=="build" set "fable_mode=build"
if /i "%~1"=="check" set "fable_mode=check"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0desktop\start-dev.ps1" -Mode "%fable_mode%"
set "fable_result=%errorlevel%"
if not "%fable_result%"=="0" pause
exit /b %fable_result%
