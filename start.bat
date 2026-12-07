@echo off
setlocal
cd /d "%~dp0"
title ASCII Studio
set "ASCII_PYTHON="
for %%V in (315 314 313 312 311 310) do if not defined ASCII_PYTHON if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" set "ASCII_PYTHON=%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
if exist ".venv\Scripts\python.exe" goto dependencies
echo Preparing Python environment...
if defined ASCII_PYTHON goto local_python
py -3 -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1
if errorlevel 1 goto try_python_command
py -3 -m venv --system-site-packages .venv
goto check_environment
:try_python_command
python -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1
if errorlevel 1 goto python_missing
python -m venv --system-site-packages .venv
goto check_environment
:local_python
"%ASCII_PYTHON%" -m venv --system-site-packages .venv
:check_environment
if not exist ".venv\Scripts\python.exe" goto failed
:dependencies
".venv\Scripts\python.exe" -c "from PIL import Image; import PIL; assert (10, 4) <= tuple(int(x) for x in PIL.__version__.split('.')[:2]) < (13, 0)" >nul 2>&1
if not errorlevel 1 goto run
echo Installing Pillow. Internet is needed on the first run...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
:run
".venv\Scripts\python.exe" ascii_converter.py
if errorlevel 1 goto failed
exit /b 0
:python_missing
echo Python 3.10 or newer was not found. Install Python from python.org and try again.
pause
exit /b 1
:failed
echo.
echo Could not start ASCII Studio. The error is shown above.
pause
exit /b 1
