@echo off
title Collegio beheer (alleen voor de maker)
cd /d "%~dp0"
:menu
echo.
echo  Collegio beheer
echo  1. Sleutelpaar maken (eenmalig)
echo  2. Ontwikkelaar goedkeuren (maakt een sleutel)
echo  3. Winkelindex ondertekenen
echo  4. Plugin controleren
echo  5. Stoppen
set /p keuze=Keuze: 
if "%keuze%"=="1" goto sleutel
if "%keuze%"=="2" goto goedkeuren
if "%keuze%"=="3" goto index
if "%keuze%"=="4" goto controleer
goto :eof
:sleutel
".venv\Scripts\studiehulp.exe" beheer sleutelpaar
goto menu
:goedkeuren
set /p gh=GitHub-naam: 
set /p nm=Volledige naam: 
".venv\Scripts\studiehulp.exe" beheer goedkeuren --github "%gh%" --naam "%nm%"
echo Stuur bovenstaande sleutel naar de ontwikkelaar (bijv. als antwoord op de aanvraag).
goto menu
:index
set /p bs=Pad naar index.json: 
".venv\Scripts\studiehulp.exe" beheer index --bestand "%bs%"
goto menu
:controleer
set /p bs=Map van de plugin: 
".venv\Scripts\studiehulp.exe" beheer controleer --bestand "%bs%"
goto menu
