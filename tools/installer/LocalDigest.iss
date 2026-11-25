; LocalDigest 标准 Windows 安装包（Inno Setup 6.x）
; 阶段 13：在便携目录版之外，提供带安装向导/桌面快捷方式/卸载入口的安装包。
;
; 用法：
;   1. 先跑 .venv/Scripts/python.exe tools/build_release.py --version 0.3.0
;      得到 dist/LocalDigest_<日期>_v0.3.0/（exe + _internal/ + models/）
;   2. 用 Inno Setup 6 编译本脚本（Unicode 版）；
;      若产物目录名不同，改下面的 MyBuildDir。
;   3. 输出 dist/installer/LocalDigest_v0.3.0_Setup.exe

#define MyAppName "LocalDigest"
#define MyAppVersion "0.3.0"
#define MyAppPublisher "LocalDigest"
#define MyAppExeName "LocalDigest.exe"
; 产物目录：build_release.py 按日期命名，按实际情况修改
#define MyBuildDir "..\..\dist\LocalDigest_20261120_v0.3.0"

[Setup]
AppId={{8F3C1A72-5B49-4E2D-9A6F-1C7D0E8B4A31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
OutputDir=..\..\dist\installer
OutputBaseFilename=LocalDigest_v{#MyAppVersion}_Setup
; 安装包自身图标（指向源码树的图标资源）
SetupIconFile=..\..\localdigest\gui\qml\app.ico
; 微信取钥需管理员，与 LocalDigest.spec 的 uac_admin=True 一致
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#MyAppName} {#MyAppVersion}
DisableProgramGroupPage=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"

[Files]
Source: "{#MyBuildDir}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#MyBuildDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
; 随包模型（如放置了）；不强制存在
Source: "{#MyBuildDir}\models\*"; DestDir: "{app}\models"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 LocalDigest"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 卸载时删除运行时生成的数据（如需保留用户数据，删掉这两行）
Type: filesandordirs; Name: "{app}\data"
Type: filesandordirs; Name: "{app}\logs"
