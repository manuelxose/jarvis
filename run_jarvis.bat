@echo off
setlocal
pushd "%~dp0" || exit /b 1
rem Started from PowerShell 7, Windows PowerShell inherits its module path and cannot load its own cmdlets.
set "PSModulePath="
powershell -NoProfile -ExecutionPolicy Bypass -File ".\run_jarvis.ps1" %*
set "exit_code=%errorlevel%"
popd
exit /b %exit_code%
