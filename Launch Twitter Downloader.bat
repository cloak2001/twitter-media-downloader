@echo off
cd /d "%~dp0"
where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw app.py --auto-exit
    exit /b 0
)
python app.py
if errorlevel 1 (
    echo.
    echo Failed to start Twitter / X Media Downloader. Make sure Python 3.10+ is installed.
    pause
)
