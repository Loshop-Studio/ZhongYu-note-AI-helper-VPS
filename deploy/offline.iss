#ifndef PackageDir
  #error Pass /DPackageDir=<directory containing all four edition installers>
#endif
#ifndef ReleaseVersion
  #error Pass /DReleaseVersion=<version without v>
#endif

[Setup]
AppName=中育云笔记 AI 助手
AppVersion={#ReleaseVersion}
VersionInfoVersion={#ReleaseVersion}
AppPublisher=nickfox395
MinVersion=6.1sp1
PrivilegesRequired=lowest
CreateAppDir=no
Uninstallable=no
CreateUninstallRegKey=no
DisableProgramGroupPage=yes
DisableWelcomePage=yes
DisableReadyPage=yes
DisableFinishedPage=yes
OutputDir={#PackageDir}
OutputBaseFilename=Setup
Compression=none
WizardStyle=modern

[Files]
Source: "{#PackageDir}\ZhongYuAI-Setup-x64.exe"; Flags: dontcopy
Source: "{#PackageDir}\ZhongYuAI-Setup-Win7-x86.exe"; Flags: dontcopy
Source: "{#PackageDir}\ZhongYuHub-Setup-x64.exe"; Flags: dontcopy
Source: "{#PackageDir}\ZhongYuHub-Setup-Win7-x86.exe"; Flags: dontcopy

[Messages]
SetupWindowTitle=中育云笔记 AI 助手 · 离线安装
ButtonInstall=开始安装(&I)
ButtonNext=下一步(&N) >
ButtonCancel=取消

[Code]
var
  EditionPage: TInputOptionWizardPage;

function VerifyOnly: Boolean;
begin
  Result := ExpandConstant('{param:VerifyOnly|0}') = '1';
end;

function InitializeSetup: Boolean;
var
  Edition: String;
begin
  Edition := Lowercase(ExpandConstant('{param:Edition|}'));
  Result := VerifyOnly or (Edition = 'personal') or (Edition = 'classroom') or
            ((Edition = '') and not WizardSilent);
  if not Result then
    Log('Specify /Edition=personal or /Edition=classroom for unattended installation.');
end;

procedure InitializeWizard;
begin
  EditionPage := CreateInputOptionPage(wpWelcome, '这台电脑给谁使用？',
    '请选择要安装或升级的版本。', '程序会自动选择适合这台 Windows 的安装包。',
    True, False);
  EditionPage.Add('个人电脑 · 一个中育账号，登录 Windows 后运行');
  EditionPage.Add('教室一体机 · 多个学生同时使用，开机自动运行');
  if Lowercase(ExpandConstant('{param:Edition|}')) = 'classroom' then
    EditionPage.SelectedValueIndex := 1
  else
    EditionPage.SelectedValueIndex := 0;
end;

function InstallerName(Classroom, Modern64: Boolean): String;
begin
  if Classroom then Result := 'ZhongYuHub' else Result := 'ZhongYuAI';
  if Modern64 then Result := Result + '-Setup-x64.exe'
  else Result := Result + '-Setup-Win7-x86.exe';
end;

procedure VerifyPayload(Classroom, Modern64: Boolean);
var
  Name: String;
begin
  Name := InstallerName(Classroom, Modern64);
  ExtractTemporaryFile(Name);
  Log('Payload SHA256 ' + Name + ' ' + GetSHA256OfFile(ExpandConstant('{tmp}\') + Name));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Name, Params, Verb: String;
  ExitCode: Integer;
  Classroom: Boolean;
  WindowsVersion: TWindowsVersion;
begin
  Result := '';
  if VerifyOnly then begin
    VerifyPayload(False, False);
    VerifyPayload(True, False);
    VerifyPayload(False, True);
    VerifyPayload(True, True);
    Exit;
  end;

  Classroom := EditionPage.SelectedValueIndex = 1;
  GetWindowsVersionEx(WindowsVersion);
  Name := InstallerName(Classroom, IsWin64 and (WindowsVersion.Major >= 10));
  ExtractTemporaryFile(Name);
  Params := '/SP- /NORESTART';
  if WizardSilent then Params := Params + ' /VERYSILENT /SUPPRESSMSGBOXES';
  if Classroom then Verb := 'runas' else Verb := 'open';
  if not ShellExec(Verb, ExpandConstant('{tmp}\') + Name, Params, '', SW_SHOWNORMAL,
                   ewWaitUntilTerminated, ExitCode) then
    Result := '无法启动安装程序。' + SysErrorMessage(ExitCode)
  else if ExitCode <> 0 then
    Result := Format('安装未完成（返回码 %d）。', [ExitCode]);
end;
