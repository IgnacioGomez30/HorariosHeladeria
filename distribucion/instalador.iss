#ifndef AppVersion
  #error AppVersion debe identificar el build
#endif
#ifndef PayloadDir
  #error PayloadDir debe indicar el directorio de la aplicación empaquetada
#endif
#ifndef OutputDir
  #error OutputDir debe indicar el directorio de entrega
#endif

[Setup]
AppId={{1E753577-8FB2-43AE-A7E2-841F2594C8BE}
AppName=Horarios de la heladería
AppVersion={#AppVersion}
AppPublisher=Proyecto HorariosHeladeria
AppSupportURL=https://github.com/IgnacioGomez30/HorariosHeladeria
DefaultDirName={localappdata}\Programs\HorariosHeladeria
DefaultGroupName=Horarios de la heladería
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
PrivilegesRequired=lowest
UsePreviousAppDir=yes
UsePreviousTasks=yes
CloseApplications=yes
RestartApplications=no
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\HorariosHeladeria.exe
OutputBaseFilename=HorariosHeladeria-{#AppVersion}-Windows-x64
OutputDir={#OutputDir}

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; Flags: unchecked

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Horarios de la heladería"; Filename: "{app}\HorariosHeladeria.exe"
Name: "{group}\Instalación y recuperación"; Filename: "{app}\Guia.txt"
Name: "{userdesktop}\Horarios de la heladería"; Filename: "{app}\HorariosHeladeria.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\HorariosHeladeria.exe"; Description: "Abrir Horarios de la heladería"; Flags: nowait postinstall skipifsilent
