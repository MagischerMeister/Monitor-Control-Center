#!/bin/bash

echo "========================================"
echo "Monitor Management System - Server"
echo "========================================"
echo ""
echo "Installiere Abhängigkeiten..."
pip3 install -r requirements.txt
echo ""
echo "Starte Server..."
echo ""
python3 server.py
