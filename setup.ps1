<#
.SYNOPSIS
Gets everything Multi-MP3 needs into this folder: Python, its packages, spotdl's own, and ffmpeg.

.DESCRIPTION
Needs the internet and a few minutes, but no administrator rights, and nothing outside this
folder changes. The Windows installer runs it, and Multi-MP3.cmd offers it. Run it again
after an update, or when it was interrupted: what is there already is kept.

.EXAMPLE
./setup.ps1

.EXAMPLE
./setup.ps1 -Music "D:\Music\Multi-MP3"     # where the songs go, if there is no .env yet. Otherwise Documents\Multi-MP3
#>
param(
    [string]$Music,
    [switch]$ToolsOnly,         # only what is missing of uv, ffmpeg, fpcalc and rustunes: the app is installed another way
    [switch]$Pause              # keep the window open when it fails, so that it can be read
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$tools = Join-Path $root ".tools"

# Exactly these files: a download that is anything else is thrown away
$uv = @{
    Name = "uv"; Files = @("uv.exe"); Size = "15 MB"
    Url = "https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip"
    Sha256 = "4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f"
}
$ffmpeg = @{
    Name = "ffmpeg"; Files = @("ffmpeg.exe", "ffprobe.exe"); Size = "114 MB"
    Url = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
    Sha256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
}
# AcoustID's own, which makes the fingerprints for src/acoustid.py
$fpcalc = @{
    Name = "fpcalc"; Files = @("fpcalc.exe"); Size = "2 MB"
    Url = "https://github.com/acoustid/chromaprint/releases/download/v1.6.2/chromaprint-fpcalc-1.6.2-windows-x86_64.zip"
    Sha256 = "b74369726676670af3ab0eadff45f960cf969fdf4a87a971ba37eaf8d530e874"
}

# Talks to an iPhone (src/iphone.py): our fork, built by GitHub from one commit, with its licences and the two
# Cygwin DLLs it runs on. Another version of it only reaches people when these lines change
$rustunes = @{
    Name = "rustunes"; Files = @("rustunes.exe"); Folder = $true; Size = "15 MB"
    Url = "https://github.com/TC6IDM/rustunes/releases/download/multi-mp3-3/rustunes-x86_64-windows.zip"
    Sha256 = "7e857c1ee454d4674a00cd424de9eeeb631ebe0b8d4bb03ce312d2aaa671547c"
}

function Get-Tool($tool) {
    $note = Join-Path $tools "$($tool.Name).sha256"
    if ((Test-Path $note) -and (Get-Content $note) -eq $tool.Sha256) { return }
    Write-Host "Downloading $($tool.Name) ($($tool.Size))"
    $zip = Join-Path $tools "$($tool.Name).zip"
    & "$env:SystemRoot\System32\curl.exe" -fL --retry 3 --progress-bar -o $zip $tool.Url
    if ($LASTEXITCODE) { throw "$($tool.Name) couldn't be downloaded. Is the internet connection working?" }
    if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $tool.Sha256) {
        Remove-Item $zip
        throw "The download of $($tool.Name) isn't the file it should be, so it wasn't used. Try again later."
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if ($tool.Folder) {
        $folder = Join-Path $tools $tool.Name
        Remove-Item $folder -Recurse -Force -ErrorAction SilentlyContinue
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $folder)
        Remove-Item $zip
        Set-Content $note $tool.Sha256
        return
    }
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        foreach ($file in $tool.Files) {
            $entry = $archive.Entries | Where-Object Name -eq $file | Select-Object -First 1
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $tools $file), $true)
        }
    }
    finally { $archive.Dispose() }
    Remove-Item $zip
    Set-Content $note $tool.Sha256
}

function Invoke-Uv([string]$what) {
    Write-Host $what
    & (Join-Path $tools "uv.exe") @args
    if ($LASTEXITCODE) { throw "That didn't work: $what. The lines above say why." }
}

# The installer proposes the same one (installer/multi-mp3.iss)
function Get-MusicFolder {
    $documents = [Environment]::GetFolderPath("MyDocuments")
    # OneDrive has taken it over: it would upload every song, and hold on to files we still change
    if (-not $documents -or $documents -like "*OneDrive*") { $documents = Join-Path $env:USERPROFILE "Music" }
    Join-Path $documents "Multi-MP3"
}

Push-Location $root
try {
    $running = Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith("$root\.", "OrdinalIgnoreCase") }
    if ($running -and -not $ToolsOnly) { throw "Multi-MP3 is running. Quit it first: right-click its icon by the clock." }

    New-Item -ItemType Directory -Force $tools | Out-Null
    [Net.ServicePointManager]::SecurityProtocol = "Tls12"
    foreach ($tool in $uv, $ffmpeg, $fpcalc, $rustunes) {
        # An app set up by hand mostly has them already
        if ($ToolsOnly -and (Get-Command $tool.Files[0] -ErrorAction SilentlyContinue)) { continue }
        Get-Tool $tool
    }
    if ($ToolsOnly) { Write-Host "The app has its tools now. Restart it if it runs." -ForegroundColor Green; exit 0 }

    # Python too comes into this folder, and leaves with it
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $tools "python"
    $env:UV_CACHE_DIR = Join-Path $tools "cache"
    $env:UV_PYTHON_PREFERENCE = "only-managed"
    $env:UV_PYTHON_INSTALL_REGISTRY = "0"
    $env:VIRTUAL_ENV = $null
    # --inexact: what else somebody put in there stays
    Invoke-Uv "Installing the app" sync --locked --inexact --extra web --python 3.13
    if (-not (Test-Path ".venv-spotdl\Scripts\python.exe")) {
        Invoke-Uv "Making a place for spotdl" venv .venv-spotdl --python 3.13
    }
    Invoke-Uv "Installing spotdl, for Spotify" pip install --python .venv-spotdl -r requirements-spotdl.txt
    Remove-Item $env:UV_CACHE_DIR -Recurse -Force -ErrorAction SilentlyContinue

    # A set-up from before this keeps its folder: "downloads", beside the app
    if (-not $Music -and -not (Test-Path "downloads")) { $Music = Get-MusicFolder }
    if ($Music -and -not (Test-Path ".env")) {
        New-Item -ItemType Directory -Force $Music | Out-Null
        $path = $Music.Replace("\", "/").Replace("'", "\'")
        # Without the mark at the start that Set-Content writes: it would be part of the first name
        [IO.File]::WriteAllText((Join-Path $root ".env"), "# Where the songs go. .env-example has every setting`r`nOUTPUT_DIR='$path'`r`n")
    }
    Write-Host "Multi-MP3 is ready. The Links tab says where the songs are saved." -ForegroundColor Green
}
catch {
    Write-Host "$_" -ForegroundColor Red
    if ($Pause) { Read-Host "Press Enter to close this window" | Out-Null }
    exit 1
}
finally { Pop-Location }
exit 0
