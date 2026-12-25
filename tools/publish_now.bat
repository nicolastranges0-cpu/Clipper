@echo off
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m clipper publish > data\publish_now.log 2>&1
