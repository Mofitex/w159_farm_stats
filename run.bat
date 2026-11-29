@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Python environment not found, running setup...
  call setup.bat
  if not exist ".venv\Scripts\python.exe" exit /b 1
)

echo.
echo   World 159 Loot Tracker
echo   http://127.0.0.1:8000
echo   Press Ctrl+C to stop.
echo.

start "" http://127.0.0.1:8000
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
