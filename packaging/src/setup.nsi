Target amd64-unicode
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID lzma
!include "MUI2.nsh"
!define PROD "Mimovira"
!define APPKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Mimovira"
Name "Mimovira 0.1.0"
OutFile "output/Mimovira-0.1.0-Setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\Mimovira"
BrandingText "Mimovira Project"
VIProductVersion "0.1.0.0"
VIAddVersionKey /LANG=1033 "ProductName" "Mimovira"
VIAddVersionKey /LANG=1033 "CompanyName" "Mimovira Project"
VIAddVersionKey /LANG=1033 "FileDescription" "Mimovira Setup"
VIAddVersionKey /LANG=1033 "FileVersion" "0.1.0"
VIAddVersionKey /LANG=1033 "ProductVersion" "0.1.0"
VIAddVersionKey /LANG=1033 "LegalCopyright" "Copyright 2026 wangkaxds and contributors"
!define MUI_ICON "src/Mimovira.ico"
!define MUI_UNICON "src/Mimovira.ico"
!define MUI_WELCOMEPAGE_TITLE "Install Mimovira"
!define MUI_WELCOMEPAGE_TEXT "Mimovira 0.1.0  /  Windows x64$\r$\n$\r$\nFace tracking for VTube Studio using Live Link Face.$\r$\n$\r$\nSetup installs the app for your Windows account and adds it to the Start menu. Python is included.$\r$\n$\r$\nClose any running copy before updating."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\Mimovira.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Launch Mimovira"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "Mimovira will be removed from this account. Settings and phone approvals will remain in the data folder."
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
Section "Mimovira"
  SetShellVarContext current
  SetRegView 64
  SetOutPath "$INSTDIR"
  SetOverwrite on
  File /r "dist/Mimovira/*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\Mimovira.lnk" "$INSTDIR\Mimovira.exe"
  WriteRegStr HKCU "${APPKEY}" "DisplayName" "Mimovira"
  WriteRegStr HKCU "${APPKEY}" "DisplayVersion" "0.1.0"
  WriteRegStr HKCU "${APPKEY}" "Publisher" "Mimovira Project"
  WriteRegStr HKCU "${APPKEY}" "DisplayIcon" "$INSTDIR\Mimovira.exe"
  WriteRegStr HKCU "${APPKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${APPKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${APPKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${APPKEY}" "NoRepair" 1
SectionEnd
Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  ReadRegStr $0 HKCU "${APPKEY}" "InstallLocation"
  StrCmp $0 "$INSTDIR" +2
  Abort "Mimovira installation folder does not match the registered location."
  Delete "$SMPROGRAMS\Mimovira.lnk"
  !include "uninstall.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  DeleteRegKey HKCU "${APPKEY}"
  RMDir "$INSTDIR"
SectionEnd
