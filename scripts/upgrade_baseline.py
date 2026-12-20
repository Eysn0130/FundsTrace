"""Validate the explicit, source-controlled Windows installer upgrade pair."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re


REPOSITORY = "Eysn0130/FundsTrace"
STARTUP_CLOSE_CHECKS = (
    "installedStartupCloseBusinessPaused", "installedStartupCloseNativeCaption",
    "installedStartupCloseCleanExit", "installedStartupCloseBackendReleased",
    "installedStartupCloseNoPageExceptions",
)
INSTALL_CHECKS = (
    "upgradeBaseline", "presentationPreferencesSeeded", "installedExecutableIcons", "installedShortcutIcons",
    "sameVersionReinstalled", "reinstalledResourceIntegrity", "reinstalledDataFilesUnchanged",
    "reinstalledExistingCaseData", "reinstalledPresentationPreferences", "presentationPreferencesRetained",
)
UPGRADE_DATA_CHECKS = (
    "upgradedFactsUnchanged", "upgradedCanvasAndTracking", "legacyPackageRoundTrip",
    "upgradedAnalysisPaths", "upgradedAnalysisCycles", "upgradedAtomicCanvas",
    "upgradedEofReopened", "upgradedSourceFilesUnchanged",
)
UPDATE_CLOSE_CHECKS = (
    "windowPresent", "workspaceTitle", "windowEnabled", "windowVisible", "responding",
    "requestSent", "exited", "processExitedZero", "backendReleased",
)
GRAPH_CHECKS = (
    "installedGraphModulesLoaded", "installedCsvPreviewMapping", "installedCsvCommittedExact",
    "installedQueryExact", "installedFirstTrackExact", "installedSecondTrackVisible",
    "installedAutomaticNodeLabelRecovery",
    "installedPartialViewportNodeLabels",
    "installedAnnotationDialogSave", "installedAnnotationUndoRedo", "installedAnnotationOffsetDrag",
    "installedAnnotationNodeFollow", "installedCanvasSaveRestoreAnnotation",
    "installedContextTrackedConsistent", "installedNeighborhoodTrackVisible", "installedCanvasCloneExact",
    "installedCanvasSaveRestoreTypes", "installedCanvasUndoRedoTypes", "installedKeyboardUndoRedoOutsideGraph",
    "installedCaseIsolationAndReturn",
)
FRESH_STARTUP_CHECKS = frozenset({
    "freshStateInitiallyAbsent", "installedExecutableStarted", "authenticatedWorkspaceLoaded", "defaultCaseEmpty",
    "activationFree", "noPageExceptions", "normalClose", "backendReleasedAfterClose", "clientCreatedDefaultData",
})
FORMAT_CHECKS = frozenset({
    "fourFormatsExact", "deterministicControls", "sourceReportsAndTraces", "publicRawPackageFacts",
    "cancellationChainExact", "lateConflictExact", "suffixlessPackageExact", "cleanProcessRestore",
    "reimportAddsZero", "desktopAuthentication", "activationFree", "ownedRuntime", "eofShutdown", "cleanup",
})


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", value):
        raise ValueError("Upgrade versions must be stable three-part versions")
    return tuple(map(int, value.split(".")))


def dual_library(version):
    return _version(version) >= (0, 2, 1)


def same_identity(value, expected):
    """JSON objects can differ in key order. A boolean cannot stand in for a number."""
    return json.dumps(value, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON field")
        value[key] = item
    return value


def validate_baseline(value, package_version):
    """Return portable evidence identity; never accept a stale target after a bump."""
    if not isinstance(value, dict) or set(value) != {"schemaVersion", "targetVersion", "prior"}:
        raise ValueError("Unexpected upgrade baseline fields")
    if type(value["schemaVersion"]) is not int or value["schemaVersion"] != 1:
        raise ValueError("Unsupported upgrade baseline schema")
    target = _version(value["targetVersion"])
    _version(package_version)
    if value["targetVersion"] != package_version:
        raise ValueError("Upgrade baseline target differs from desktop package version")
    prior = value["prior"]
    if not isinstance(prior, dict) or set(prior) != {"version", "sha256", "bytes"}:
        raise ValueError("Unexpected prior installer fields")
    if _version(prior["version"]) >= target:
        raise ValueError("Prior installer must be older than the target")
    if not isinstance(prior["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", prior["sha256"]):
        raise ValueError("Prior installer SHA-256 must be lowercase hexadecimal")
    if type(prior["bytes"]) is not int or not 0 < prior["bytes"] <= 2**53 - 1:
        raise ValueError("Prior installer byte count must be a positive safe integer")
    # Hash normalized JSON so Windows CRLF checkout does not change identity.
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    version = prior["version"]
    return {"schemaVersion": 1, "targetVersion": value["targetVersion"], "prior": dict(prior),
            "baselineSha256": hashlib.sha256(canonical).hexdigest(),
            "priorInstallerUrl": f"https://github.com/{REPOSITORY}/releases/download/v{version}/"
                                 f"FundsTrace-{version}-windows-x64-unsigned.exe"}


def load_baseline(path, package_version):
    return parse_baseline(Path(path).read_text(encoding="utf-8-sig"), package_version)


def parse_baseline(content, package_version):
    value = json.loads(content, object_pairs_hook=_object)
    return validate_baseline(value, package_version)


def validate_installer_identity(report, baseline, current_sha256, current_bytes):
    """Bind lifecycle evidence to this commit's pair and the transferred EXE."""
    expected = {"upgradeBaseline": baseline, "priorVersion": baseline["prior"]["version"],
                "currentVersion": baseline["targetVersion"],
                "priorInstallerSha256": baseline["prior"]["sha256"],
                "priorInstallerBytes": baseline["prior"]["bytes"],
                "currentInstallerSha256": current_sha256, "currentInstallerBytes": current_bytes}
    if dual_library(baseline["targetVersion"]):
        expected["targetVersion"] = baseline["targetVersion"]
    for name, value in expected.items():
        if name not in report or not same_identity(report[name], value):
            raise ValueError(f"Installer report differs from verified pair: {name}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_first_preferences(fresh, current):
    """Keep the first real GUI's bounded original JSON, not only its digest."""
    encoded = fresh.get("firstStartupPreferencesBase64")
    size = fresh.get("firstStartupPreferencesBytes")
    expected_sha = fresh.get("firstStartupPreferencesSha256")
    require(isinstance(encoded, str) and 0 < len(encoded) <= 21848 and
            type(size) is int and 0 < size <= 16384 and isinstance(expected_sha, str) and
            re.fullmatch(r"[0-9a-f]{64}", expected_sha), "First startup preferences original evidence missing")
    try:
        original = base64.b64decode(encoded, validate=True)
        require(base64.b64encode(original).decode("ascii") == encoded and len(original) == size and
                hashlib.sha256(original).hexdigest() == expected_sha, "First startup preferences bytes or SHA differ")
        def reject_constant(_):
            raise ValueError("Non-JSON preference constant")
        value = json.loads(original.decode("utf-8-sig"), parse_constant=reject_constant,
                           object_pairs_hook=_object if current else None)
        require(isinstance(value, dict), "First startup preferences must be a JSON object")
    except (ValueError, UnicodeError, RecursionError) as error:
        raise ValueError("First startup preferences original JSON is invalid") from error
    if current:
        require(value.get("fund_case") == "1", "First startup did not select the default case")


def require_true(values, names, section):
    for name in names:
        if not isinstance(values, dict) or values.get(name) is not True:
            raise ValueError(f"Missing or failed {section}.{name}")


def _passed(checks, names):
    for name in names:
        if not isinstance(checks, dict) or checks.get(name) != "passed":
            raise ValueError(f"Missing or failed installer check: {name}")


def validate_startup_close(report):
    _passed(report.get("checks"), ("installedApplicationStartupClose",))
    require_true(report.get("startupCloseChecks"), STARTUP_CLOSE_CHECKS, "Startup-close")


def valid_native_close(caption):
    if not isinstance(caption, dict) or caption.get("status") != "passed" or caption.get("failedCheck") is not None:
        return False
    interaction = caption.get("interaction")
    return (type(caption.get("schemaVersion")) is int and caption["schemaVersion"] == 1
            and caption.get("processBound") is True
            and not {"failureCode", "failureDetail", "reason"}.intersection(caption)
            and isinstance(interaction, dict) and interaction.get("CloseButtonClicked") is True
            and interaction.get("WindowClosedObserved") is True)


def _clean_application(report):
    markers = report.get("mainProcessErrorMarkers")
    return (report.get("instrumentationFailed", False) is False and report.get("rendererFaults", []) == []
            and not {"startupNativeFailure", "failure", "failureDetail", "startupFailure", "productionFailure",
                     "startupLayoutFailure", "startupObservationFailure", "titlebarFailure",
                     "nativeWindowIconFailure"}.intersection(report)
            and isinstance(markers, dict) and markers.keys() >= {
                "objectDestroyed", "javascriptErrorInMainProcess", "uncaughtException"}
            and all(value is False for value in markers.values()))


def valid_startup_close_diagnostic(helper):
    """Optional copy of --startup-close. Late errors can coexist with earlier successful checks."""
    if not isinstance(helper, dict) or helper.get("status") != "passed" or helper.get("failedCheck") is not None:
        return False
    flags = helper.get("checks")
    close = helper.get("startupClose")
    return (type(helper.get("schemaVersion")) is int and helper["schemaVersion"] == 1
            and isinstance(flags, dict) and flags.keys() >= set(STARTUP_CLOSE_CHECKS)
            and all(value is True for value in flags.values())
            and _clean_application(helper)
            and isinstance(close, dict) and all(close.get(key) is True for key in (
                "businessRendererPausedBeforeScript", "backendOriginObserved", "keptPausedForNativeClose"))
            and valid_native_close(close.get("nativeCaption")))


def passed_report(report, name, *, current=True):
    require(isinstance(report, dict) and report.get("status") == "passed" and report.get("failedCheck") is None,
            f"Failed lifecycle report: {name}")
    flags = report.get("checks")
    installer = name == "native-installer-smoke.json"
    require(isinstance(flags, dict) and flags and
            all((value == "passed" if installer else value is True) for value in flags.values()),
            f"Incomplete lifecycle checks: {name}")
    if current:
        require(type(report.get("schemaVersion")) is int and report["schemaVersion"] == 1
                and ("failedCheck" in report or name in ("installed-formats-smoke.json", "native-backend-smoke.json"))
                and report.get("failedStage") is None and report.get("failures", []) == []
                and report.get("cleanupFailureType") is None,
                f"Inconsistent lifecycle diagnostic: {name}")
        if installer:
            require(all(report.get(key) is None for key in (
                "helperFailedCheck", "helperFailedStep", "helperFailureKind", "failureType", "failureId",
                "failedNativeStep", "nativeErrorCode", "failureReason", "nativeDiagnostic",
            )), "Installer retained a failure diagnostic")
        elif name in ("native-installed-app-smoke.json", "fresh-startup-smoke.json",
                      "native-prior-presentation-baseline.json", "native-production-update.json"):
            require(_clean_application(report), f"Application error diagnostic: {name}")
    return report


def validate_packaged_backend(candidate, backend):
    """Only the original build runs this cold start. It cannot stand in for installed import recovery."""
    passed_report(backend, "native-backend-smoke.json")
    _passed(candidate["checks"], ("nativeBackendSmoke",))
    require(backend.get("platform") == "win32" and backend.get("arch") == "x64", "Backend smoke platform differs")
    require_true(backend["checks"], (
        "normalFirstBootWithoutActivation", "syntheticCaseCreatedWithoutActivation", "ownedChildForcedExit",
        "syntheticCasePersistedAfterCrash", "normalReopenWithoutActivation", "desktopTokenRequired",
        "eofShutdown", "temporaryStateRemoved", "legacyAndVersionedEntryPoints", "localEntryScriptsServed",
        "packagedReportAfterLazyImport", "chineseAndSpacePaths", "noLicenseFileGenerated",
    ), "packaged backend")


def _validate_standard_user(wrapper, environment):
    require_true(wrapper["checks"], (
        "standardAccount", "standardUserLifecycle", "firewallProfilesEnabled", "offlineRules",
        "firewallRulesRemoved", "firewallProfilesRestored", "testProcessClosed", "testProfileRemoved",
        "testAccountRemoved", "testTemporaryRemoved", "cleanup",
    ), "standard-user")
    # The token probe itself has no status or checks envelope.
    require_true(environment, ("standardToken", "unicodeProfile", "ownAppData", "ownLocalAppData",
                               "localCacheBaseWritable", "ownTemporaryRemoved"), "standard-user environment")
    require(all(value is True for value in environment.values()), "Contradictory standard-user environment")


def _validate_installed_runtime(installer, app, recovery, private_update):
    checks = installer["checks"]
    _passed(checks, (
        "ciFreshUser", "syntheticDataSeeded", "installedResourceIntegrity", "reviewTracesKeptOnUpdate",
        "installedBackendWithoutActivation", "installedBackendAuthentication", "syntheticCaseCreatedAndReopened",
        "eofShutdown", "installedImportRecovery", "harnessRuntimeUnpacked", "harnessRuntimeKept", "agentHostCleanup",
        "installedApplicationStarted", "installedApplicationSingleInstance", "installedApplicationNormalClose",
        "installedGraphJourney", "uninstallRegistrationRemoved", "installedExecutableRemoved", "reviewTracesRemoved",
        "syntheticDataRetained", "cleanup",
    ))
    validate_startup_close(installer)
    require(same_identity(installer.get("reviewTracesAfterCleanup"),
                          dict.fromkeys(("container", "crashExclusion", "crashDumps"), False)),
            "Uninstall cleanup diagnostics incomplete")
    _validate_agent_exit(installer)
    _validate_import_recovery(recovery)
    _validate_installed_application(installer, app, private_update)


def _validate_agent_exit(installer):
    processes = installer.get("agentProcessChecks")
    require(isinstance(processes, dict) and set(processes) == {"first", "later"}, "Missing Agent process checks")
    for start, counts in processes.items():
        # First launch can finish unpacking before a Host starts. Later launch must actually observe one.
        require(isinstance(counts, dict) and type(counts.get("directBeforeClose")) is int
                and counts["directBeforeClose"] >= (1 if start == "later" else 0)
                and type(counts.get("remaining")) is int and counts["remaining"] == 0,
                f"Missing or unclean Agent process check: {start}")
    starts = installer.get("agentHostStarts")
    require(isinstance(starts, list) and any(isinstance(item, dict) and item.get("start") == "later"
            and item.get("role") in ("case", "settings") for item in starts), "No later Agent Host observed")


def _validate_import_recovery(recovery):
    require(isinstance(recovery, dict), "Missing installed import recovery")
    require_true(recovery.get("checks"), (
        "ciSyntheticRuntime", "installedBackendReady", "syntheticCaseCreated", "syntheticPeerCaseCreated",
        "syntheticUploadPreviewed", "activeImportObservedAndOwnedBackendKilled", "interruptedBackendReopened",
        "interruptedImportQueuedForAutomaticRedo", "interruptionLeftNoPartialBatchFlowOrSource",
        "resumedImportBoundToCaseAndToken", "workbenchFirstScreenAnswered", "recoveredImportCompleted",
        "exactMoneyDedupAndProvenance", "completedBackendClosed", "completedReceiptReopened",
        "doneReceiptNeverReplayed", "finalOwnedBackendClosed",
    ), "installed import recovery")
    if "synthetic" in recovery:
        require(same_identity(recovery["synthetic"], {
            "inputRows": 20003, "uniqueRows": 20000, "duplicateRows": 3, "expectedAmount": "1240000.00",
        }), "Import recovery synthetic inputs differ")
    if "limits" in recovery:
        limits = recovery["limits"]
        require_true(limits, ("installedBackendPublicHttp", "automaticResumeAfterRestart"), "import recovery")
        require(limits.get("defaultUserDataTouched") is False and limits.get("recoveryUiInteraction") is False,
                "Import recovery scope differs")


def _validate_installed_application(installer, app, private_update):
    checks = installer["checks"]
    require("mode" not in app, "Startup helper cannot prove installed application lifecycle")
    require_true(app["checks"], (
        "ciSyntheticUser", "installedExecutableStarted", "installedWindowReady",
        "authenticatedWorkspaceLoaded", "activationFree", "singleInstance",
        "noPageExceptions", "normalClose", "backendReleasedAfterClose", "nodeSelectionModuleLoaded",
        "installedStartupAnimationAndBounds", "installedPersistentCaptionStartup",
        "installedPersistentCaptionZoomReloadAndNativeControls", "installedPersistentCaptionNavigation",
        "installedAnalysisCaptionBoundToWindow", "installedWorkspaceWindowIcon", "installedAnalysisWindowIcon",
        "installedGraphScreenshot", *GRAPH_CHECKS,
    ), "installed application")
    if private_update:
        require("installedMaximizedWindowRecovery" not in checks and "presentationMemory" not in app,
                "Private update cannot also prove a normal maximized restart")
    else:
        require("installedInAppUpdate" not in checks and "inAppUpdateDataChecks" not in installer
                and "updateCycle" not in app and "updateRelaunchClose" not in app, "Undeclared private update")
        _passed(checks, ("installedMaximizedWindowRecovery",))
        require_true(app["checks"], (
            "installedPresentationUserResize", "installedPresentationMaximizedBeforeClose",
            "installedPresentationMaximizedAfterRelaunch", "installedPresentationRestoredAfterRelaunch",
            "isolatedPresentationPreferencesRestored",
        ), "installed presentation")
        memory = app.get("presentationMemory")
        require(isinstance(memory, dict) and memory.get("windowStateRendererReadable") is False
                and memory.get("changedSize") is True and same_identity(memory.get("nativeUserResize"), {
                    "source": "SendInput-native-resize-edge", "userResizeObserved": True,
                }), "Installed presentation diagnostics differ")
        titlebar = app.get("titlebar")
        require(isinstance(titlebar, dict) and valid_native_close(titlebar.get("nativeClose")),
                "Installed native close not bound to installed process")


def _validate_prior_preferences(report):
    ui = report.get("priorUiPresentationBaseline")
    if (not isinstance(ui, dict) or ui.get("priorVersion") != report["priorVersion"]
            or ui.get("windowStateRendererReadable") is not False):
        raise ValueError("Prior UI version or window-state isolation differs")
    # The old client adds the native window state. First launch then changes
    # only the non-default case selection to '1'. All three byte streams differ.
    digests = [ui.get(key) for key in ("originalSha256", "baselineSha256", "expectedDefaultCaseSha256")]
    if not all(isinstance(s, str) and re.fullmatch(r"[a-f0-9]{64}", s) for s in digests) or len(set(digests)) != 3:
        raise ValueError("Invalid or reused prior UI preference digest")
    require_true(ui, (
        "originalPreferencesUnchanged", "onlyExpectedKeys", "windowStateMatchesNative", "nativeUserResizeObserved",
        "nativeCaptionCloseObserved", "processExitedZero", "backendReleased", "closePreservedPreferenceBytes",
    ), "priorUiPresentationBaseline")


def _validate_private_update(app, version, current):
    major, minor, patch = _version(version)
    cycle = app.get("updateCycle")
    if (not isinstance(cycle, dict) or cycle.get("currentVersion") != version
            or cycle.get("nextVersion") != f"{major}.{minor}.{patch + 1}"
            or cycle.get("privateFixtureOnly") is not True or cycle.get("productionFeedModified") is not False
            or cycle.get("tlsVerificationDisabled") is not False or not isinstance(cycle.get("installerSha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", cycle["installerSha256"])):
        raise ValueError("Private update identity differs")
    requests = cycle.get("requests")
    for name in ("manifest", "truncate", "corrupt", "valid"):
        count = requests.get(name) if isinstance(requests, dict) else None
        if not isinstance(count, (int, float)) or not count > 0 or (current and type(count) is not int):
            raise ValueError(f"Missing private update request: {name}")
    require_true(app.get("checks"), (
        "installedInterruptedUpdateRejected", "installedCorruptUpdateRejected", "installedUpdateProgressAndReady",
        "installedUpdateLaterRetainsApplication", "installedUpdateConfirmedRestart", "installedUpdateAutoRelaunch",
        "installedUpdateExactResources", "installedUpdateRelaunchNormalClose",
    ), "private update")
    if current:
        if cycle.get("productionFeed", False) is not False:
            raise ValueError("Private update cannot use production feed")
        require_true(app["checks"], ("installedUpdateAvailableFromTrustedPrivateHttps",), "private update")
        require_true(app.get("updateRelaunchClose"), UPDATE_CLOSE_CHECKS, "updateRelaunchClose")


def validate_upgrade_checks(installer, app, version, *, private_update, production_update=False, recovery=None):
    """Verify one already identity-bound account. Only the declared journey may supply update evidence."""
    current = dual_library(version)
    checks = installer.get("checks")
    _passed(checks, (
        *INSTALL_CHECKS, "obsoleteInstalledFileRemoved", "upgradedPresentationPreferences",
    ))
    require_true(installer.get("priorDataChecks"), (
        "priorBackendSeeded", "priorExactMoneyAndCurrency", "priorCanvasAndTracking",
        "priorPackageExported", "priorEofReopened",
    ), "priorDataChecks")
    required = UPGRADE_DATA_CHECKS
    sections = ["upgradedDataChecks", "reinstalledDataChecks"]
    if private_update:
        _passed(checks, ("installedInAppUpdate",))
        _validate_private_update(app, version, current)
        sections.append("inAppUpdateDataChecks")
    if current:
        _passed(checks, (
            "priorInstallerDigest", "priorInstalled", "priorCaseDataWrittenByInstalledBackend",
            "priorUiPresentationBaseline", "upgradedSameIdentity", "upgradeFirstStartup",
            "upgradedExistingCaseData", "legacyCasePackageCompatible", "upgradedAnalysisAndAtomicCanvas",
            "priorLibraryRetained",
        ))
        _validate_installed_runtime(installer, app, recovery, private_update)
        _validate_prior_preferences(installer)
        required += ("upgradedRereadSettled", "upgradedDefaultLibraryVerified")
        if production_update:
            _passed(checks, ("productionUpdateOfficialFeedConfigured", "productionUpdateAutoRelaunch",
                             "productionUpdateRelaunchClose"))
            require_true(installer.get("productionUpdateClose"), (*UPDATE_CLOSE_CHECKS, "sameWindowsSession"),
                         "productionUpdateClose")
        elif "productionUpdateClose" in installer or any(key.startswith("productionUpdate") for key in checks):
            raise ValueError("Undeclared production update")
    for section in sections:
        require_true(installer.get(section), required, section)


def validate_upgrade_account(read, baseline, sha256, size, *, standard, private_update, production_update=False):
    """Read one account's own reports, whether loose or in its public evidence ZIP."""
    version = baseline["targetVersion"]
    current = dual_library(version)

    def report(name):
        return passed_report(read(name), name, current=current)

    if standard:
        wrapper = report("compatibility.json")
        require("mode" not in wrapper, "Fresh wrapper cannot prove upgrade")
        if current:
            _validate_standard_user(wrapper, read("standard-user-environment.json"))
        else:
            require_true(wrapper["checks"], ("standardAccount", "standardUserLifecycle", "cleanup"), "standard-user")
    installer = report("native-installer-smoke.json")
    app = report("native-installed-app-smoke.json")
    require("mode" not in installer and "fixtureOrigin" not in installer, "Fresh installer cannot prove upgrade")
    validate_installer_identity(installer, baseline, sha256, size)
    if current:
        require(not {"freshInstalled", "freshStartup", "frozenBackendFormats"}.intersection(installer["checks"])
                and "currentSeededDataChecks" not in installer and "currentDataChecks" not in installer,
                "Mixed fresh and upgrade evidence")
    validate_upgrade_checks(installer, app, version, private_update=private_update, production_update=production_update,
                            recovery=report("native-import-recovery-smoke.json") if current else None)
    if private_update:
        require(app["updateCycle"]["installerSha256"] not in (sha256, baseline["prior"]["sha256"]),
                "Private update reuses an earlier EXE")
    return installer, app


def validate_fresh_account(read, baseline, sha256, size):
    version = baseline["targetVersion"]
    current = dual_library(version)

    def report(name):
        return passed_report(read(name), name, current=current)

    fresh = report("native-installer-smoke.json")
    wrapper = report("compatibility.json")
    require(wrapper["checks"].get("cleanup") is True, "Fresh user cleanup incomplete")
    for value in (fresh, wrapper):
        require(value.get("mode") == "fresh" and value.get("targetVersion") == version and
                value.get("currentInstallerSha256") == sha256 and type(value.get("currentInstallerBytes")) is int and
                value["currentInstallerBytes"] == size, "Fresh lifecycle identity differs")
    require(fresh.get("fixtureOrigin") == "current-seeded" and
            all(fresh["checks"].get(key) == "passed" for key in
                ("freshInstalled", "freshStartup", "frozenBackendFormats", "cleanup")) and
            all(fresh["checks"].get(key) != "passed" for key in
                ("priorInstalled", "upgradedExistingCaseData", "legacyCasePackageCompatible")),
            "Fresh lifecycle or cleanup incomplete")
    verify_first_preferences(fresh, current)
    startup = report("fresh-startup-smoke.json")
    formats = report("installed-formats-smoke.json")
    require(startup.get("mode") == "fresh-startup", "Fresh first startup evidence incomplete")
    require_true(startup["checks"], FRESH_STARTUP_CHECKS, "fresh startup")
    require_true(formats["checks"], FORMAT_CHECKS, "frozen formats")
    if current:
        _validate_standard_user(wrapper, read("standard-user-environment.json"))
        _validate_installed_runtime(fresh, report("native-installed-app-smoke.json"),
                                    report("native-import-recovery-smoke.json"), False)
        _passed(fresh["checks"], (*INSTALL_CHECKS, "currentCaseDataWrittenByInstalledBackend",
                                  "currentPresentationPreferences", "currentSeededCaseData",
                                  "currentPackageCompatible", "currentAnalysisAndAtomicCanvas"))
        require(not any(key.startswith(("prior", "upgraded", "productionUpdate")) or key in
                        ("upgradeFirstStartup", "obsoleteInstalledFileRemoved") for key in fresh["checks"])
                and all(fresh.get(key) is None for key in (
                    "priorVersion", "priorInstallerSha256", "priorInstallerBytes", "priorDataChecks",
                    "upgradedDataChecks", "priorUiPresentationBaseline", "productionUpdateClose",
                )), "Upgrade evidence cannot prove a fresh install")
        require_true(fresh.get("currentSeededDataChecks"), (
            "currentBackendSeeded", "currentExactMoneyAndCurrency", "currentCanvasAndTracking",
            "currentPackageExported", "currentEofReopened",
        ), "currentSeededDataChecks")
        for section in ("currentDataChecks", "reinstalledDataChecks"):
            require_true(fresh.get(section), (
                "currentRereadSettled", "currentFactsUnchanged", "currentCanvasAndTracking",
                "currentPackageRoundTrip", "currentAnalysisPaths", "currentAnalysisCycles",
                "currentAtomicCanvas", "currentEofReopened", "currentSourceFilesUnchanged",
            ), section)
        require(formats.get("mode") == "installed-frozen-public-imports", "Wrong installed formats journey")
        require(fresh.get("currentVersion") == version and same_identity(fresh.get("upgradeBaseline"), baseline),
                "Fresh installed version or baseline differs")
        fixture = fresh.get("presentationPreferenceFixture")
        require(isinstance(fixture, dict) and fixture.get("beforeSha256") == fresh["firstStartupPreferencesSha256"]
                and isinstance(fixture.get("afterSha256"), str) and re.fullmatch(r"[a-f0-9]{64}", fixture["afterSha256"])
                and fixture["afterSha256"] != fixture["beforeSha256"] and fixture.get("otherClientKeysPreserved") is True
                and fixture.get("mergedKeys") == ["fund_case", "fund_edge_labels", "fund_edge_type",
                                                  "fund_show_ids", "fund_show_photos"],
                "Fresh presentation fixture differs from first startup")
        require_true(startup["checks"], ("ciSyntheticUser", "installedWindowReady", "firstWorkspaceEntered",
                                         "defaultCaseSelected"), "fresh startup")
        limits = startup.get("limits")
        require_true(limits, ("firstNormalGuiBeforeSeed", "preferencesWrittenOnlyByInstalledClient"), "fresh startup")
        require(limits.get("preferencesRestoredByHelper") is False, "Unexpected first-start preference restore")
        require(valid_native_close(startup.get("nativeClose")),
                "Fresh native close not bound to installed process")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    package = json.loads(args.package.read_text(encoding="utf-8-sig"))
    print(json.dumps(load_baseline(args.baseline, package["version"]), separators=(",", ":")))


if __name__ == "__main__":
    main()
