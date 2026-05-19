[Setup]
; App Information
AppName=Voelori
AppVersion=1.8.0
AppPublisher=Voelori
AppPublisherURL=https://voelori.online

; Installation Directory (Standard Windows Program Files)
DefaultDirName={autopf}\Voelori
DisableProgramGroupPage=yes

; Output settings
OutputDir=C:\Users\mat76\OneDrive\Documents\Voelori\InstallerOutput
OutputBaseFilename=Voelori_Setup_v1.8
Compression=lzma2/ultra64
SolidCompression=yes

; Icons (Replace with your actual .ico path)
SetupIconFile=C:\Users\mat76\OneDrive\Documents\Voelori\V\Voelori_Ico.ico
UninstallDisplayIcon={app}\Voelori.exe

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Scoops up the executable
Source: "C:\Users\mat76\OneDrive\Documents\Voelori\V\dist\Voelori\Voelori.exe"; DestDir: "{app}"; Flags: ignoreversion
; Scoops up all dependent DLLs, terminal runtime files, and model support files created by PyInstaller
Source: "C:\Users\mat76\OneDrive\Documents\Voelori\V\dist\Voelori\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; Start Menu Shortcut
Name: "{autoprograms}\Voelori"; Filename: "{app}\Voelori.exe"; IconFilename: "{app}\Voelori.exe"
; Desktop Shortcut
Name: "{autodesktop}\Voelori"; Filename: "{app}\Voelori.exe"; Tasks: desktopicon; IconFilename: "{app}\Voelori.exe"

[Run]
; Gives the user a checkbox to launch the app immediately after installing
Filename: "{app}\Voelori.exe"; Description: "{cm:LaunchProgram,Voelori}"; Flags: nowait postinstall skipifsilent
