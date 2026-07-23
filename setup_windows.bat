@echo off
REM ============================================================
REM   SMART ALPHA — Windows Setup Script
REM   Run this once to set up the entire system
REM ============================================================

echo.
echo ============================================================
echo   SMART ALPHA - Setup Wizard
echo ============================================================
echo.

REM Check if Python is installed
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH.
    echo Please install Python 3.11+ from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

echo [1/5] Checking Python version...
python --version
echo.

REM Create virtual environment
echo [2/5] Creating virtual environment...
if not exist venv (
    python -m venv venv
    echo Virtual environment created.
) else (
    echo Virtual environment already exists.
)
echo.

REM Activate venv
echo [3/5] Activating virtual environment...
call venv\Scripts\activate.bat
echo.

REM Install dependencies
echo [4/5] Installing dependencies (this may take a few minutes)...
pip install --upgrade pip
pip install -r requirements.txt
echo.

REM Set up .env file
echo [5/5] Setting up configuration...
if not exist config\.env (
    copy config\.env.example config\.env
    echo.
    echo [IMPORTANT] config\.env created from template.
    echo You MUST edit it to add your API keys before running the system.
    echo.
    echo Required keys:
    echo   - ANTHROPIC_API_KEY (free at console.anthropic.com)
    echo   - JWT_SECRET (generate any 32-char random string)
    echo   - FLASK_SECRET_KEY (generate any 32-char random string)
    echo   - DB_ENCRYPTION_KEY (generate any 32-char random string)
    echo.
) else (
    echo config\.env already exists. Skipping.
)
echo.

REM Initialize database
echo Initializing database...
python core\database\db.py
echo.

echo ============================================================
echo   SETUP COMPLETE!
echo ============================================================
echo.
echo Next steps:
echo   1. Edit config\.env with your API keys
echo   2. Run: python main.py
echo.
echo To activate the venv in the future, run:
echo   venv\Scripts\activate
echo.
pause
