@echo off
cd /d "%~dp0.."
set PYTHONPATH=.
".venv\Scripts\python.exe" tools\week_batch.py > data\week_batch.log 2>&1
".venv\Scripts\python.exe" -m clipper publish >> data\week_batch.log 2>&1
