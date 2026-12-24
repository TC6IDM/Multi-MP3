param(
    [string]$InputFile = "links.txt",
    [switch]$Parallel
)

$ImageName = "multi-mp3-cli"

docker build --target cli -t $ImageName .

if (-not (Test-Path "./downloads")) {
    New-Item -ItemType Directory -Path "./downloads" | Out-Null
}

$projectPath = (Get-Location).Path
$linksPath = Join-Path $projectPath $InputFile
$downloads = Join-Path $projectPath "downloads"

$extraArgs = @()
if ($Parallel) {
    $extraArgs += "--parallel"
}

# .env is optional, and Docker makes a folder in the place of a file that isn't there.
if ($InputFile -eq "links.txt" -and -not (Test-Path $linksPath)) {
    Copy-Item "./links.example.txt" $linksPath
    Write-Host "There was no links.txt, so here is an empty one. Put your playlist links in it, then run this again."
    exit 1
}
if (-not (Test-Path $linksPath -PathType Leaf)) {
    Write-Error "There is no $InputFile here. Make one with a playlist link on each line."
    exit 1
}
$envMount = @()
if (Test-Path "./.env" -PathType Leaf) {
    $envMount = @("-v", "${projectPath}/.env:/app/.env:ro")
}

docker run --rm @envMount `
  -v "${projectPath}/.spotdl:/home/app/.config/spotdl" `
  -v "${linksPath}:/app/input_links.txt:ro" `
  -v "${downloads}:/app/music" `
  $ImageName `
  "input_links.txt" "/app/music" $extraArgs
