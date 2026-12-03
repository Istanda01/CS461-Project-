@echo off
cd /d "%~dp0"
py -3.11 -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" check_project.py
if errorlevel 1 goto failed
echo Setup complete. Open run_demo.cmd.
pause
exit /b 0
:failed
echo Setup failed. Check Python 3.11 and internet access.
pause
exit /b 1
