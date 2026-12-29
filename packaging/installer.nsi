Unicode true
RequestExecutionLevel user
Name "Miftah"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\AIStudyAssistant"
SetCompressor zlib
ShowInstDetails show
ShowUninstDetails show
VIProductVersion "0.1.0.0"
VIAddVersionKey "ProductName" "Miftah"
VIAddVersionKey "FileDescription" "Miftah per-user installer"
VIAddVersionKey "FileVersion" "0.1.0"
VIAddVersionKey "LegalCopyright" "See bundled notices"

!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "${CLEANUP}"
!define Registration "Software\Microsoft\Windows\CurrentVersion\Uninstall\AIStudyAssistant"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "Install Miftah for this account. Close any running copy before upgrading. Documents and settings remain in your local library."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\app\Miftah.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "This application requires 64-bit Windows." /SD IDOK
    Abort
  ${EndIf}
  SetRegView 64
  ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full" "Release"
  ${If} $0 < 528040
    MessageBox MB_ICONSTOP "Install .NET Framework 4.8 or later before continuing." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "Miftah"
  SetShellVarContext current
  IfFileExists "$INSTDIR\Uninstall.exe" existing
  IfFileExists "$INSTDIR\*.*" conflict stage
existing:
  StrCpy $1 "Miftah.exe"
  IfFileExists "$INSTDIR\app\Miftah.exe" +3
  StrCpy $1 "AIStudyAssistant.exe"
  IfFileExists "$INSTDIR\app\AIStudyAssistant.exe" 0 conflict
  IfFileExists "$INSTDIR\app\backend\AIStudyBackend.exe" 0 conflict
  ClearErrors
  FileOpen $0 "$INSTDIR\app\$1" a
  IfErrors locked
  FileClose $0
  FileOpen $0 "$INSTDIR\app\backend\AIStudyBackend.exe" a
  IfErrors locked
  FileClose $0
stage:
  IfFileExists "$INSTDIR\.previous\*.*" conflict
  IfFileExists "$INSTDIR\.staging\*.*" conflict
  SetOutPath "$INSTDIR\.staging"
  File /r "${PAYLOAD}\*.*"
  SetOutPath "$INSTDIR"
  ClearErrors
  IfFileExists "$INSTDIR\app\*.*" 0 commit
  Rename "$INSTDIR\app" "$INSTDIR\.previous"
  IfErrors locked
commit:
  Rename "$INSTDIR\.staging" "$INSTDIR\app"
  IfErrors rollback
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  Delete "$INSTDIR\.previous\AIStudyAssistant.exe"
  !insertmacro CleanPayload "$INSTDIR\.previous"
  ; Only the default per-user install registers system integration. An
  ; isolated /D= location is usable for validation without changing HKCU.
  ${If} $INSTDIR == "$LOCALAPPDATA\Programs\AIStudyAssistant"
    Delete "$SMPROGRAMS\AI Study Assistant.lnk"
    CreateShortcut "$SMPROGRAMS\Miftah.lnk" "$INSTDIR\app\Miftah.exe"
    WriteRegStr HKCU "${Registration}" "DisplayName" "Miftah"
    WriteRegStr HKCU "${Registration}" "DisplayVersion" "0.1.0"
    WriteRegStr HKCU "${Registration}" "DisplayIcon" "$INSTDIR\app\Miftah.exe"
    WriteRegStr HKCU "${Registration}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${Registration}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegDWORD HKCU "${Registration}" "NoModify" 1
    WriteRegDWORD HKCU "${Registration}" "NoRepair" 1
  ${EndIf}
  Goto finish
rollback:
  Rename "$INSTDIR\.previous" "$INSTDIR\app"
locked:
  MessageBox MB_ICONSTOP "Close the app and retry. Setup could not update the program files." /SD IDOK
  Abort
conflict:
  MessageBox MB_ICONSTOP "Setup found an unexpected installation folder. Check its contents before retrying." /SD IDOK
  Abort
finish:
SectionEnd

Section "Uninstall"
  SetRegView 64
  SetShellVarContext current
  IfFileExists "$INSTDIR\app\Miftah.exe" 0 invalid
  ClearErrors
  FileOpen $0 "$INSTDIR\app\Miftah.exe" a
  IfErrors invalid
  FileClose $0
  FileOpen $0 "$INSTDIR\app\backend\AIStudyBackend.exe" a
  IfErrors invalid
  FileClose $0
  !insertmacro CleanPayload "$INSTDIR\app"
  ${If} $INSTDIR == "$LOCALAPPDATA\Programs\AIStudyAssistant"
    Delete "$SMPROGRAMS\Miftah.lnk"
    DeleteRegKey HKCU "${Registration}"
  ${EndIf}
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Goto finish
invalid:
  MessageBox MB_ICONSTOP "Close Miftah and check the installation directory." /SD IDOK
  Abort
finish:
SectionEnd
