; Inno Setup script for ULTRAVIS Windows Installer (outputs Output\setup.exe)
; Compile with: iscc installer.iss

#define MyAppName "ULTRAVIS"
#define RawVersion GetEnv("ULTRAVIS_VERSION")
#if RawVersion == ""
  #define MyAppVersion "1.0.0"
#else
  #define MyAppVersion RawVersion
#endif
#define RawPublisher GetEnv("ULTRAVIS_RELEASE_SOURCE")
#if RawPublisher == ""
  #define MyAppPublisher "ULTRAVIS"
#else
  #define MyAppPublisher RawPublisher
#endif
#define MyAppExeName "ULTRAVIS.exe"

[Setup]
; Stable AppId ensures future versions cleanly upgrade in-place over older installs.
AppId={{9F4C2E1A-8B7D-4A3F-9E5C-6D1A2B3C4D5E}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=Output
OutputBaseFilename=setup
SetupIconFile=config\jarvis.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Uninstallable=yes
CreateUninstallRegKey=yes
CloseApplications=force
RestartApplications=no
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 is the oldest Windows the bundled Python runtime can start on.
; Older systems get the message in [Code] below, not a DLL error at launch.
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startmenuicon"; Description: "Create a Start Menu shortcut"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Remove stale bundled internals before copying the new version so upgrades stay clean.
; User data (config\api_keys.json and memory\long_term.json) is intentionally preserved.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\ULTRAVIS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\config\jarvis.ico"; Tasks: startmenuicon
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"; Tasks: startmenuicon
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\config\jarvis.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
function InitializeSetup(): Boolean;
var
  Version: TWindowsVersion;
begin
  Result := True;
  GetWindowsVersionEx(Version);
  if Version.Major < 10 then
  begin
    MsgBox('ULTRAVIS needs a 64-bit Windows 10 or Windows 11 PC.' + #13#10 + #13#10 +
           'This PC runs an older Windows version, which the bundled Python' + #13#10 +
           'runtime cannot start on. Windows 7 and 8 are not supported.',
           mbError, MB_OK);
    Result := False;
  end;
end;
