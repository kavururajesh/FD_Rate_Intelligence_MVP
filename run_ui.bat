@echo off
rem Starts the web app at http://localhost:8000 (opens the browser).
cd /d %~dp0
call scripts\find_python.bat
"%PY%" -m src.main web
if errorlevel 1 pause
