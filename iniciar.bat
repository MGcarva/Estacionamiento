@echo off
cd /d "%~dp0"
echo Iniciando sistema de estacionamiento...
echo.
call venv\Scripts\activate.bat
python app.py
pause
