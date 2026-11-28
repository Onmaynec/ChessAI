@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
call scripts\SELECT_PYTHON.bat
if not defined CHESSAI_PYTHON goto fail
set "ENGINE=build\Release\chessai.exe"
if not exist "%ENGINE%" set "ENGINE=build\chessai.exe"
if not exist "%ENGINE%" goto fail
echo Stop all training and external GPU workloads first.
echo 1. Open Chess AI Lab ^(Evaluation tab; all participants and reports^)
echo 2. Validate V5 position library only
choice /c 12 /n /m "Select: "
if errorlevel 2 goto validate
call START_CHESS_AI.bat
exit /b %ERRORLEVEL%
:validate
"%CHESSAI_PYTHON%" -m benchmark.arena --engine "%ENGINE%" --validate-suite
if errorlevel 1 goto fail
pause
exit /b 0
:fail
echo Evaluation could not start. Check Python and C++ core; no training data changed.
pause
exit /b 1
