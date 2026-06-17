@echo off
set "CLIENT_FILE=%USERPROFILE%\Desktop\client.py"
if not exist "%CLIENT_FILE%" set "CLIENT_FILE=%USERPROFILE%\OneDrive\Desktop\client.py"

if not exist "%CLIENT_FILE%" exit /b 1

where pythonw >nul 2>&1
if not errorlevel 1 (
    start "" pythonw "%CLIENT_FILE%"
    exit /b 0
)

where pyw >nul 2>&1
if not errorlevel 1 (
    start "" pyw -3 "%CLIENT_FILE%"
    exit /b 0
)

where py >nul 2>&1
if not errorlevel 1 (
    start "" /min py -3 "%CLIENT_FILE%"
    exit /b 0
)

start "" /min python "%CLIENT_FILE%"
