"""Synthetic source/artifact controls; never install or contact GitHub."""
import hashlib
import base64
from functools import cache
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import types
import zipfile
import zlib

import pytest

from scripts import candidate_recheck as checks
from test_release_evidence import ASAR, ASAR_PATH, HOST_REPORT, bind_llama, packaged_host, startup_report

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "a" * 40
VERSION = "0.1.13"
BACKEND_EXE = b"MZ synthetic packaged backend"
APPLICATION_EXE = b"MZ synthetic installed EXE"
OFFLINE = "installed Electron and backend outbound firewall block; loopback retained"
ONLINE = "installed backend outbound block; Electron online for official update feed"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
STARTUP_SIZES = {"normal": (1440, 880), "minimum": (960, 580), "small": (683, 284)}


@cache
def renderer_png(size):
    """Encode each fixed DPR 1 viewport once, at one bit per pixel."""
    from PIL import Image
    data = io.BytesIO()
    Image.new("1", size).save(data, "PNG")
    return data.getvalue()


def json_bytes(value):
    return (json.dumps(value, indent=2) + "\n").encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def executable_icon(digest):
    return dict(schemaVersion=1, status="passed", selection="default-icon-index-0",
                executableSha256=digest, expectedIcoSha256=sha((ROOT / "desktop/assets/icon.ico").read_bytes()),
                verifiedLanguageVariants=1, frames=[dict(width=32, height=32, bitCount=32, bytes=4, sha256=sha(b"icon"))])


def icon_report(installer_sha):
    return dict(schemaVersion=1, status="passed", application=executable_icon(sha(APPLICATION_EXE)),
                installer=executable_icon(installer_sha))


@pytest.fixture
def origin():
    run = {"id": 123, "event": "workflow_dispatch", "status": "completed", "conclusion": "success",
           "path": checks.WORKFLOW, "head_sha": COMMIT,
           "repository": {"full_name": checks.REPOSITORY}, "head_repository": {"full_name": checks.REPOSITORY}}
    artifact = {"id": 456, "name": "fundstrace-windows-x64-candidate-123", "expired": False,
                "size_in_bytes": 99, "workflow_run": {"id": 123, "head_sha": COMMIT}}
    return run, artifact


@pytest.fixture
def artifact(tmp_path):
    return make_artifact(tmp_path, VERSION)


def synthetic_baseline(version):
    prior = "0.1.17" if version == "0.2.1" else "0.1.12"
    baseline = {"schemaVersion": 1, "targetVersion": version,
                "prior": {"version": prior, "sha256": "b" * 64, "bytes": 123},
                "priorInstallerUrl": f"https://github.com/Eysn0130/FundsTrace/releases/download/v{prior}/"
                                     f"FundsTrace-{prior}-windows-x64-unsigned.exe"}
    raw_baseline = {key: value for key, value in baseline.items() if key != "priorInstallerUrl"}
    baseline["baselineSha256"] = sha(json.dumps(raw_baseline, sort_keys=True, separators=(",", ":")).encode())
    return baseline


def make_artifact(tmp_path, version):
    base = tmp_path / "source" / "artifact"
    base.mkdir(parents=True)
    baseline = synthetic_baseline(version)
    prior = baseline["prior"]["version"]
    installer = b"MZ synthetic original EXE"
    native = json_bytes({"platform": "win32", "arch": "x64", "protocol": 1})
    payload = {"FundsTrace.exe": APPLICATION_EXE,
               "resources/backend/build-manifest.json": native,
               "locales/zh-CN.pak": b"synthetic locale"}
    if version == "0.2.1":
        payload["resources/backend/funds-trace-backend.exe"] = BACKEND_EXE
        payload["resources/app.asar"] = ASAR
    installer_name = f"electron/FundsTrace-{version}-windows-x64-unsigned.exe"
    files = {installer_name: installer, "backend/funds-trace-backend/build-manifest.json": native,
             "fresh-standard-user/compatibility.json": json_bytes({"status": "passed", "mode": "fresh",
                 "targetVersion": version, "currentInstallerSha256": sha(installer),
                 "currentInstallerBytes": len(installer)})}
    file_records = [{"path": checks.PREFIX + installer_name, "bytes": len(installer), "sha256": sha(installer)}]
    file_records += [{"path": checks.PAYLOAD + name, "bytes": len(value), "sha256": sha(value)}
                     for name, value in payload.items()]
    candidate = {"schemaVersion": 1, "candidate": "unsigned-installer", "platform": "win32", "arch": "x64",
                 "checks": {"installerLifecycle": "passed", "freshInstallerLifecycle": "passed"},
                 "executableVersion": {"fileVersion": version + ".0", "productVersion": version},
                 "upgradeBaseline": baseline, "installerUpgradeFrom": prior, "files": file_records,
                 "nativeManifestSha256": sha(native),
                 "freshUserCompatibilitySha256": sha(files["fresh-standard-user/compatibility.json"])}
    if version == "0.2.1":
        reports = current_reports(baseline, sha(installer), len(installer), sha(native))
        files.update(reports)
        files.update(update_user_reports(reports))
        candidate["checks"]["inAppUpdate"] = "passed"
        candidate["updateUserCompatibilitySha256"] = sha(files["update-user/compatibility.json"])
        files[HOST_REPORT] = json_bytes(packaged_host())
        candidate["hostResourcesReportSha256"] = sha(files[HOST_REPORT])
        files["native-backend-smoke.json"] = json_bytes(BACKEND_OK)
        files["native-icon-resources.json"] = json_bytes(icon_report(sha(installer)))
        candidate["checks"]["nativeIconResources"] = "passed"
        candidate["iconResourcesReportSha256"] = sha(files["native-icon-resources.json"])
        candidate["checks"]["nativeBackendSmoke"] = "passed"
        candidate.update(inAppUpdateFixture=False, installerReportSha256=sha(files["native-installer-smoke.json"]),
                         smokeReportSha256=sha(files["native-backend-smoke.json"]),
                         installedAppReportSha256=sha(files["native-installed-app-smoke.json"]),
                         importRecoveryReportSha256=sha(files["native-import-recovery-smoke.json"]),
                         standardUserCompatibilitySha256=sha(files["standard-user/compatibility.json"]),
                         freshUserCompatibilitySha256=sha(files["fresh-standard-user/compatibility.json"]))
    files["windows-candidate.json"] = json_bytes(candidate)
    for name, value in files.items():
        file = base / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(value)
    sums = {checks.PREFIX + name: sha(value) for name, value in files.items()}
    sums.update({checks.PAYLOAD + name: sha(value) for name, value in payload.items()})
    (base / "windows-candidate.sha256").write_text("".join(f"{value}  {name}\n" for name, value in sums.items()))
    return {"base": base, "payload": payload, "baseline": baseline, "sha": sha(installer),
            "bytes": len(installer), "candidate": candidate}


PRIOR_UI_FLAGS = (
    "originalPreferencesUnchanged", "onlyExpectedKeys", "windowStateMatchesNative",
    "nativeUserResizeObserved", "nativeCaptionCloseObserved", "processExitedZero",
    "backendReleased", "closePreservedPreferenceBytes",
)
DATA_FLAGS = (
    "upgradedRereadSettled", "upgradedDefaultLibraryVerified", "upgradedFactsUnchanged",
    "upgradedCanvasAndTracking", "legacyPackageRoundTrip", "upgradedAnalysisPaths",
    "upgradedAnalysisCycles", "upgradedAtomicCanvas", "upgradedEofReopened", "upgradedSourceFilesUnchanged",
)
CLOSE_FLAGS = ("windowPresent", "workspaceTitle", "windowEnabled", "windowVisible", "responding",
               "requestSent", "exited", "processExitedZero", "backendReleased")


BACKEND_OK = {"schemaVersion": 1, "status": "passed", "platform": "win32", "arch": "x64", "checks": dict.fromkeys((
    "normalFirstBootWithoutActivation", "syntheticCaseCreatedWithoutActivation", "ownedChildForcedExit",
    "syntheticCasePersistedAfterCrash", "normalReopenWithoutActivation", "desktopTokenRequired",
    "eofShutdown", "temporaryStateRemoved", "legacyAndVersionedEntryPoints", "localEntryScriptsServed",
    "packagedReportAfterLazyImport", "chineseAndSpacePaths", "noLicenseFileGenerated",
), True)}
RECOVERY_FLAGS = (
    "ciSyntheticRuntime", "installedBackendReady", "syntheticCaseCreated", "syntheticPeerCaseCreated",
    "syntheticUploadPreviewed", "activeImportObservedAndOwnedBackendKilled", "interruptedBackendReopened",
    "interruptedImportQueuedForAutomaticRedo", "interruptionLeftNoPartialBatchFlowOrSource",
    "resumedImportBoundToCaseAndToken", "workbenchFirstScreenAnswered", "recoveredImportCompleted",
    "exactMoneyDedupAndProvenance", "completedBackendClosed", "completedReceiptReopened",
    "doneReceiptNeverReplayed", "finalOwnedBackendClosed",
)
CURRENT_FLAGS = (
    "currentRereadSettled", "currentFactsUnchanged", "currentCanvasAndTracking", "currentPackageRoundTrip",
    "currentAnalysisPaths", "currentAnalysisCycles", "currentAtomicCanvas", "currentEofReopened",
    "currentSourceFilesUnchanged",
)
SEED_FLAGS = ("currentBackendSeeded", "currentExactMoneyAndCurrency", "currentCanvasAndTracking",
              "currentPackageExported", "currentEofReopened")
APP_OK = {"schemaVersion": 1, "status": "passed", "failedCheck": None,
          "mainProcessErrorMarkers": dict.fromkeys(("objectDestroyed", "javascriptErrorInMainProcess",
                                                     "uncaughtException"), False)}


def installed_formats(manifest):
    from test_upgrade_baseline import format_fixture_evidence
    # The four exported fixtures have 3, 8, 8 and 1 source rows. Only the two
    # unrelated rows in each cancellation fixture contribute to its effective total.
    def summary(label, flows, totals, replay, *, cancelled=0, pending=0):
        amounts = [dict(currency=currency, amount=amount) for currency, amount in totals]
        return dict(label=label, rawFlows=flows, effectiveFlows=2 if cancelled else flows,
                    rawAmountTotals=amounts, effectiveAmountTotals=amounts,
                    restoredFactsAndSources=True, reimportAddsZero=True, replayCount=replay,
                    coverage=dict(scope="source_reported_flows", unresolved_records=pending,
                                  non_monetary_records=0, cancelled_records=cancelled,
                                  **({"reversed_records": 6} if cancelled else {}),
                                  excluded_flows=3 if cancelled else 0, financial_interpretation_complete=not pending))

    return {"schemaVersion": 1, "mode": "installed-frozen-public-imports", "status": "passed",
            **format_fixture_evidence(),
            "checks": dict.fromkeys(checks.FORMAT_CHECKS, True),
            "backendManifestSha256": manifest, "backendExecutableSha256": sha(BACKEND_EXE),
            "cases": [
                summary("four-formats", 3, [("CNY", "125.48"), ("USD", "4.56")], 4),
                summary("chain", 8, [("CNY", "3.00")], 2, cancelled=6),
                summary("chain-conflict", 8, [("CNY", "3.00")], 1, cancelled=2, pending=5),
                summary("suffixless", 1, [("USD", "2.03")], 1),
            ]}


def presentation(area=(1920, 1040), before=(1360, 725), after=(1440, 730), scale=1):
    def rect(size):
        return dict(x=0, y=0, width=round(size[0] * scale), height=round(size[1] * scale))

    def caption(maximized):
        return dict(InputSource="SendInput-on-bound-visible-caption", PointerInputInjected=True,
                    MaximizeButtonClicked=maximized, MaximizedObserved=maximized,
                    RestoreButtonClicked=not maximized, RestoredObserved=not maximized,
                    Before=dict(Maximized=not maximized, Minimized=False),
                    After=dict(Maximized=maximized, Minimized=False, Dpi=round(scale * 96),
                               ElectronWindow=None if maximized else {k.capitalize(): v for k, v in rect(after).items()}))

    client = rect(area)
    maximized = dict(status="passed", processBound=True, maximized=True, minimized=False,
                     normalizationAvailable=False, electronWindow=None, electronMinTrack=None, frameInsets=None,
                     dpi=round(scale * 96), scaleFactor=scale, workArea=client, client=client,
                     window=dict(x=-8, y=0, width=client["width"] + 16, height=client["height"] + 8))
    return dict(windowStateRendererReadable=False, changedSize=True,
                nativeUserResize=dict(source="SendInput-native-resize-edge", userResizeObserved=True),
                before=rect(before), changed=rect(after), scaleFactor=scale, expectedSidebarWidth=340,
                savedNormalBounds=dict(x=0, y=0, width=after[0], height=after[1]),
                maximizedBeforeClose=dict(native=dict(maximized, interaction=caption(True)), persistedNormalBoundsUnchanged=True),
                maximizedAfterRelaunch=dict(native=maximized, sameUserRestart=True),
                restored=dict(native=rect(after), scaleFactor=scale, sameUserRestart=True,
                              nativeRestore=caption(False), sidebarWidth=340, persistedNormalBoundsUnchanged=True))


def startup_completion():
    # The overlay disappears before the last 'complete' frame can be captured.
    samples = []
    for ms, opacity, content in ((0, 1, 1), (480, 1, 1), (1000, 1, .5), (1580, .04, 0)):
        samples.append(dict(time=3000 + ms, phase="handoff", motion="full", exitOpacity=opacity,
            backdropOpacity=1, contentOpacity=content, veilMasked=ms >= 480, brandPresent=True,
            brandVisible=True, brandOpacity=content, captionOpacity=1, waitOpacity=1, width=1440,
            brand=dict(x=530, y=300, width=380), mark=dict(x=654, y=300, width=132, height=132),
            caption=dict(x=600, width=240), wait=dict(x=560, y=600, width=320)))
    return dict(observation=dict(resourceErrors=0, scriptErrors=0, cspViolations=0, samples=samples),
                handoff=dict(reducedMotion=False, expectedDurationMs=1650, observedSpanMs=1580,
                             targetDisposed=True, lastObservedOpacity=.04, completePhaseObserved=False))


def current_reports(baseline, digest, size, manifest, *, run="123", attempt="1", commit=None, taskbar=False):
    """Synthetic successful reports, following the installer and the two different startup helpers."""
    version, prior = baseline["targetVersion"], baseline["prior"]
    identity = dict(schemaVersion=1, status="passed", failedCheck=None, targetVersion=version,
                    currentInstallerSha256=digest, currentInstallerBytes=size)
    wrapper = dict(schemaVersion=1, status="passed", failedCheck=None, limits=dict(networkIsolation=OFFLINE),
                   checks=dict.fromkeys((
        "standardAccount", "firewallProfilesEnabled", "offlineRules", "standardUserLifecycle", "firewallRulesRemoved",
        "firewallProfilesRestored", "testProcessClosed", "testProfileRemoved", "testAccountRemoved",
        "testTemporaryRemoved", "cleanup"), True))
    environment = dict.fromkeys(("standardToken", "unicodeProfile", "ownAppData", "ownLocalAppData",
                                 "localCacheBaseWritable", "ownTemporaryRemoved"), True)
    startup_close = dict.fromkeys(("installedStartupCloseBusinessPaused", "installedStartupCloseNativeCaption",
        "installedStartupCloseCleanExit", "installedStartupCloseBackendReleased", "installedStartupCloseNoPageExceptions"), True)
    common = dict.fromkeys((
        "ciFreshUser", "syntheticDataSeeded", "installedResourceIntegrity", "reviewTracesKeptOnUpdate",
        "installedBackendWithoutActivation", "installedBackendAuthentication", "syntheticCaseCreatedAndReopened",
        "eofShutdown", "installedImportRecovery", "harnessRuntimeUnpacked", "harnessRuntimeKept", "agentHostCleanup",
        "runningAppReplacedInOneRun",
        "installedApplicationSingleInstance", "installedGraphJourney", "uninstallRegistrationRemoved",
        "installedExecutableRemoved", "reviewTracesRemoved",
        "upgradeBaseline", "presentationPreferencesSeeded", "installedExecutableIcons", "installedShortcutIcons",
        "installedApplicationStartupClose", "installedApplicationStarted", "installedApplicationNormalClose",
        "sameVersionReinstalled", "reinstalledResourceIntegrity", "reinstalledDataFilesUnchanged",
        "reinstalledExistingCaseData", "reinstalledPresentationPreferences", "presentationPreferencesRetained",
        "installedMaximizedWindowRecovery", "syntheticDataRetained", "cleanup"), "passed")
    icon_checks = dict(inputBinding="passed", nativeIconReader="passed")
    matched = dict(Matched=True, ActualSha256=sha(b"pixels"), ExpectedSha256=sha(b"pixels"))
    shortcuts = ("desktopShortcut", "startMenuShortcut")
    shortcut = dict(schemaVersion=1, status="passed", mode="shortcuts",
                    pathBindings={key: dict(targetFileMatch=True) for key in shortcuts},
                    iconComparisons=[dict(matched, Source=f"{key}/shell-{size}")
                                     for key in shortcuts for size in ("large", "small")],
                    checks=dict(icon_checks, desktopShortcut="passed", startMenuShortcut="passed"))
    lifecycle = dict(identity, currentVersion=version, upgradeBaseline=baseline, startupCloseChecks=startup_close,
                     iconResources={"FundsTrace.exe": executable_icon(sha(APPLICATION_EXE)),
                                    "Uninstall FundsTrace.exe": executable_icon(sha(b"synthetic uninstaller"))},
                     shortcutIcons=shortcut,
                     reviewTracesAfterCleanup=dict(container=False, crashExclusion=False, crashDumps=False),
                     agentProcessChecks=dict(first=dict(directBeforeClose=0, remaining=0),
                                             later=dict(directBeforeClose=1, remaining=0)),
                     agentHostStarts=[dict(start="later", role="case", timings={"localModel": 0})])
    ui = dict.fromkeys(PRIOR_UI_FLAGS, True)
    ui.update(priorVersion=prior["version"], originalSha256="1" * 64, baselineSha256="2" * 64,
              expectedDefaultCaseSha256="3" * 64, windowStateRendererReadable=False)
    upgrade = dict(lifecycle, priorVersion=prior["version"], priorInstallerSha256=prior["sha256"],
                   priorInstallerBytes=prior["bytes"], priorUiPresentationBaseline=ui,
                   priorDataChecks=dict.fromkeys(("priorBackendSeeded", "priorExactMoneyAndCurrency",
                       "priorCanvasAndTracking", "priorPackageExported", "priorEofReopened"), True),
                   upgradedDataChecks=dict.fromkeys(DATA_FLAGS, True), reinstalledDataChecks=dict.fromkeys(DATA_FLAGS, True))
    upgrade["checks"] = {**common, **dict.fromkeys((
        "priorInstallerDigest", "priorInstalled", "priorCaseDataWrittenByInstalledBackend", "priorUiPresentationBaseline",
        "obsoleteInstalledFileRemoved", "upgradedSameIdentity", "upgradeFirstStartup", "upgradedPresentationPreferences",
        "upgradedExistingCaseData", "legacyCasePackageCompatible", "upgradedAnalysisAndAtomicCanvas",
        "priorLibraryRetained"), "passed")}
    native_close = {"schemaVersion": 1, "status": "passed", "failedCheck": None, "processBound": True,
                    "interaction": {"CloseButtonClicked": True, "WindowClosedObserved": True,
                                    "Before": {"Maximized": True, "Minimized": False}}}
    window = dict(schemaVersion=1, status="passed", mode="visibleWindowIcons",
                  visibleWindowCount=2, iconComparisons=[matched, matched],
                  checks=dict(icon_checks, installedProcessBinding="passed", visibleWindowIcons="passed"))
    taskbar_capture = (dict(status="captured", width=1, height=1, sha256=sha(PNG), reviewed=False)
                       if taskbar else dict(status="unavailable", reason="SHELL_TASKBAR_UNAVAILABLE"))
    startup = startup_report()
    for capture in startup["waiting"]["screenshots"]:
        width, height = STARTUP_SIZES[capture["label"]]
        capture.update(width=width, height=height, deviceScaleFactor=1)
    for capture in startup["nativeWindows"].values():
        capture.update(status="unavailable", failedCheck="nativeWindowCapture", processBound=True)
    startup["nativeWindows"]["step"] = "completed"
    app = {**APP_OK, "titlebar": {"nativeClose": native_close},
           "startup": {**startup, "completion": startup_completion(),
                       "agent": {"workbench-ready": 2000, "session-bound": 2500, "input-ready": 3250, "entered": 3500}},
           "workspaceWindowIcons": dict(window, taskbarCapture=taskbar_capture), "analysisWindowIcons": window,
           "workspaceGraphStep": "complete",
           "presentationMemory": presentation(),
           "checks": dict.fromkeys((
        "ciSyntheticUser", "installedWindowReady", "isolatedPresentationPreferencesRestored",
        "singleInstance", "nodeSelectionModuleLoaded", "installedStartupAnimationAndBounds",
        "installedPersistentCaptionStartup", "installedPersistentCaptionZoomReloadAndNativeControls",
        "installedPersistentCaptionNavigation", "installedAnalysisCaptionBoundToWindow",
        "installedWorkspaceWindowIcon", "installedAnalysisWindowIcon", "installedGraphScreenshot",
        "minimalCssViewportScreenshot", "workspaceGraphLinkOpened",
        "installedGraphModulesLoaded", "installedCsvPreviewMapping", "installedCsvCommittedExact",
        "installedQueryExact", "installedFirstTrackExact", "installedSecondTrackVisible",
        "installedAutomaticNodeLabelRecovery", "installedPartialViewportNodeLabels", "installedAnnotationDialogSave",
        "installedAnnotationUndoRedo", "installedAnnotationOffsetDrag", "installedAnnotationNodeFollow",
        "installedCanvasSaveRestoreAnnotation", "installedContextTrackedConsistent", "installedNeighborhoodTrackVisible",
        "installedCanvasCloneExact", "installedCanvasSaveRestoreTypes", "installedCanvasUndoRedoTypes",
        "installedKeyboardUndoRedoOutsideGraph", "installedCaseIsolationAndReturn",
        "installedExecutableStarted", "authenticatedWorkspaceLoaded", "activationFree", "noPageExceptions",
        "normalClose", "backendReleasedAfterClose", "installedPresentationUserResize",
        "installedPresentationMaximizedBeforeClose", "installedPresentationMaximizedAfterRelaunch",
        "installedPresentationRestoredAfterRelaunch"), True)}
    from test_upgrade_baseline import startup_evidence
    startup_evidence(app)
    files = {"standard-user/compatibility.json": json_bytes(wrapper)}
    for prefix in ("", "standard-user/", "fresh-standard-user/"):
        files[prefix + "native-installed-app-smoke.json"] = json_bytes(app)
        files[prefix + "native-import-recovery-smoke.json"] = json_bytes({
            "schemaVersion": 1, "status": "passed", "failedCheck": None, "checks": dict.fromkeys(RECOVERY_FLAGS, True),
            "synthetic": {"inputRows": 20003, "uniqueRows": 20000, "duplicateRows": 3, "expectedAmount": "1240000.00"},
            "limits": {"windowsActionsNativeBackendOnly": True, "recoveredImportRequestMaxMs": 15000,
                       "recoveredImportTimeoutMs": 180000, "installedBackendPublicHttp": True, "automaticResumeAfterRestart": True,
                       "defaultUserDataTouched": False, "recoveryUiInteraction": False}})
        if prefix:
            files[prefix + "standard-user-environment.json"] = json_bytes(environment)
        if prefix != "fresh-standard-user/":
            files[prefix + "native-installer-smoke.json"] = json_bytes(upgrade)
    # Only a fresh install preserves the first preference bytes and the first GUI subreport.
    prefs = b'{"fund_case":"1"}\n'
    fresh = dict(lifecycle, mode="fresh", fixtureOrigin="current-seeded",
                 firstStartupPreferencesBase64=base64.b64encode(prefs).decode(),
                 firstStartupPreferencesSha256=sha(prefs), firstStartupPreferencesBytes=len(prefs))
    fresh["presentationPreferenceFixture"] = {
        "beforeSha256": sha(prefs), "afterSha256": "4" * 64, "otherClientKeysPreserved": True,
        "mergedKeys": ["fund_case", "fund_edge_labels", "fund_edge_type", "fund_show_ids", "fund_show_photos"],
    }
    fresh["checks"] = {**common, **dict.fromkeys((
        "freshInstalled", "freshStartup", "frozenBackendFormats", "currentCaseDataWrittenByInstalledBackend",
        "currentPresentationPreferences", "currentSeededCaseData", "currentPackageCompatible",
        "currentAnalysisAndAtomicCanvas"), "passed")}
    fresh.update(currentSeededDataChecks=dict.fromkeys(SEED_FLAGS, True), currentDataChecks=dict.fromkeys(CURRENT_FLAGS, True),
                 reinstalledDataChecks=dict.fromkeys(CURRENT_FLAGS, True))
    startup = {**APP_OK, "mode": "fresh-startup", "limits": {
        "firstNormalGuiBeforeSeed": True, "preferencesWrittenOnlyByInstalledClient": True,
        "preferencesRestoredByHelper": False}, "checks": dict.fromkeys((
        "ciSyntheticUser", "installedWindowReady", "freshStateInitiallyAbsent",
        "installedExecutableStarted", "authenticatedWorkspaceLoaded",
        "firstWorkspaceEntered", "defaultCaseSelected", "defaultCaseEmpty", "activationFree", "noPageExceptions",
        "normalClose", "backendReleasedAfterClose", "clientCreatedDefaultData"), True),
        "nativeClose": native_close}
    files["fresh-standard-user/compatibility.json"] = json_bytes(dict(wrapper, **identity, mode="fresh"))
    files["fresh-standard-user/native-installer-smoke.json"] = json_bytes(fresh)
    files["fresh-standard-user/fresh-startup-smoke.json"] = json_bytes(startup)
    files["fresh-standard-user/installed-formats-smoke.json"] = json_bytes(installed_formats(manifest))
    bound = {}
    for name, data in files.items():
        role = name.split("/")[0] if "/" in name else "main"
        binding = dict(testRun=run, testAttempt=attempt, testCommit=commit or COMMIT,
                       accountRole=role, targetSha256=digest)
        # The same 20 viewport records travel through each account and recheck.
        bound[name] = json.dumps({**json.loads(data), "lifecycle": binding}, separators=(",", ":")).encode()
    sizes = {"": (960, 500), ".graph": (1600, 1000)}
    sizes.update({".startup-" + label: size for label, size in STARTUP_SIZES.items()})
    for prefix in ("", "standard-user/", "fresh-standard-user/"):
        for suffix, size in sizes.items():
            bound[prefix + "native-installed-app" + suffix + ".png"] = renderer_png(size)
        if taskbar:
            bound[prefix + "native-installed-app.taskbar.png"] = PNG
    return bound


def prior_update_files(installer, *, private):
    """What an account adds when the prior client updated itself, from the official feed or from the private one."""
    installer["checks"].update(dict.fromkeys(("productionUpdateOfficialFeedConfigured",
        "productionUpdateAutoRelaunch", "productionUpdateRelaunchClose"), "passed"))
    installer["productionUpdateClose"] = dict.fromkeys((*CLOSE_FLAGS, "sameWindowsSession"), True)
    attempts = [dict(phase="ready", durationMs=1250, errorCode=None)]
    return {
        **{f"native-production-update.update-{phase}.png": PNG for phase in ("available", "ready", "downloading")},
        "native-installer-smoke.json": json_bytes(installer),
        "native-prior-presentation-baseline.json": json_bytes({
            **APP_OK, "lifecycle": installer["lifecycle"], "presentationBaseline": installer["priorUiPresentationBaseline"],
            "priorCheckpointSha256": "4" * 64, "checks": dict.fromkeys((
                "priorCaseSelected", "priorPresentationStartupCompleted", "priorPresentationPreferencesBefore",
                "priorPresentationNativeUserResize", "priorPresentationWindowPersisted", "priorPresentationNativeCaptionClose",
                "priorPresentationCleanExit", "priorPresentationBackendReleased", "priorPresentationBaselineBytes",
                "priorPresentationNoPageExceptions"), True)}),
        "native-production-update.json": json_bytes({
            **APP_OK, "lifecycle": installer["lifecycle"], "priorCheckpointSha256": "5" * 64,
            "productionUpdateObservations": {"downloadAttempts": attempts},
            "checks": dict.fromkeys(("priorCaseSelected", "installedProductionUpdateConfiguration",
                "installedProductionUpgradePreferencesBefore", "installedProductionUpdateAvailable",
                "installedProductionUpdateCacheInitiallyEmpty", "installedProductionUpdateDownloadedAndReady",
                "installedProductionDownloadedInstallerIntegrity", "installedProductionUpdateLaterRetainsApplication",
                "installedProductionUpdateConfirmedRestart", "productionUpdateOldBackendReleased",
                "productionUpdateNoPageExceptions"), True),
            "updateCycle": {"currentVersion": installer["priorVersion"], "nextVersion": installer["currentVersion"],
                "productionFeed": not private, "privateFixtureOnly": private,
                "downloadAttempts": attempts, "downloadMs": 1250, "downloadProgressObserved": True,
                "maxObservedPercent": 99.5, "productionFeedModified": False, "tlsVerificationDisabled": False,
                "installerSha256": installer["currentInstallerSha256"], "installerBytes": installer["currentInstallerBytes"],
                "installerSha512": base64.b64encode(hashlib.sha512(b"MZ synthetic original EXE").digest()).decode(),
                "cacheInitiallyEmpty": True, "downloadedInstallerIntegrityVerified": True}})}


def update_user_reports(reports):
    """The build's third account: the prior client updates to this candidate, which then updates to the next version."""
    from test_fresh_release_evidence import current_account
    prefix = "standard-user/"
    files = {name[len(prefix):]: data for name, data in reports.items() if name.startswith(prefix)}
    current_account(files, reports, prefix, update=True)
    files.update(prior_update_files(json.loads(files["native-installer-smoke.json"]), private=True))
    for name, data in files.items():
        if name.endswith(".json"):
            report = json.loads(data)
            report["lifecycle"]["accountRole"] = "update-user"
            files[name] = json_bytes(report)
    return {"update-user/" + name: data for name, data in files.items()}


def verify(value, version=VERSION):
    return checks.verify_artifact(value["base"], version, value["sha"], value["bytes"], value["baseline"],
                                  origin=dict(sourceRun="123", sourceAttempt="1", sourceCommit=COMMIT))


@pytest.fixture
def update_artifact(tmp_path):
    artifact = make_artifact(tmp_path, "0.2.1")
    candidate, _, _ = bind_llama(artifact["base"])
    rebind_original(artifact["base"], candidate)
    return artifact, candidate


@pytest.mark.parametrize("fault", ["not-run", "undeclared", "no-reports", "other-digest"])
def test_a_build_without_its_in_app_update_check_cannot_be_released(update_artifact, fault):
    artifact, candidate = update_artifact
    verify(artifact, "0.2.1")
    if fault == "not-run":
        candidate["checks"]["inAppUpdate"] = "not-run"
    elif fault == "undeclared":
        del candidate["checks"]["inAppUpdate"]
    elif fault == "no-reports":
        for file in (artifact["base"] / "update-user").iterdir():
            file.unlink()
        sums = artifact["base"] / "windows-candidate.sha256"
        sums.write_text("".join(line for line in sums.read_text().splitlines(True) if "/update-user/" not in line))
    else:
        candidate["updateUserCompatibilitySha256"] = "0" * 64
    rebind_original(artifact["base"], candidate)
    with pytest.raises(ValueError, match="in-app update check did not run|check"):
        verify(artifact, "0.2.1")


@pytest.mark.parametrize("name,field,wrong", [
    ("native-installer-smoke.json", "lifecycle.accountRole", "standard-user"),
    ("native-installer-smoke.json", "checks.productionUpdateAutoRelaunch", None),
    ("native-installer-smoke.json", "checks.installedInAppUpdate", None),
    ("native-installer-smoke.json", "upgradedDataChecks.upgradedFactsUnchanged", False),
    ("native-installer-smoke.json", "inAppUpdateDataChecks.upgradedFactsUnchanged", False),
    ("native-production-update.json", "updateCycle.nextVersion", "0.2.2"),
    ("native-production-update.json", "updateCycle.installerSha256", "c" * 64),
    ("native-production-update.json", "updateCycle.privateFixtureOnly", False),
    ("native-production-update.json", "updateCycle.productionFeed", True),
    ("native-production-update.json", "checks.installedProductionUpdateConfirmedRestart", False),
    ("native-installed-app-smoke.json", "updateCycle.nextVersion", "0.2.1"),
])
def test_the_update_account_needs_both_updates_and_its_data(update_artifact, name, field, wrong):
    artifact, candidate = update_artifact
    path = artifact["base"] / "update-user" / name
    report = checks.read_json(path)
    change_report(report, field, wrong)
    path.write_bytes(json_bytes(report))
    rebind_original(artifact["base"], candidate)
    with pytest.raises(ValueError) as refused:
        verify(artifact, "0.2.1")
    assert "Checksum" not in str(refused.value)


def test_the_build_reads_its_update_account_as_the_release_does(update_artifact, capsys):
    from scripts import check_update_evidence
    base = update_artifact[0]["base"]
    check_update_evidence.main(base)
    assert "complete" in capsys.readouterr().out
    path = base / "update-user/native-production-update.json"
    path.write_bytes(path.read_bytes().replace(b'"0.2.1"', b'"0.2.2"'))
    with pytest.raises(ValueError):
        check_update_evidence.main(base)


def unpack(value, tmp_path):
    root = tmp_path / "unpacked"
    root.mkdir()
    for name, content in value["payload"].items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
    return root


def test_unique_artifact_id_is_selected_from_the_exact_successful_source(origin):
    run, artifact = origin
    result = checks.validate_source(run, [artifact], "123", COMMIT)
    assert result["artifactId"] == 456 and result["artifactName"] == artifact["name"]


@pytest.mark.parametrize("version", [VERSION, "0.2.1"])
def test_download_reads_the_exact_selected_artifact_id_without_a_name_based_or_write_command(origin, tmp_path, monkeypatch, version):
    run, item = origin
    artifact = make_artifact(tmp_path, version)
    if version == "0.2.1":
        run["run_attempt"] = 1
        candidate, _, _ = bind_llama(artifact["base"])
        rebind_original(artifact["base"], candidate)
    archive = tmp_path / "api-download.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        for file in artifact["base"].rglob("*"):
            if file.is_file():
                zipped.write(file, file.relative_to(artifact["base"]).as_posix())
    content = archive.read_bytes()
    item["digest"] = "sha256:" + sha(content)
    project = tmp_path / "project"
    (project / "desktop").mkdir(parents=True)
    (project / "desktop/package.json").write_bytes(json_bytes({"version": version}))
    baseline = {key: artifact["baseline"][key] for key in ("schemaVersion", "targetVersion", "prior")}
    (project / "desktop/upgrade-baseline.json").write_bytes(json_bytes(baseline))
    endpoints = []
    def api(endpoint):
        endpoints.append(endpoint)
        if endpoint == "actions/runs/123":
            return run
        assert endpoint == "actions/runs/123/artifacts?per_page=100&page=1"
        return {"total_count": 1, "artifacts": [item]}
    commands = []
    def download(command, *, stdout, check):
        assert check is True
        commands.append(command)
        stdout.write(content)
    monkeypatch.setattr(checks, "gh_json", api)
    monkeypatch.setattr(checks.subprocess, "run", download)
    source_root = tmp_path / "downloaded"
    monkeypatch.setattr(sys, "argv", ["candidate_recheck.py", "download", "--run-id", "123", "--commit", COMMIT,
        "--project-root", str(project), "--source-root", str(source_root), "--sha256", artifact["sha"],
        "--bytes", str(artifact["bytes"])])
    checks.main()
    assert commands == [["gh", "api", "repos/Eysn0130/FundsTrace/actions/artifacts/456/zip"]]
    assert checks.read_json(source_root / "source.json")["artifactId"] == 456
    assert (source_root / "artifact/windows-candidate.json").read_bytes() == (artifact["base"] / "windows-candidate.json").read_bytes()
    if version == "0.2.1":
        assert checks.read_json(source_root / "source.json")["sourceAttempt"] == "1"
        run["run_attempt"] = 2
        retry = tmp_path / "retry"
        monkeypatch.setattr(sys, "argv", [str(retry) if arg == str(source_root) else arg for arg in sys.argv])
        with pytest.raises(ValueError, match="Lifecycle identity differs"):
            checks.main()
        assert not (retry / "source.json").exists()


@pytest.mark.parametrize("field,wrong", [
    ("id", 999), ("event", "push"), ("status", "in_progress"), ("conclusion", "failure"),
    ("path", ".github/workflows/other.yml"), ("head_sha", "b" * 40),
    ("repository", {"full_name": "other/FundsTrace"}), ("head_repository", {"full_name": "fork/FundsTrace"}),
])
def test_wrong_source_run_cannot_supply_an_artifact(origin, field, wrong):
    run, artifact = origin
    run[field] = wrong
    with pytest.raises(ValueError):
        checks.validate_source(run, [artifact], "123", COMMIT)


@pytest.mark.parametrize("change", [
    lambda values: values.clear(), lambda values: values.append({**values[0], "id": 789}),
    lambda values: values.append(dict(values[0])), lambda values: values[0].update(expired=True),
    lambda values: values[0].update(workflow_run={"id": 999, "head_sha": COMMIT}),
    lambda values: values[0].update(workflow_run={"id": 123, "head_sha": "c" * 40}),
    lambda values: values[0].update(name="fundstrace-windows-x64-candidate-999"),
])
def test_missing_duplicate_expired_and_rebound_artifacts_fail(origin, change):
    run, artifact = origin
    values = [artifact]
    change(values)
    with pytest.raises(ValueError):
        checks.validate_source(run, values, "123", COMMIT)


def test_installer_artifact_is_verified_before_payload_exists_and_preserves_originals(artifact, tmp_path):
    manifest = (artifact["base"] / "windows-candidate.json").read_bytes()
    sums = (artifact["base"] / "windows-candidate.sha256").read_bytes()
    source = verify(artifact)
    assert not (artifact["base"] / "electron/win-unpacked").exists()
    assert checks.verify_payload(source, unpack(artifact, tmp_path))["fileCount"] == 3
    assert (artifact["base"] / "windows-candidate.json").read_bytes() == manifest
    assert (artifact["base"] / "windows-candidate.sha256").read_bytes() == sums


@pytest.mark.parametrize("fault", ["missing", "extra", "bytes", "hash", "native"])
def test_unpacked_payload_requires_the_exact_set_bytes_hashes_and_native_manifest(artifact, tmp_path, fault):
    source = verify(artifact)
    root = unpack(artifact, tmp_path)
    file = root / "FundsTrace.exe"
    if fault == "missing":
        file.unlink()
    elif fault == "extra":
        (root / "unlisted.dll").write_bytes(b"extra")
    elif fault == "bytes":
        file.write_bytes(file.read_bytes() + b"extra")
    elif fault == "hash":
        file.write_bytes(b"x" * file.stat().st_size)
    else:
        (root / "resources/backend/build-manifest.json").write_bytes(b"{}")
    with pytest.raises(ValueError):
        checks.verify_payload(source, root)


@pytest.mark.parametrize("fault", ["sha", "bytes", "evidence_missing", "evidence_extra", "nested_checksums", "manifest", "native"])
def test_original_artifact_rejects_changed_or_incomplete_evidence(artifact, fault):
    if fault == "sha":
        artifact["sha"] = "d" * 64
    elif fault == "bytes":
        artifact["bytes"] += 1
    elif fault == "evidence_missing":
        (artifact["base"] / "fresh-standard-user/compatibility.json").unlink()
    elif fault == "evidence_extra":
        (artifact["base"] / "extra.json").write_text("{}")
    elif fault == "nested_checksums":
        (artifact["base"] / "extra").mkdir()
        (artifact["base"] / "extra/windows-candidate.sha256").write_text("unbound nested checksums")
    elif fault == "manifest":
        (artifact["base"] / "windows-candidate.json").write_text("{}")
    else:
        (artifact["base"] / "backend/funds-trace-backend/build-manifest.json").write_text("{}")
    with pytest.raises(ValueError):
        verify(artifact)


def test_original_manifest_declaration_cannot_disagree_with_artifact_and_payload(artifact, tmp_path):
    source = verify(artifact)
    root = unpack(artifact, tmp_path)
    # Even if a caller tampers with the remembered checksum, the original
    # candidate declaration still has to equal both native manifest files.
    source["nativeManifestSha256"] = "d" * 64
    with pytest.raises(ValueError, match="three native"):
        checks.verify_payload(source, root)


def test_artifact_native_manifest_must_equal_the_original_candidate_declaration(artifact):
    native = artifact["base"] / "backend/funds-trace-backend/build-manifest.json"
    native.write_bytes(json_bytes({"platform": "win32", "arch": "x64", "protocol": 1, "other": "different"}))
    sums = artifact["base"] / "windows-candidate.sha256"
    lines = sums.read_text().splitlines()
    name = "build/desktop/backend/funds-trace-backend/build-manifest.json"
    sums.write_text("\n".join(f"{checks.digest(native)}  {name}" if line.endswith("  " + name) else line
                              for line in lines) + "\n")
    with pytest.raises(ValueError, match="Original native manifest differs"):
        verify(artifact)


def rebind_original(base, candidate):
    """Keep all ordinary artifact checksums valid while testing conflicting declarations."""
    (base / "windows-candidate.json").write_bytes(json_bytes(candidate))
    sums = base / "windows-candidate.sha256"
    entries = {checks.PREFIX + path.relative_to(base).as_posix(): checks.digest(path)
               for path in base.rglob("*") if path.is_file() and path != sums}
    entries.update({item["path"]: item["sha256"] for item in candidate["files"]})
    sums.write_text("".join(f"{value}  {name}\n" for name, value in entries.items()))


@pytest.mark.parametrize("field,wrong", [("bytes", 1), ("sha256", "d" * 64)])
def test_downloaded_native_manifest_must_match_payload_record_before_unpack(artifact, field, wrong):
    candidate = artifact["candidate"]
    native = next(entry for entry in candidate["files"]
                  if entry["path"] == checks.PAYLOAD + "resources/backend/build-manifest.json")
    native[field] = wrong
    rebind_original(artifact["base"], candidate)
    with pytest.raises(ValueError, match="Original native manifest differs"):
        verify(artifact)


@pytest.mark.parametrize("fault", [None, "omitted", "missing", "changed", "undeclared", "runtime"])
def test_recheck_binds_llama_receipt_to_candidate_and_payload_even_with_recomputed_sums(tmp_path, fault):
    artifact = make_artifact(tmp_path, "0.2.1")
    base = artifact["base"]
    if fault != "omitted":
        candidate, raw, _ = bind_llama(base)
        receipt = base / "llama-receipt.json"
        if fault == "missing":
            receipt.unlink()
        elif fault == "changed":
            receipt.write_bytes(raw + b"\n")
        elif fault == "undeclared":
            del candidate["llamaRuntimeReceiptSha256"]
        elif fault == "runtime":
            candidate["files"][-1]["bytes"] += 1
        rebind_original(base, candidate)
    if fault is None:
        assert verify(artifact, "0.2.1")["targetVersion"] == "0.2.1"
    else:
        with pytest.raises(ValueError, match="llama"):
            verify(artifact, "0.2.1")


def test_historical_recheck_does_not_accept_an_undeclared_runtime_receipt(artifact):
    (artifact["base"] / "llama-receipt.json").write_bytes(b"{}")
    rebind_original(artifact["base"], artifact["candidate"])
    with pytest.raises(ValueError, match="llama"):
        verify(artifact)


@pytest.mark.parametrize("field,wrong", [("mode", "upgrade"), ("currentInstallerBytes", 99),
                                          ("currentInstallerSha256", "e" * 64)])
def test_original_fresh_report_cannot_claim_another_mode_or_exe(artifact, field, wrong):
    file = artifact["base"] / "fresh-standard-user/compatibility.json"
    value = checks.read_json(file)
    value[field] = wrong
    file.write_bytes(json_bytes(value))
    candidate_file = artifact["base"] / "windows-candidate.json"
    candidate = checks.read_json(candidate_file)
    candidate["freshUserCompatibilitySha256"] = checks.digest(file)
    candidate_file.write_bytes(json_bytes(candidate))
    sums = artifact["base"] / "windows-candidate.sha256"
    replacements = {"build/desktop/fresh-standard-user/compatibility.json": checks.digest(file),
                    "build/desktop/windows-candidate.json": checks.digest(candidate_file)}
    lines = []
    for line in sums.read_text().splitlines():
        digest, name = line.split("  ", 1)
        lines.append(f"{replacements.get(name, digest)}  {name}")
    sums.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="fresh-user identity"):
        verify(artifact)


@pytest.fixture(params=["/", "\\"], ids=["posix-separator", "windows-separator"])
def zipfile_with_separator(request, monkeypatch):
    private = types.ModuleType("candidate_recheck_private_zipfile")
    private.__file__ = zipfile.__file__
    exec(compile(Path(zipfile.__file__).read_bytes(), zipfile.__file__, "exec"), private.__dict__)

    class OsWithSeparator:
        sep = request.param

        def __getattr__(self, name):
            return getattr(os, name)

    private.os = OsWithSeparator()
    original_zipfile, original_separator = checks.zipfile, os.sep
    with monkeypatch.context() as patch:
        patch.setattr(checks, "zipfile", private)
        yield private
    assert checks.zipfile is original_zipfile
    assert os.sep == original_separator and zipfile.os is os


def write_raw_zip_member(module, archive, name, content):
    info = module.ZipInfo(name)
    info.filename = name
    with module.ZipFile(archive, "w") as zipped:
        zipped.writestr(info, content)
    with module.ZipFile(archive) as zipped:
        [member] = zipped.infolist()
        assert member.orig_filename == name
        return member.filename


@pytest.mark.parametrize("name", ["../escape", "/absolute", "C:/drive", "a\\b", "a/../b"])
def test_artifact_extraction_rejects_unsafe_paths(tmp_path, name, zipfile_with_separator):
    archive = tmp_path / "input.zip"
    write_raw_zip_member(zipfile_with_separator, archive, name, b"no")
    with pytest.raises(ValueError):
        checks.extract_artifact(archive, tmp_path / "extract")
    assert not list((tmp_path / "extract").rglob("*"))


def test_artifact_extraction_rejects_raw_nul_before_filename_truncation(tmp_path, zipfile_with_separator):
    archive = tmp_path / "input.zip"
    assert write_raw_zip_member(zipfile_with_separator, archive, "a\0b", b"no") == "a"
    with pytest.raises(ValueError, match="Artifact member name was normalized"):
        checks.extract_artifact(archive, tmp_path / "extract")
    assert not list((tmp_path / "extract").rglob("*"))


def test_artifact_extraction_preserves_legal_names_and_exact_bytes(tmp_path, zipfile_with_separator):
    archive = tmp_path / "input.zip"
    files = {"root.json": b"{}\n", "normal/path.bin": b"\0\xff\x01",
             "中文 目录/合法 文件.csv": "合成,数据\n".encode()}
    directories = ["empty directory/", "中文 目录/"]
    with zipfile_with_separator.ZipFile(archive, "w") as zipped:
        for name in directories:
            zipped.writestr(name, b"")
        for name, content in files.items():
            zipped.writestr(name, content)
    with zipfile_with_separator.ZipFile(archive) as zipped:
        assert [(item.orig_filename, item.filename) for item in zipped.infolist()] == [
            (name, name) for name in [*directories, *files]]
    destination = tmp_path / "extract"
    checks.extract_artifact(archive, destination)
    assert {file.relative_to(destination).as_posix(): file.read_bytes()
            for file in destination.rglob("*") if file.is_file()} == files
    assert {file.relative_to(destination).as_posix() for file in destination.rglob("*") if file.is_dir()} == {
        "empty directory", "中文 目录", "normal"}


@pytest.mark.parametrize("zipfile_with_separator", ["\\"], indirect=True, ids=["windows-separator"])
def test_artifact_extraction_accepts_backslash_normalized_by_the_windows_writer(tmp_path, zipfile_with_separator):
    archive = tmp_path / "input.zip"
    content = b"legal normalized writer output\0\xff"
    with zipfile_with_separator.ZipFile(archive, "w") as zipped:
        zipped.writestr("a\\b", content)
    with zipfile_with_separator.ZipFile(archive) as zipped:
        [member] = zipped.infolist()
        assert member.orig_filename == member.filename == "a/b"
    destination = tmp_path / "extract"
    checks.extract_artifact(archive, destination)
    assert (destination / "a/b").read_bytes() == content
    assert {file.relative_to(destination).as_posix() for file in destination.rglob("*")} == {"a", "a/b"}


def test_original_artifact_changed_after_download_cannot_be_used(artifact, tmp_path):
    source = verify(artifact)
    (artifact["base"] / "windows-candidate.sha256").write_text("altered\n")
    with pytest.raises(ValueError, match="changed after download"):
        checks.verify_payload(source, unpack(artifact, tmp_path))


def test_second_run_receipt_has_candidate_source_and_no_release_claims():
    value = {"status": "passed", "source": checks.SOURCE_KIND, "rebuilt": False,
             "sourceRun": "123", "testRun": "999", "sourceCommit": COMMIT, "testCommit": COMMIT,
             "artifactId": 456, "artifactName": "fundstrace-windows-x64-candidate-123",
             "targetVersion": VERSION, "targetSha256": "a" * 64, "targetBytes": 123,
             "originalManifestSha256": "b" * 64, "originalChecksumsSha256": "c" * 64,
             "nativeManifestSha256": "d" * 64, "upgradeBaseline": {"targetVersion": VERSION},
             "reports": {"fresh/compatibility.json": {"bytes": 2, "sha256": "a" * 64}}}
    assert checks.validate_receipt(value) is value
    for update in ({"source": "published GitHub Release installer"}, {"targetReleaseTag": "v0.1.13"},
                   {"rebuilt": True}, {"testCommit": "b" * 40}, {"testRun": "123"}, {"artifactId": 0}):
        with pytest.raises(ValueError):
            checks.validate_receipt({**value, **update})


@pytest.fixture
def lifecycle_reports(artifact, tmp_path):
    source = verify(artifact)
    root = tmp_path / "reports"
    (root / "standard-user").mkdir(parents=True)
    (root / "fresh-standard-user").mkdir()
    identity = {"status": "passed", "upgradeBaseline": source["upgradeBaseline"],
                "priorVersion": "0.1.12", "currentVersion": VERSION,
                "priorInstallerSha256": source["upgradeBaseline"]["prior"]["sha256"],
                "priorInstallerBytes": source["upgradeBaseline"]["prior"]["bytes"],
                "currentInstallerSha256": source["targetSha256"], "currentInstallerBytes": source["targetBytes"],
                "checks": {"cleanup": "passed"}}
    compatibility = {"status": "passed", "checks": {"standardAccount": True, "cleanup": True}}
    fresh = {"status": "passed", "mode": "fresh", "targetVersion": VERSION,
             "currentInstallerSha256": source["targetSha256"], "currentInstallerBytes": source["targetBytes"]}
    preferences = b'{"window":{"width":1080},"sidebar":true}\n'
    preference_evidence = {"firstStartupPreferencesBase64": base64.b64encode(preferences).decode("ascii"),
                           "firstStartupPreferencesSha256": sha(preferences),
                           "firstStartupPreferencesBytes": len(preferences)}
    files = {"native-installer-smoke.json": identity,
             "native-installed-app-smoke.json": {"status": "passed"},
             "native-import-recovery-smoke.json": {"status": "passed"},
             "standard-user/native-installer-smoke.json": identity,
             "standard-user/compatibility.json": compatibility,
             "standard-user/standard-user-environment.json": {"ownTemporaryRemoved": True},
             "fresh-standard-user/compatibility.json": {**compatibility, **fresh},
             "fresh-standard-user/native-installer-smoke.json": {**fresh, **preference_evidence, "fixtureOrigin": "current-seeded",
                                                                  "checks": {"freshInstalled": "passed", "freshStartup": "passed",
                                                                             "frozenBackendFormats": "passed", "cleanup": "passed"}},
             "fresh-standard-user/fresh-startup-smoke.json": {"status": "passed", "mode": "fresh-startup",
                                                              "checks": {key: True for key in (
                     "freshStateInitiallyAbsent", "installedExecutableStarted", "authenticatedWorkspaceLoaded", "defaultCaseEmpty",
                     "activationFree", "noPageExceptions", "normalClose", "backendReleasedAfterClose", "clientCreatedDefaultData")}},
             "fresh-standard-user/installed-formats-smoke.json": {"status": "passed", "checks": {key: True for key in (
                     "fourFormatsExact", "deterministicControls", "sourceReportsAndTraces", "publicRawPackageFacts",
                     "cancellationChainExact", "lateConflictExact", "suffixlessPackageExact", "cleanProcessRestore",
                     "reimportAddsZero", "desktopAuthentication", "activationFree", "ownedRuntime", "eofShutdown", "cleanup")}}}
    for name, value in files.items():
        (root / name).write_bytes(json_bytes(value))
    (root / "fresh-standard-user/native-installed-app.png").write_bytes(b"synthetic screenshot")
    return root, source


def test_receipt_binds_fresh_upgrade_reports_and_environment_without_a_status_field(lifecycle_reports):
    root, source = lifecycle_reports
    result = checks.collect_reports(root, source)
    assert result["fresh-standard-user/native-installed-app.png"]["sha256"] == sha(b"synthetic screenshot")
    assert "standard-user/standard-user-environment.json" in result


@pytest.fixture
def current_lifecycle(tmp_path):
    artifact = make_artifact(tmp_path, "0.2.1")
    candidate, _, _ = bind_llama(artifact["base"])
    rebind_original(artifact["base"], candidate)
    source = verify(artifact, "0.2.1")
    root = tmp_path / "recheck"
    source.update(sourceRun="123", sourceAttempt="1", sourceCommit=COMMIT,
                  testRun="999", testAttempt="2", testCommit=COMMIT)
    reports = current_reports(artifact["baseline"], artifact["sha"], artifact["bytes"],
                              source["nativeManifestSha256"], run="999", attempt="2")
    for name, raw in reports.items():
        (root / name).parent.mkdir(exist_ok=True, parents=True)
        (root / name).write_bytes(raw)
    return root, source


@pytest.mark.parametrize("account", ["", "standard-user"])
@pytest.mark.parametrize("section,key", [
    ("checks", key) for key in ("priorUiPresentationBaseline", "upgradeFirstStartup", "priorLibraryRetained",
                                "upgradedPresentationPreferences", "legacyCasePackageCompatible",
                                "sameVersionReinstalled", "runningAppReplacedInOneRun", "reinstalledPresentationPreferences",
                                "syntheticDataRetained")
] + [("priorUiPresentationBaseline", key) for key in (*PRIOR_UI_FLAGS, "windowStateRendererReadable",
     "originalSha256", "baselineSha256", "expectedDefaultCaseSha256", "priorVersion")]
  + [(section, key) for section in ("upgradedDataChecks", "reinstalledDataChecks") for key in DATA_FLAGS])
def test_current_recheck_requires_every_upgrade_proof(current_lifecycle, account, section, key):
    root, source = current_lifecycle
    path = root / account / "native-installer-smoke.json"
    report = checks.read_json(path)
    original = report[section].pop(key)
    for wrong in (None, 0, 1, not original, "true"):
        if wrong is not None:
            report[section][key] = wrong
        path.write_bytes(json_bytes(report))
        with pytest.raises(ValueError):
            checks.collect_reports(root, source)


@pytest.fixture
def receipt_command(current_lifecycle, monkeypatch):
    root, source = current_lifecycle
    source = {key: value for key, value in source.items() if not key.startswith("test")}
    source.update(source=checks.SOURCE_KIND, rebuilt=False, sourceRun="123", sourceCommit=COMMIT,
                  artifactId=456, artifactName="fundstrace-windows-x64-candidate-123")
    source_file = root.parent / "source.json"
    output = root.parent / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["candidate_recheck.py", "receipt", "--source", str(source_file),
        "--report-root", str(root), "--commit", COMMIT, "--test-run", "999", "--test-attempt", "2", "--output", str(output)])
    checks.write_json(source_file, source)
    preparation = {key: source[key] for key in (
        "source", "rebuilt", "sourceCommit", "sourceRun", "sourceAttempt", "artifactId", "artifactName", "targetVersion",
        "targetSha256", "targetBytes", "originalManifestSha256", "originalChecksumsSha256", "upgradeBaseline")}
    preparation.update(status="passed", schemaVersion=1, testCommit=COMMIT, testRun="999", testAttempt="2",
                       extractedApplicationSha256=sha(APPLICATION_EXE), applicationIcon=executable_icon(sha(APPLICATION_EXE)),
                       installerIcon=executable_icon(source["targetSha256"]))
    checks.write_json(root / "preparation.json", preparation)
    return root, source, output


@pytest.mark.parametrize("key,wrong", [
    ("applicationIcon", {"schemaVersion": 1, "status": "failed"}), ("installerIcon", None),
    ("applicationIcon", executable_icon("4" * 64)),
    ("testAttempt", "1"), ("sourceAttempt", "2"),
    ("artifactId", 999), ("sourceRun", "555"), ("testRun", "555"), ("testCommit", "b" * 40),
    ("rebuilt", 0), ("targetSha256", "c" * 64), ("extractedApplicationSha256", "f" * 64),
    ("originalChecksumsSha256", "1" * 64), ("upgradeBaseline", None), ("failedCheck", "installerIcon"),
])
def test_recheck_preparation_must_match_source_and_run(receipt_command, key, wrong):
    root, _, output = receipt_command
    path = root / "preparation.json"
    report = checks.read_json(path)
    report[key] = wrong
    path.write_bytes(json_bytes(report))
    with pytest.raises(ValueError):
        checks.main()
    assert not output.exists()


def test_current_receipt_cannot_drop_account_reports_or_rebind_recovery(receipt_command):
    _, source, output = receipt_command
    checks.main()
    receipt = checks.read_json(output)
    assert sum(name.endswith(".png") for name in receipt["reports"]) == 15
    for key in receipt["reports"]:
        incomplete = {**receipt, "reports": receipt["reports"].copy()}
        del incomplete["reports"][key]
        with pytest.raises(ValueError, match="Incomplete recheck receipt"):
            checks.validate_receipt(incomplete)
    base = Path(source["evidenceRoot"])
    candidate = checks.read_json(base / "windows-candidate.json")
    candidate["importRecoveryReportSha256"] = "f" * 64
    rebind_original(base, candidate)
    with pytest.raises(ValueError, match="digest differs: native-import-recovery"):
        checks.verify_artifact(base, "0.2.1", source["targetSha256"], source["targetBytes"], source["upgradeBaseline"],
                               origin=source)


def check_missing_images(folder, verify):
    for image in sorted(folder.glob("*.png")):
        data = image.read_bytes()
        image.unlink()
        with pytest.raises(ValueError, match="screenshots"):
            verify()
        image.write_bytes(data)


def replace_normal_with_small(folder):
    path = folder / "native-installed-app-smoke.json"
    app = checks.read_json(path)
    by_label = {item["label"]: item for item in app["startup"]["waiting"]["screenshots"]}
    normal, small = by_label["normal"], by_label["small"]
    normal.update(width=683, height=284)
    (folder / normal["path"]).write_bytes((folder / small["path"]).read_bytes())
    path.write_bytes(json_bytes(app))


def test_receipt_rejects_relabelled_startup_png(receipt_command):
    root, _, output = receipt_command
    replace_normal_with_small(root / "standard-user")
    with pytest.raises(ValueError, match="PNG"):
        checks.main()
    assert not output.exists()


def test_published_update_rejects_relabelled_startup_png(published_upgrade, tmp_path, monkeypatch):
    args, *_ = published_command(published_upgrade, tmp_path, True)
    monkeypatch.setattr(sys, "argv", args)
    replace_normal_with_small(published_upgrade[0] / "standard-user")
    with pytest.raises(ValueError, match="PNG"):
        checks.main()


def test_recheck_requires_actual_account_screenshots_and_declared_capture_digests(receipt_command):
    root, _, output = receipt_command
    for folder in (root, root / "standard-user", root / "fresh-standard-user"):
        check_missing_images(folder, checks.main)
    path = root / "standard-user/native-installed-app-smoke.json"
    app = checks.read_json(path)
    app["workspaceWindowIcons"]["taskbarCapture"] = dict(
        status="captured", width=1, height=1, sha256=sha(PNG), reviewed=False)
    capture = app["startup"]["nativeWindows"]["initialCapture"]
    capture.update(status="passed", failedCheck=None)
    capture["screenshot"].update(captured=True, width=1, height=1, sha256=sha(PNG))
    path.write_bytes(json_bytes(app))
    for name in ("native-installed-app.taskbar.png", "native-installed-app.startup-native-default.png"):
        with pytest.raises(ValueError, match="screenshots"):
            checks.main()
        (path.parent / name).write_bytes(PNG)
    for name in ("native-installed-app.taskbar.png", "native-installed-app.startup-native-default.png"):
        image = path.parent / name
        image.write_bytes(PNG + b"changed")
        with pytest.raises(ValueError, match="checksum"):
            checks.main()
        image.write_bytes(PNG)
    image = path.parent / "native-installed-app.graph.png"
    original = image.read_bytes()
    image.write_bytes(b"not an image")
    with pytest.raises(ValueError, match="PNG"):
        checks.main()
    image.write_bytes(original)
    assert not output.exists()
    checks.main()
    receipt = checks.read_json(output)
    assert sum(name.endswith(".png") for name in receipt["reports"]) == 17


@pytest.mark.parametrize("field,wrong", [
    ("missing", None), ("status", "failed"), ("schemaVersion", True), ("version", "0.1.17"),
    ("failedCheck", "packageIdentity"), ("checks", {}), ("checks.exactHostAllowlist", None),
    ("checks.sourceHashes", 1), ("hostFiles", {}), ("hostFiles.backend.cjs", None),
    ("digest", None), ("appArchiveSha256", sha(b"another archive")), ("no-asar", None), ("empty-asar", None),
])
def test_receipt_requires_original_host_proof_even_with_recomputed_hashes(receipt_command, field, wrong):
    root, source, output = receipt_command
    base = Path(source["evidenceRoot"])
    candidate = checks.read_json(base / "windows-candidate.json")
    path = base / HOST_REPORT
    if field == "missing":
        path.unlink()
    elif field == "digest":
        candidate["hostResourcesReportSha256"] = "c" * 64
    elif field == "no-asar":
        candidate["files"] = [entry for entry in candidate["files"] if entry["path"] != ASAR_PATH]
    elif field == "empty-asar":
        next(entry for entry in candidate["files"] if entry["path"] == ASAR_PATH)["bytes"] = 0
    else:
        host = checks.read_json(path)
        if field == "hostFiles.backend.cjs":
            del host["hostFiles"]["backend.cjs"]
        else:
            change_report(host, field, wrong)
        path.write_bytes(json_bytes(host))
        candidate["hostResourcesReportSha256"] = checks.digest(path)
    rebind_original(base, candidate)
    for record in (root / "preparation.json", root.parent / "source.json"):
        value = checks.read_json(record)
        value.update(originalManifestSha256=checks.digest(base / "windows-candidate.json"),
                     originalChecksumsSha256=checks.digest(base / "windows-candidate.sha256"))
        record.write_bytes(json_bytes(value))
    with pytest.raises(ValueError, match="host|asar"):
        checks.main()
    assert not output.exists()


def test_recheck_payload_binds_actual_asar_and_rechecks_original_report(tmp_path):
    artifact = make_artifact(tmp_path, "0.2.1")
    base = artifact["base"]
    source = dict(evidenceRoot=str(base), targetVersion="0.2.1",
                  nativeManifestSha256=artifact["candidate"]["nativeManifestSha256"],
                  originalManifestSha256=checks.digest(base / "windows-candidate.json"),
                  originalChecksumsSha256=checks.digest(base / "windows-candidate.sha256"))
    payload = unpack(artifact, tmp_path)
    assert checks.verify_payload(source, payload)["status"] == "passed"
    path = payload / "resources/app.asar"
    path.write_bytes(b"!" + ASAR[1:])
    with pytest.raises(ValueError, match="app.asar"):
        checks.verify_payload(source, payload)
    path.write_bytes(ASAR)
    (base / HOST_REPORT).write_bytes(b"{}")
    with pytest.raises(ValueError, match="host"):
        checks.verify_payload(source, payload)


def png_with_data(data):
    """Replace IDAT in the 1x1 grayscale/alpha fixture, keeping a valid chunk CRC."""
    return (PNG[:33] + len(data).to_bytes(4, "big") + b"IDAT" + data +
            zlib.crc32(b"IDAT" + data).to_bytes(4, "big") + PNG[-12:])


@pytest.mark.parametrize("invalid", [
    PNG[:9], PNG[:-1], PNG[:-12], PNG + b"suffix", PNG[:30] + b"bad" + PNG[33:],
    png_with_data(b"not zlib"), png_with_data(zlib.compress(b"\x00\xff")),
    png_with_data(zlib.compress(b"\x05\x00\xff")), png_with_data(zlib.compress(b"\x00\xff\xff")[:-1]),
    png_with_data(zlib.compress(b"\x00\xff\xff\xff")),
], ids=["header-only", "truncated", "missing-end", "after-end", "crc", "zlib", "short-row",
        "filter", "short-stream", "long-row"])
def test_receipt_requires_complete_decodable_png(receipt_command, invalid):
    root, _, output = receipt_command
    # Keep exercising the full decoder even when the fixed graph dimensions
    # alone would reject the damaged 1x1 fixture before reading its IDAT.
    with pytest.raises(ValueError, match="Invalid PNG evidence"):
        checks.release_evidence.validate_png(invalid, "damaged.png")
    (root / "standard-user/native-installed-app.graph.png").write_bytes(invalid)
    with pytest.raises(ValueError, match="PNG"):
        checks.main()
    assert not output.exists()


def test_recheck_decodes_multiple_idat_chunks_and_matches_native_size(receipt_command):
    from PIL import Image

    root, _, output = receipt_command
    folder = root / "fresh-standard-user"
    path = folder / "native-installed-app.startup-native-minimum.png"
    # A row spans decode blocks. Pillow independently encodes and reads the full raster.
    size = (683, 284)
    Image.new("RGBA", size, "white").save(path, compress_level=0)
    assert path.read_bytes().count(b"IDAT") > 1
    with Image.open(path) as image:
        image.load()
        assert image.size == size
    app = folder / "native-installed-app-smoke.json"
    report = checks.read_json(app)
    capture = report["startup"]["nativeWindows"]["minimumCapture"]
    capture.update(status="passed", failedCheck=None)
    capture["screenshot"].update(captured=True, width=683, height=285, sha256=checks.digest(path))
    app.write_bytes(json_bytes(report))
    with pytest.raises(ValueError, match="PNG dimensions"):
        checks.main()
    capture["screenshot"]["height"] = 284
    app.write_bytes(json_bytes(report))
    checks.main()
    assert checks.read_json(output)["reports"][f"fresh-standard-user/{path.name}"]["sha256"] == checks.digest(path)


def test_receipt_rejects_replays_but_accepts_identical_results_from_the_new_attempt(receipt_command):
    root, source, output = receipt_command
    original = Path(source["evidenceRoot"])
    files = sorted(checks.CURRENT_RECEIPT_FILES - {"preparation.json"})
    previous = {name: (original / name).read_bytes() for name in files}
    current = {name: (root / name).read_bytes() for name in files}
    assert len(files) == 15
    for name in files:
        a, b = json.loads(previous[name]), json.loads(current[name])
        assert a.pop("lifecycle") != b.pop("lifecycle")
        assert a == b

    def reject(replacements):
        for name, data in replacements.items():
            (root / name).write_bytes(data)
        with pytest.raises(ValueError, match="Lifecycle identity differs"):
            checks.main()
        assert not output.exists()
        for name in replacements:
            (root / name).write_bytes(current[name])

    reject(previous)
    for name in files:
        reject({name: previous[name]})
    reject({"standard-user/" + name: current[name] for name in files if "/" not in name})
    reject({"standard-user/standard-user-environment.json": current["fresh-standard-user/standard-user-environment.json"]})
    # Reruns keep the same commit, installer, run ID and roles. Only the attempt differs.
    stale = {}
    for name, data in current.items():
        record = json.loads(data)
        record["lifecycle"]["testAttempt"] = "1"
        stale[name] = json_bytes(record)
    reject(stale)
    checks.main()
    receipt = checks.read_json(output)
    assert (receipt["sourceRun"], receipt["sourceAttempt"], receipt["testRun"], receipt["testAttempt"]) == (
        "123", "1", "999", "2")
    assert all(receipt["reports"][name]["sha256"] == sha(data) for name, data in current.items())


@pytest.mark.parametrize("account", ["", "standard-user", "fresh-standard-user"])
def test_current_recheck_needs_each_accounts_own_child_evidence(current_lifecycle, account):
    root, source = current_lifecycle
    folder = root / account
    required = ["native-installed-app-smoke.json", "native-import-recovery-smoke.json"]
    if account:
        required.append("standard-user-environment.json")
    for name in required:
        path = folder / name
        original = path.read_bytes()
        path.unlink()
        with pytest.raises(ValueError):
            checks.collect_reports(root, source)
        path.write_bytes(original)
    sections = [("native-import-recovery-smoke.json", "checks", RECOVERY_FLAGS)]
    if account == "fresh-standard-user":
        sections.extend([
            ("native-installer-smoke.json", "currentSeededDataChecks", SEED_FLAGS),
            ("native-installer-smoke.json", "currentDataChecks", CURRENT_FLAGS),
            ("native-installer-smoke.json", "reinstalledDataChecks", CURRENT_FLAGS),
        ])
    for name, section, keys in sections:
        path = folder / name
        original = path.read_bytes()
        for key in keys:
            report = json.loads(original)
            del report[section][key]
            path.write_bytes(json_bytes(report))
            with pytest.raises(ValueError, match=key):
                checks.collect_reports(root, source)
        path.write_bytes(original)
    checks.collect_reports(root, source)


@pytest.mark.parametrize("area,scale,initial,first,second", [
    ((1920, 1040), 1, (1440, 810), (1360, 725), (1440, 730)),
    ((1024, 728), 1, (1024, 720), (1024, 725), (1024, 728)),
    ((1536, 832), 1.25, (1365, 768), (1360, 725), (1440, 730)),
    ((1440, 860), 1.5, (1376, 774), (1360, 725), (1440, 730)),
])
def test_fresh_and_upgrade_keep_native_dpi_tolerances(receipt_command, area, scale, initial, first, second):
    root, _, output = receipt_command
    for account, before, after in (("fresh-standard-user", initial, first), ("standard-user", first, second)):
        path = root / account / "native-installed-app-smoke.json"
        app = checks.read_json(path)
        memory = app["presentationMemory"] = presentation(area, before, after, scale)
        memory["savedNormalBounds"]["x"] = -2
        memory["restored"]["native"]["y"] = int(2 * scale)
        memory["restored"]["nativeRestore"]["After"]["ElectronWindow"]["Y"] = int(2 * scale)
        # Agent initialization need not wait for workbench readiness.
        app["startup"]["agent"] = {"session-bound": 100, "input-ready": 200, "workbench-ready": 300, "entered": 300}
        path.write_bytes(json_bytes(app))
    checks.main()
    assert checks.read_json(output)["status"] == "passed"


def change_report(report, field, value):
    if field == "preferenceBytes":
        # The original bytes, size, hash and pre-merge digest agree. Only their meaning conflicts.
        report.update(firstStartupPreferencesBase64=base64.b64encode(value).decode(),
                      firstStartupPreferencesBytes=len(value), firstStartupPreferencesSha256=sha(value))
        report["presentationPreferenceFixture"]["beforeSha256"] = sha(value)
        return
    *parents, key = field.split(".")
    for parent in parents:
        report = report[int(parent) if isinstance(report, list) else parent]
    if value is None:
        del report[key]
    else:
        report[key] = value


UPGRADE_FAULTS = [
    ("standard-user", "native-installed-app-smoke.json", "startup.waiting.matrix", None),
    ("standard-user", "native-installed-app-smoke.json", "startup.waiting.matrix.19.resources.iconLoaded", False),
    ("standard-user", "native-installed-app-smoke.json", "startup.waiting.matrix.19.overflow.width", 743),
    ("standard-user", "native-installed-app-smoke.json", "startup.waiting.matrix.19.surface.height", 240),
    ("", "native-installed-app-smoke.json", "startup.waiting.screenshots.0.deviceScaleFactor", True),
    ("standard-user", "compatibility.json", "limits.networkIsolation", None),
    ("standard-user", "native-import-recovery-smoke.json", "synthetic", None),
    ("", "native-import-recovery-smoke.json", "limits", None),
    ("", "native-import-recovery-smoke.json", "limits.defaultUserDataTouched", True),
    ("standard-user", "native-import-recovery-smoke.json", "limits.windowsActionsNativeBackendOnly", False),
    ("standard-user", "native-installer-smoke.json", "shortcutIcons.status", "failed"),
    ("", "native-installer-smoke.json", "shortcutIcons.pathBindings.desktopShortcut.targetFileMatch", False),
    ("standard-user", "native-installed-app-smoke.json", "analysisWindowIcons.visibleWindowCount", 1),
    ("", "native-installed-app-smoke.json", "workspaceWindowIcons.iconComparisons.0.Matched", False),
    ("", "native-installed-app-smoke.json", "analysisWindowIcons.status", "failed"),
    ("standard-user", "native-installed-app-smoke.json", "workspaceWindowIcons.checks.visibleWindowIcons", "failed"),
    ("standard-user", "native-installed-app-smoke.json", "startup.completion.observation.scriptErrors", 1),
    ("", "native-installed-app-smoke.json", "startup.completion.observation.resourceErrors", False),
    ("", "native-installed-app-smoke.json", "startup.completion.observation.cspViolations", 1),
    ("", "native-installed-app-smoke.json", "startup.completion.handoff.targetDisposed", False),
    ("standard-user", "native-installed-app-smoke.json", "startup.completion", None),
    ("standard-user", "native-installed-app-smoke.json", "startup.completion.handoff.observedSpanMs", 200),
    ("", "native-installed-app-smoke.json", "startup.completion.observation.samples.2.contentOpacity", 1),
    ("standard-user", "native-installed-app-smoke.json", "workspaceGraphStep", "wait-ready"),
    ("", "native-installed-app-smoke.json", "startup.waiting.screenshots.1.path", "native-installed-app.png"),
    ("", "native-installer-smoke.json", "lifecycle.testCommit", "b" * 40),
    ("standard-user", "native-installed-app-smoke.json", "lifecycle.accountRole", "main"),
    ("", "native-import-recovery-smoke.json", "lifecycle.targetSha256", "f" * 64),
    ("standard-user", "standard-user-environment.json", "lifecycle.testRun", "4321"),
    ("standard-user", "compatibility.json", "lifecycle.testAttempt", True),
    ("standard-user", "native-installed-app-smoke.json", "startup.agent.input-ready", None),
    ("", "native-installed-app-smoke.json", "startup.agent.session-bound", 3300),
    ("", "native-installed-app-smoke.json", "startup.agent.workbench-ready", 3501),
    ("standard-user", "native-installed-app-smoke.json", "startup.agent.entered", True),
    ("standard-user", "standard-user-environment.json", "standardToken", False),
    ("standard-user", "standard-user-environment.json", "ownTemporaryRemoved", 1),
    ("standard-user", "compatibility.json", "checks.testProfileRemoved", None),
    ("standard-user", "compatibility.json", "cleanupFailureType", "System.IO.IOException"),
    ("standard-user", "native-import-recovery-smoke.json", "status", "failed"),
    ("standard-user", "native-import-recovery-smoke.json", "checks.recoveredImportCompleted", False),
    ("standard-user", "native-import-recovery-smoke.json", "limits.automaticResumeAfterRestart", False),
    ("", "native-import-recovery-smoke.json", "synthetic.expectedAmount", "1240000.01"),
    ("", "native-import-recovery-smoke.json", "checks.finalOwnedBackendClosed", 1),
    ("", "native-import-recovery-smoke.json", "failures", [{"check": "ownedProcessCleanup"}]),
    ("standard-user", "native-installer-smoke.json", "agentProcessChecks.later.remaining", 1),
    ("", "native-installer-smoke.json", "agentProcessChecks.first.remaining", False),
    ("", "native-installer-smoke.json", "agentProcessChecks.later.directBeforeClose", True),
    ("standard-user", "native-installer-smoke.json", "agentHostStarts", [{"start": "first", "role": "case"}]),
    ("", "native-installer-smoke.json", "helperFailedCheck", "normalClose"),
    ("standard-user", "native-installer-smoke.json", "reviewTracesAfterCleanup.container", True),
    ("standard-user", "native-installed-app-smoke.json", "mainProcessErrorMarkers.uncaughtException", True),
    ("", "native-installed-app-smoke.json", "checks.singleInstance", None),
    ("", "native-installed-app-smoke.json", "rendererFaults", [{"type": "error"}]),
    ("standard-user", "native-installed-app-smoke.json", "instrumentationFailed", True),
    ("standard-user", "native-installed-app-smoke.json", "checks.installedCsvCommittedExact", None),
    *[(account, "native-installer-smoke.json", "checks." + key, None)
      for account in ("", "standard-user") for key in ("installedImportRecovery", "eofShutdown",
          "uninstallRegistrationRemoved", "installedExecutableRemoved", "reviewTracesRemoved")],
]
FRESH_FAULTS = [
    ("fresh-standard-user", "compatibility.json", "limits.networkIsolation", ONLINE),
    ("fresh-standard-user", "native-installer-smoke.json", "iconResources", None),
    ("fresh-standard-user", "native-installed-app-smoke.json", "titlebar.nativeClose.interaction.Before.Minimized", True),
    ("fresh-standard-user", "native-installed-app-smoke.json", "startup.nativeWindows.initialCapture.status", "failed"),
    ("fresh-standard-user", "installed-formats-smoke.json", "lifecycle", None),
    ("fresh-standard-user", "fresh-startup-smoke.json", "lifecycle.accountRole", "standard-user"),
    ("fresh-standard-user", "compatibility.json", "lifecycle.testRun", "4321"),
    *[("fresh-standard-user", "installed-formats-smoke.json", key, wrong) for key, wrong in (
        ("backendManifestSha256", "0" * 64), ("backendExecutableSha256", "e" * 64),
        ("cases.0.effectiveAmountTotals.0.amount", "1025.48"), ("cases.0.rawAmountTotals.1.currency", "CNY"),
        ("cases.1.rawFlows", 2), ("cases.1.restoredFactsAndSources", False),
        ("cases.2.coverage.financial_interpretation_complete", True), ("cases.2.replayCount", True),
        ("cases.3.reimportAddsZero", False), ("cases.3.label", "chain"), ("cases", None),
    )],
    ("fresh-standard-user", "native-installed-app-smoke.json", "presentationMemory.restored.native.height", 810),
    ("fresh-standard-user", "standard-user-environment.json", "standardToken", False),
    ("fresh-standard-user", "compatibility.json", "checks.offlineRules", None),
    ("fresh-standard-user", "native-installed-app-smoke.json", "checks.normalClose", None),
    ("fresh-standard-user", "native-installed-app-smoke.json", "checks.backendReleasedAfterClose", None),
    ("fresh-standard-user", "native-installed-app-smoke.json", "checks.isolatedPresentationPreferencesRestored", None),
    ("fresh-standard-user", "fresh-startup-smoke.json", "mainProcessErrorMarkers.objectDestroyed", True),
    ("fresh-standard-user", "fresh-startup-smoke.json", "limits.firstNormalGuiBeforeSeed", False),
    ("fresh-standard-user", "fresh-startup-smoke.json", "limits.preferencesRestoredByHelper", True),
    ("fresh-standard-user", "installed-formats-smoke.json", "failedStage", "eof"),
    ("fresh-standard-user", "native-import-recovery-smoke.json", "checks.doneReceiptNeverReplayed", None),
    ("fresh-standard-user", "native-installer-smoke.json", "currentSeededDataChecks.currentExactMoneyAndCurrency", 1),
    ("fresh-standard-user", "native-installer-smoke.json", "currentDataChecks.currentFactsUnchanged", False),
    ("fresh-standard-user", "native-installer-smoke.json", "reinstalledDataChecks.currentPackageRoundTrip", False),
    ("fresh-standard-user", "native-installer-smoke.json", "checks.installedExecutableRemoved", None),
    ("fresh-standard-user", "native-installer-smoke.json", "checks.currentSeededCaseData", None),
    ("fresh-standard-user", "native-installer-smoke.json", "checks.reinstalledExistingCaseData", None),
    *[("fresh-standard-user", "native-installer-smoke.json", "preferenceBytes", raw)
      for raw in (b'{"fund_case":"3"}\n', b'{"fund_case":1}', b'{}', b'{"fund_case":"3","fund_case":"1"}')],
]


@pytest.mark.parametrize("account,name,field,value", [
    *UPGRADE_FAULTS, *FRESH_FAULTS,
    ("standard-user", "compatibility.json", "limits.networkIsolation", ONLINE),
    ("", "native-installed-app-smoke.json", "titlebar.nativeClose.interaction.Before.Maximized", False),
    ("standard-user", "native-installed-app-smoke.json", "titlebar.nativeClose.interaction.Before", None),
    *[("standard-user", "native-installed-app-smoke.json", "presentationMemory." + key, wrong) for key, wrong in (
        ("before", dict(x=12, y=5, width=1440, height=730)), ("savedNormalBounds.x", 3),
        ("maximizedAfterRelaunch.native.maximized", False), ("maximizedBeforeClose.native.client.width", 1918),
        ("maximizedBeforeClose.native.interaction.After.Maximized", False),
        ("restored.nativeRestore.RestoredObserved", False), ("maximizedAfterRelaunch.native.dpi", 120),
        ("restored.nativeRestore.After.ElectronWindow.Height", 810), ("restored.nativeRestore", None),
        ("restored.native.y", -3), ("restored.sameUserRestart", False), ("scaleFactor", True),
    )],
    ("", "native-installer-smoke.json", "priorUiPresentationBaseline", None),
    ("", "native-installer-smoke.json", "targetVersion", "0.1.13"),
    ("standard-user", "native-installer-smoke.json", "priorUiPresentationBaseline.priorVersion", "0.1.16"),
    ("", "native-installer-smoke.json", "priorUiPresentationBaseline.originalSha256", "2" * 64),
    ("", "native-installer-smoke.json", "priorUiPresentationBaseline.baselineSha256", "3" * 64),
    ("", "native-installer-smoke.json", "priorUiPresentationBaseline.expectedDefaultCaseSha256", "1" * 64),
    ("", "native-installer-smoke.json", "priorUiPresentationBaseline.expectedDefaultCaseSha256", "D" * 64),
    ("standard-user", "native-installer-smoke.json", "priorDataChecks.priorExactMoneyAndCurrency", 1),
    ("standard-user", "native-installer-smoke.json", "startupCloseChecks.installedStartupCloseCleanExit", 1),
    ("standard-user", "native-installer-smoke.json", "productionUpdateClose", {"exited": False}),
    ("", "native-installed-app-smoke.json", "updateRelaunchClose", {"backendReleased": False}),
    ("standard-user", "native-installed-app-smoke.json", "checks.normalClose", None),
    ("standard-user", "native-installed-app-smoke.json", "checks.backendReleasedAfterClose", 1),
    ("", "native-installed-app-smoke.json", "presentationMemory.windowStateRendererReadable", 0),
    ("fresh-standard-user", "fresh-startup-smoke.json", "checks.firstWorkspaceEntered", None),
    ("fresh-standard-user", "fresh-startup-smoke.json", "checks.defaultCaseSelected", None),
    ("fresh-standard-user", "fresh-startup-smoke.json", "nativeClose.processBound", 1),
    ("fresh-standard-user", "native-installer-smoke.json", "currentVersion", "0.1.17"),
    ("fresh-standard-user", "native-installer-smoke.json", "upgradeBaseline.schemaVersion", True),
    ("fresh-standard-user", "native-installer-smoke.json", "presentationPreferenceFixture.beforeSha256", "1" * 64),
    ("fresh-standard-user", "native-installer-smoke.json", "presentationPreferenceFixture.otherClientKeysPreserved", 1),
])
def test_current_receipt_rechecks_both_original_and_new_reports(receipt_command, account, name, field, value):
    root, source, output = receipt_command
    path = root / account / name
    original = path.read_bytes()
    report = checks.read_json(path)
    change_report(report, field, value)
    path.write_bytes(json_bytes(report))
    with pytest.raises(ValueError):
        checks.main()
    assert not output.exists()
    path.write_bytes(original)
    checks.main()
    assert checks.read_json(output)["reports"][path.relative_to(root).as_posix()]["sha256"] == sha(original)

    base = Path(source["evidenceRoot"])
    # Mutate the source independently. A copied recheck identity would hide regressions in the other checks.
    report = checks.read_json(base / account / name)
    change_report(report, field, value)
    (base / account / name).write_bytes(json_bytes(report))
    candidate = checks.read_json(base / "windows-candidate.json")
    candidate.update(installerReportSha256=checks.digest(base / "native-installer-smoke.json"),
                     installedAppReportSha256=checks.digest(base / "native-installed-app-smoke.json"),
                     importRecoveryReportSha256=checks.digest(base / "native-import-recovery-smoke.json"),
                     standardUserCompatibilitySha256=checks.digest(base / "standard-user/compatibility.json"),
                     freshUserCompatibilitySha256=checks.digest(base / "fresh-standard-user/compatibility.json"))
    rebind_original(base, candidate)
    with pytest.raises(ValueError):
        checks.verify_artifact(base, "0.2.1", source["targetSha256"], source["targetBytes"], source["upgradeBaseline"],
                               origin=source)


@pytest.fixture
def published_upgrade(current_lifecycle):
    root, source = current_lifecycle
    inputs = {key: source[key] for key in ("upgradeBaseline", "targetVersion", "targetSha256", "targetBytes")}
    inputs.update(source="published GitHub Release installer", rebuilt=False, productionInAppUpdate=True,
                  schemaVersion=1, extractedApplicationSha256=sha(APPLICATION_EXE),
                  applicationIcon=executable_icon(sha(APPLICATION_EXE)), installerIcon=executable_icon(source["targetSha256"]),
                  targetReleaseTag="v0.2.1", testCommit=COMMIT, testRun="999", testAttempt="2")
    checks.write_json(root / "published-upgrade-inputs.json", inputs)
    wrapper = root / "standard-user/compatibility.json"
    wrapper.write_bytes(json_bytes({**checks.read_json(wrapper), "limits": dict(networkIsolation=ONLINE)}))
    for folder in (root, root / "standard-user"):
        files = prior_update_files(checks.read_json(folder / "native-installer-smoke.json"), private=False)
        for name, data in files.items():
            (folder / name).write_bytes(data)
    return root, source["upgradeBaseline"], source["targetSha256"], source["targetBytes"]


def published_artifact(root, target):
    """Round-trip only the upload paths of the published-upgrade job."""
    workflow = (ROOT / checks.WORKFLOW).read_text(encoding="utf-8")
    upload = workflow.split("name: fundstrace-published-upgrade-", 1)[1].split("\n  candidate-recheck:", 1)[0]
    paths = textwrap.dedent(upload.split("path: |", 1)[1]).strip().splitlines()
    archive = target.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w") as output:
        for pattern in paths:
            assert pattern.startswith("源码 FundsTrace/build/desktop/")
            for match in root.glob(pattern.removeprefix("源码 FundsTrace/build/desktop/")):
                for path in match.rglob("*") if match.is_dir() else [match]:
                    if path.is_file():
                        output.write(path, path.relative_to(root).as_posix())
    checks.extract_artifact(archive, target)
    # The two executable inputs stay outside public evidence.
    for relative in ("published-upgrade-inputs/FundsTrace-0.2.1-windows-x64-unsigned.exe",
                     "electron/win-unpacked/FundsTrace.exe"):
        assert not (target / relative).exists()
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        (target / relative).write_bytes((root / relative).read_bytes())


def published_command(published_upgrade, tmp_path, in_app):
    root, baseline, digest, size = published_upgrade
    project = tmp_path / "project"
    desktop = project / "desktop"
    desktop.mkdir(parents=True)
    checks.write_json(desktop / "package.json", {"version": "0.2.1"})
    checks.write_json(desktop / "upgrade-baseline.json", {
        key: baseline[key] for key in ("schemaVersion", "targetVersion", "prior")})
    raw = b"MZ synthetic original EXE"
    exe = root / "published-upgrade-inputs/FundsTrace-0.2.1-windows-x64-unsigned.exe"
    exe.parent.mkdir()
    exe.write_bytes(raw)
    app = root / "electron/win-unpacked/FundsTrace.exe"
    app.parent.mkdir(parents=True)
    app.write_bytes(b"MZ synthetic installed EXE")
    inputs = root / "published-upgrade-inputs.json"
    record = checks.read_json(inputs)
    record.update(schemaVersion=1, productionInAppUpdate=in_app, extractedApplicationSha256=checks.digest(app))
    inputs.write_bytes(json_bytes(record))
    if not in_app:
        wrapper = root / "standard-user/compatibility.json"
        wrapper.write_bytes(json_bytes({**checks.read_json(wrapper), "limits": dict(networkIsolation=OFFLINE)}))
        for folder in (root, root / "standard-user"):
            for image in folder.glob("native-production-update.update-*.png"):
                image.unlink()
            (folder / "native-prior-presentation-baseline.json").unlink()
            (folder / "native-production-update.json").unlink()
            path = folder / "native-installer-smoke.json"
            installer = checks.read_json(path)
            del installer["productionUpdateClose"]
            for key in ("productionUpdateOfficialFeedConfigured", "productionUpdateAutoRelaunch",
                        "productionUpdateRelaunchClose"):
                del installer["checks"][key]
            path.write_bytes(json_bytes(installer))
    args = ["candidate_recheck.py", "verify-published", "--project-root", str(project),
            "--report-root", str(root), "--commit", COMMIT, "--sha256", digest, "--bytes", str(size),
            "--test-run", "999", "--test-attempt", "2", "--mode", "in-app" if in_app else "overwrite"]
    return args, exe, app, inputs, record


@pytest.mark.parametrize("in_app", [False, True])
@pytest.mark.parametrize("captured", [False, True])
def test_published_command_reopens_workflow_artifact(published_upgrade, tmp_path, monkeypatch, in_app, captured):
    root = published_upgrade[0]
    args, *_ = published_command(published_upgrade, tmp_path, in_app)
    if captured:
        main_report = root / "native-installed-app-smoke.json"
        report = checks.read_json(main_report)
        report["workspaceWindowIcons"]["taskbarCapture"] = dict(
            status="captured", width=1, height=1, sha256=sha(PNG), reviewed=False)
        (root / "native-installed-app.taskbar.png").write_bytes(PNG)
        for key, suffix in (("initialCapture", "default"), ("minimumCapture", "minimum")):
            capture = report["startup"]["nativeWindows"][key]
            capture.update(status="passed", failedCheck=None)
            capture["screenshot"].update(captured=True, width=1, height=1, sha256=sha(PNG))
            (root / f"native-installed-app.startup-native-{suffix}.png").write_bytes(PNG)
        main_report.write_bytes(json_bytes(report))
    monkeypatch.setattr(sys, "argv", args)
    checks.main()
    target = tmp_path / "downloaded"
    published_artifact(root, target)
    args[args.index("--report-root") + 1] = str(target)
    checks.main()
    image = target / ("native-production-update.update-ready.png" if in_app
                      else "standard-user/native-installed-app.graph.png")
    image.write_bytes(PNG[:9])
    with pytest.raises(ValueError, match="PNG"):
        checks.main()


@pytest.mark.parametrize("in_app", [False, True])
def test_published_command_verifies_the_bytes_and_both_account_journeys(
        published_upgrade, tmp_path, monkeypatch, in_app):
    root = published_upgrade[0]
    args, exe, app, inputs, record = published_command(published_upgrade, tmp_path, in_app)
    monkeypatch.setattr(sys, "argv", args)
    checks.main()
    for folder in (root, root / "standard-user"):
        check_missing_images(folder, checks.main)
    wrapper = root / "standard-user/compatibility.json"
    original = wrapper.read_bytes()
    wrapper.write_bytes(json_bytes({**json.loads(original), "limits": dict(networkIsolation=OFFLINE if in_app else ONLINE)}))
    with pytest.raises(ValueError, match="network isolation"):
        checks.main()
    wrapper.write_bytes(original)
    for account, name, field, value in UPGRADE_FAULTS:
        path = root / account / name
        original = path.read_bytes()
        broken = json.loads(original)
        change_report(broken, field, value)
        path.write_bytes(json_bytes(broken))
        with pytest.raises(ValueError):
            checks.main()
        path.write_bytes(original)
    checks.main()
    for file in (exe, app):
        original = file.read_bytes()
        file.write_bytes(b"!" + original[1:])
        with pytest.raises(ValueError):
            checks.main()
        file.write_bytes(original)
    for key, wrong in (("applicationIcon", {"schemaVersion": 1, "status": "failed"}),
                       ("installerIcon", executable_icon("1" * 64)), ("applicationIcon", None),
                       ("testCommit", "b" * 40), ("testRun", "123"), ("testAttempt", "1"),
                       ("schemaVersion", True), ("productionInAppUpdate", not in_app)):
        inputs.write_bytes(json_bytes({**record, key: wrong}))
        with pytest.raises(ValueError):
            checks.main()
        inputs.write_bytes(json_bytes(record))
    for folder in (root, root / "standard-user"):
        report = folder / "native-installer-smoke.json"
        original = report.read_bytes()
        broken = checks.read_json(report)
        del broken["checks"]["priorLibraryRetained"]
        report.write_bytes(json_bytes(broken))
        with pytest.raises(ValueError):
            checks.main()
        report.write_bytes(original)
    if in_app:
        report = root / "standard-user/native-installer-smoke.json"
        original = report.read_bytes()
        for field in ("afterTimeout", "capture"):
            failed = json.loads(original)
            failed["productionUpdateClose"][field] = dict(processAlive=True, directOwnedBackendCount=1)
            report.write_bytes(json_bytes(failed))
            with pytest.raises(ValueError, match="close timeout"):
                checks.main()
        report.write_bytes(original)
        for name in ("native-prior-presentation-baseline.json", "native-production-update.json"):
            other = root / "standard-user" / name
            original = other.read_bytes()
            other.write_bytes((root / name).read_bytes())
            with pytest.raises(ValueError, match="Lifecycle identity differs"):
                checks.main()
            other.write_bytes(original)
        # The accounts may agree on a digest that belongs to neither tested executable.
        for folder in (root, root / "standard-user"):
            report = folder / "native-production-update.json"
            broken = checks.read_json(report)
            broken["updateCycle"]["installerSha512"] = base64.b64encode(hashlib.sha512(b"other").digest()).decode()
            report.write_bytes(json_bytes(broken))
        with pytest.raises(ValueError):
            checks.main()


def test_production_download_allows_only_one_supported_retry_with_matching_observations(published_upgrade):
    path = published_upgrade[0] / "standard-user/native-production-update.json"
    original = path.read_bytes()
    ready = dict(phase="ready", durationMs=1250, errorCode=None)
    failed = dict(phase="error", durationMs=80, errorCode="ERR_CONNECTION_RESET")
    (path.parent / "native-production-update.update-downloading.png").unlink()

    def verify(attempts, *, retried=False, observed=None, elapsed=1250):
        report = json.loads(original)
        if retried:
            report["checks"].update(installedProductionFailedDownloadRetainsOldApplication=True,
                                    installedProductionUpdateRecheckedAfterError=True)
        report["updateCycle"].update(downloadAttempts=attempts, downloadMs=elapsed,
                                     downloadProgressObserved=False, maxObservedPercent=0)
        report["productionUpdateObservations"]["downloadAttempts"] = attempts if observed is None else observed
        path.write_bytes(json_bytes(report))
        checks.verify_upgrade_reports(*published_upgrade, production_update=True)

    verify([ready])
    with pytest.raises(ValueError, match="screenshots"):
        verify([failed, ready], retried=True)
    retry_image = path.parent / "native-production-update.update-error.png"
    retry_image.write_bytes(PNG)
    verify([failed, ready], retried=True)
    verify([dict(failed, errorCode="UNKNOWN"), ready], retried=True)
    retry_image.unlink()
    for attempts, options in (
        ([failed], {}), ([ready], {"observed": [failed]}), ([ready], {"elapsed": 1249}),
        ([failed, ready], {}), ([failed, failed, ready], {"retried": True}),
        ([dict(failed, errorCode="ERR_SHA512_CHECKSUM_MISMATCH"), ready], {"retried": True}),
    ):
        if len(attempts) > 1:
            retry_image.write_bytes(PNG)
        with pytest.raises(ValueError):
            verify(attempts, **options)


@pytest.mark.parametrize("account", ["", "standard-user"])
def test_published_upgrade_verifies_the_actual_production_helpers_only(published_upgrade, account):
    checks.verify_upgrade_reports(*published_upgrade, production_update=True)
    with pytest.raises(ValueError):
        checks.verify_upgrade_reports(*published_upgrade)
    folder = published_upgrade[0] / account
    for name, section, keys in (
        ("native-installer-smoke.json", "productionUpdateClose", (*CLOSE_FLAGS, "sameWindowsSession")),
        ("native-installer-smoke.json", "checks", ("productionUpdateAutoRelaunch", "productionUpdateRelaunchClose")),
        ("native-production-update.json", "checks", ("productionUpdateOldBackendReleased", "priorCaseSelected")),
        ("native-production-update.json", "mainProcessErrorMarkers", ("uncaughtException",)),
        ("native-prior-presentation-baseline.json", "mainProcessErrorMarkers", ("objectDestroyed",)),
        ("native-production-update.json", "updateCycle", ("currentVersion", "nextVersion", "installerSha256",
            "installerBytes", "productionFeed", "privateFixtureOnly", "tlsVerificationDisabled")),
        ("native-prior-presentation-baseline.json", "presentationBaseline", ("originalSha256", "processExitedZero")),
    ):
        path = folder / name
        original = path.read_bytes()
        for key in keys:
            report = json.loads(original)
            old = report[section].pop(key)
            for wrong in (None, 1, 0, not old, "true", "f" * 64):
                if wrong is not None:
                    report[section][key] = wrong
                path.write_bytes(json_bytes(report))
                with pytest.raises(ValueError):
                    checks.verify_upgrade_reports(*published_upgrade, production_update=True)
        path.write_bytes(original)


@pytest.mark.parametrize("key", ["freshInstalled", "freshStartup", "frozenBackendFormats"])
def test_receipt_requires_each_fresh_lifecycle_step(lifecycle_reports, key):
    root, source = lifecycle_reports
    file = root / "fresh-standard-user/native-installer-smoke.json"
    value = checks.read_json(file)
    del value["checks"][key]
    file.write_bytes(json_bytes(value))
    with pytest.raises(ValueError):
        checks.collect_reports(root, source)


@pytest.mark.parametrize("folder", ["standard-user", "fresh-standard-user"])
@pytest.mark.parametrize("fault", ["missing", "false"])
def test_receipt_requires_explicit_successful_cleanup_in_both_wrappers(lifecycle_reports, folder, fault):
    root, source = lifecycle_reports
    file = root / folder / "compatibility.json"
    value = checks.read_json(file)
    if fault == "missing":
        del value["checks"]["cleanup"]
    else:
        value["checks"]["cleanup"] = False
    file.write_bytes(json_bytes(value))
    with pytest.raises(ValueError):
        checks.collect_reports(root, source)


@pytest.mark.parametrize("key", ["priorInstalled", "upgradedExistingCaseData", "legacyCasePackageCompatible"])
def test_receipt_fresh_lifecycle_cannot_claim_old_install_or_upgrade_success(lifecycle_reports, key):
    root, source = lifecycle_reports
    file = root / "fresh-standard-user/native-installer-smoke.json"
    value = checks.read_json(file)
    value["checks"][key] = "passed"
    file.write_bytes(json_bytes(value))
    with pytest.raises(ValueError):
        checks.collect_reports(root, source)


@pytest.mark.parametrize("name,field,wrong", [
    ("native-installer-smoke.json", "currentInstallerSha256", "e" * 64),
    ("standard-user/compatibility.json", "checks", {"cleanup": False}),
    ("fresh-standard-user/native-installer-smoke.json", "fixtureOrigin", "prior-version"),
    ("fresh-standard-user/fresh-startup-smoke.json", "mode", "upgrade"),
    ("fresh-standard-user/installed-formats-smoke.json", "checks", {"fourFormats": False}),
])
def test_receipt_rejects_incomplete_cleanup_or_wrong_fresh_and_upgrade_semantics(lifecycle_reports, name, field, wrong):
    root, source = lifecycle_reports
    file = root / name
    value = checks.read_json(file)
    value[field] = wrong
    file.write_bytes(json_bytes(value))
    with pytest.raises(ValueError):
        checks.collect_reports(root, source)


@pytest.mark.parametrize("name,key", [
    ("fresh-startup-smoke.json", "defaultCaseEmpty"),
    ("fresh-startup-smoke.json", "normalClose"),
    ("installed-formats-smoke.json", "cancellationChainExact"),
    ("installed-formats-smoke.json", "cleanup"),
])
def test_all_true_subset_cannot_stand_in_for_required_native_checks(lifecycle_reports, name, key):
    root, source = lifecycle_reports
    file = root / "fresh-standard-user" / name
    value = checks.read_json(file)
    del value["checks"][key]
    file.write_bytes(json_bytes(value))
    with pytest.raises(ValueError):
        checks.collect_reports(root, source)


@pytest.mark.parametrize("fault", ["missing", "base64", "sha", "bytes", "noncanonical", "too_large", "nonobject", "invalid_json"])
def test_first_startup_preferences_need_original_bounded_json_bytes(lifecycle_reports, fault):
    root, source = lifecycle_reports
    file = root / "fresh-standard-user/native-installer-smoke.json"
    value = checks.read_json(file)
    if fault == "missing":
        del value["firstStartupPreferencesBase64"]
    elif fault == "base64":
        value["firstStartupPreferencesBase64"] = "not base64!"
    elif fault == "sha":
        value["firstStartupPreferencesSha256"] = "a" * 64
    elif fault == "bytes":
        value["firstStartupPreferencesBytes"] += 1
    elif fault == "noncanonical":
        value["firstStartupPreferencesBase64"] += "\n"
    else:
        original = {"too_large": b'{"padding":"' + b"x" * 16384 + b'"}',
                    "nonobject": b"[]", "invalid_json": b'{"value":NaN}'}[fault]
        value.update(firstStartupPreferencesBase64=base64.b64encode(original).decode("ascii"),
                     firstStartupPreferencesSha256=sha(original), firstStartupPreferencesBytes=len(original))
    file.write_bytes(json_bytes(value))
    with pytest.raises(ValueError):
        checks.collect_reports(root, source)


@pytest.mark.parametrize("inputs,accepted", [
    ({"RECHECK_RUN_ID": "123"}, False), ({"RECHECK_SHA256": "a" * 64}, False),
    ({"RECHECK_BYTES": "123"}, False), ({"RECHECK_RUN_ID": "123", "RECHECK_BYTES": "123"}, False),
    ({"RECHECK_RUN_ID": "123", "RECHECK_SHA256": "a" * 64, "RECHECK_BYTES": "123"}, True),
    ({"RECHECK_RUN_ID": "123", "RECHECK_SHA256": "a" * 64, "RECHECK_BYTES": "123", "BUILD_INSTALLER": "true"}, False),
    ({"RECHECK_RUN_ID": "123", "RECHECK_SHA256": "a" * 64, "RECHECK_BYTES": "123", "IN_APP_UPDATE": "true"}, False),
    ({"RECHECK_RUN_ID": "123", "RECHECK_SHA256": "a" * 64, "RECHECK_BYTES": "123", "TARGET_BYTES": "123"}, False),
    ({"RECHECK_RUN_ID": "123", "RECHECK_SHA256": "a" * 64, "RECHECK_BYTES": "123", "UPDATE_FIXTURE_PROBE": "tls"}, False),
    ({"RECHECK_RUN_ID": "123", "RECHECK_SHA256": "a" * 64, "RECHECK_BYTES": "123", "TRANSFER_RUN_ID": "123"}, False),
    ({"BUILD_INSTALLER": "true"}, True), ({"BUILD_INSTALLER": "true", "SKIP_IN_APP_UPDATE": "true"}, True),
    ({"SKIP_IN_APP_UPDATE": "true"}, False),
])
def test_partial_or_mixed_recheck_modes_cannot_fall_through_to_build(inputs, accepted):
    workflow = (ROOT / ".github/workflows/windows-candidate.yml").read_text()
    validation = workflow.split("        shell: python\n        run: |\n", 1)[1].split("  update-fixture-probe:", 1)[0]
    environment = {**os.environ, "BUILD_INSTALLER": "false", "IN_APP_UPDATE": "false",
                   "UPDATE_FIXTURE_PROBE": "none", "TRANSFER_RUN_ID": "", "DRAFT_TAG": "",
                   "TARGET_SHA256": "", "TARGET_BYTES": "", "RECHECK_RUN_ID": "",
                   "RECHECK_SHA256": "", "RECHECK_BYTES": "", **inputs}
    result = subprocess.run([sys.executable, "-c", textwrap.dedent(validation)], env=environment,
                            text=True, capture_output=True)
    assert (result.returncode == 0) is accepted


def test_workflow_keeps_recheck_read_only_separate_and_original_fresh_reports_in_artifacts():
    workflow = (ROOT / ".github/workflows/windows-candidate.yml").read_text()
    recheck = workflow.split("\n  candidate-recheck:\n", 1)[1]
    assert "actions: read" in recheck and "contents: read" in recheck and "contents: write" not in recheck
    assert "retention-days: 90" in recheck and "fundstrace-candidate-recheck-${{ github.run_id }}" in recheck
    assert "build-windows.ps1" not in recheck and "transfer_windows_candidate.py" not in recheck
    assert recheck.count("GH_TOKEN:") == 1
    assert workflow.count("源码 FundsTrace/build/desktop/fresh-standard-user/") >= 3
    for job in ("update-fixture-probe", "source-regressions", "windows-candidate", "transfer-verified-candidate", "published-upgrade"):
        section = workflow.split(f"\n  {job}:\n", 1)[1].split("    runs-on:", 1)[0]
        assert all(f"inputs.{field} == ''" in section for field in
                   ("candidate_recheck_run_id", "candidate_recheck_sha256", "candidate_recheck_bytes"))


def test_a_candidate_is_built_only_after_the_source_regressions_pass():
    workflow = (ROOT / ".github/workflows/windows-candidate.yml").read_text(encoding="utf-8")
    regressions = workflow.split("\n  source-regressions:\n", 1)[1].split("\n  windows-candidate:\n", 1)[0]
    candidate = workflow.split("\n  windows-candidate:\n", 1)[1].split("\n    steps:\n", 1)[0]
    assert "needs: [validate-inputs, source-regressions, vc-runtime, knowledge-engine]" in candidate
    assert "always()" not in candidate and "continue-on-error" not in regressions
    assert "tests/test_import_process_recovery.py" in regressions and "Parser]::ParseFile" in regressions


def test_recheck_cache_environment_is_initialized_after_checkout_for_all_later_steps():
    workflow = (ROOT / ".github/workflows/windows-candidate.yml").read_text()
    recheck = workflow.split("\n  candidate-recheck:\n", 1)[1]
    header, steps = recheck.split("\n    steps:\n", 1)
    environment = header.split("\n    env:\n", 1)[1]
    assert "runner." not in environment
    assert "UV_CACHE_DIR:" not in environment and "npm_config_cache:" not in environment
    assert "shell: pwsh" in header and "working-directory: 源码 FundsTrace" in header

    initialization_name = "      - name: Initialize isolated recheck caches"
    assert steps.index("actions/checkout@") < steps.index(initialization_name) < steps.index("actions/setup-node@")
    initialization = steps.split(initialization_name, 1)[1].split("\n      - ", 1)[0]
    assert "$uvCache = Join-Path $env:RUNNER_TEMP 'candidate-recheck-uv-cache'" in initialization
    assert "$nodeCache = Join-Path $env:RUNNER_TEMP 'candidate-recheck-node-cache'" in initialization
    for assignment in ('"UV_CACHE_DIR=$uvCache"', '"npm_config_cache=$nodeCache"'):
        assert f"{assignment} | Add-Content -LiteralPath $env:GITHUB_ENV -Encoding utf8" in initialization
    assert initialization.count("Add-Content -LiteralPath $env:GITHUB_ENV -Encoding utf8") == 2
    assert "UV_CACHE_DIR:" not in steps and "npm_config_cache:" not in steps
    assert steps.index(initialization_name) < steps.index("Prepare only the pinned development test dependencies")
    assert steps.index(initialization_name) < steps.index("Run fresh startup and both upgrade lifecycles using the same original EXE")


def test_published_preparation_retains_release_semantics_and_recheck_never_uses_transfer():
    published = (ROOT / "scripts/test-windows-published-upgrade.ps1").read_text()
    recheck = (ROOT / "scripts/test-windows-candidate-recheck.ps1").read_text()
    assert "source = 'published GitHub Release installer'" in published and 'targetReleaseTag = "v$Version"' in published
    assert published.index("test-windows-standard-user.ps1") < published.index("verify-published")
    assert "--commit $env:GITHUB_SHA" in published and "--mode $Mode" in published
    assert "if ($LASTEXITCODE -ne 0)" in published.split("verify-published", 1)[1]
    assert "prepare-windows-installer.ps1" in published and "prepare-windows-installer.ps1" in recheck
    assert "targetReleaseTag" not in recheck and "transfer_windows_candidate" not in recheck
    assert "-FreshInstallOnly" in recheck and "-PriorVersion $Source.upgradeBaseline.prior.version" in recheck
