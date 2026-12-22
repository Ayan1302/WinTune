@echo off
rem WinTune one-click launcher -- double-click this file.
rem Runs the read-only checks, then opens your results dashboard
rem in your browser with your data already loaded. Nothing is
rem changed on your PC, nothing is uploaded.
setlocal EnableExtensions DisableDelayedExpansion
title WinTune
rem Absolute PowerShell path: a bare powershell.exe would resolve
rem through PATH / the current folder, where a planted copy could
rem run instead. SystemRoot is set by Windows itself.
if not defined SystemRoot set "SystemRoot=C:\Windows"
rem Re-quote each argument individually instead of forwarding
rem them verbatim, so an argument containing spaces or & stays one
rem argument to WinTune.ps1 instead of splitting / injecting a
rem second command. (Empty-string arguments are dropped; the
rem switches WinTune.ps1 takes do not use them.)
set "WT_ARGS="
:wt_arg_loop
if "%~1"=="" goto wt_run
set "WT_ARGS=%WT_ARGS% "%~1""
shift
goto wt_arg_loop
:wt_run
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0WinTune.ps1" %WT_ARGS%
set "WT_EXIT=%ERRORLEVEL%"
if not "%WT_EXIT%"=="0" (
  echo.
  echo WinTune hit a problem. Read the message above -- it says
  echo what to do next. You can also ask for help at
  echo https://github.com/Ayan1302/WinTune/issues
  pause
)
endlocal & exit /b %WT_EXIT%
