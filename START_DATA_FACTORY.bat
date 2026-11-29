@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
call scripts\SELECT_PYTHON.bat
if not defined CHESSAI_PYTHON goto fail
rem Prefer the separate candidate, never rebuild a frozen engine.
rem Keep v0.9.7 teacher preference unchanged across neural search updates.
set "STAMP=097"
set "ENGINE=build-search-%STAMP%\Release\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build-search-%STAMP%\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build-search-096\Release\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build-search-096\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build\Release\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build\chessai.exe"
if not exist "%ENGINE%" goto fail
echo Neural Data Factory. Teacher: %ENGINE%
echo Stop all training first. Resume requires the same teacher SHA-256.
"%CHESSAI_PYTHON%" -m neural.data_factory wizard --engine "%ENGINE%"
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
:fail
echo C++ core or configured Python is missing. No files changed.
pause
exit /b 1
