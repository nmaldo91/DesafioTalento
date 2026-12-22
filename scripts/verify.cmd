@echo off
rem Reconstruye el stack, ejecuta pruebas unitarias, prueba de humo y captura de la UI.
cd /d %~dp0..
set OUT=%~dp0verify-result.txt
echo inicio > "%OUT%"
docker compose up -d --build --wait >> "%OUT%" 2>&1
echo ==== compose: %ERRORLEVEL% >> "%OUT%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0test.ps1" > nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0smoke.ps1" > nul 2>&1
docker run --rm -v "%cd%\docs:/out" zenika/alpine-chrome:latest --no-sandbox --hide-scrollbars --window-size=1440,2400 --virtual-time-budget=15000 --screenshot=/out/ui.png http://host.docker.internal:8080/ > nul 2>&1
echo ==== fin >> "%OUT%"
