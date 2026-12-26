<#
.SYNOPSIS
Installs Multi-MP3-setup.exe, opens the app, updates over it, and uninstalls it. For CI: it uses the real places.
#>
param([string]$Installer = "dist\Multi-MP3-setup.exe")

$ErrorActionPreference = "Stop"
if (-not $env:CI) { throw "This installs and uninstalls the real app. Only for a computer that is thrown away." }
$app = "$env:LOCALAPPDATA\Programs\Multi-MP3"
$music = Join-Path $env:RUNNER_TEMP "Zoë's music"
function Assert([bool]$fine, [string]$what) { if (-not $fine) { throw "Not so: $what" }; Write-Host "ok: $what" }

function Install {
    $log = Join-Path $env:RUNNER_TEMP "install.log"
    $done = Start-Process $Installer "/VERYSILENT /SUPPRESSMSGBOXES /LOG=`"$log`" /MUSIC=`"$music`"" -Wait -PassThru
    if ($done.ExitCode) { Get-Content $log -Tail 40 }
    Assert ($done.ExitCode -eq 0) "the installer ended well"
    Assert (Test-Path "$app\.venv\Scripts\python.exe") "the app's Python is there"
    Assert (Test-Path "$app\.venv-spotdl\Scripts\spotdl.exe") "spotdl is there"
}

Install
Assert (Test-Path "$([Environment]::GetFolderPath('Programs'))\Multi-MP3.lnk") "it is in the Start menu"

$tray = Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -File `"$app\tray.ps1`" -Hidden" -PassThru
$system = $null
foreach ($try in 1..120) {
    try { $system = Invoke-RestMethod "http://localhost:8080/api/system" -TimeoutSec 20; break } catch { Start-Sleep -Milliseconds 500 }
}
Assert ($null -ne $system) "the page answers"
Write-Host ($system | ConvertTo-Json -Depth 4)
Assert ([bool]$system.ffmpeg) "it finds ffmpeg"
Assert ([bool]$system.spotdl) "it finds spotdl"
$own = Invoke-RestMethod "http://localhost:8080/api/system/app" -TimeoutSec 60
$given = (Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Multi-MP3_is1").DisplayVersion
Assert ($own.kind -eq "installer" -and $own.version -eq $given) "it knows that it is $given"
Assert (Test-Path -LiteralPath (Join-Path $music ".web")) "it works in the music folder"
Set-Content "$app\links.txt" "# mine"
Set-Content -LiteralPath (Join-Path $music "song.m4a") "a song"
Stop-Process $tray          # not a clean end, and the server still goes with it
foreach ($try in 1..60) { if (-not (Get-Process | Where-Object { $_.Path -like "$app\.*" })) { break }; Start-Sleep 1 }

Install                     # an update
Assert ((Get-Content "$app\links.txt") -eq "# mine") "an update keeps the playlists"

Start-Process "$app\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES" -Wait
foreach ($try in 1..60) { if (-not (Test-Path "$app\unins000.exe")) { break }; Start-Sleep 1 }
Assert (Test-Path -LiteralPath (Join-Path $music "song.m4a")) "uninstalling keeps the music"
$left = (Get-ChildItem $app -Force | Sort-Object Name).Name -join " "
Assert ($left -eq ".env links.txt") "only the settings and the playlists are left ($left)"
