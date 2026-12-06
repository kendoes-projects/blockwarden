; Blockwarden for Windows: the setup program (Blockwarden-Setup-<version>.exe).
; Built by .github/workflows/windows-installer.yml (or build.ps1 on a Windows PC) with Inno Setup 6:
;   ISCC.exe /DAppVersion=0.10.0 /DBuildDir=<folder build.ps1 made> blockwarden.iss
;
; It installs Blockwarden with its own private copy of Python (nothing else needs installing), asks
; where to keep servers, which port to use and the first account, then sets up two background tasks
; that start with Windows and run as the signed-in user: "Blockwarden Helper" and "Blockwarden".

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef BuildDir
  #define BuildDir "build"
#endif

[Setup]
AppId={{6B2F7C1E-4A1D-4C55-9E2B-B10C4A7D3E21}
AppName=Blockwarden
AppVersion={#AppVersion}
AppVerName=Blockwarden {#AppVersion}
AppPublisher=The Blockwarden contributors
AppPublisherURL=https://github.com/kendoes-projects/blockwarden
AppSupportURL=https://github.com/kendoes-projects/blockwarden/issues
DefaultDirName={autopf}\Blockwarden
DisableProgramGroupPage=yes
DefaultGroupName=Blockwarden
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputBaseFilename=Blockwarden-Setup-{#AppVersion}
SetupIconFile=blockwarden.ico
UninstallDisplayIcon={app}\blockwarden.ico
UninstallDisplayName=Blockwarden
LicenseFile=..\..\..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
SetupLogging=yes

[Tasks]
Name: "firewall"; Description: "Let other computers on my home network reach Blockwarden and the game ports (Windows Firewall, private networks only)"
Name: "desktopicon"; Description: "Put a Blockwarden shortcut on the desktop"; Flags: unchecked

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "blockwarden.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "launcher.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "setup.ps1"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; old code is replaced as a whole on update (settings and servers live in the data folder, not here)
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\static"
Type: filesandordirs; Name: "{app}\helper"

[INI]
Filename: "{app}\Open Blockwarden.url"; Section: "InternetShortcut"; Key: "URL"; String: "http://localhost:{code:GetPort}/"
Filename: "{app}\Open Blockwarden.url"; Section: "InternetShortcut"; Key: "IconFile"; String: "{app}\blockwarden.ico"
Filename: "{app}\Open Blockwarden.url"; Section: "InternetShortcut"; Key: "IconIndex"; String: "0"

[Icons]
Name: "{group}\Open Blockwarden"; Filename: "{app}\Open Blockwarden.url"; IconFilename: "{app}\blockwarden.ico"
Name: "{group}\Blockwarden data folder"; Filename: "{code:GetDataDir}"
Name: "{group}\Uninstall Blockwarden"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Blockwarden"; Filename: "{app}\Open Blockwarden.url"; IconFilename: "{app}\blockwarden.ico"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; \
  Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup.ps1"" -AppDir ""{app}"" -DataDir ""{code:GetDataDir}"" -Port {code:GetPort} -PortRange {code:GetPortRange} -AccountFile ""{tmp}\account.txt"" {code:FirewallFlag}"; \
  StatusMsg: "Setting up the background tasks and starting Blockwarden…"; Flags: runhidden waituntilterminated
Filename: "http://localhost:{code:GetPort}/"; Description: "Open Blockwarden"; Flags: shellexec postinstall nowait skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\setup.ps1"" -AppDir ""{app}"" -Uninstall"; \
  Flags: runhidden waituntilterminated; RunOnceId: "RemoveBlockwardenTasks"

[UninstallDelete]
Type: files; Name: "{app}\Open Blockwarden.url"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\static"
Type: filesandordirs; Name: "{app}\helper"

[Messages]
FinishedLabel=Blockwarden is running. Open it, sign in and choose "Add a server".%n%nYour servers, worlds and backups are in the data folder you chose. Uninstalling Blockwarden leaves them there.

[Code]
var
  DataPage: TInputDirWizardPage;
  PortPage: TInputQueryWizardPage;
  AccountPage: TInputQueryWizardPage;

function IsUpdate(): Boolean;
begin
  Result := FileExists(AddBackslash(DataPage.Values[0]) + 'config\portal.db');
end;

procedure InitializeWizard;
begin
  DataPage := CreateInputDirPage(wpSelectDir, 'Where to keep your servers',
    'Servers, worlds, backups and Blockwarden''s settings go here.',
    'Pick a folder on a disk with plenty of space. It''s kept if you uninstall Blockwarden.', False, '');
  DataPage.Add('');
  DataPage.Values[0] := GetPreviousData('DataDir', 'C:\Blockwarden');

  PortPage := CreateInputQueryPage(DataPage.ID, 'Ports',
    'Which ports Blockwarden uses', 'The defaults are fine unless something else on this PC already uses them.');
  PortPage.Add('Port for Blockwarden''s web page:', False);
  PortPage.Add('Game ports new servers may use (from-to):', False);
  PortPage.Values[0] := GetPreviousData('Port', '8787');
  PortPage.Values[1] := GetPreviousData('PortRange', '25565-25600');

  AccountPage := CreateInputQueryPage(PortPage.ID, 'Your Blockwarden account',
    'The account you sign in to Blockwarden with', 'This is just for Blockwarden''s web page, not your Windows account. You can add accounts for friends later.');
  AccountPage.Add('Username:', False);
  AccountPage.Add('Password (at least 10 characters):', True);
  AccountPage.Add('Password again:', True);
  AccountPage.Values[0] := 'admin';
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'DataDir', DataPage.Values[0]);
  SetPreviousData(PreviousDataKey, 'Port', PortPage.Values[0]);
  SetPreviousData(PreviousDataKey, 'PortRange', PortPage.Values[1]);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = AccountPage.ID) and IsUpdate();
end;

function IsDigits(S: String): Boolean;
var
  I: Integer;
begin
  Result := Length(S) > 0;
  for I := 1 to Length(S) do
    if (S[I] < '0') or (S[I] > '9') then Result := False;
end;

function ValidPort(S: String): Boolean;
begin
  Result := IsDigits(S) and (Length(S) <= 5) and (StrToIntDef(S, 0) >= 1024) and (StrToIntDef(S, 0) <= 65535);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Dash: Integer;
  Name: String;
begin
  Result := True;
  if CurPageID = DataPage.ID then begin
    if Pos(' ', DataPage.Values[0]) > 0 then begin
      MsgBox('Please pick a folder without spaces in its path (for example C:\Blockwarden). Some Minecraft mod loaders can''t cope with spaces.', mbError, MB_OK);
      Result := False;
    end;
  end else if CurPageID = PortPage.ID then begin
    Dash := Pos('-', PortPage.Values[1]);
    if not ValidPort(PortPage.Values[0]) then begin
      MsgBox('The web page port must be a number from 1024 to 65535.', mbError, MB_OK);
      Result := False;
    end else if (Dash = 0) or not ValidPort(Copy(PortPage.Values[1], 1, Dash - 1)) or not ValidPort(Copy(PortPage.Values[1], Dash + 1, 5)) then begin
      MsgBox('Write the game ports like 25565-25600.', mbError, MB_OK);
      Result := False;
    end;
  end else if CurPageID = AccountPage.ID then begin
    Name := Trim(AccountPage.Values[0]);
    if (Length(Name) < 2) or (Length(Name) > 32) or (Pos(' ', Name) > 0) then begin
      MsgBox('Pick a username of 2 to 32 characters, without spaces.', mbError, MB_OK);
      Result := False;
    end else if Length(AccountPage.Values[1]) < 10 then begin
      MsgBox('Use a password of at least 10 characters.', mbError, MB_OK);
      Result := False;
    end else if AccountPage.Values[1] <> AccountPage.Values[2] then begin
      MsgBox('The two passwords don''t match.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  // Hand the first account to setup.ps1 in a file in Setup's private temporary folder (deleted
  // straight after use), never on a command line where other programs could see it.
  if (CurStep = ssInstall) and not IsUpdate() then
    SaveStringToFile(ExpandConstant('{tmp}\account.txt'), Trim(AccountPage.Values[0]) + #13#10 + AccountPage.Values[1] + #13#10, False);
end;

function GetDataDir(Param: String): String;
begin
  Result := RemoveBackslashUnlessRoot(DataPage.Values[0]);
end;

function GetPort(Param: String): String;
begin
  Result := PortPage.Values[0];
end;

function GetPortRange(Param: String): String;
begin
  Result := PortPage.Values[1];
end;

function FirewallFlag(Param: String): String;
begin
  if WizardIsTaskSelected('firewall') then Result := '-Firewall' else Result := '';
end;
