; The Windows installer (#269), built by .github/workflows/installer.yml with Inno Setup:
;   iscc /DVersion=2.1.0 installer\multi-mp3.iss
; It copies the app and lets setup.ps1 fetch the rest. So the two Python environments are
; ordinary ones, and "Update yt-dlp" on the System tab works.

#ifndef Version
  #define Version "0.0.0"
#endif
#define Shell "{sys}\WindowsPowerShell\v1.0\powershell.exe"

[Setup]
AppId=Multi-MP3
AppName=Multi-MP3
AppVersion={#Version}
AppPublisherURL=https://github.com/TC6IDM/Multi-MP3
DefaultDirName={localappdata}\Programs\Multi-MP3
; For this user only, so no administrator is asked
PrivilegesRequired=lowest
; Inno Setup 6.7 made this "yes" by itself, and setup.ps1 inherits it: Windows then refuses the folder link that uv
; makes to its Python ("untrusted mount point", error 448). Every install without administrator rights stopped there
; in 2.1.2 (#344). It guards installers that run as an administrator, and this one never does
RedirectionGuard=no
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17134
; tray.ps1 holds this while it runs: installing and uninstalling ask to quit it first
AppMutex=Multi-MP3-tray-8080
OutputDir=..\dist
OutputBaseFilename=Multi-MP3-setup
SetupIconFile=..\static\icons\app.ico
UninstallDisplayIcon={app}\static\icons\app.ico
WizardStyle=modern

[InstallDelete]
; Files that a new version no longer has
Type: filesandordirs; Name: "{app}\src"
Type: filesandordirs; Name: "{app}\templates"
Type: filesandordirs; Name: "{app}\static"

[Files]
Source: "..\main.py"; DestDir: "{app}"
Source: "..\web_app.py"; DestDir: "{app}"
Source: "..\src\*"; DestDir: "{app}\src"; Flags: recursesubdirs; Excludes: "__pycache__"
Source: "..\templates\*"; DestDir: "{app}\templates"; Flags: recursesubdirs
Source: "..\static\*"; DestDir: "{app}\static"; Flags: recursesubdirs
Source: "..\pyproject.toml"; DestDir: "{app}"
Source: "..\uv.lock"; DestDir: "{app}"
Source: "..\requirements-spotdl.txt"; DestDir: "{app}"
Source: "..\README.md"; DestDir: "{app}"
Source: "..\LICENSE"; DestDir: "{app}"
Source: "..\.env-example"; DestDir: "{app}"
Source: "..\links.example.txt"; DestDir: "{app}"
Source: "..\Multi-MP3.cmd"; DestDir: "{app}"
Source: "..\setup.ps1"; DestDir: "{app}"
Source: "..\tray.ps1"; DestDir: "{app}"
Source: "..\web.ps1"; DestDir: "{app}"
Source: "..\schedule.ps1"; DestDir: "{app}"

[Icons]
Name: "{autoprograms}\Multi-MP3"; Filename: "{#Shell}"; Parameters: "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""{app}\tray.ps1"""; WorkingDir: "{app}"; IconFilename: "{app}\static\icons\app.ico"; Flags: runminimized

[Run]
Filename: "{app}\Multi-MP3.cmd"; Description: "Open Multi-MP3"; Flags: postinstall nowait skipifsilent shellexec runhidden; Check: IsSetUp

[UninstallRun]
Filename: "{#Shell}"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\schedule.ps1"" -Remove"; RunOnceId: "DailySync"; Flags: runhidden

[UninstallDelete]
; Never the music, and the list of playlists and the settings (links.txt, .env) stay too
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\.venv-spotdl"
Type: filesandordirs; Name: "{app}\.tools"
Type: filesandordirs; Name: "{app}\update"
Type: filesandordirs; Name: "{app}\src"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\multi_mp3.egg-info"
Type: files; Name: "{userstartup}\Multi-MP3.lnk"
Type: dirifempty; Name: "{app}"

[Code]
var
  MusicPage: TInputDirWizardPage;

function IsSetUp: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\.venv\Scripts\python.exe'));
end;

{ The same as in setup.ps1. OneDrive would upload every song }
function MusicFolder: String;
begin
  Result := ExpandConstant('{param:music}');
  if Result <> '' then
    Exit;
  Result := ExpandConstant('{userdocs}');
  if Pos('onedrive', Lowercase(Result)) > 0 then
    Result := ExpandConstant('{%USERPROFILE}\Music');
  Result := Result + '\Multi-MP3';
end;

procedure InitializeWizard;
begin
  MusicPage := CreateInputDirPage(wpSelectDir, 'Where should the music go?',
    'Each playlist gets a folder of its own in here.',
    'Uninstalling Multi-MP3 never touches this folder.', False, 'Multi-MP3');
  MusicPage.Add('');
  MusicPage.Values[0] := MusicFolder;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  { An update: the settings are there, with the folder in them }
  Result := (PageID = MusicPage.ID) and FileExists(AddBackslash(WizardDirValue) + '.env');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Music, Options: String;
  Code, Show: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;
  Music := MusicPage.Values[0];
  { "D:\" would take the closing quote with it }
  if Copy(Music, Length(Music), 1) = '\' then
    Music := Music + '.';
  Options := ' -Music "' + Music + '"';
  { An update by itself (#336) shows nothing }
  Show := SW_HIDE;
  if not WizardSilent then
  begin
    Options := Options + ' -Pause';
    Show := SW_SHOW;
  end;
  WizardForm.StatusLabel.Caption := 'Getting Python, spotdl and ffmpeg. This takes a few minutes…';
  repeat
    if Exec(ExpandConstant('{#Shell}'), '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\setup.ps1') + '"' + Options,
      ExpandConstant('{app}'), Show, ewWaitUntilTerminated, Code) and (Code = 0) then
      Exit;
  until SuppressibleMsgBox('Multi-MP3 isn''t complete yet: something it needs could not be installed. Is the internet working?' + #13#10#13#10 +
    'Try again now, or cancel and open Multi-MP3 later: it offers to finish this.', mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY;
end;
