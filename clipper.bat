@echo off
REM Avvio rapido: clipper.bat run | dashboard | publish | login | schedule | cleanup
cd /d "%~dp0"
".venv\Scripts\python.exe" -m clipper %*
