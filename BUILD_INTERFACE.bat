@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
  echo Python is required on PATH.
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Creating venv...
  python -m venv .venv
)

echo Installing deps...
".venv\Scripts\python.exe" -m pip install -U pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
".venv\Scripts\python.exe" -m pip install pyinstaller pytest

if not exist "assets\interface.ico" goto genicon
if not exist "assets\interface.png" goto genicon
goto iconsdone
:genicon
echo Generating Interface icon...
".venv\Scripts\python.exe" scripts\make_interface_icon.py
:iconsdone

echo Testing...
".venv\Scripts\python.exe" -m pytest tests -q
if errorlevel 1 (
  echo TESTS FAILED
  exit /b 1
)

echo Compiling...
".venv\Scripts\python.exe" -m compileall -q iface interface_app.py

echo Building Interface...
".venv\Scripts\python.exe" -m PyInstaller interface.spec --noconfirm --clean

if exist "dist\Interface\Interface.exe" if exist "dist\Interface\interface-cli.exe" (
  echo.
  echo Built: dist\Interface\Interface.exe
  echo        dist\Interface\interface-cli.exe
  exit /b 0
)
echo BUILD FAILED
exit /b 1
