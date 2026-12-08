@echo off
chcp 65001 >nul
title dev-hub Remote MCP Bridge
cd /d "%~dp0.."

REM Double-click (no args) -> menu
REM CLI: bridge.bat start|stop|status|logs|help
if "%~1"=="" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bridge.ps1" menu
  echo.
  pause
  exit /b 0
)

if /I "%~1"=="-h" goto :help
if /I "%~1"=="-help" goto :help
if /I "%~1"=="--help" goto :help
if /I "%~1"=="/?" goto :help
if /I "%~1"=="help" goto :help

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bridge.ps1" %*
set EXITCODE=%ERRORLEVEL%

if /I "%~1"=="status" goto :pause
if /I "%~1"=="logs" goto :pause
exit /b %EXITCODE%

:help
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bridge.ps1" help
exit /b 0

:pause
echo.
pause
exit /b %EXITCODE%
