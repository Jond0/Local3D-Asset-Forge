; Installateur Windows de Local3D Asset Forge (Inno Setup 6).
; Construction : scripts\build_installer.ps1  (PyInstaller puis ISCC, version lue dans app/core/version.py)
; Installation par utilisateur (sans droits administrateur) ; la config et les projets ne sont jamais supprimés.
; L'IA locale (ComfyUI + modèles, ~25 Go) n'est pas dans ce fichier : l'application la télécharge à la fin
; (Local3DAssetForge.exe --install-ai), après contrôle du matériel.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\Local3DAssetForge"
#endif
#define AppName "Local3D Asset Forge"
#define AppExe "Local3DAssetForge.exe"

[Setup]
AppId={{3253A15C-87F3-48E2-ABFD-D50ED4474A17}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Local3D
DefaultDirName={autopf}\Local3D Asset Forge
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Local3D-Setup-{#AppVersion}
SetupIconFile=icon.ico
WizardImageFile=wizard_large.bmp
WizardSmallImageFile=wizard_small.bmp
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le Bureau"; GroupDescription: "Raccourcis :"
Name: "ailocal"; Description: "Sur cet ordinateur : installer ComfyUI et les modèles (~25 Go ; carte NVIDIA 8 Go minimum)"; GroupDescription: "Où tournera l'IA (génération 3D) ?"; Flags: exclusive
Name: "remote"; Description: "Sur un autre ordinateur (ex. un ordinateur plus puissant), à la maison ou à distance via Tailscale"; GroupDescription: "Où tournera l'IA (génération 3D) ?"; Flags: exclusive unchecked
Name: "ailater"; Description: "Choisir plus tard (Paramètres de l'application)"; GroupDescription: "Où tournera l'IA (génération 3D) ?"; Flags: exclusive unchecked
Name: "blender"; Description: "Installer Blender 5.2 (nécessaire au traitement du maillage ; via winget, ~400 Mo)"; GroupDescription: "Composants :"; Check: not BlenderInstalled
Name: "tailscale"; Description: "Installer Tailscale (réseau privé pour joindre l'autre ordinateur ; via winget)"; GroupDescription: "Composants :"; Check: not TailscaleInstalled; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "guide_acces_distant.html"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD_PARTY_LICENSES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Installer ou compléter l'IA sur cet ordinateur"; Filename: "{app}\{#AppExe}"; Parameters: "--install-ai"
Name: "{group}\Guide - utiliser l'IA de l'autre ordinateur"; Filename: "{app}\guide_acces_distant.html"
Name: "{group}\Désinstaller {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "winget"; Parameters: "install -e --id BlenderFoundation.Blender --accept-source-agreements --accept-package-agreements"; StatusMsg: "Installation de Blender (une confirmation Windows peut s'afficher)…"; Flags: waituntilterminated; Tasks: blender
Filename: "winget"; Parameters: "install -e --id Tailscale.Tailscale --accept-source-agreements --accept-package-agreements"; StatusMsg: "Installation de Tailscale (une confirmation Windows peut s'afficher)…"; Flags: waituntilterminated; Tasks: tailscale
Filename: "{app}\{#AppExe}"; Parameters: "--use-remote ""{code:RemoteUrl}"""; StatusMsg: "Configuration de l'IA de l'autre ordinateur…"; Flags: runhidden waituntilterminated; Tasks: remote
Filename: "{app}\{#AppExe}"; Parameters: "--install-ai"; Description: "Installer l'IA maintenant (téléchargement de ComfyUI et des modèles, puis ouverture de l'application)"; Flags: postinstall nowait skipifsilent; Tasks: ailocal
Filename: "{app}\guide_acces_distant.html"; Description: "Lire le guide « utiliser l'IA d'un autre ordinateur »"; Flags: postinstall shellexec skipifsilent unchecked; Tasks: remote
Filename: "{app}\{#AppExe}"; Description: "Lancer {#AppName}"; Flags: postinstall nowait skipifsilent; Tasks: not ailocal

[Code]
var
  RemotePage: TInputQueryWizardPage;
  TasksPreset: Boolean;
  GpuName: String;
  GpuVramMiB, GpuDriverMajor: Integer;

function BlenderInstalled: Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if FindFirst(ExpandConstant('{commonpf64}\Blender Foundation\Blender 5.*'), FindRec) then
  begin
    Result := True;
    FindClose(FindRec);
  end;
end;

function TailscaleInstalled: Boolean;
begin
  Result := FileExists(ExpandConstant('{commonpf64}\Tailscale\tailscale.exe'));
end;

{ Valeur de comfyui_root dans la config machine (simple lecture de ligne) ; '' si absente }
function ConfiguredComfyUIRoot: String;
var
  Lines: TArrayOfString;
  I, P: Integer;
  L: String;
begin
  Result := '';
  if not LoadStringsFromFile(ExpandConstant('{userappdata}\Local3DAssetForge\config.toml'), Lines) then Exit;
  for I := 0 to GetArrayLength(Lines) - 1 do
  begin
    L := Trim(Lines[I]);
    if Pos('comfyui_root', L) = 1 then
    begin
      P := Pos('=', L);
      if P > 0 then
      begin
        L := Trim(Copy(L, P + 1, Length(L)));
        StringChangeEx(L, '"', '', True);
        StringChangeEx(L, '''', '', True);
        StringChangeEx(L, '/', '\', True);
        StringChangeEx(L, '\\', '\', True);
        Result := L;
      end;
      Exit;
    end;
  end;
end;

function LocalComfyUIInstalled: Boolean;
var
  Cfg: String;
begin
  Result := DirExists(ExpandConstant('{localappdata}\Local3D\ComfyUI_windows_portable'));
  if not Result then
  begin
    Cfg := ConfiguredComfyUIRoot;
    Result := (Cfg <> '') and DirExists(Cfg);
  end;
end;

{ Carte NVIDIA via nvidia-smi (installé avec le pilote) : « nom, Mio, version du pilote » }
procedure DetectGpu;
var
  Tmp, Line, Rest: String;
  Lines: TArrayOfString;
  Code, P: Integer;
begin
  GpuName := '';
  GpuVramMiB := 0;
  GpuDriverMajor := 0;
  Tmp := ExpandConstant('{tmp}\l3d_gpu.txt');
  if not Exec(ExpandConstant('{cmd}'), '/C nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits > "' + Tmp + '" 2>nul',
              '', SW_HIDE, ewWaitUntilTerminated, Code) then Exit;
  if (Code <> 0) or not LoadStringsFromFile(Tmp, Lines) then Exit;
  if GetArrayLength(Lines) = 0 then Exit;
  Line := Lines[0];
  P := Pos(',', Line);
  if P = 0 then Exit;
  GpuName := Trim(Copy(Line, 1, P - 1));
  Rest := Copy(Line, P + 1, Length(Line));
  P := Pos(',', Rest);
  if P = 0 then Exit;
  GpuVramMiB := StrToIntDef(Trim(Copy(Rest, 1, P - 1)), 0);
  Rest := Trim(Copy(Rest, P + 1, Length(Rest)));
  P := Pos('.', Rest);
  if P > 0 then Rest := Copy(Rest, 1, P - 1);
  GpuDriverMajor := StrToIntDef(Rest, 0);
end;

{ Raisons pour lesquelles l'IA locale sera inutilisable ('' = configuration suffisante) }
function GpuProblems: String;
begin
  Result := '';
  if GpuName = '' then
    Result := '- aucune carte graphique NVIDIA détectée' + #13#10
  else
  begin
    if GpuVramMiB < 7680 then
      Result := Result + '- ' + GpuName + ' : ' + IntToStr(GpuVramMiB div 1024) + ' Go de mémoire vidéo (8 Go minimum)' + #13#10;
    if (GpuDriverMajor > 0) and (GpuDriverMajor < 580) then
      Result := Result + '- pilote NVIDIA ' + IntToStr(GpuDriverMajor) + ' trop ancien (580 ou plus récent)' + #13#10;
  end;
end;

function MinimumText: String;
begin
  Result := 'Configuration minimum pour l''IA sur cet ordinateur :' + #13#10 +
    '- carte NVIDIA RTX (série 20 ou plus récente), 8 Go de mémoire vidéo (12 Go recommandés)' + #13#10 +
    '- pilote NVIDIA 580 ou plus récent' + #13#10 +
    '- 16 Go de mémoire vive (32 Go recommandés)' + #13#10 +
    '- environ 40 Go libres et une connexion Internet';
end;

function RemoteUrl(Param: String): String;
begin
  Result := Trim(RemotePage.Values[0]);
end;

procedure InitializeWizard;
begin
  DetectGpu;
  RemotePage := CreateInputQueryPage(wpSelectTasks, 'IA sur un autre ordinateur',
    'Adresse du ComfyUI de l''autre ordinateur',
    'Les générations seront calculées par l''autre ordinateur (sa carte graphique), via Tailscale. ' +
    'Saisissez son adresse Tailscale (100.x.y.z), affichée dans ses Paramètres quand « Partager » est coché. ' +
    'Modifiable plus tard dans Paramètres › « Où tourne l''IA ? ».');
  RemotePage.Add('Adresse (ex. mon-pc:8188) :', False);
  RemotePage.Values[0] := GetPreviousData('RemoteUrl', '');
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'RemoteUrl', RemoteUrl(''));
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  { choix par défaut selon le matériel : carte suffisante → IA locale, sinon → autre ordinateur }
  if (CurPageID = wpSelectTasks) and not TasksPreset then
  begin
    TasksPreset := True;
    if LocalComfyUIInstalled then
      WizardSelectTasks('ailater')
    else if GpuProblems <> '' then
    begin
      WizardSelectTasks('remote');
      if not TailscaleInstalled then
        WizardSelectTasks('tailscale');
    end;
  end;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = RemotePage.ID) and not WizardIsTaskSelected('remote');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Problems: String;
begin
  Result := True;
  if (CurPageID = wpSelectTasks) and WizardIsTaskSelected('ailocal') then
  begin
    Problems := GpuProblems;
    if Problems <> '' then
      Result := MsgBox('Cet ordinateur n''a pas la configuration minimum : l''IA installée ici sera inutilisable ' +
        '(les générations 3D échoueront).' + #13#10#13#10 + Problems + #13#10 + MinimumText + #13#10#13#10 +
        'Conseil : choisissez plutôt « Sur un autre ordinateur ».' + #13#10#13#10 +
        'Installer quand même l''IA sur cet ordinateur ?', mbError, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  end;
  if (CurPageID = RemotePage.ID) and (RemoteUrl('') = '') then
  begin
    MsgBox('Indiquez l''adresse de l''autre ordinateur (ex. mon-pc:8188).', mbError, MB_OK);
    Result := False;
  end;
end;
