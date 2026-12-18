@echo off
rem Runs the full automated test suite.
cd /d %~dp0
call scripts\find_python.bat
"%PY%" -m pytest
pause
