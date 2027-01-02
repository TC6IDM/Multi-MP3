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
$here = (Get-Location).Path
Push-Location $app
& .venv\Scripts\python.exe -X utf8 "$here\scripts\try_phone.py"
Pop-Location
Assert ($LASTEXITCODE -eq 0) "the iPhone program runs"
Assert (Test-Path "$app\.tools\rustunes\licenses\rustunes.txt") "and has its licence with it"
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

# It updates itself (#336): this same installer, as if it were a newer version that has been fetched already
[IO.Directory]::CreateDirectory("$app\update") | Out-Null
Copy-Item $Installer "$app\update\Multi-MP3-setup.exe"
$sum = (Get-FileHash $Installer -Algorithm SHA256).Hash.ToLower()
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
[IO.File]::WriteAllText((Join-Path $music ".cache\releases.json"), ('{"asked": ' + $now + ', "answered": true, "releases": [{"version": "99.0.0", ' +
    '"commit": "", "new": [], "at": 0, "files": {"Multi-MP3-setup.exe": {"sha256": "' + $sum + '"}}}]}'))
Set-Content "$app\src\gone_in_the_new_version.py" ""
$said = Invoke-RestMethod "http://localhost:8080/api/system/update-app" -Method Post -TimeoutSec 60
Assert ($said.can) "it can update itself"
Assert ($tray.WaitForExit(120000)) "the old one makes room"
$own = $null
foreach ($try in 1..300) {
    try { $own = Invoke-RestMethod "http://localhost:8080/api/system/app" -TimeoutSec 20; break } catch { Start-Sleep 1 }
}
Assert ($null -ne $own) "it opens again by itself"
Assert ($own.version -eq $given -and -not $own.update.error) "the update went well ($($own.update.error))"
Assert (-not (Test-Path "$app\src\gone_in_the_new_version.py")) "the new code is in place"
Assert ((Get-Content "$app\links.txt") -eq "# mine") "updating itself keeps the playlists"
$tray = Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" | Where-Object { $_.CommandLine -like "*tray.ps1*-Hidden*" } |
    ForEach-Object { Get-Process -Id $_.ProcessId }
Assert (@($tray).Count -eq 1) "with one icon"
Stop-Process $tray          # not a clean end, and the server still goes with it
foreach ($try in 1..60) { if (-not (Get-Process | Where-Object { $_.Path -like "$app\.*" })) { break }; Start-Sleep 1 }

Install                     # an update
Assert ((Get-Content "$app\links.txt") -eq "# mine") "an update keeps the playlists"

Start-Process "$app\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES" -Wait
foreach ($try in 1..60) { if (-not (Test-Path "$app\unins000.exe")) { break }; Start-Sleep 1 }
Assert (Test-Path -LiteralPath (Join-Path $music "song.m4a")) "uninstalling keeps the music"
$left = (Get-ChildItem $app -Force | Sort-Object Name).Name -join " "
Assert ($left -eq ".env links.txt") "only the settings and the playlists are left ($left)"
