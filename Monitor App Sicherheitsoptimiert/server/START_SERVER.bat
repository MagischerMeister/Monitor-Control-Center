@echo off
cd /d "%~dp0"
echo ========================================
echo Pentagon Monitore - Server
echo ========================================
echo.
echo Installiere Abhaengigkeiten...
pip install -r requirements.txt
echo.
echo Starte Server...
echo.
python server.py
pause
