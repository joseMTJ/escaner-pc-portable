@echo off
setlocal
cd /d "%~dp0"
set PATH=%~dp0python-embedded;%PATH%
set PYTHONNOUSERSITE=1

echo ==========================================
echo    Iniciando Servidor Escaner PC...
echo ==========================================
echo Para detener el servidor, cierra esta ventana o presiona Ctrl+C.
echo.

python-embedded\python.exe -m app.server --port 8080

echo.
echo El servidor se ha detenido.
pause
