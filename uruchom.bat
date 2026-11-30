@echo off
cd /d "%~dp0.."
start "" cmd /c "timeout /t 2 >nul & start http://localhost:8780"
".venv\Scripts\python.exe" poczta\serwer.py --port 8780
pause
