@echo off
rem One Live refresh by hand: reads every enabled bank, checks the data, publishes a clean run or holds it for review.
cd /d %~dp0
call scripts\find_python.bat
"%PY%" -m src.main refresh
pause
