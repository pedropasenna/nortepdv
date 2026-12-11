$ErrorActionPreference = "SilentlyContinue"
$DesktopLink = Join-Path ([Environment]::GetFolderPath("Desktop")) "NortePDV.lnk"
$StartMenuDir = Join-Path ([Environment]::GetFolderPath("Programs")) "NortePDV"
$StartupLink = Join-Path ([Environment]::GetFolderPath("Startup")) "NortePDV.lnk"

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "launcher.ps1") -Mode Stop

if (Test-Path $DesktopLink) { Remove-Item $DesktopLink -Force }
if (Test-Path $StartupLink) { Remove-Item $StartupLink -Force }
if (Test-Path $StartMenuDir) { Remove-Item $StartMenuDir -Recurse -Force }

Write-Host "Atalhos e inicio automatico do NortePDV removidos (seus dados em data\pdv.db foram preservados)." -ForegroundColor Green
