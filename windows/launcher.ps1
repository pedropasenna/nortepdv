param(
    [ValidateSet("App", "ServerOnly", "Stop")]
    [string]$Mode = "App",
    [int]$Port = 8000
)

$ErrorActionPreference = "SilentlyContinue"
$RootDir = Split-Path -Parent $PSScriptRoot
$Url = "http://127.0.0.1:$Port"
$HealthUrl = "$Url/health"
$LogDir = Join-Path $RootDir "data"
$LogFile = Join-Path $LogDir "nortepdv_server.log"
$ErrLogFile = Join-Path $LogDir "nortepdv_server_err.log"

function Test-ServerHealthy {
    try {
        $resp = Invoke-WebRequest -UseBasicParsing -Uri $HealthUrl -TimeoutSec 2
        return ($resp.StatusCode -eq 200 -and $resp.Content -match "ok")
    } catch {
        return $false
    }
}

function Stop-NortePdvServer {
    $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $conns) {
        if ($c.OwningProcess -gt 0) {
            Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
        }
    }
}

function Start-NortePdvServer {
    if (Test-ServerHealthy) {
        return $true
    }
    if (-not (Test-Path $LogDir)) {
        New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
    }

    $PyW = Join-Path $RootDir ".venv\Scripts\pythonw.exe"
    $Py = Join-Path $RootDir ".venv\Scripts\python.exe"
    $Exe = $null
    if (Test-Path $PyW) {
        $Exe = $PyW
    } elseif (Test-Path $Py) {
        $Exe = $Py
    } else {
        $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
        if ($uvCmd) {
            $Exe = $uvCmd.Source
        }
    }

    if (-not $Exe) {
        return $false
    }

    if ($Exe -like "*uv.exe") {
        Start-Process -FilePath $Exe `
            -ArgumentList "run", "python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "$Port" `
            -WorkingDirectory $RootDir `
            -WindowStyle Hidden `
            -RedirectStandardOutput $LogFile `
            -RedirectStandardError $ErrLogFile | Out-Null
    } else {
        Start-Process -FilePath $Exe `
            -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "$Port" `
            -WorkingDirectory $RootDir `
            -WindowStyle Hidden `
            -RedirectStandardOutput $LogFile `
            -RedirectStandardError $ErrLogFile | Out-Null
    }

    for ($i = 0; $i -lt 45; $i++) {
        if (Test-ServerHealthy) {
            return $true
        }
        Start-Sleep -Milliseconds 400
    }
    return $false
}

function Open-NortePdvAppWindow {
    $candidates = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    )
    foreach ($browser in $candidates) {
        if ($browser -and (Test-Path $browser)) {
            Start-Process -FilePath $browser -ArgumentList "--app=$Url", "--window-size=1366,820" | Out-Null
            return
        }
    }
    Start-Process $Url | Out-Null
}

if ($Mode -eq "Stop") {
    Stop-NortePdvServer
    exit 0
}

$started = Start-NortePdvServer
if (-not $started) {
    Add-Type -AssemblyName PresentationFramework -ErrorAction SilentlyContinue
    [System.Windows.MessageBox]::Show(
        "Nao foi possivel iniciar o servidor local do NortePDV na porta $Port. Execute windows\Instalar_NortePDV_Windows.bat para verificar o ambiente Python.",
        "NortePDV",
        "OK",
        "Error"
    ) | Out-Null
    exit 1
}

if ($Mode -eq "App") {
    Open-NortePdvAppWindow
}
exit 0
