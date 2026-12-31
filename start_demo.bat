@echo off
title NIFTY Order Book Ladder (DEMO)
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found in "%~dp0venv".
    pause
    exit /b 1
)

echo Starting NIFTY Order Book Ladder in DEMO mode at http://127.0.0.1:5000 ...
start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:5000"
"venv\Scripts\python.exe" app.py --demo --mode full_d30 --host 127.0.0.1 --port 5000
pause
