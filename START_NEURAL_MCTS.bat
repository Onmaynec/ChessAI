@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
call scripts\SELECT_PYTHON.bat
if not defined CHESSAI_PYTHON goto fail
set /p PROJECT_VERSION=<VERSION
set "STAMP=%PROJECT_VERSION:.=%"
set "ENGINE=build-search-%STAMP%\Release\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build-search-%STAMP%\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build\Release\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build\chessai.exe"
if not exist "%ENGINE%" goto fail
echo Experimental Neural MCTS. Core: %ENGINE%
echo Read-only checkpoint. Stop training first.
"%CHESSAI_PYTHON%" -m neural.mcts wizard --engine "%ENGINE%"
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
:fail
echo Configured Python or core not found. No training files changed.
pause
exit /b 1
