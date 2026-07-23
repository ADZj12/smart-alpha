#!/bin/bash
# ============================================================
#   SMART ALPHA — Linux/macOS Setup Script
# ============================================================

set -e

echo ""
echo "============================================================"
echo "  SMART ALPHA - Setup Wizard"
echo "============================================================"
echo ""

# Check Python
if ! command -v python3 &> /dev/null; then
    echo "[ERROR] Python 3 is not installed."
    echo "Install: brew install python3 (macOS) or apt install python3 (Linux)"
    exit 1
fi

echo "[1/5] Checking Python version..."
python3 --version
echo ""

# Create venv
echo "[2/5] Creating virtual environment..."
if [ ! -d "venv" ]; then
    python3 -m venv venv
    echo "Virtual environment created."
else
    echo "Virtual environment already exists."
fi
echo ""

# Activate
echo "[3/5] Activating virtual environment..."
source venv/bin/activate
echo ""

# Install
echo "[4/5] Installing dependencies..."
pip install --upgrade pip
pip install -r requirements.txt
echo ""

# Setup .env
echo "[5/5] Setting up configuration..."
if [ ! -f "config/.env" ]; then
    cp config/.env.example config/.env
    echo ""
    echo "[IMPORTANT] config/.env created."
    echo "You MUST edit it to add your API keys before running."
    echo ""
else
    echo "config/.env already exists. Skipping."
fi
echo ""

# Init DB
echo "Initializing database..."
python core/database/db.py
echo ""

echo "============================================================"
echo "  SETUP COMPLETE!"
echo "============================================================"
echo ""
echo "Next steps:"
echo "  1. Edit config/.env with your API keys"
echo "  2. Run: python main.py"
echo ""
echo "To activate venv in the future:"
echo "  source venv/bin/activate"
echo ""
