@echo off
REM Launch CADViewer Enhanced on Windows.
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\activate.bat" call ".venv\Scripts\activate.bat"

python -c "import PySide6" 2>nul
if errorlevel 1 (
    echo PySide6 is not installed. Run: pip install -r requirements.txt
    exit /b 1
)

python main.py %*
endlocal
