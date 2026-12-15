; The CBL Stems installer for Windows (per user, no administrator needed).
; Built by packaging/build.py: makensis -DVERSION=.. -DVERSION4=.. -DFILES=.. -DICON=.. -DOUT=.. installer.nsi
Unicode true
!include "MUI2.nsh"

Name "CBL Stems ${VERSION}"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\CBL Stems"
RequestExecutionLevel user
SetCompressor /SOLID lzma
VIProductVersion "${VERSION4}"
VIAddVersionKey "ProductName" "CBL Stems"
VIAddVersionKey "FileDescription" "CBL Stems installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "CBL (non-commercial church use)"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_WELCOMEPAGE_TITLE "CBL Stems ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "Splits songs into vocals, bass, drums, guitar, piano and other on this computer, for practice and preparing songs.$\r$\n$\r$\nThe first start sets things up: it downloads Python and the audio packages (about 2.5 GB with an NVIDIA graphics card, 300 MB without), which takes 5-15 minutes. Its window shows the progress.$\r$\n$\r$\nUpdating? Press Quit in CBL Stems first. Your songs and models are kept."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\CBL Stems.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Start CBL Stems now"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\CBLStems"

Section "Install"
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\app"        ; the previous version's code
  File "${FILES}\uv.exe"
  File "${FILES}\CBL Stems.exe"
  File "${FILES}\icon.ico"
  File /r "${FILES}\app"
  ; Python itself, now (with progress here), so the first start has less to do. If there's no
  ; internet right now, the first start does it instead.
  DetailPrint "Downloading Python 3.13 for CBL Stems (about 30 MB)..."
  System::Call 'Kernel32::SetEnvironmentVariable(t "UV_PYTHON_PREFERENCE", t "only-managed")i'
  nsExec::ExecToLog '"$INSTDIR\uv.exe" python install 3.13'
  Pop $0
  StrCmp $0 "0" +2
    DetailPrint "Couldn't download Python now; CBL Stems will do it when it first starts."
  CreateShortcut "$SMPROGRAMS\CBL Stems.lnk" "$INSTDIR\CBL Stems.exe" "" "$INSTDIR\icon.ico"
  CreateShortcut "$DESKTOP\CBL Stems.lnk" "$INSTDIR\CBL Stems.exe" "" "$INSTDIR\icon.ico"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "CBL Stems"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "CBL"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\icon.ico"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  Delete "$SMPROGRAMS\CBL Stems.lnk"
  Delete "$DESKTOP\CBL Stems.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNINST_KEY}"
  MessageBox MB_YESNO|MB_ICONQUESTION "Also delete CBL Stems' Python setup and downloaded models ($LOCALAPPDATA\CBL Stems, several GB)?$\r$\n$\r$\nYour songs (Documents\CBL Stems) are kept either way." IDNO keep
    RMDir /r "$LOCALAPPDATA\CBL Stems"
  keep:
SectionEnd
