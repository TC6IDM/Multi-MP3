<#
.SYNOPSIS
Downloads the playlists of a links file, in Docker.

.EXAMPLE
./run.ps1

.EXAMPLE
./run.ps1 -InputFile gym.txt --speed careful --providers soundcloud

.NOTES
Everything after the links file goes to main.py: ./run.ps1 --help lists what there is.
#>
param(
    [Parameter(Position = 0)] [string]$InputFile = "links.txt",
    [switch]$Parallel,                      # does nothing; old shortcuts have it
    [Parameter(ValueFromRemainingArguments = $true)] [string[]]$Rest = @()
)

# Without this, a build that failed went on to run last week's image (#180)
$ErrorActionPreference = "Stop"
$ImageName = "multi-mp3-cli"

function Stop-Run([string]$Why) {
    Write-Host $Why -ForegroundColor Red
    exit 1
}

# ./run.ps1 --speed fast: the first word is an option, not a links file
if ($InputFile.StartsWith("-")) {
    $Rest = @($InputFile) + $Rest
    $InputFile = "links.txt"
}
$linksPath = $null
if (Test-Path -LiteralPath $InputFile -PathType Leaf) {
    $linksPath = (Resolve-Path -LiteralPath $InputFile).ProviderPath
}

# From here on in the folder of this script, wherever it was started
Push-Location $PSScriptRoot
try {
    if ($InputFile -eq "links.txt") {
        $linksPath = Join-Path $PSScriptRoot "links.txt"
        if (-not (Test-Path $linksPath)) {
            Copy-Item "./links.example.txt" $linksPath
            Stop-Run "There was no links.txt, so here is an empty one. Put your playlist links in it, then run this again."
        }
    }
    elseif (-not $linksPath -and (Test-Path -LiteralPath $InputFile -PathType Leaf)) {
        $linksPath = (Resolve-Path -LiteralPath $InputFile).ProviderPath
    }
    if (-not $linksPath -or -not (Test-Path -LiteralPath $linksPath -PathType Leaf)) {
        Stop-Run "There is no $InputFile here. Make one with a playlist link on each line."
    }
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Stop-Run "Docker isn't installed, or this window was open before it was. See docs/getting-started.md."
    }

    docker build --target cli -t $ImageName .
    if ($LASTEXITCODE -ne 0) {
        Stop-Run "Docker couldn't build the app, so nothing was downloaded. Is Docker Desktop running? What it said is above."
    }

    New-Item -ItemType Directory -Force -Path "./downloads", "./.spotdl" | Out-Null
    # .env is optional, and Docker makes a folder in the place of a file that isn't there.
    $envMount = @()
    if (Test-Path "./.env" -PathType Leaf) {
        $envMount = @("-v", "${PSScriptRoot}/.env:/app/.env:ro")
    }

    docker run --rm @envMount `
      -v "${PSScriptRoot}/.spotdl:/home/app/.config/spotdl" `
      -v "${linksPath}:/app/input_links.txt:ro" `
      -v "${PSScriptRoot}/downloads:/app/music" `
      $ImageName `
      "input_links.txt" "/app/music" @Rest
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
