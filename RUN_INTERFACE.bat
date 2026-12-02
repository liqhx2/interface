@echo off
cd /d "%~dp0"
if exist "dist\Interface\Interface.exe" (
  start "" "dist\Interface\Interface.exe"
  exit /b 0
)
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
start "" ".venv\Scripts\pythonw.exe" interface_app.py
