<#
.SYNOPSIS
Multi-MP3 as an app: an icon by the clock that runs the web page and opens it in a window of its own.

.DESCRIPTION
Double-click Multi-MP3.cmd to start it. Right-click the icon to open the page or the songs,
to have it start when you log in, and to quit.

.EXAMPLE
./tray.ps1 -Hidden          # only the icon; the window opens when you ask for it
#>
param(
    [int]$Port = 8080,
    [switch]$Hidden,
    [int]$QuitAfter = 0,        # seconds; for the tests
    [string]$Install,           # it starts itself with these two for an update (#336)
    [int]$After
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$name = "Multi-MP3"
$page = "http://localhost:$Port"
$root = $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$iconFile = Join-Path $root "static\icons\app.ico"

# ── A newer version, which the server fetched and checked (src/updater.py) ──
# In a process of its own: the installer can't replace an app that runs
if ($Install) {
    if ($After) { Wait-Process -Id $After -Timeout 120 -ErrorAction SilentlyContinue }
    $why = $null
    try {
        $done = Start-Process $Install "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART" -Wait -PassThru
        if ($done.ExitCode) { $why = "The installer of the new version ended with $($done.ExitCode)." }
        # Its last step gets the packages. Cut short, the new code is there without them
        $starts = Start-Process $python '-c "import web_app"' -WorkingDirectory $root -WindowStyle Hidden -Wait -PassThru
        if ($starts.ExitCode) {
            Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -File `"$root\setup.ps1`" -Pause" -Wait
        }
    }
    catch { $why = "$_" }
    if ($why) { [IO.File]::WriteAllText("$root\update\failed.txt", $why) }
    Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\tray.ps1`" -Hidden -Port $Port" -WindowStyle Hidden
    exit 0
}

function Show-Message([string]$text, [string]$buttons = "OK", [string]$kind = "Information") {
    [Windows.Forms.MessageBox]::Show($text, $name, $buttons, $kind)
}

function Open-Page($at = "") {
    # A window without tabs and address bar, from Edge or Chrome. Otherwise the usual browser
    foreach ($exe in "msedge.exe", "chrome.exe") {
        foreach ($hive in "HKCU:", "HKLM:") {
            $known = Get-ItemProperty "$hive\Software\Microsoft\Windows\CurrentVersion\App Paths\$exe" -ErrorAction SilentlyContinue
            if ($known -and $known.'(default)' -and (Test-Path $known.'(default)')) {
                Start-Process $known.'(default)' "--app=$page$at"
                return
            }
        }
    }
    Start-Process "$page$at"
}

function Test-Port {
    $try = New-Object Net.Sockets.TcpClient
    try { $try.Connect("127.0.0.1", $Port); $true } catch { $false } finally { $try.Close() }
}

function Get-Shortcut([string]$folder) { Join-Path ([Environment]::GetFolderPath($folder)) "$name.lnk" }

function Switch-Shortcut([string]$folder, [string]$options) {
    $file = Get-Shortcut $folder
    if (Test-Path $file) { Remove-Item $file; return }
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($file)
    $link.TargetPath = "powershell.exe"
    $link.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\tray.ps1`" $options".Trim()
    $link.WorkingDirectory = $root
    $link.IconLocation = $iconFile
    $link.WindowStyle = 7
    $link.Save()
}

# A second double-click only opens the window
$mutex = New-Object Threading.Mutex($false, "Local\Multi-MP3-tray-$Port")
try { $first = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $first = $true }
if (-not $first -or (Test-Port)) {
    if (-not $Hidden) { Open-Page }
    exit 0
}
# Without spotdl the rest works, so that is only asked where setup.ps1 was cut short
$half = (Test-Path "$root\.tools") -and -not (Test-Path "$root\.venv-spotdl\Scripts\spotdl.exe")
if (-not (Test-Path $python) -or ($half -and -not $Hidden)) {
    $answer = Show-Message "Multi-MP3 needs a few things first: Python, spotdl and ffmpeg. Get them now? It takes a few minutes, and everything stays in the app's own folder." "YesNo" "Question"
    if ($answer -eq "Yes") {
        Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -File `"$root\setup.ps1`" -Pause" -Wait
    }
    if (-not (Test-Path $python)) { exit 1 }
}

$start = New-Object Diagnostics.ProcessStartInfo $python, "-m src.desktop --port $Port --updates --notices"
$start.WorkingDirectory = $root
$start.UseShellExecute = $false
$start.CreateNoWindow = $true
$start.RedirectStandardInput = $true        # closing it is what stops the server: see src/desktop.py
$start.RedirectStandardOutput = $true       # a line for each message to show here
$start.StandardOutputEncoding = [Text.Encoding]::UTF8
$server = [Diagnostics.Process]::Start($start)
$script:line = $server.StandardOutput.ReadLineAsync()

$menu = New-Object Windows.Forms.ContextMenuStrip
$open = $menu.Items.Add("Open $name")
$open.Font = New-Object Drawing.Font $open.Font, ([Drawing.FontStyle]::Bold)
$open.add_Click({ Open-Page })
$menu.Items.Add("Open the songs' folder").add_Click({
    Start-Process $python "-m src.desktop --open-songs" -WorkingDirectory $root -WindowStyle Hidden
})
$menu.Items.Add("Check for updates").add_Click({ Open-Page "/?updates" })
$menu.Items.Add("-") | Out-Null
$login = $menu.Items.Add("Start when I log in")
$login.add_Click({ Switch-Shortcut "Startup" "-Hidden -Port $Port" })
$programs = $menu.Items.Add("Show in the Start menu")
$programs.add_Click({ Switch-Shortcut "Programs" "-Port $Port" })
$menu.add_Opening({
    $login.Checked = Test-Path (Get-Shortcut "Startup")
    $programs.Checked = Test-Path (Get-Shortcut "Programs")
})
$menu.Items.Add("-") | Out-Null
$menu.Items.Add("Quit").add_Click({
    # With a login set it doesn't answer us, so then it asks every time
    $busy = try { (Invoke-RestMethod "$page/api/status" -TimeoutSec 5).running } catch { $true }
    if ($busy -and (Show-Message "Quit? A download that is running stops, and the next one goes on where it stopped." "YesNo" "Question") -ne "Yes") { return }
    [Windows.Forms.Application]::Exit()
})

$icon = New-Object Windows.Forms.NotifyIcon
$icon.Icon = New-Object Drawing.Icon $iconFile, ([Windows.Forms.SystemInformation]::SmallIconSize)
$icon.Text = $name
$icon.ContextMenuStrip = $menu
$icon.add_MouseClick({ if ($_.Button -eq "Left") { Open-Page } })
$icon.add_BalloonTipClicked({ Open-Page "/#system" })
$icon.Visible = $true

function Show-Notices {
    while ($script:line -and $script:line.IsCompleted) {
        $said = try { $script:line.Result } catch { $null }
        if ($null -eq $said) { $script:line = $null; return }
        # A program it started can have printed something of its own
        $notice = try { $said | ConvertFrom-Json } catch { $null }
        if ($notice.title -and $notice.text) { $icon.ShowBalloonTip(10000, $notice.title, $notice.text, "None") }
        $script:line = $server.StandardOutput.ReadLineAsync()
    }
}

$script:opened = [bool]$Hidden
$script:died = $false
$script:update = $false
$began = Get-Date
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 500
$timer.add_Tick({
    Show-Notices
    if ($server.HasExited) {
        if ($server.ExitCode -eq 75) { $script:update = $true } else { $script:died = $true }       # updater.EXIT_CODE
        [Windows.Forms.Application]::Exit()
        return
    }
    if (-not $script:opened -and (Test-Port)) { $script:opened = $true; Open-Page }
    if ($QuitAfter -and ((Get-Date) - $began).TotalSeconds -gt $QuitAfter) { [Windows.Forms.Application]::Exit() }
})
$timer.Start()

try { [Windows.Forms.Application]::Run() }
finally {
    $timer.Stop()
    $icon.Text = "$name is stopping"
    if (-not $server.HasExited) {
        $server.StandardInput.Close()
        if (-not $server.WaitForExit(90000)) { $server.Kill() }
    }
    $icon.Visible = $false
    $icon.Dispose()
    $mutex.ReleaseMutex()
}
if ($script:update) {
    Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\tray.ps1`" -Install `"$root\update\Multi-MP3-setup.exe`" -After $PID -Port $Port" -WindowStyle Hidden
    exit 0
}
if ($script:died) {
    if (-not $QuitAfter) {
        Show-Message "$name stopped by itself. The end of .web\server.log, in the songs' folder, says why." "OK" "Error" | Out-Null
    }
    exit 1
}
exit 0
