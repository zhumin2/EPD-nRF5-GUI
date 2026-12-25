@echo off
title EPD-nRF5 E-Paper Manager
cd /d "%~dp0"

set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not exist "%PY%" set "PY=python"

echo Starting E-Paper Manager...
"%PY%" epd_gui.py
if errorlevel 1 (
    echo.
    echo Start failed. Please install dependencies:
    echo   "%PY%" -m pip install -r requirements.txt
    pause
)
