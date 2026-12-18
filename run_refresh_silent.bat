@echo off
rem Scheduled Live refresh (Windows Task Scheduler). A clean run is published automatically;
rem a run with flags (big rate move, stale bank) waits for review: python -m src.main approve RUN_ID
cd /d %~dp0
if not exist logs mkdir logs
call scripts\find_python.bat
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HHmm"') do set "STAMP=%%i"
"%PY%" -m src.main refresh > "logs\refresh_%STAMP%.txt" 2>&1
set "RC=%errorlevel%"
copy /y "logs\refresh_%STAMP%.txt" "logs\last_refresh.txt" > nul
exit /b %RC%
