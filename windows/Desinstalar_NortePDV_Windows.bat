@echo off
chcp 65001 >nul
echo ====================================================
echo   NortePDV - Remover Inicio Automatico e Atalhos
echo ====================================================
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall_windows.ps1"
echo.
pause
