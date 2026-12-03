@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment not found. Run setup_demo.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" start_demo.py
if errorlevel 1 pause
