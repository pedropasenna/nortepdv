@echo off
chcp 65001 >nul
echo ====================================================
echo   NortePDV - Instalador Local e Inicio Automatico
echo ====================================================
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_windows.ps1"
echo.
pause
