@echo off
cd /d "%~dp0"
set PYTHONPATH=%~dp0
start "" "%~dp0.venv\Scripts\pythonw.exe" main.py
