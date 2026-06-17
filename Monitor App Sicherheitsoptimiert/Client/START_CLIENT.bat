@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

echo ========================================
echo Pentagon Monitore - Client Setup
echo ========================================
echo.
echo Diese Datei richtet den Client einmalig ein.
echo Sie installiert Python/Libraries und schreibt die Server-IP in client.py.
echo.

echo Pruefe Python...
call :FindPython
if not defined PYTHON_EXE (
    echo Python wurde nicht gefunden.
    echo Installiere Python automatisch...
    call :InstallPython
    call :FindPython
)

if not defined PYTHON_EXE (
    echo.
    echo FEHLER: Python konnte nicht automatisch installiert werden.
    echo Bitte installiere Python 3 manuell von https://www.python.org/downloads/
    echo Wichtig: Beim Installieren "Add python.exe to PATH" aktivieren.
    echo Danach diese Datei erneut starten.
    echo.
    pause
    exit /b 1
)

echo Verwende Python: "%PYTHON_EXE%"
echo.
echo Pruefe pip...
"%PYTHON_EXE%" -m ensurepip --upgrade >nul 2>&1

echo Aktualisiere pip...
"%PYTHON_EXE%" -m pip install --upgrade pip
if errorlevel 1 (
    echo.
    echo WARNUNG: pip konnte nicht aktualisiert werden. Versuche trotzdem die Installation.
    echo.
)

echo.
echo Installiere Abhaengigkeiten...
"%PYTHON_EXE%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo FEHLER: Abhaengigkeiten konnten nicht installiert werden.
    echo Pruefe die Internetverbindung und starte diese Datei danach erneut.
    echo.
    pause
    exit /b 1
)

echo.
set /p SERVER_IP="Server-IP oder URL eingeben (z.B. 192.168.1.100 oder http://192.168.1.100:5000): "
if "%SERVER_IP%"=="" (
    echo.
    echo FEHLER: Es wurde keine Server-IP eingegeben.
    pause
    exit /b 1
)

echo.
echo Schreibe Server-IP in client.py...
"%PYTHON_EXE%" -c "import re,sys; from pathlib import Path; value=sys.argv[1].strip(); value=value if value.startswith(('http://','https://')) else 'http://'+value; host=value.split('//',1)[-1].rstrip('/'); value=value.rstrip('/'); value=value if re.search(r':\d+$', host) else value+':5000'; Path('server_url.txt').write_text(value, encoding='utf-8'); p=Path('client.py'); text=p.read_text(encoding='utf-8'); line='SERVER_URL = '+repr(value)+'  # Change this to your server IP'; text,new_count=re.subn(r'^SERVER_URL\s*=.*$', line, text, count=1, flags=re.M); assert new_count == 1, 'SERVER_URL nicht gefunden'; p.write_text(text, encoding='utf-8'); print(value)" "%SERVER_IP%"
if errorlevel 1 (
    echo.
    echo FEHLER: Server-IP konnte nicht in client.py geschrieben werden.
    pause
    exit /b 1
)

echo.
echo Setup fertig.
echo Kopiere client.py auf den Desktop und lege START_CLIENT_AUTOSTART.bat in den Autostart-Ordner.
echo.
pause
exit /b 0

:FindPython
set "PYTHON_EXE="

where py >nul 2>&1
if not errorlevel 1 (
    py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
    if not errorlevel 1 (
        for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PYTHON_EXE=%%P"
        exit /b 0
    )
)

where python >nul 2>&1
if not errorlevel 1 (
    python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
    if not errorlevel 1 (
        for /f "delims=" %%P in ('python -c "import sys; print(sys.executable)" 2^>nul') do set "PYTHON_EXE=%%P"
        exit /b 0
    )
)

for /f "delims=" %%P in ('dir /b /s "%LocalAppData%\Programs\Python\Python3*\python.exe" 2^>nul') do (
    set "PYTHON_EXE=%%P"
    exit /b 0
)

for /f "delims=" %%P in ('dir /b /s "%ProgramFiles%\Python3*\python.exe" 2^>nul') do (
    set "PYTHON_EXE=%%P"
    exit /b 0
)

for /f "delims=" %%P in ('dir /b /s "%ProgramFiles(x86)%\Python3*\python.exe" 2^>nul') do (
    set "PYTHON_EXE=%%P"
    exit /b 0
)

exit /b 0

:InstallPython
where winget >nul 2>&1
if not errorlevel 1 (
    winget install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
    if not errorlevel 1 exit /b 0
)

set "PYTHON_INSTALLER=%TEMP%\python-3.12-installer.exe"
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile $env:PYTHON_INSTALLER } catch { exit 1 }"
if errorlevel 1 exit /b 1

"%PYTHON_INSTALLER%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_pip=1
exit /b %errorlevel%
