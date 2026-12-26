[Setup]
AppId=ZhongYuNoteHub
AppName=中育云笔记多账户管理台
AppVersion=2.8.0
AppPublisher=nickfox395
DefaultDirName={autopf}\ZhongYuHub
UsePreviousAppDir=no
DisableDirPage=yes
PrivilegesRequired=admin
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

[Files]
Source: "SetupHub.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\artifacts\{#Target}\ZhongYuHub\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{commonprograms}\中育云笔记多账户"; Filename: "{app}\ZhongYuHub.exe"; Parameters: "--open"
Name: "{commonprograms}\中育多账户首次设置"; Filename: "{app}\SetupHub.cmd"

[Run]
Filename: "{app}\ZhongYuHub.exe"; Parameters: "--open"; Description: "打开中育学习助手"; Flags: postinstall skipifsilent runascurrentuser

[UninstallRun]
Filename: "{sys}\schtasks.exe"; Parameters: "/End /TN ZhongYuHub"; Flags: runhidden
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ZhongYuHub /F"; Flags: runhidden

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer;
begin
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN ZhongYuHub', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;
procedure CurStepChanged(CurStep: TSetupStep);
var Code: Integer;
begin
  if CurStep = ssPostInstall then begin
    if not Exec(ExpandConstant('{app}\ZhongYuHub.exe'), '--install-boot "' + ExpandConstant('{%USERPROFILE}\.zhongyu-hub') + '"', '', SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
      RaiseException('开机任务注册失败或服务未就绪。请检查 ZhongYuHub 计划任务和端口 18766 后再覆盖安装。');
    DeleteFile(ExpandConstant('{userstartup}\中育云笔记多账户.lnk'));
  end;
end;
