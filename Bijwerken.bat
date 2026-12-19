@echo off
title Collegio bijwerken
cd /d "%~dp0"
echo Collegio bijwerken... (dit kan een paar minuten duren)
echo Sluit eerst Claude Desktop helemaal af (ook via het pictogram rechtsonder), anders kan het mislukken.
pause
echo.
REM Draaiende app eerst afsluiten, anders kan het bijwerken mislukken.
powershell -NoProfile -Command "try { Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/afsluiten -Headers @{Host='127.0.0.1:8765'} | Out-Null; Start-Sleep 2 } catch {}"
nvidia-smi >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -e "." --quiet
) else (
  ".venv\Scripts\python.exe" -m pip install -e ".[gpu]" --quiet
)
if errorlevel 1 (
  echo.
  echo Bijwerken mislukt. Stuur de rode tekst hierboven door.
  pause
  exit /b 1
)
".venv\Scripts\studiehulp.exe" snelkoppeling
echo.
echo Klaar. Open Collegio via het pictogram op je bureaublad.
pause
