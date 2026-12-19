@echo off
setlocal
cd /d "%~dp0"

if not exist "logs" mkdir "logs"

echo [%date% %time%] Starting cpg-market-pulse-agent >> "logs\pulse.log"

".venv\Scripts\python.exe" "src\fetch_feeds.py" >> "logs\pulse.log" 2>&1
if errorlevel 1 (
    echo [%date% %time%] ERROR: fetch_feeds.py failed >> "logs\pulse.log"
    exit /b 1
)

".venv\Scripts\python.exe" "src\build_digest.py" >> "logs\pulse.log" 2>&1
if errorlevel 1 (
    echo [%date% %time%] ERROR: build_digest.py failed >> "logs\pulse.log"
    exit /b 1
)

echo [%date% %time%] Completed cpg-market-pulse-agent successfully >> "logs\pulse.log"
endlocal
