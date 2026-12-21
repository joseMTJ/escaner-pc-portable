@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\activate.bat" (
  echo No se encontro el entorno virtual .venv
  echo Crea primero el entorno e instala las dependencias:
  echo   python -m venv .venv
  echo   .venv\Scripts\activate.bat
  echo   pip install -r requirements.txt
  pause
  exit /b 1
)

call ".venv\Scripts\activate.bat"
python -m app.server --port 8080
if errorlevel 1 pause
