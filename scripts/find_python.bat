@echo off
rem Sets PY to the Python that runs this app: FD_PYTHON if set, else the project .venv, else the conda env sber_analytics, else python on PATH.
set "PY=python"
if exist "%USERPROFILE%\miniconda3\envs\sber_analytics\python.exe" set "PY=%USERPROFILE%\miniconda3\envs\sber_analytics\python.exe"
if exist "%USERPROFILE%\anaconda3\envs\sber_analytics\python.exe" set "PY=%USERPROFILE%\anaconda3\envs\sber_analytics\python.exe"
if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if defined FD_PYTHON set "PY=%FD_PYTHON%"
