@echo off
REM PANDA-QC launcher (Windows). Double-click to start.
REM First run installs packages into .venv (needs internet once). Output is logged to setup_log.txt.
cd /d "%~dp0"
title PANDA-QC

set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY ( where python >nul 2>nul && set PY=python )
if not defined PY goto nopython

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python environment...
    %PY% -m venv .venv > setup_log.txt 2>&1 || goto failed
)

".venv\Scripts\python.exe" -c "import streamlit, pandas, plotly, pydicom, PIL, openpyxl" >nul 2>nul
if errorlevel 1 (
    echo Installing packages. The first time this takes a few minutes - please keep this window open...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >> setup_log.txt 2>&1
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt >> setup_log.txt 2>&1 || goto failed
    ".venv\Scripts\python.exe" -c "import streamlit, pandas, plotly, pydicom, PIL, openpyxl" >> setup_log.txt 2>&1 || goto failed
    echo Packages installed.
)

REM Skip Streamlit's optional first-run newsletter email prompt
if not exist "%USERPROFILE%\.streamlit\credentials.toml" (
    if not exist "%USERPROFILE%\.streamlit" mkdir "%USERPROFILE%\.streamlit"
    > "%USERPROFILE%\.streamlit\credentials.toml" echo [general]
    >> "%USERPROFILE%\.streamlit\credentials.toml" echo email = ""
)

REM Close any portal still running from before, so the browser never shows an old copy of the code
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:":8501 .*LISTENING"') do taskkill /F /PID %%p >nul 2>nul
if exist "__pycache__" rmdir /s /q "__pycache__"

echo Starting the portal. It will open in your browser; keep this window open while you use it.
".venv\Scripts\python.exe" -m streamlit run app.py --server.port 8501
echo.
echo The portal stopped. If that was unexpected, the message above explains why.
pause
goto :eof

:nopython
echo.
echo Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/  (tick "Add python.exe to PATH"), then run this file again.
pause
goto :eof

:failed
echo.
echo Setup failed. The details are in setup_log.txt in this folder.
pause
