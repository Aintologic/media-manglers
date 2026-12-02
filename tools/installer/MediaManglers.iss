; Media Manglers: the per-user installer edition (installer plan, Stage 6).
;
; Compiled only by tools/installer/Build-MediaManglersRelease.ps1, with the pinned Inno Setup (build-tools.lock.json),
; from the same packaged application folder the portable ZIP is made from. The build passes every value below with /D.
;
; - Installs for the current Windows account only, with no administrator rights, always into
;   %LOCALAPPDATA%\Programs\Media Manglers. Nothing is added to PATH; no file types are claimed.
; - Update: run a newer installer over the top. Repair: run the same installer again. Before copying, Setup's own
;   [InstallDelete] removes the folders it owns, so files an older version left behind (stale compiled Python files
;   among them) never survive an update or a repair.
; - Setup asks for a running Media Manglers to be closed (the MediaManglers.Running lock every Media Manglers program
;   holds), at the start and again right before copying. It never closes it itself.
; - An older installer refuses to replace a newer installed version, in one sentence.
; - Uninstall removes the program and the downloaded add-ons, and keeps the settings and library unless the one
;   unticked box "Also remove my settings and library" is ticked; they then go to the Recycle Bin. Both steps run in
;   Media Manglers' own Python through its shared safe file helper (file-step), hidden. Recordings, outputs and the
;   Whisper models are never touched.
; - Inno Setup's own file steps (unpacking, copying, its uninstaller files, shortcuts) are the one accepted exception
;   to the app's file-step rules: when a file is held it offers Try again, Skip or Cancel, and running it again repairs.

#ifndef AppVersion
  #error AppVersion is set by the release build.
#endif
#ifndef FileVersion
  #error FileVersion is set by the release build.
#endif
#ifndef StageDir
  #error StageDir (the packaged application folder) is set by the release build.
#endif
#ifndef OutputDir
  #error OutputDir is set by the release build.
#endif
#ifndef OutputBaseName
  #error OutputBaseName is set by the release build.
#endif
#ifndef IconFile
  #error IconFile is set by the release build.
#endif
#ifndef TestBuild
  #define TestBuild 0
#endif
; SIGNING STEP B: off. The release build turns it on with -Sign once a signing certificate exists, passing /DSign=1 and
; the sign tool's command line (/Smmsign=...). Inno then signs Setup and its uninstaller while it compiles.
#ifndef Sign
  #define Sign 0
#endif

; The fixed identity that lets a newer installer find the installed one. Never change it.
#define AppGuid "8C0E0B5A-6F1D-4C3B-9E57-2A9D4E61B7C3"
; "{{" is Inno's way of writing one "{" in [Setup]: the id is {8C0E...}.
#define AppIdValue "{{" + AppGuid + "}"
#if TestBuild
  #define TitleNote " - Test build - not for public release"
#else
  #define TitleNote ""
#endif

[Setup]
AppId={#AppIdValue}
AppName=Media Manglers
AppVersion={#AppVersion}
AppVerName=Media Manglers {#AppVersion}{#TitleNote}
UninstallDisplayName=Media Manglers {#AppVersion}{#TitleNote}
AppPublisher=Media Manglers Contributors
AppPublisherURL=https://github.com/Aintologic/media-manglers
AppSupportURL=https://github.com/Aintologic/media-manglers/issues
AppCopyright=Copyright 2026 Media Manglers Contributors
VersionInfoVersion={#FileVersion}
VersionInfoProductName=Media Manglers
VersionInfoProductVersion={#FileVersion}
VersionInfoDescription=Media Manglers Setup{#TitleNote}
PrivilegesRequired=lowest
DefaultDirName={userpf}\Media Manglers
DisableDirPage=yes
DisableWelcomePage=yes
UsePreviousAppDir=no
AlwaysShowDirOnReadyPage=yes
DisableProgramGroupPage=yes
CloseApplications=no
RestartApplications=no
AppMutex=MediaManglers.Running
SetupArchitecture=x64
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
ChangesEnvironment=no
ChangesAssociations=no
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseName}
OutputManifestFile={#OutputBaseName}.manifest.txt
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\VideoManglerWorkbench.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
#if Sign
SignTool=mmsign
SignedUninstaller=yes
#else
SignedUninstaller=no
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
; Setup's title is "Setup - " and AppVerName (which carries the test-build note) while the welcome page is off; the
; uninstaller's title is built from AppName alone, so the note is added to it here.
UninstallAppFullTitle=%1 Uninstall{#TitleNote}
SetupAppRunningError=Media Manglers is running.%n%nClose every Media Manglers window and let its jobs finish, then click OK to continue, or Cancel to stop Setup. Setup does not close it for you, and nothing has been changed yet.
UninstallAppRunningError=Media Manglers is running.%n%nClose every Media Manglers window and let its jobs finish, then click OK to continue, or Cancel to stop. Nothing has been removed yet.
ConfirmUninstall=Remove %1 from this PC now?
UninstalledAll=%1 was removed from this PC.
UninstalledMost=%1 was removed from this PC.%n%nSome of its files could not be removed, because another program had them open. You can delete them yourself once that program lets go of them.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; The folders this installer owns, emptied before every update or repair copies the packaged application folder.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\python-core"
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\licenses"
Type: filesandordirs; Name: "{app}\glossaries"
; Inno Setup's own temporary copies (is-*.tmp) that an update cut short left beside the program, for example when
; another program (an antivirus scan) held a file Setup was replacing. Only Setup names files this way.
Type: files; Name: "{app}\is-*.tmp"

[UninstallDelete]
; The same leftovers, so that uninstalling leaves no program folder behind.
Type: files; Name: "{app}\is-*.tmp"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Video Mangler Workbench"; Filename: "{app}\VideoManglerWorkbench.exe"; WorkingDir: "{app}"; Comment: "Media Manglers"
Name: "{autodesktop}\Video Mangler Workbench"; Filename: "{app}\VideoManglerWorkbench.exe"; WorkingDir: "{app}"; Comment: "Media Manglers"; Tasks: desktopicon

[Run]
Filename: "{app}\VideoManglerWorkbench.exe"; Description: "{cm:LaunchProgram,Video Mangler Workbench}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
const
  RunningLock = 'MediaManglers.Running';
  ThisVersion = '{#AppVersion}';

var
  RemoveData: Boolean;
  UninstallReport: String;

{ Where Setup records the installed version (this installer's own uninstall entry, for the current account). }
function UninstallKey(): String;
begin
  Result := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + '{' + '{#AppGuid}' + '}_is1';
end;

{ Versions are compared number by number (0.12.0 is newer than 0.11.9); anything after a number is ignored. }
function NextVersionNumber(var Rest: String): Integer;
var
  P: Integer;
  Part: String;
begin
  P := Pos('.', Rest);
  if P = 0 then begin
    Part := Rest;
    Rest := '';
  end else begin
    Part := Copy(Rest, 1, P - 1);
    Rest := Copy(Rest, P + 1, Length(Rest));
  end;
  P := 1;
  while (P <= Length(Part)) and (Part[P] >= '0') and (Part[P] <= '9') do
    P := P + 1;
  Result := StrToIntDef(Copy(Part, 1, P - 1), 0);
end;

function CompareVersions(A, B: String): Integer;
var
  I, X, Y: Integer;
begin
  Result := 0;
  for I := 1 to 4 do begin
    X := NextVersionNumber(A);
    Y := NextVersionNumber(B);
    if X > Y then begin
      Result := 1;
      Exit;
    end;
    if X < Y then begin
      Result := -1;
      Exit;
    end;
  end;
end;

function InitializeSetup(): Boolean;
var
  Installed, Refusal: String;
begin
  Result := True;
  if RegQueryStringValue(HKCU, UninstallKey(), 'DisplayVersion', Installed) then begin
    Log('Installed version: ' + Installed + '; this installer: ' + ThisVersion);
    if CompareVersions(Installed, ThisVersion) > 0 then begin
      Refusal := 'A newer version of Media Manglers (' + Installed + ') is already installed; this installer has the older version ' + ThisVersion + ' and will not replace it.';
      Log(Refusal);
      SuppressibleMsgBox(Refusal, mbError, MB_OK, IDOK);
      Result := False;
    end;
  end;
end;

{ Asked again right before anything is changed: Media Manglers may have been started while the wizard was open. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  while CheckForMutexes(RunningLock) do begin
    Log('Media Manglers is running; asking for it to be closed.');
    if SuppressibleMsgBox(FmtMessage(SetupMessage(msgSetupAppRunningError), ['Media Manglers']), mbError, MB_OKCANCEL, IDCANCEL) <> IDOK then begin
      Result := 'Media Manglers is still running, so Setup changed nothing. Close Media Manglers, then run Setup again.';
      Exit;
    end;
  end;
end;

{ The uninstaller ---------------------------------------------------------------------------------------------------- }

function ParamGiven(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then
      Result := True;
end;

function ModelsFolder(): String;
begin
  Result := GetEnv('XDG_CACHE_HOME');
  if Result <> '' then
    Result := AddBackslash(Result) + 'whisper'
  else
    Result := ExpandConstant('{%USERPROFILE}') + '\.cache\whisper';
end;

function AddLabel(Form: TSetupForm; const Text: String; Top: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(Form);
  Result.Parent := Form;
  Result.Left := ScaleX(14);
  Result.Top := Top;
  Result.Width := Form.ClientWidth - ScaleX(28);
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.Caption := Text;
  Result.AdjustHeight();
end;

{ The one question: the program and its downloads are removed; the settings and library only when the box is ticked. }
function AskAboutData(): Boolean;
var
  Form: TSetupForm;
  Intro, Note: TNewStaticText;
  Box: TNewCheckBox;
  RemoveButton, CancelButton: TNewButton;
  W: Integer;
begin
  Form := CreateCustomForm(470, 230, False, True);
  try
    Form.Caption := 'Uninstall Media Manglers{#TitleNote}';
    Intro := AddLabel(Form, 'This removes Media Manglers and the speech-recognition files it downloaded. Your recordings, and the packages and videos Media Manglers made, are never touched. Your speech models stay in ' + ModelsFolder() + '.', ScaleY(14));
    Box := TNewCheckBox.Create(Form);
    Box.Parent := Form;
    Box.Left := ScaleX(14);
    Box.Top := Intro.Top + Intro.Height + ScaleY(14);
    Box.Width := Form.ClientWidth - ScaleX(28);
    Box.Height := ScaleY(20);
    Box.Caption := 'Also remove my settings and library';
    Box.Checked := False;
    Note := AddLabel(Form, 'Leave it unticked to keep them for a later install. Ticked, they go to the Recycle Bin, so you can still restore them.', Box.Top + Box.Height + ScaleY(6));
    RemoveButton := TNewButton.Create(Form);
    RemoveButton.Parent := Form;
    RemoveButton.Caption := 'Uninstall';
    RemoveButton.ModalResult := mrOk;
    RemoveButton.Default := True;
    CancelButton := TNewButton.Create(Form);
    CancelButton.Parent := Form;
    CancelButton.Caption := 'Cancel';
    CancelButton.ModalResult := mrCancel;
    CancelButton.Cancel := True;
    W := Form.CalculateButtonWidth([RemoveButton.Caption, CancelButton.Caption]);
    RemoveButton.Width := W;
    CancelButton.Width := W;
    RemoveButton.Height := ScaleY(23);
    CancelButton.Height := ScaleY(23);
    Form.ClientHeight := Note.Top + Note.Height + ScaleY(14 + 23 + 14);
    RemoveButton.Top := Form.ClientHeight - ScaleY(23 + 12);
    CancelButton.Top := RemoveButton.Top;
    CancelButton.Left := Form.ClientWidth - ScaleX(14) - W;
    RemoveButton.Left := CancelButton.Left - ScaleX(8) - W;
    Form.ActiveControl := RemoveButton;
    Result := Form.ShowModal() = mrOk;
    RemoveData := Box.Checked;
  finally
    Form.Free();
  end;
end;

function InitializeUninstall(): Boolean;
begin
  RemoveData := ParamGiven('/REMOVEDATA=1');
  if UninstallSilent then
    Result := True
  else
    Result := AskAboutData();
  Log('Also remove my settings and library: ' + IntToStr(Ord(RemoveData)));
end;

{ One file step in Media Manglers' own Python (pythonw: no window), through the shared safe file helper. Its answer, in
  plain words, is read back for the report. }
function RunFileStep(const Action: String): String;
var
  Python, MessageFile: String;
  Code, I: Integer;
  Lines: TArrayOfString;
begin
  Result := '';
  Python := ExpandConstant('{app}\runtime\python\pythonw.exe');
  MessageFile := ExpandConstant('{tmp}\file-step-' + Action + '.txt');
  if not FileExists(Python) then begin
    Result := 'Media Manglers'' own Python was missing, so this was not done: ' + Action + '.';
    Log(Result);
    Exit;
  end;
  if not Exec(Python, '-B -m media_manglers file-step ' + Action + ' --message-file "' + MessageFile + '"',
              ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, Code) then begin
    Result := 'Media Manglers'' own Python could not be started, so this was not done: ' + Action + ' (' + SysErrorMessage(Code) + ').';
    Log(Result);
    Exit;
  end;
  Log('file-step ' + Action + ' exit code ' + IntToStr(Code));
  if LoadStringsFromFile(MessageFile, Lines) then begin
    for I := 0 to GetArrayLength(Lines) - 1 do
      if Trim(Lines[I]) <> '' then begin
        Log('file-step ' + Action + ': ' + Lines[I]);
        Result := Result + Lines[I] + #13#10;
      end;
  end else
    Result := 'The step ' + Action + ' gave no answer (exit code ' + IntToStr(Code) + ').';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then begin
    { Before Inno removes the program, while Media Manglers' own Python is still there. }
    UninstallReport := RunFileStep('remove-addons');
    if RemoveData then
      UninstallReport := UninstallReport + RunFileStep('remove-data')
    else
      UninstallReport := UninstallReport + 'Your settings and library were kept: ' + ExpandConstant('{userappdata}') + '\MediaManglers and ' + ExpandConstant('{localappdata}') + '\MediaManglers.' + #13#10;
    UninstallReport := UninstallReport + 'Your speech models were kept in ' + ModelsFolder() + '. Your recordings and outputs were not touched.';
  end else if CurUninstallStep = usPostUninstall then begin
    Log(UninstallReport);
    if not UninstallSilent then
      MsgBox(UninstallReport, mbInformation, MB_OK);
  end;
end;
