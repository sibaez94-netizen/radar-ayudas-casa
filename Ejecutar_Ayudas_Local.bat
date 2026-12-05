@echo off
chcp 65001 > nul
title Radar de Ayudas para la Casa
echo ============================================================================
echo   RADAR DE AYUDAS PARA LA CASA (autoconsumo, baterias, aislamiento, rehabilitacion)
echo ============================================================================
cd /d "%~dp0"
python main.py
echo.
echo Abriendo el panel...
start "" "docs\index.html"
pause
