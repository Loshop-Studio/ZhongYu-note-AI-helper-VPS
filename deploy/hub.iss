[Setup]
AppId=ZhongYuNoteHub
AppName=中育云笔记多账户管理台
AppVersion=2.5.0
AppPublisher=nickfox395
DefaultDirName={localappdata}\Programs\ZhongYuHub
PrivilegesRequired=lowest
#ifdef Legacy
#define Target "Win7-x86"
MinVersion=6.1sp1
#else
#define Target "x64"
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#endif
OutputDir=..\artifacts
OutputBaseFilename=ZhongYuHub-Setup-{#Target}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\ZhongYuHub.exe

[Tasks]
Name: "startup"; Description: "登录 Windows 后自动启动"; Flags: unchecked

[Files]
Source: "..\artifacts\{#Target}\ZhongYuHub\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\中育云笔记多账户"; Filename: "{app}\ZhongYuHub.exe"
Name: "{userstartup}\中育云笔记多账户"; Filename: "{app}\ZhongYuHub.exe"; Parameters: "--background"; Tasks: startup; Flags: runminimized

[Run]
Filename: "{app}\ZhongYuHub.exe"; Description: "启动助手并打开管理台"; Flags: nowait postinstall skipifsilent
