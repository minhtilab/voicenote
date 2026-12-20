; VoiceNote Windows 10/11 Installer Script (Inno Setup 6+)
; Built automatically from Nuitka C++ standalone output in GitHub Actions

#ifndef MyAppVersion
  #define MyAppVersion "2.2.0"
#endif

#ifndef SourceDistDir
  #define SourceDistDir "..\dist\voicenote.dist"
#endif

#ifndef OutputInstallerDir
  #define OutputInstallerDir "..\dist\release"
#endif

#define MyAppName "VoiceNote"
#define MyAppPublisher "MinhtiLab"
#define MyAppURL "https://minhtilab.com"
#define MyAppRepoURL "https://github.com/minhtilab/voicenote"
#define MyAppExeName "VoiceNote.exe"

[Setup]
AppId={{7B2E8A91-4C5D-4F3B-9E12-8D6C3A4F9021}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppRepoURL}/issues
AppUpdatesURL={#MyAppRepoURL}/releases
DefaultDirName={autopf}\{#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
LicenseFile=..\LICENSE
SetupIconFile=..\voicenote.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
OutputDir={#OutputInstallerDir}
OutputBaseFilename=VoiceNote_Setup_v{#MyAppVersion}_win64
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
#if VER >= EncodeVer(6, 3, 0, 0)
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#else
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Launch VoiceNote automatically when Windows starts"; GroupDescription: "Startup options:"; Flags: unchecked

[Files]
Source: "{#SourceDistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Comment: "Ultra-Lightweight Bilingual Voice Sticky Notes"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon; Comment: "Ultra-Lightweight Bilingual Voice Sticky Notes"

[Registry]
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "VoiceNote"; ValueData: """{app}\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
const
  WM_APP_SHUTDOWN_APP = $802C;
  TRAY_IPC_WINDOW_TITLE = 'VoiceNote_TrayIPC_v2';

procedure RequestGracefulVoiceNoteQuit();
var
  Wnd: HWND;
  Tries: Integer;
begin
  Wnd := FindWindowByWindowName(TRAY_IPC_WINDOW_TITLE);
  if Wnd <> 0 then
  begin
    PostMessage(Wnd, WM_APP_SHUTDOWN_APP, 0, 0);
    Tries := 0;
    while (FindWindowByWindowName(TRAY_IPC_WINDOW_TITLE) <> 0) and (Tries < 35) do
    begin
      Sleep(100);
      Tries := Tries + 1;
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  RequestGracefulVoiceNoteQuit();
end;

function InitializeUninstall(): Boolean;
begin
  RequestGracefulVoiceNoteQuit();
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  RegVal: String;
  AppExe: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    AppExe := LowerCase(ExpandConstant('{app}\{#MyAppExeName}'));
    if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'VoiceNote', RegVal) then
    begin
      if Pos(AppExe, LowerCase(RegVal)) > 0 then
        RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'VoiceNote');
    end;
  end;
end;
