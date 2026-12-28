<#
.SYNOPSIS
Installs Multi-MP3-setup.exe as somebody who isn't an administrator, as most people are. For CI: it adds an account.

.DESCRIPTION
GitHub's Windows runs everything as an administrator, whose folder links Windows trusts. So try.ps1 passed, and
2.1.2 went out with an installer that stopped for everybody else (#344).
#>
param([string]$Installer = "dist\Multi-MP3-setup.exe")

$ErrorActionPreference = "Stop"
if (-not $env:CI) { throw "This adds an account to Windows. Only for a computer that is thrown away." }
$here = "C:\try-plain"
$pass = "Aa1!" + [guid]::NewGuid().ToString("N").Substring(0, 10)      # longer than 14, and "net user" asks a question
net user plain $pass /add | Out-Null
if ($LASTEXITCODE) { throw "The account couldn't be made" }
New-Item -ItemType Directory $here | Out-Null
Copy-Item $Installer "$here\Multi-MP3-setup.exe"
icacls $here /grant "plain:(OI)(CI)F" | Out-Null

# What that account does. Its last line is what is waited for
@'
$who = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
$admin = $who.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$done = Start-Process C:\try-plain\Multi-MP3-setup.exe '/VERYSILENT /SUPPRESSMSGBOXES /LOG=C:\try-plain\install.log /MUSIC="C:\try-plain\music"' -Wait -PassThru
$app = "$env:LOCALAPPDATA\Programs\Multi-MP3"
$starts = $false
if (Test-Path "$app\.venv\Scripts\python.exe") {
    Set-Location $app
    & "$app\.venv\Scripts\python.exe" -c "import web_app" *> C:\try-plain\python.log
    $starts = $LASTEXITCODE -eq 0
}
@{ admin = $admin; code = $done.ExitCode; starts = $starts; spotdl = (Test-Path "$app\.venv-spotdl\Scripts\spotdl.exe") } |
    ConvertTo-Json | Set-Content C:\try-plain\said.tmp
Rename-Item C:\try-plain\said.tmp said.json
'@ | Set-Content "$here\go.ps1"

# A task can run as another account, if that account may "log on as a batch job"
$sid = (New-Object Security.Principal.NTAccount "plain").Translate([Security.Principal.SecurityIdentifier]).Value
secedit /export /cfg "$here\rights.inf" /areas USER_RIGHTS | Out-Null
$rights = Get-Content "$here\rights.inf"
$rights = if ($rights -match "^SeBatchLogonRight") { $rights -replace "^(SeBatchLogonRight.*)$", "`$1,*$sid" }
else { $rights -replace "^\[Privilege Rights\]$", "[Privilege Rights]`r`nSeBatchLogonRight = *$sid" }
$rights | Set-Content "$here\rights.inf" -Encoding Unicode
secedit /configure /db "$here\rights.sdb" /cfg "$here\rights.inf" /areas USER_RIGHTS | Out-Null
$action = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -File $here\go.ps1"
Register-ScheduledTask -TaskName "try plain" -Action $action -User plain -Password $pass | Out-Null
Start-ScheduledTask "try plain"
foreach ($try in 1..240) { if (Test-Path "$here\said.json") { break }; Start-Sleep 5 }

if (-not (Test-Path "$here\said.json")) { throw "The other account never got to the end" }
$said = Get-Content "$here\said.json" -Raw | ConvertFrom-Json
$said | Format-List | Out-String | Write-Host
$fine = -not $said.admin -and $said.code -eq 0 -and $said.starts -and $said.spotdl
if (-not $fine) {
    Get-Content "$here\python.log", "$here\install.log" -Tail 40 -ErrorAction SilentlyContinue
    throw "Multi-MP3 can't be installed without administrator rights"
}
Write-Host "ok: it installs without administrator rights"
