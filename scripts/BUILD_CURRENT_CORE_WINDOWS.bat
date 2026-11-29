@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0\.."
set /p CORE_VERSION=<VERSION
set "STAMP=%CORE_VERSION:.=%"
set "DEST=build-search-%STAMP%"
if exist "%DEST%\Release\chessai.exe" goto existing
if exist "%DEST%\chessai.exe" goto existing
where cmake >nul 2>nul
if errorlevel 1 goto fail
echo Building %CORE_VERSION% into %DEST%. Existing builds are untouched.
cmake -S . -B "%DEST%" -DCMAKE_BUILD_TYPE=Release
if errorlevel 1 goto fail
cmake --build "%DEST%" --config Release --parallel
if errorlevel 1 goto fail
ctest --test-dir "%DEST%" -C Release --output-on-failure
if errorlevel 1 goto fail
echo Ready: %DEST%\Release\chessai.exe
pause
exit /b 0
:existing
echo Existing candidate binary is protected. No rebuild performed.
echo Use this binary, or choose a new CMake directory after checking frozen manifests.
pause
exit /b 0
:fail
echo Build or test failed. Check CMake and C++ Build Tools.
pause
exit /b 1
