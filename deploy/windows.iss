[Setup]
AppId=ZhongYuNoteAI
AppName=中育云笔记 AI 助手
AppVersion=2.3.2
AppPublisher=nickfox395
DefaultDirName={localappdata}\Programs\ZhongYuAI
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\artifacts
OutputBaseFilename=ZhongYuAI-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\ZhongYuAI.exe

[Tasks]
Name: "startup"; Description: "登录 Windows 后自动启动"; Flags: unchecked

[Files]
Source: "..\artifacts\ZhongYuAI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\中育云笔记 AI"; Filename: "{app}\ZhongYuAI.exe"
Name: "{userstartup}\中育云笔记 AI"; Filename: "{app}\ZhongYuAI.exe"; Parameters: "--background"; Tasks: startup; Flags: runminimized

[Run]
Filename: "{app}\ZhongYuAI.exe"; Description: "启动助手并打开管理台"; Flags: nowait postinstall skipifsilent
