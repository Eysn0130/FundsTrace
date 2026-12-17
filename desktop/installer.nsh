; Adapted from Analytix build/standard-win-installer.nsh.
; Copyright 2026 Guoqin He (GitHub: Eysn0130)
; Licensed under the Apache License, Version 2.0. See licenses/Apache-2.0.txt.
; FundsTrace modifications (2026-10-15): retain the per-user identity and normal
; NSIS UI, report the installed version, and replace forced process termination
; with install-directory-scoped normal window closing and a retry/cancel gate.

!include "LogicLib.nsh"
!include "FileFunc.nsh"

!ifndef BUILD_UNINSTALLER
  Var FundsTraceInstalledVersion
  Var FundsTraceWelcomeText
!endif
Var FundsTraceInstallerCheckRoot
Var FundsTraceInstallerCheckedRegisteredRoot
Var FundsTraceInstallerStopResult
Var FundsTraceInstallerFailureMessage

!macro customInit
  ${if} ${isForAllUsers}
    DetailPrint "FundsTrace supports installation for the current user only."
    SetErrorLevel 2
    Quit
  ${endif}
  !insertmacro setInstallModePerUser
  ReadRegStr $FundsTraceInstalledVersion HKCU "${UNINSTALL_REGISTRY_KEY}" DisplayVersion
  ${if} $FundsTraceInstalledVersion == ""
    StrCpy $FundsTraceWelcomeText "Install FundsTrace ${VERSION} for the current Windows user.$\r$\n$\r$\nCase data is stored separately in your AppData folder. Uninstalling retains it by default."
  ${else}
    StrCpy $FundsTraceWelcomeText "FundsTrace $FundsTraceInstalledVersion is installed for this Windows user.$\r$\n$\r$\nContinue to replace it with FundsTrace ${VERSION}. Close any active work before continuing. Your case data and settings are retained."
    DetailPrint "Detected FundsTrace $FundsTraceInstalledVersion; installing ${VERSION}."
  ${endif}
!macroend

!macro customWelcomePage
  !insertmacro skipPageIfUpdated
  !define MUI_WELCOMEPAGE_TITLE "FundsTrace ${VERSION}"
  !define MUI_WELCOMEPAGE_TEXT "$FundsTraceWelcomeText"
  !insertmacro MUI_PAGE_WELCOME
!macroend

; The assisted template calls this for both installer and uninstaller UI.
!macro customInstallMode
  StrCpy $isForceCurrentInstall "1"
  StrCpy $isForceMachineInstall "0"
!macroend

!macro customUnInit
  ${if} ${isForAllUsers}
    DetailPrint "FundsTrace supports uninstallation for the current user only."
    SetErrorLevel 2
    Quit
  ${endif}
  !insertmacro setInstallModePerUser
!macroend

; electron-builder 26.15.3 inserts this before replacing an old installation,
; and in un.checkAppRunning before an interactive or silent uninstall removes
; files. The uninstaller process itself is excluded by PID, never by image name.
!macro customCheckAppRunning
  InitPluginsDir
  File /oname=$PLUGINSDIR\funds-trace-installer-processes.ps1 "${PROJECT_DIR}\installer-processes.ps1"
  ; The default NSIS process is 32-bit. Native PowerShell can inspect the x64
  ; Electron process Path before sending it a normal window-close request.
  IfFileExists "$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe" 0 +2
    StrCpy $PowerShellPath "$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
  System::Call 'kernel32::GetCurrentProcessId() i .r0'
  System::Call 'kernel32::SetEnvironmentVariable(t, t)i ("FUNDS_TRACE_INSTALLER_SELF_PID", "$0").r1'
  StrCpy $FundsTraceInstallerCheckRoot $INSTDIR
  StrCpy $FundsTraceInstallerCheckedRegisteredRoot "0"
  !ifdef BUILD_UNINSTALLER
    StrCpy $FundsTraceInstallerFailureMessage "FundsTrace is still running, or its process state could not be checked. Finish active work and close FundsTrace, then choose Retry. Cancel leaves the installation unchanged."
  !else
    StrCpy $FundsTraceInstallerFailureMessage "Close FundsTrace before retrying. If this installer EXE is inside the selected or existing installation directory, cancel and move the EXE outside that directory before running it again. Process state may also be unavailable. Cancel leaves the installation unchanged."
  !endif

  FundsTraceCheckInstallDirectory:
    System::Call 'kernel32::SetEnvironmentVariable(t, t)i ("FUNDS_TRACE_INSTALLER_APP_ROOT", "$FundsTraceInstallerCheckRoot").r0'
    DetailPrint "Waiting for FundsTrace to close normally."
    !ifdef BUILD_UNINSTALLER
      nsExec::Exec /TIMEOUT=40000 `"$PowerShellPath" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\funds-trace-installer-processes.ps1"`
    !else
      nsExec::Exec /TIMEOUT=40000 `"$PowerShellPath" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\funds-trace-installer-processes.ps1" -RejectInstallerInInstallDirectory`
    !endif
    Pop $FundsTraceInstallerStopResult
    ${if} $FundsTraceInstallerStopResult != 0
      ${if} ${Silent}
        DetailPrint $FundsTraceInstallerFailureMessage
        SetErrorLevel 2
        Quit
      ${endif}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$FundsTraceInstallerFailureMessage" /SD IDCANCEL IDRETRY FundsTraceCheckInstallDirectory
      SetErrorLevel 2
      Quit
    ${endif}

  !ifndef BUILD_UNINSTALLER
    ; The directory page can select a new destination. Check the registered old
    ; location too, before the template starts even a historical uninstaller.
    ${if} $FundsTraceInstallerCheckedRegisteredRoot == "0"
      StrCpy $FundsTraceInstallerCheckedRegisteredRoot "1"
      ReadRegStr $0 HKCU "${INSTALL_REGISTRY_KEY}" InstallLocation
      ${if} $0 != ""
      ${andIf} $0 != $FundsTraceInstallerCheckRoot
        StrCpy $FundsTraceInstallerCheckRoot $0
        Goto FundsTraceCheckInstallDirectory
      ${endif}
    ${endif}
  !endif
!macroend

; Per-user traces outside the installation directory, kept by the uninstaller an update runs and removed
; by a real uninstall; none needs administrator rights.
; - The local model server is kept out of Windows Error Reporting for this user (its memory holds case
;   values); the backend adds the exclusion before it first starts a model.
; - The background review's AppContainer profile and its Node's crash-report exclusion; the next start
;   prepares them again.
!macro customUnInstall
  ${ifNot} ${isUpdated}
    DeleteRegValue HKCU "Software\Microsoft\Windows\Windows Error Reporting\ExcludedApplications" "funds-trace-llama-server.exe"
    System::Call 'userenv::DeleteAppContainerProfile(w "FundsTrace.BackgroundReview") i .r0'
    DetailPrint "FundsTrace background review container removal result $0."
    System::Call 'wer::WerRemoveExcludedApplication(w "fundstrace-review-node.exe", i 0) i .r0'
    DetailPrint "FundsTrace background review crash-report exclusion removal result $0."
    ; Crash dumps of the review's Node in WER's default per-user folder (review_isolation_win.clear_review_dumps).
    Delete "$LOCALAPPDATA\CrashDumps\fundstrace-review-node.exe.*.dmp"
    ; The Harness and review trees the app unpacked from the installed archives (desktop/runtime-unpack.cjs,
    ; app/services/official_review_host.py), beside the downloaded models, which stay. Their paths may pass MAX_PATH.
    ${if} ${FileExists} "$LOCALAPPDATA\FundsTrace\r\*.*"
      nsExec::Exec `"$SYSDIR\cmd.exe" /d /c rd /s /q "\\?\$LOCALAPPDATA\FundsTrace\r"`
      Pop $0
      RMDir /r "$LOCALAPPDATA\FundsTrace\r"
    ${endIf}
  ${endIf}
!macroend

; electron-builder 26.15.3 handleUninstallResult shows MessageBox "uninstallFailed" without /SD when the old
; uninstaller keeps failing, so a silent install (including the in-app update) waits forever on a dialog no one
; sees. Keep its result handling, but in silent mode leave with error level 2 and the old installation unchanged.
!macro customUnInstallCheck
  ${if} ${Errors}
    DetailPrint `Uninstall was not successful. Not able to launch uninstaller!`
  ${elseif} $R0 != 0
    DetailPrint `Uninstall was not successful. Uninstaller error code: $R0.`
    ${ifNot} ${Silent}
      MessageBox MB_OK|MB_ICONEXCLAMATION "$(uninstallFailed): $R0"
    ${endif}
    SetErrorLevel 2
    Quit
  ${endif}
!macroend

; The template removes the old files one by one with NSIS Rename (and RMDir /r), which cannot reach paths of
; MAX_PATH or more. The Harness runtime's deepest files are 174 characters below resources\harness-runtime\, so an
; update over 0.2.x could not rename them and the old uninstaller aborted. An update now moves the installation's
; top-level entries, one rename each, into a folder inside it (same volume; the installer's or the app's working
; directory being the installation folder itself does not matter). A file in use anywhere below refuses its
; entry's rename: what moved goes back and nothing has changed. The moved entries, like a plain uninstall, are
; deleted through a \\?\ path, which has no length limit.
!macro customRemoveFiles
  SetOutPath $TEMP
  StrCpy $R1 "$INSTDIR\.removing"
  ${if} ${FileExists} "$R1\*.*"
    nsExec::Exec `"$SYSDIR\cmd.exe" /d /c rd /s /q "\\?\$R1"`
    Pop $R0
    RMDir /r $R1
  ${endif}
  ${if} ${isUpdated}
    CreateDirectory $R1
    StrCpy $R4 ""
    ${Do}
      ; List again after every move: the folder is changing.
      StrCpy $R3 ""
      FindFirst $R2 $R5 "$INSTDIR\*.*"
      ${DoWhile} $R5 != ""
        ${if} $R5 != "."
        ${andIf} $R5 != ".."
        ${andIf} $R5 != ".removing"
        ${andIf} $R5 != "${UNINSTALL_FILENAME}"
          StrCpy $R3 $R5
          ${ExitDo}
        ${endif}
        FindNext $R2 $R5
      ${Loop}
      FindClose $R2
      ${if} $R3 == ""
        ${ExitDo}
      ${endif}
      ClearErrors
      Rename "$INSTDIR\$R3" "$R1\$R3"
      ${if} ${Errors}
        StrCpy $R4 $R3
        ${ExitDo}
      ${endif}
    ${Loop}
    ${if} $R4 != ""
      DetailPrint "File is busy, aborting: $INSTDIR\$R4"
      ${Do}
        StrCpy $R3 ""
        FindFirst $R2 $R5 "$R1\*.*"
        ${DoWhile} $R5 != ""
          ${if} $R5 != "."
          ${andIf} $R5 != ".."
            StrCpy $R3 $R5
            ${ExitDo}
          ${endif}
          FindNext $R2 $R5
        ${Loop}
        FindClose $R2
        ${if} $R3 == ""
          ${ExitDo}
        ${endif}
        ClearErrors
        Rename "$R1\$R3" "$INSTDIR\$R3"
        ${if} ${Errors}
          ${ExitDo}
        ${endif}
      ${Loop}
      RMDir $R1
      Abort `Can't move "$INSTDIR\$R4" aside.`
    ${endif}
    nsExec::Exec `"$SYSDIR\cmd.exe" /d /c rd /s /q "\\?\$R1"`
    Pop $R0
    RMDir /r $R1
    ; As the template does: a copied old uninstaller leaves nothing behind when the update picked another
    ; folder. Run in place, the uninstaller and the folder stay and the new installer overwrites them.
    Delete "$INSTDIR\${UNINSTALL_FILENAME}"
    RMDir $INSTDIR
  ${else}
    nsExec::Exec `"$SYSDIR\cmd.exe" /d /c rd /s /q "\\?\$INSTDIR"`
    Pop $R0
    ; Anything rd could not remove (an uninstaller run in place with _?=) goes the template's way.
    RMDir /r $INSTDIR
  ${endif}
!macroend
