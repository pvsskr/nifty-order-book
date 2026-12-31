@echo off
title NIFTY Order Book Ladder - First-Time Setup
cd /d "%~dp0"

echo ========================================================
echo   NIFTY 3-Ladder DOM - First-Time Setup
echo ========================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python is not installed or not added to PATH.
    echo Install Python 3.10+ from https://www.python.org/downloads/
    echo IMPORTANT: Check "Add python.exe to PATH" during installation.
    pause
    exit /b 1
)

python --version
echo.

if not exist "venv\Scripts\python.exe" (
    echo [1/3] Creating Python virtual environment...
    python -m venv venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/3] Virtual environment already exists.
)

echo.
echo [2/3] Installing required packages...
"venv\Scripts\python.exe" -m pip install --upgrade pip
"venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install packages. Check your internet connection.
    pause
    exit /b 1
)

echo.
if not exist ".env" (
    copy /Y ".env.example" ".env" >nul
    echo [3/3] Created .env from .env.example.
    echo       Open ".env" in Notepad and paste your Upstox and Telegram keys.
) else (
    echo [3/3] .env already exists ^(kept unchanged^).
)

echo.
echo ========================================================
echo   Setup Complete!
echo   1. Edit ".env" with your Upstox ^& Telegram credentials.
echo   2. Double-click "start.bat" to launch the dashboard.
echo      ^(Or "start_demo.bat" to test without market open.^)
echo ========================================================
pause
