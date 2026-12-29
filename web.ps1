<#
.SYNOPSIS
Starts the web page without Docker, and opens it in your browser. Ctrl-C stops it.

.EXAMPLE
./web.ps1

.EXAMPLE
./web.ps1 -Lan          # your phone and other computers on your network can open it too

.EXAMPLE
./web.ps1 -NoBrowser    # only the server

.EXAMPLE
./web.ps1 -Restart      # if it is already on: close that one and start again, with the files as they are now
#>
param(
    [int]$Port = 8080,
    [switch]$Lan,
    [switch]$NoBrowser,
    [switch]$Restart
)

$ErrorActionPreference = "Stop"
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$page = "http://localhost:$Port"

if (-not (Test-Path $python)) {
    Write-Host "The app isn't set up yet. In this folder, run: ./setup.ps1" -ForegroundColor Red
    exit 1
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -and -not (Test-Path (Join-Path $PSScriptRoot ".tools\ffmpeg.exe"))) {
    Write-Host "ffmpeg isn't installed, or this window was open before it was, so downloads will fail. See docs/getting-started.md." -ForegroundColor Yellow
}
if (-not (Test-Path (Join-Path $PSScriptRoot ".venv-spotdl"))) {
    Write-Host "There is no .venv-spotdl, so Spotify links will fail. See docs/getting-started.md." -ForegroundColor Yellow
}

# Already on, in another window: a second one could only fail
$busy = New-Object Net.Sockets.TcpClient
try { $busy.Connect("127.0.0.1", $Port) } catch { } # nobody there: good
# A running one keeps the code it started with. The owner opened it again after a change and got the old page (#370)
if ($busy.Connected -and $Restart) {
    $why = "it isn't this copy of the app"
    $listens = (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
    $app = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$listens)"
    if ($app -and $app.CommandLine -like "*$python*web_app:app*") {
        $why = "it is busy, or asks for a login"
        try {
            $now = Invoke-RestMethod "http://127.0.0.1:$Port/api/status" -TimeoutSec 10
            if (-not $now.running -and -not @($now.queue).Count) {
                Stop-Process -Id $app.ProcessId -Force
                $why = ""
            }
        }
        catch { }       # then it stays on
    }
    if ($why) { Write-Host "Not started again: $why." -ForegroundColor Yellow }
    else {
        $busy.Close()
        $busy = New-Object Net.Sockets.TcpClient
        foreach ($try in 1..40) {
            if (-not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) { break }
            Start-Sleep -Milliseconds 250
        }
    }
}
if ($busy.Connected) {
    $busy.Close()
    Write-Host "Something already uses port $Port, most likely this app. Opening $page"
    if (-not $NoBrowser) { Start-Process $page }
    exit 0
}

$address = "127.0.0.1"
if ($Lan) {
    $address = "0.0.0.0"
    Write-Host "Everybody on your network can open it: http://$($env:COMPUTERNAME.ToLower()):$Port"
    Write-Host "Set WEB_USERNAME and WEB_PASSWORD in .env to ask for a login."
}
$opener = $null
if (-not $NoBrowser) {
    $opener = Start-Job -ArgumentList $page, $Port {
        param($page, $port)
        foreach ($try in 1..120) {
            $there = New-Object Net.Sockets.TcpClient
            try { $there.Connect("127.0.0.1", $port); Start-Process $page; return } catch { Start-Sleep -Milliseconds 500 }
            finally { $there.Close() }
        }
    }
}

Push-Location $PSScriptRoot
try {
    & $python -m uvicorn web_app:app --host $address --port $Port --timeout-graceful-shutdown 5
    exit $LASTEXITCODE
}
finally {
    if ($opener) { Remove-Job $opener -Force }
    Pop-Location
}
