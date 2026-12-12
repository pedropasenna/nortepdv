param(
    [switch]$ServerOnlyOnBoot,
    [switch]$SkipOpenApp
)

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$IconPath = Join-Path $RootDir "static\nortepdv.ico"
$VbsApp = Join-Path $PSScriptRoot "Iniciar_NortePDV.vbs"
$VbsSrv = Join-Path $PSScriptRoot "Iniciar_NortePDV_Servidor.vbs"
$VbsStop = Join-Path $PSScriptRoot "Parar_NortePDV.vbs"

Write-Host "=== Instalador do NortePDV para Windows ===" -ForegroundColor Cyan
Write-Host "Pasta do sistema: $RootDir"

# 1. Garante ambiente Python (.venv) e dependencias (testa imports reais sem abortar no PS 5.1)
$VenvReady = $false
if (Test-Path $VenvPython) {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $VenvPython -c "import fastapi, uvicorn, sqlalchemy, cryptography, defusedxml" 2>$null | Out-Null
    $checkExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($checkExit -eq 0) { $VenvReady = $true }
}

if (-not $VenvReady) {
    Write-Host "[1/4] Preparando ambiente Python local (.venv) e dependencias..." -ForegroundColor Yellow
    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($uvCmd) {
        if (-not (Test-Path $VenvPython)) {
            & $uvCmd.Source venv (Join-Path $RootDir ".venv")
            if ($LASTEXITCODE -ne 0) { throw "Falha ao criar .venv com uv (exit $LASTEXITCODE)." }
        }
        & $uvCmd.Source pip install --python $VenvPython -r (Join-Path $RootDir "requirements.txt")
        if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar dependencias com uv pip (exit $LASTEXITCODE)." }
    } else {
        $pyCmd = Get-Command python -ErrorAction SilentlyContinue
        if (-not $pyCmd) {
            throw "Python 3.11+ ou uv nao encontrado no PATH. Instale o Python em python.org e execute novamente."
        }
        if (-not (Test-Path $VenvPython)) {
            & $pyCmd.Source -m venv (Join-Path $RootDir ".venv")
            if ($LASTEXITCODE -ne 0) { throw "Falha ao criar .venv com python (exit $LASTEXITCODE)." }
        }
        & $VenvPython -m pip install --upgrade pip
        & $VenvPython -m pip install -r (Join-Path $RootDir "requirements.txt")
        if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar dependencias com pip (exit $LASTEXITCODE)." }
    }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $VenvPython -c "import fastapi, uvicorn, sqlalchemy, cryptography, defusedxml"
    $verifyExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($verifyExit -ne 0) { throw "Ambiente .venv incompleto apos instalacao." }
} else {
    Write-Host "[1/4] Ambiente Python (.venv) verificado e pronto." -ForegroundColor Green
}

# 2. Garante icone .ico
if (-not (Test-Path $IconPath)) {
    Write-Host "[2/4] Gerando icone do NortePDV..." -ForegroundColor Yellow
    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($uvCmd) {
        & $uvCmd.Source run --with pillow python (Join-Path $PSScriptRoot "generate_icon.py")
    }
} else {
    Write-Host "[2/4] Icone oficial encontrado: $IconPath" -ForegroundColor Green
}

# 3. Cria atalhos (Area de Trabalho, Menu Iniciar e Inicializacao Automatica do Windows)
Write-Host "[3/4] Criando atalhos e configurando inicio automatico com o Windows..." -ForegroundColor Yellow
$Wsh = New-Object -ComObject WScript.Shell
$DesktopDir = [Environment]::GetFolderPath("Desktop")
$StartMenuDir = Join-Path ([Environment]::GetFolderPath("Programs")) "NortePDV"
$StartupDir = [Environment]::GetFolderPath("Startup")

if (-not (Test-Path $StartMenuDir)) {
    New-Item -ItemType Directory -Path $StartMenuDir -Force | Out-Null
}

function New-NorteShortcut {
    param([string]$LinkPath, [string]$TargetVbs, [string]$Description)
    $sc = $Wsh.CreateShortcut($LinkPath)
    $sc.TargetPath = "$env:SystemRoot\System32\wscript.exe"
    $sc.Arguments = "`"$TargetVbs`""
    $sc.WorkingDirectory = $RootDir
    $sc.Description = $Description
    if (Test-Path $IconPath) {
        $sc.IconLocation = "$IconPath,0"
    }
    $sc.Save()
}

# Area de Trabalho
New-NorteShortcut -LinkPath (Join-Path $DesktopDir "NortePDV.lnk") -TargetVbs $VbsApp -Description "Abrir o sistema NortePDV"

# Menu Iniciar
New-NorteShortcut -LinkPath (Join-Path $StartMenuDir "NortePDV.lnk") -TargetVbs $VbsApp -Description "Abrir o sistema NortePDV"
New-NorteShortcut -LinkPath (Join-Path $StartMenuDir "Iniciar Servidor NortePDV.lnk") -TargetVbs $VbsSrv -Description "Iniciar apenas o servidor local do NortePDV em segundo plano"
New-NorteShortcut -LinkPath (Join-Path $StartMenuDir "Parar Servidor NortePDV.lnk") -TargetVbs $VbsStop -Description "Parar o servidor local do NortePDV"

# Inicio automatico com o Windows (pasta Startup do usuario — sem exigir UAC/Admin)
$BootVbs = if ($ServerOnlyOnBoot) { $VbsSrv } else { $VbsApp }
$BootDesc = if ($ServerOnlyOnBoot) {
    "Inicia o servidor local do NortePDV automaticamente com o Windows"
} else {
    "Inicia o servidor local e abre o NortePDV automaticamente com o Windows"
}
New-NorteShortcut -LinkPath (Join-Path $StartupDir "NortePDV.lnk") -TargetVbs $BootVbs -Description $BootDesc

Write-Host "  - Atalho Area de Trabalho: $(Join-Path $DesktopDir 'NortePDV.lnk')"
Write-Host "  - Atalho Menu Iniciar:     $(Join-Path $StartMenuDir 'NortePDV.lnk')"
Write-Host "  - Inicio automatico:       $(Join-Path $StartupDir 'NortePDV.lnk')"

# 4. Inicia servidor em segundo plano (e opcionalmente abre o app)
Write-Host "[4/4] Iniciando servidor local do NortePDV..." -ForegroundColor Yellow
$LaunchMode = if ($SkipOpenApp) { "ServerOnly" } else { "App" }
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "launcher.ps1") -Mode $LaunchMode
if ($LASTEXITCODE -ne 0) {
    throw "Falha ao iniciar o servidor local do NortePDV (launcher.ps1 exit $LASTEXITCODE)."
}

Write-Host ""
Write-Host "INSTALL_WINDOWS_OK" -ForegroundColor Green
Write-Host "NortePDV instalado! Ele iniciara automaticamente toda vez que o Windows ligar." -ForegroundColor Green
