@echo off
title NIFTY Order Book Ladder Dashboard
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found in "%~dp0venv".
    echo Please create it with: python -m venv venv ^&^& venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

echo ========================================================
echo   NIFTY Order Book Ladder ^& Telegram Alert Dashboard
echo ========================================================
echo.
echo   [1] Live Market Mode (30-level full_d30)
echo   [2] Live Market Mode (5-level full)
echo   [3] Demo Replay Mode (simulated 600-lot walls)
echo.
choice /C 123 /N /D 1 /T 15 /M "Select mode [1-3] (defaults to 1 in 15s): "
set "MODE_CHOICE=%ERRORLEVEL%"

echo.
if "%MODE_CHOICE%"=="3" (
    echo Starting in DEMO mode at http://127.0.0.1:5000 ...
    start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:5000"
    "venv\Scripts\python.exe" app.py --demo --mode full_d30 --host 127.0.0.1 --port 5000
) else if "%MODE_CHOICE%"=="2" (
    echo Starting in LIVE 5-level ^(full^) mode at http://127.0.0.1:5000 ...
    start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:5000"
    "venv\Scripts\python.exe" app.py --mode full --host 127.0.0.1 --port 5000
) else (
    echo Starting in LIVE 30-level ^(full_d30^) mode at http://127.0.0.1:5000 ...
    start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:5000"
    "venv\Scripts\python.exe" app.py --mode full_d30 --host 127.0.0.1 --port 5000
)

echo.
echo Server stopped.
pause
