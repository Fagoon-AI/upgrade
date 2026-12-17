; Upgrade for Windows: per-user installer (no admin rights needed).
; Built on Linux by desktop/build/build.sh with:
;   makensis -DVERSION=x.y.z -DSTAGE=<staged folder> -DOUTFILE=<setup.exe> installer.nsi

Unicode true
ManifestDPIAware true
; Not /SOLID: a solid block is staged in one file, which NSIS caps at 2 GB, and
; the payload is ~3.4 GB uncompressed (~1.5 GB compressed).
SetCompressor lzma
SetCompressorDictSize 64
RequestExecutionLevel user

!include "MUI2.nsh"
!include "LogicLib.nsh"

!define APPNAME "Upgrade"
!define PUBLISHER "Fagoon AI"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\FagoonUpgrade"

Name "${APPNAME}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\Upgrade"
InstallDirRegKey HKCU "Software\Fagoon\Upgrade" "InstallDir"
BrandingText "${APPNAME} ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "CompanyName" "${PUBLISHER}"
VIAddVersionKey "FileDescription" "${APPNAME} installer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Apache-2.0"

!define MUI_ICON "${STAGE}\launcher\upgrade.ico"
!define MUI_UNICON "${STAGE}\launcher\upgrade.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "This installs Upgrade, a self-hosted AI platform, on this computer.$\r$\n$\r$\nEverything runs locally: the database, the app, an AI model that runs inside Upgrade itself, and the assistant's speech. No Docker or internet connection is needed to use it.$\r$\n$\r$\nIt needs about 4.5 GB of disk space."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Start Upgrade now"
!define MUI_FINISHPAGE_RUN_FUNCTION StartApp
!define MUI_FINISHPAGE_TEXT "Upgrade is installed.$\r$\n$\r$\nStart it from the Start menu or the desktop shortcut. It opens in your browser at http://localhost:3000 and shows an icon in the system tray, where you can quit it.$\r$\n$\r$\nSign in with admin@fagoon.ai / adminpassword123."

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${STAGE}\LICENSE.txt"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; Stop a running copy (launcher, backend, frontend, Ollama, Postgres) that
; runs from the install folder, so its files can be replaced or removed.
!macro StopRunning DIR
  nsExec::Exec `powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Process | Where-Object { $$_.Path -and $$_.Path.StartsWith('${DIR}\', 'OrdinalIgnoreCase') } | Stop-Process -Force -ErrorAction SilentlyContinue"`
  Pop $0
  Sleep 1500
!macroend

Function StartApp
  ExecShell "" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\launcher\upgrade_desktop.py"'
FunctionEnd

Section "Upgrade" SecMain
  SectionIn RO
  !insertmacro StopRunning "$INSTDIR"

  ; Replace the program files wholesale; user data lives in %LOCALAPPDATA%\Upgrade.
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\frontend"
  RMDir /r "$INSTDIR\launcher"
  RMDir /r "$INSTDIR\companion"
  RMDir /r "$INSTDIR\whatsapp-bridge"
  ; Earlier versions ran the model with Ollama; the backend runs it itself now.
  RMDir /r "$INSTDIR\ollama"
  RMDir /r "$INSTDIR\models"
  Delete "$SMPROGRAMS\Upgrade\*.lnk"

  SetOutPath "$INSTDIR"
  File "${STAGE}\LICENSE.txt"
  File /r "${STAGE}\python"
  File /r "${STAGE}\app"
  File /r "${STAGE}\frontend"
  File /r "${STAGE}\node"
  File /r "${STAGE}\launcher"
  ; Live: the part that sees and controls this computer (desktop/native, and
  ; desktop/companion as the fallback).
  File /r "${STAGE}\companion"
  ; Links a WhatsApp account by QR code (whatsapp-bridge).
  File /r "${STAGE}\whatsapp-bridge"
  ; The model (GGUF) doesn't compress; storing it saves build and install time.
  SetCompress off
  File /r "${STAGE}\models"
  SetCompress auto

  WriteRegStr HKCU "Software\Fagoon\Upgrade" "InstallDir" "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall Upgrade.exe"

  ; Shortcuts start the launcher with the windowless Python.
  CreateDirectory "$SMPROGRAMS\Upgrade"
  CreateShortcut "$SMPROGRAMS\Upgrade\Upgrade.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\launcher\upgrade_desktop.py"' "$INSTDIR\launcher\upgrade.ico" 0 SW_SHOWNORMAL "" "Start Upgrade"
  CreateShortcut "$SMPROGRAMS\Upgrade\Connect Upgrade to Claude.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\launcher\upgrade_desktop.py" --connect-claude' "$INSTDIR\launcher\upgrade.ico" 0 SW_SHOWNORMAL "" "Let Claude Desktop use Upgrade (MCP)"
  CreateShortcut "$SMPROGRAMS\Upgrade\Uninstall Upgrade.lnk" "$INSTDIR\Uninstall Upgrade.exe"
  CreateShortcut "$DESKTOP\Upgrade.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\launcher\upgrade_desktop.py"' "$INSTDIR\launcher\upgrade.ico" 0 SW_SHOWNORMAL "" "Start Upgrade"

  ; Apps & features entry
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\launcher\upgrade.ico"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Uninstall Upgrade.exe"'
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "EstimatedSize" 4000000
SectionEnd

Section "Uninstall"
  !insertmacro StopRunning "$INSTDIR"

  Delete "$DESKTOP\Upgrade.lnk"
  RMDir /r "$SMPROGRAMS\Upgrade"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "Software\Fagoon\Upgrade"

  MessageBox MB_YESNO|MB_ICONQUESTION "Also delete your Upgrade data (database, settings and logs in $LOCALAPPDATA\Upgrade)?$\r$\n$\r$\nChoose No to keep it for a later reinstall." /SD IDNO IDNO keep
    RMDir /r "$LOCALAPPDATA\Upgrade"
  keep:
SectionEnd
