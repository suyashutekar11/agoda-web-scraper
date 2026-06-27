@echo off
setlocal enabledelayedexpansion

echo ============================================================
echo  Agoda Scraper - EXE Build Script
echo ============================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo ERROR: Python was not found on PATH. Install Python 3.10+ first.
    pause
    exit /b 1
)

echo [1/5] Creating virtual environment...
python -m venv build_venv
call build_venv\Scripts\activate.bat

echo [2/5] Installing Python dependencies...
pip install --upgrade pip
pip install -r requirements.txt

echo [3/5] Installing Playwright Chromium browser...
python -m playwright install chromium

echo [4/5] Locating Playwright browser cache to bundle...
for /f "delims=" %%i in ('python -c "import playwright; from pathlib import Path; print(Path(playwright.__file__).parent)"') do set PLAYWRIGHT_PKG=%%i

python -c "import os; print(os.path.expanduser(r'%%LOCALAPPDATA%%\ms-playwright'))" > nul 2>nul
set PW_BROWSERS=%LOCALAPPDATA%\ms-playwright

if not exist "%PW_BROWSERS%" (
    echo ERROR: Could not find Playwright browser cache at %PW_BROWSERS%
    echo Run "python -m playwright install chromium" manually and re-run this script.
    pause
    exit /b 1
)

echo Found Playwright browsers at: %PW_BROWSERS%

echo [5/5] Running PyInstaller...
pyinstaller --noconfirm --onedir --windowed --name AgodaScraper ^
    --add-data "%PW_BROWSERS%;ms-playwright" ^
    --collect-all playwright ^
    --collect-all pandas ^
    --collect-all rapidfuzz ^
    main.py

echo.
echo ============================================================
echo  Build complete.
echo  Your app is in: dist\AgodaScraper\AgodaScraper.exe
echo  Copy the ENTIRE "dist\AgodaScraper" folder to the target
echo  machine - do not copy just the .exe file alone.
echo ============================================================
pause
