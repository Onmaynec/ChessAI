@echo off
setlocal
cd /d "%~dp0\.."
where cmake >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Install CMake and Visual Studio C++ Build Tools.
  pause
  exit /b 1
)
echo Building v0.9.6 separately; existing build directory is untouched.
cmake -S . -B build-search-096 -DCMAKE_BUILD_TYPE=Release
if errorlevel 1 (pause & exit /b 1)
cmake --build build-search-096 --config Release --parallel
if errorlevel 1 (pause & exit /b 1)
ctest --test-dir build-search-096 -C Release --output-on-failure
if errorlevel 1 (pause & exit /b 1)
echo Candidate executable: build-search-096\Release\chessai.exe
echo Do not overwrite a frozen training executable.
pause
