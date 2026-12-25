@echo off
REM Apre Claude Code (incluso nell'app desktop di Claude) per fare /login una volta sola
setlocal
set "CL="
REM App Claude installata dal Microsoft Store: i file stanno in LocalCache
for /d %%p in ("%LOCALAPPDATA%\Packages\AnthropicPBC.Claude_*") do (
  for /f "delims=" %%i in ('dir /b /s /o-d "%%p\LocalCache\Roaming\Claude\claude-code\claude.exe" 2^>nul') do if not defined CL set "CL=%%i"
  if not defined CL if exist "%%p\LocalCache\Roaming\npm\claude.cmd" set "CL=%%p\LocalCache\Roaming\npm\claude.cmd"
)
REM App Claude installata normalmente
if not defined CL for /f "delims=" %%i in ('dir /b /s /o-d "%APPDATA%\Claude\claude-code\claude.exe" 2^>nul') do if not defined CL set "CL=%%i"
if not defined CL (
  where claude >nul 2>nul && set "CL=claude"
)
if not defined CL (
  echo Claude Code non trovato.
  pause
  exit /b 1
)
echo Avvio: %CL%
echo Scrivi /login e scegli l'abbonamento Claude. Poi /exit.
echo.
call "%CL%"
pause
