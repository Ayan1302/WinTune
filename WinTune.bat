@echo off
rem WinTune one-click launcher -- double-click this file.
rem Runs the read-only checks, then opens your results dashboard
rem in your browser with your data already loaded. Nothing is
rem changed on your PC, nothing is uploaded.
title WinTune
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0WinTune.ps1" %*
if errorlevel 1 (
  echo.
  echo WinTune hit a problem. Read the message above -- it says
  echo what to do next. You can also ask for help at
  echo https://github.com/Ayan1302/WinTune/issues
  pause
)
