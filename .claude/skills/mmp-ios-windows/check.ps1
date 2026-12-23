# Read-only: is this Windows computer ready to put the iOS app on the iPhone?
# Prints one line per piece, OK or FIX with the command that fixes it, then runs
# the Ubuntu half (check.sh). Changes nothing. references/ios-on-windows.md explains each piece.
#   powershell -NoProfile -ExecutionPolicy Bypass -File .claude\skills\<prefix>-ios-windows\check.ps1
$ErrorActionPreference = 'Continue'
$set = Select-String -Path (Join-Path $PSScriptRoot 'ios.config.sh') -Pattern '^WSL_DISTRO="([^"]+)"' -ErrorAction SilentlyContinue | Select-Object -First 1
$distro = if ($set) { $set.Matches[0].Groups[1].Value } else { 'Ubuntu' }
function Ok($m)  { Write-Output "OK    $m" }
function Fix($m) { Write-Output "FIX   $m" }

# 1. Apple's own device service (Apple Devices or iTunes), which owns the phone.
$apple = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 27015 -State Listen -ErrorAction SilentlyContinue
if ($apple) { Ok "Apple device service listening on 127.0.0.1:27015" }
else { Fix "Apple device service is not running: open the Apple Devices app once (Microsoft Store), or install it" }

# 2. The phone, as Windows sees it. It must belong to Windows, not to usbipd.
#    Without usbipd installed nothing can have taken it, so Windows' own device list answers.
$usbipd = Get-Command usbipd -ErrorAction SilentlyContinue
$row = if ($usbipd) { (usbipd list 2>$null) | Select-String '05ac:' | Select-Object -First 1 }
$seen = if (-not $usbipd) { Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -match 'Apple iPhone|Apple Mobile Device USB' } | Select-Object -First 1 }
if ($seen) { Ok "iPhone on USB, owned by Windows (usbipd is not installed, and not needed)" }
elseif (-not $row) { Fix "No iPhone on USB: plug it in with a data cable and unlock it" }
else {
  $line = $row.ToString()
  $busid = ($line -split '\s+')[0]
  if ($line -cmatch 'Attached|Shared') {   # case-sensitive: "Not shared" is the good state
    Fix "iPhone ($busid) is bound to usbipd, so Windows cannot use it. As administrator: usbipd unbind --busid $busid ; then unplug and replug"
  } else { Ok "iPhone on USB ($busid), owned by Windows" }
}

# 3. WSL's view of Windows: the address Ubuntu reaches Windows at.
$wslIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceAlias -match 'WSL' } | Select-Object -First 1).IPAddress
if (-not $wslIp) { Fix "No WSL network adapter: start Ubuntu once (wsl -d $distro), then run this again" }
else {
  # 4. The forward from that address to Apple's service. WSL's address changes after a restart, so an
  #    old forward is named for removal; the person's other forwards are never touched.
  $rows = netsh interface portproxy show v4tov4 | Select-String '^\s*([\d.]+)\s+27015\s' | ForEach-Object { $_.Matches[0].Groups[1].Value }
  if ($rows -contains $wslIp) { Ok "Port forward $($wslIp):27015 -> 127.0.0.1:27015" }
  else {
    Fix "Port forward missing or on an old address (WSL is on $wslIp now). As administrator:"
    foreach ($old in $rows) { Write-Output "        netsh interface portproxy delete v4tov4 listenaddress=$old listenport=27015" }
    Write-Output "        netsh interface portproxy set v4tov4 listenaddress=$wslIp listenport=27015 connectaddress=127.0.0.1 connectport=27015"
  }
  # 5. The firewall letting Ubuntu in on that port only.
  if (Get-NetFirewallRule -DisplayName 'WSL to Apple usbmuxd' -ErrorAction SilentlyContinue) { Ok "Firewall rule 'WSL to Apple usbmuxd'" }
  else {
    Fix "Firewall rule missing. As administrator:"
    Write-Output "        New-NetFirewallRule -DisplayName 'WSL to Apple usbmuxd' -Direction Inbound -InterfaceAlias Any -LocalAddress 172.16.0.0/12 -Protocol TCP -LocalPort 27015 -Action Allow"
  }
}

# 6. The Ubuntu half.
Write-Output "--- Ubuntu ($distro)"
$sh = Join-Path $PSScriptRoot 'check.sh'
$shInWsl = (wsl.exe -d $distro -- wslpath -a ($sh -replace '\\', '/')) | Select-Object -First 1
wsl.exe -d $distro -- bash -l $shInWsl
