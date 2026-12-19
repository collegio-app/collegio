@echo off
rem Installeert Collegio vanuit deze uitgepakte map. Makkelijker: gebruik Collegio-Setup.exe.
cd /d "%~dp0"
start "" powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0install.ps1"
