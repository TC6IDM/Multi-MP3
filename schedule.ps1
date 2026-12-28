<#
.SYNOPSIS
Has Windows download what is new in your playlists, every day, with the command line in .venv.

.DESCRIPTION
If the computer is off or asleep at that time, it runs as soon as it is on again. It skips
a day when a download is already going on. Run it again to change the time.

.EXAMPLE
./schedule.ps1                 # every day at 4:00

.EXAMPLE
./schedule.ps1 -At 21:30

.EXAMPLE
./schedule.ps1 -Remove         # stop doing it

.EXAMPLE
./schedule.ps1 -WhatIf         # only show what it would set up
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [datetime]$At = "04:00",
    [string]$LinksFile,         # as set in .env for the web page, or links.txt
    [string]$Output,            # the same: OUTPUT_DIR, or downloads
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$name = "Multi-MP3 daily sync"
$there = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue

if ($Remove) {
    if (-not $there) { Write-Host "There is no daily sync."; exit 0 }
    if ($PSCmdlet.ShouldProcess($name, "Remove")) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "The daily sync is off. Your songs stay as they are."
    }
    exit 0
}

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "The app isn't set up yet. In this folder, run: ./setup.ps1" -ForegroundColor Red
    exit 1
}

# In a hidden PowerShell: python.exe by itself opens a window, and without any window
# (pythonw.exe) spotdl and ffmpeg would each open one of their own
function Get-Quoted([string]$text) { "'" + $text.Replace("'", "''") + "'" }
$command = "& $(Get-Quoted $python) main.py --skip-if-busy"
if ($LinksFile) { $command += " -i $(Get-Quoted $LinksFile)" }
if ($Output) { $command += " -o $(Get-Quoted $Output)" }
$arguments = "-NoProfile -WindowStyle Hidden -Command `"$command`""

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 12)

if ($PSCmdlet.ShouldProcess("$name, every day at $($At.ToString('HH:mm'))", "powershell.exe $arguments")) {
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force `
        -Description "Downloads what is new in your playlists. Set up by schedule.ps1 in $PSScriptRoot" | Out-Null
    Write-Host "Every day at $($At.ToString('HH:mm')), as long as you are logged in. What it did is in multi-mp3.log, beside the songs."
    Write-Host "To stop it: ./schedule.ps1 -Remove"
}
