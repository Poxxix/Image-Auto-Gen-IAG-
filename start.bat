@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] Virtual environment not found. Running setup.ps1...
    powershell -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
    if errorlevel 1 exit /b 1
)

set "NEED_BUILD=0"
if not exist "frontend\dist\index.html" set "NEED_BUILD=1"
if "%NEED_BUILD%"=="0" (
    powershell -NoProfile -Command "$dist = (Get-Item 'frontend\dist\index.html').LastWriteTimeUtc; $newer = Get-ChildItem -Path 'frontend\src' -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTimeUtc -gt $dist } | Select-Object -First 1; if ($newer) { exit 0 } else { exit 1 }" >nul 2>&1
    if not errorlevel 1 set "NEED_BUILD=1"
)
if "%NEED_BUILD%"=="1" (
    echo [INFO] Building latest frontend UI bundle...
    npm --prefix frontend run build
    if errorlevel 1 exit /b 1
)

.\.venv\Scripts\python.exe app.py %*
