@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
set /p CHESSAI_VERSION=<VERSION
:menu
echo.
echo ChessAI v%CHESSAI_VERSION%
echo 1. Chess AI Lab
echo 2. Vision Bot
echo 3. Bot Lab
echo 4. Multi-Engine Lab
echo 5. Tactical Trainer / Neural Scaling
echo 6. Intelligence Benchmark
echo 7. External Intelligence
echo 8. Diagnostics
echo 9. Checkpoint integrity audit
echo A. Evaluation 2.0 / Benchmark V5
echo B. Neural Data Factory
echo C. Neural MCTS ^(Experimental^)
echo 0. Exit
choice /c 1234567890ABC /n /m "Select: "
if errorlevel 13 (call START_NEURAL_MCTS.bat & goto menu)
if errorlevel 12 (call START_DATA_FACTORY.bat & goto menu)
if errorlevel 11 (call START_EVALUATION_2.bat & goto menu)
if errorlevel 10 exit /b 0
if errorlevel 9 goto audit
if errorlevel 8 goto doctor
if errorlevel 7 (call START_EXTERNAL_INTELLIGENCE.bat & goto menu)
if errorlevel 6 (call START_INTELLIGENCE_BENCHMARK.bat & goto menu)
if errorlevel 5 (call START_TACTICAL_TRAINER.bat & goto menu)
if errorlevel 4 (call START_MULTI_ENGINE_LAB.bat & goto menu)
if errorlevel 3 (call START_CHESSCOM_BOT_LAB.bat & goto menu)
if errorlevel 2 (call START_CHESS_VISION_BOT.bat & goto menu)
if errorlevel 1 (call START_CHESS_AI.bat & goto menu)
goto menu
:doctor
call scripts\SELECT_PYTHON.bat
if not defined CHESSAI_PYTHON goto no_python
"%CHESSAI_PYTHON%" -m tools.doctor
pause
goto menu
:audit
call scripts\SELECT_PYTHON.bat
if not defined CHESSAI_PYTHON goto no_python
"%CHESSAI_PYTHON%" -m tools.integrity audit
pause
goto menu
:no_python
echo Run Chess AI Lab once to configure Python, or set config\python_path.txt.
pause
goto menu
