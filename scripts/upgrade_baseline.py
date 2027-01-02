"""Validate the explicit, source-controlled Windows installer upgrade pair."""
import argparse
import base64
import hashlib
import json
import math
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
OFFLINE_NETWORK = "installed Electron and backend outbound firewall block; loopback retained"
OFFICIAL_UPDATE_NETWORK = "installed backend outbound block; Electron online for official update feed"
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


def lifecycle_identity(run, attempt, commit, sha256):
    """Expected public identity from the selected run and installer, never from a child report."""
    require(all(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value) for value in (run, attempt))
            and isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit)
            and isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256),
            "Invalid lifecycle run, attempt or candidate")
    return {"testRun": run, "testAttempt": attempt, "testCommit": commit, "targetSha256": sha256}


def lifecycle_reader(read, identity, role):
    """Apply the same check to loose JSON, auxiliary reports and archive members."""
    require(isinstance(identity, dict) and role in ("main", "standard-user", "fresh-standard-user", "update-user"),
            "Missing lifecycle execution or account")
    expected = {**identity, "accountRole": role}

    def checked(name):
        report = read(name)
        require(isinstance(report, dict) and same_identity(report.get("lifecycle"), expected),
                f"Lifecycle identity differs: {role}/{name}")
        return report

    return checked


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
            and not {"failureCode", "failureDetail", "reason", "fallback"}.intersection(caption)
            and isinstance(interaction, dict) and interaction.get("CloseButtonClicked") is True
            and interaction.get("WindowClosedObserved") is True)


def _clean_application(report):
    markers = report.get("mainProcessErrorMarkers")
    return (report.get("instrumentationFailed", False) is False and report.get("rendererFaults", []) == []
            and report.get("privateFixtureCleanupFailed", False) is False
            and all(report.get(key) is None for key in ("wrapperFailedCheck", "failureType", "failureLine", "failureId"))
            and not {"startupNativeFailure", "failure", "failureDetail", "startupFailure", "productionFailure",
                     "startupLayoutFailure", "startupObservationFailure", "titlebarFailure",
                     "nativeWindowIconFailure", "updateFixtureDiagnostics", "workspaceGraphDiagnostic",
                     "workspaceGraphEventDiagnostic"}.intersection(report)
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
                "helperFailedCheck", "helperFailedStep", "helperFailureKind", "helperFailedLine", "failureType", "failureId",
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


def _validate_standard_user(wrapper, environment, *, production_update=False):
    require_true(wrapper["checks"], (
        "standardAccount", "standardUserLifecycle", "firewallProfilesEnabled", "offlineRules",
        "firewallRulesRemoved", "firewallProfilesRestored", "testProcessClosed", "testProfileRemoved",
        "testAccountRemoved", "testTemporaryRemoved", "cleanup",
    ), "standard-user")
    limits = wrapper.get("limits")
    expected = OFFICIAL_UPDATE_NETWORK if production_update else OFFLINE_NETWORK
    require(isinstance(limits, dict) and limits.get("networkIsolation") == expected,
            "Standard-user network isolation differs from the selected journey")
    # The token probe itself has no status or checks envelope.
    require_true(environment, ("standardToken", "unicodeProfile", "ownAppData", "ownLocalAppData",
                               "localCacheBaseWritable", "ownTemporaryRemoved"), "standard-user environment")
    require(all(value is True for key, value in environment.items() if key != "lifecycle"),
            "Contradictory standard-user environment")


def _validate_installed_runtime(installer, app, recovery, private_update):
    checks = installer["checks"]
    _passed(checks, (
        "ciFreshUser", "syntheticDataSeeded", "installedResourceIntegrity", "reviewTracesKeptOnUpdate",
        "installedBackendWithoutActivation", "installedBackendAuthentication", "syntheticCaseCreatedAndReopened",
        "eofShutdown", "installedImportRecovery", "harnessRuntimeUnpacked", "harnessRuntimeKept", "agentHostCleanup",
        "runningAppReplacedInOneRun",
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
    require(same_identity(recovery.get("synthetic"), {
        "inputRows": 20003, "uniqueRows": 20000, "duplicateRows": 3, "expectedAmount": "1240000.00",
    }), "Import recovery synthetic inputs differ")
    limits = recovery.get("limits")
    require_true(limits, ("windowsActionsNativeBackendOnly", "installedBackendPublicHttp",
                          "automaticResumeAfterRestart"), "import recovery")
    require(limits.get("defaultUserDataTouched") is False and limits.get("recoveryUiInteraction") is False
            and same_identity(limits.get("recoveredImportRequestMaxMs"), 15000)
            and same_identity(limits.get("recoveredImportTimeoutMs"), 180000),
            "Import recovery scope differs")


def _number(value):
    return (type(value) is int and abs(value) < 2**53) or (type(value) is float and math.isfinite(value))


def _near(value, expected, tolerance):
    return _number(value) and abs(value - expected) <= tolerance


# installed-startup-journey.cjs uses these CSS viewports at each simulated DPR.
# Only the three labelled DPR 1 rows also produce renderer screenshots.
STARTUP_CAPTURE_SIZES = {"normal": (1440, 880), "minimum": (960, 580), "small": (683, 284)}
STARTUP_VIEWPORTS = (*STARTUP_CAPTURE_SIZES.values(), (1302, 604), (960, 440))
STARTUP_CHILDREN = {"mark", "caption", "cn-name", "wordmark", "subtitle", "wait", "wait-track", "wait-telemetry"}


def _css_box(box):
    # getBoundingClientRect returns fractional CSS pixels, unlike Win32 RECT.
    require(isinstance(box, dict) and all(_number(box.get(k)) for k in ("x", "y", "width", "height"))
            and box["width"] > 0 and box["height"] > 0, "Invalid startup CSS rectangle")
    return box


def _startup_layout(row, width, height, dpr):
    """Replay assertLayout and return the children's unscaled positions within the group."""
    viewport, overflow = row.get("viewport"), row.get("overflow")
    require(row.get("phase") == "waiting" and row.get("motion") in ("full", "reduce")
            and isinstance(viewport, dict) and viewport.get("width") == width and viewport.get("height") == height
            and _near(viewport.get("dpr"), dpr, .001), "Invalid startup viewport")
    require(isinstance(overflow, dict) and all(type(overflow.get(k)) is int and 0 < overflow[k] <= limit + 1
            for k, limit in (("width", width), ("height", height))), "Invalid startup document overflow")
    require_true(row.get("resources"), ("iconLoaded", "stylesheetLoaded", "rendererInitialized"), "startup resources")
    surface = _css_box(row.get("surface"))
    require(_near(surface["x"], 0, 1) and _near(surface["y"], 0, 1)
            and _near(surface["width"], width, 1) and _near(surface["height"], height, 1),
            "Incomplete startup surface coverage")

    intrinsic, fonts, boxes = row.get("intrinsic"), row.get("fonts"), row.get("boxes")
    require(isinstance(intrinsic, dict) and intrinsic.get("width") == 380
            and type(intrinsic.get("height")) is int and 300 < intrinsic["height"] < 500
            and isinstance(fonts, dict) and fonts.get("cn") == 44 and _near(fonts.get("en"), 17.5, .1)
            and row.get("loadingSlot") == 54 and isinstance(boxes, dict) and boxes.keys() == STARTUP_CHILDREN,
            "Invalid startup group measurements")
    scale = min(1.12, (width - 48) / 380, (height - 48) / intrinsic["height"])
    lift = max(0, height / 2 + (intrinsic["height"] - 66) * scale - (height - 24))
    brand = _css_box(row.get("brand"))
    center = brand["x"] + brand["width"] / 2
    require(_near(row.get("scale"), scale, .00002) and _near(center, width / 2, .6)
            and brand["x"] >= 23.3 and brand["y"] >= 23.3
            and brand["x"] + brand["width"] <= width - 23.3 and brand["y"] + brand["height"] <= height - 23.3,
            "Invalid startup group scale or margins")
    relative = {}
    for name, box in boxes.items():
        _css_box(box)
        x, y, w, h = box["x"], box["y"], box["width"], box["height"]
        require(_near(x + w / 2, center, .8) and x >= -.5 and y >= -.5 and x + w <= width + .5
                and y + h <= height + .5, f"Misaligned or clipped startup child: {name}")
        relative[name] = ((x - brand["x"]) / scale, (y - brand["y"]) / scale, w / scale, h / scale)
    mark, caption, wait = boxes["mark"], boxes["caption"], boxes["wait"]
    require(_near(mark["y"] + mark["height"] / 2, height / 2 - lift, .8)
            and _near(mark["width"], 132 * scale, .25) and _near(mark["height"], 132 * scale, .25)
            and _near(wait["height"], 54 * scale, .4) and caption["y"] >= mark["y"] + mark["height"] - .5
            and wait["y"] >= caption["y"] + caption["height"] - .5, "Invalid startup logo or loading slot")
    return relative


def _validate_startup_matrix(stage):
    rows = stage.get("matrix")
    expected = {(w, h, dpr) for w, h in STARTUP_VIEWPORTS for dpr in (1, 1.25, 1.5, 2)}
    require(stage.get("simulatedCssViewportOnly") is True and stage.get("actualSystemDpiValidated") is False
            and isinstance(rows, list) and len(rows) == len(expected), "Missing or incomplete startup matrix")
    layouts = {}
    for row in rows:
        require(isinstance(row, dict) and type(row.get("width")) is int and type(row.get("height")) is int
                and _number(row.get("deviceScaleFactor")), "Invalid startup matrix entry")
        key = row["width"], row["height"], row["deviceScaleFactor"]
        require(key in expected and key not in layouts, "Unexpected or duplicate startup viewport/DPR")
        layouts[key] = _startup_layout(row, *key)
    reference = layouts[(*STARTUP_CAPTURE_SIZES["normal"], 1)]
    for layout in layouts.values():
        for name, values in layout.items():
            require(all(_near(value, original, 1) for value, original in zip(values, reference[name])),
                    f"Relative startup geometry changed: {name}")


def _validate_waiting(startup, observation, frames):
    # observeCompletion appends the CDP handoff stream to the last waiting snapshot.
    stage = startup.get("waiting")
    summary = stage.get("waiting") if isinstance(stage, dict) else None
    require(frames and isinstance(summary, dict) and _number(observation.get("installedAt")),
            "Missing installed startup waiting observation")
    _validate_startup_matrix(stage)
    progress = 0
    for frame in frames:
        require(frame["phase"] == "waiting" and _near(frame["exitOpacity"], 1, .0001)
                and _near(frame["backdropOpacity"], 1, .001)
                and frame.get("brandPresent") is True and frame.get("brandVisible") is True
                and _number(frame.get("progress")) and 0 <= frame["progress"] < 1
                and frame["progress"] >= progress - .001, "Invalid installed startup waiting frame")
        progress = frame["progress"]
    last = frames[-1]
    reduced = last.get("motion") == "reduce"
    coverage = "early-attach" if observation["installedAt"] <= 1200 else "late-attach"
    require(last["time"] >= 2000 and (reduced or .195 <= progress < .96)
            and summary.get("initialOpaqueObserved") is True and summary.get("initialOpaqueCoverage") == coverage
            and summary.get("reducedMotion") is reduced and _near(summary.get("finalProgress"), progress, 0)
            and _near(summary.get("finalBackdropOpacity"), last["backdropOpacity"], 0),
            "Contradictory installed startup waiting observation")


def _handoff_geometry(frame):
    width = frame.get("width")
    require(_number(width) and width > 0, "Missing installed startup width")
    for key in ("brand", "mark", "caption", "wait"):
        box = frame.get(key)
        require(isinstance(box, dict) and _number(box.get("width")) and box["width"] > 0
                and _number(box.get("x")) and _near(box["x"] + box["width"] / 2, width / 2, .8)
                and (key == "caption" or _number(box.get("y"))), "Invalid installed startup alignment")
    mark, brand = frame["mark"], frame["brand"]
    require(_number(mark.get("height")) and mark["height"] > 0
            and _near(mark["width"] / brand["width"], 132 / 380, .002), "Invalid installed startup geometry")
    return mark["y"] + mark["height"] / 2, (frame["wait"]["y"] - brand["y"]) / brand["width"]


def _animation_time(frame):
    return frame["rafTime"] if frame.get("source") == "raf" and _number(frame.get("rafTime")) else frame["time"]


def _validate_fade(frames, reduced, duration):
    """Replay assertHandoffObservation, including the renderer's animation clock."""
    first = frames[0]
    center, offset = _handoff_geometry(first)
    previous = previous_exit = 1
    midpoint = masked = False
    for frame in frames:
        content = frame.get("contentOpacity")
        if content is None:
            content = frame.get("brandOpacity")
        require(_number(content) and 0 <= content <= 1 and content <= previous + .001
                and (frame is not first or content >= .9)
                and frame["exitOpacity"] <= previous_exit + .001
                and frame.get("motion") == first["motion"]
                and _near(frame["backdropOpacity"], first["backdropOpacity"], .001),
                "Invalid installed startup fade")
        if frame["phase"] == "handoff":
            require(frame.get("brandPresent") is True and frame.get("brandVisible") is True
                    and _near(frame.get("brandOpacity"), 1 if reduced else content, .005)
                    and _near(frame.get("captionOpacity"), 1, .001) and _number(first.get("waitOpacity"))
                    and _near(frame.get("waitOpacity"), first["waitOpacity"], .001),
                    "Invalid installed startup group or child fade")
            if frame is not first:
                current_center, current_offset = _handoff_geometry(frame)
                require(_near(current_center, center, .8) and _near(current_offset, offset, .004),
                        "Installed startup geometry changed")
        elapsed = _animation_time(frame) - first["time"]
        if reduced:
            progress = (elapsed / duration - .04) / .92
        else:
            progress = ((elapsed - 180) / (duration - 180) - .26) / .6
        x = max(0, min(1, progress))
        active = frame["exitOpacity"] if reduced else content
        require(_near(active, 1 - x * x * x * (x * (x * 6 - 15) + 10), .1 if reduced else .12),
                "Invalid installed startup handoff curve")
        midpoint |= .2 <= active <= .8
        masked |= frame.get("veilMasked") is True
        previous, previous_exit = content, frame["exitOpacity"]
    require(midpoint and (reduced or masked), "Incomplete installed startup fade")


def _validate_startup(app):
    startup = app.get("startup")
    times = startup.get("agent") if isinstance(startup, dict) else None
    require(isinstance(times, dict) and all(type(times.get(key)) is int and 0 <= times[key] < 10**7
            for key in ("workbench-ready", "session-bound", "input-ready", "entered")),
            "Missing or invalid installed startup milestones")
    # The workbench and Agent initialize concurrently. Entry waits for both.
    require(times["session-bound"] <= times["input-ready"] <= times["entered"]
            and times["workbench-ready"] <= times["entered"], "Installed startup milestones out of order")
    completion = startup.get("completion")
    require(isinstance(completion, dict), "Missing installed startup completion")
    observation, handoff = completion.get("observation"), completion.get("handoff")
    require(isinstance(observation, dict) and all(type(observation.get(key)) is int and observation[key] == 0
            for key in ("resourceErrors", "scriptErrors", "cspViolations")), "Installed startup observation failed")
    samples = observation.get("samples")
    require(isinstance(samples, list) and all(isinstance(sample, dict) and _number(sample.get("time"))
            and sample.get("phase") in ("waiting", "handoff", "complete")
            and all(_number(sample.get(key)) and 0 <= sample[key] <= 1 for key in ("exitOpacity", "backdropOpacity"))
            for sample in samples) and all(a["time"] <= b["time"] for a, b in zip(samples, samples[1:])),
            "Invalid installed startup samples")
    split = next((i for i, sample in enumerate(samples) if sample["phase"] != "waiting"), len(samples))
    _validate_waiting(startup, observation, samples[:split])
    frames = samples[split:]
    require(len(frames) >= 4 and frames[0]["phase"] == "handoff" and frames[0]["exitOpacity"] >= .9
            and frames[0].get("motion") in ("full", "reduce")
            and all(frame["phase"] != "waiting" for frame in frames)
            and isinstance(handoff, dict) and handoff.get("targetDisposed") is True,
            "Incomplete installed startup handoff")
    # The CDP target can disappear before the final 'complete' frame. Use the
    # same animation clock and last observed opacity as assertHandoffObservation.
    first, last = frames[0], frames[-1]
    span = _animation_time(last) - first["time"]
    reduced = first.get("motion") == "reduce"
    duration = 140 if reduced else 1650
    _validate_fade(frames, reduced, duration)
    require(handoff.get("reducedMotion") is reduced and handoff.get("expectedDurationMs") == duration
            and _number(handoff.get("observedSpanMs")) and abs(handoff["observedSpanMs"] - span) < .001
            and duration * .7 <= span <= duration + 300 and last["exitOpacity"] < .2
            and _number(handoff.get("lastObservedOpacity")) and handoff["lastObservedOpacity"] == last["exitOpacity"]
            and handoff.get("completePhaseObserved") is (last["phase"] == "complete"),
            "Contradictory installed startup handoff")
    native = startup.get("nativeWindows")
    require(isinstance(native, dict) and native.get("step") == "completed" and app.get("workspaceGraphStep") == "complete",
            "Installed window or workspace journey incomplete")
    _validate_native_startup(native)


def _rectangle(value):
    require(isinstance(value, dict) and all(type(value.get(key)) is int and abs(value[key]) < 2**53
            for key in ("x", "y", "width", "height")) and value["width"] > 0 and value["height"] > 0,
            "Invalid installed window bounds")
    return value


def _scale(record):
    scale = record.get("scaleFactor")
    require(_number(scale) and scale > 0, "Invalid installed window scale")
    return scale


def _validate_startup_bounds(record, expected, minimum):
    """Normal HWND measurements are physical pixels. Electron expectations are DIP."""
    raw, logical, area = (_rectangle(record.get(key)) for key in ("window", "electronWindow", "workArea"))
    insets = record.get("frameInsets")
    track, smallest = record.get("minTrack"), record.get("electronMinTrack")
    require(record.get("maximized") is False and record.get("normalizationAvailable") is True
            and isinstance(track, dict) and isinstance(smallest, dict) and isinstance(insets, dict)
            and all(type(insets.get(key)) is int and 0 <= insets[key] <= 256
                    for key in ("left", "right", "top", "bottom")), "Missing native startup frame measurements")
    for pos, size, low, high in (("x", "width", "left", "right"), ("y", "height", "top", "bottom")):
        border = insets[low] + insets[high]
        limit = expected.get("min" + size.capitalize())
        target = limit if minimum else expected.get(size)
        scale = record["scaleFactor"]
        require(_near(logical[pos], raw[pos] + insets[low], 1) and _near(logical[size], raw[size] - border, 1)
                and logical[pos] >= area[pos] - 1 and logical[pos] + logical[size] <= area[pos] + area[size] + 1
                and _number(track.get(size)) and _near(smallest.get(size), track[size] - border, 1)
                and _near(target, logical[size] / scale, 2) and _near(limit, smallest[size] / scale, 2),
                f"Invalid native startup bounds: {size}")


def _validate_native_startup(native):
    # Inspect, Restore and Resize must succeed. Only the separate screen captures
    # may be unavailable (their declarations and files are checked by release_evidence).
    maximized = native.get("expectedInitialMaximized")
    expected, clients = native.get("expectedInitialDip"), native.get("clientMeasurements")
    require(native.get("status", "passed") == "passed" and native.get("failedCheck") is None
            and not {"failureCode", "failureDetail", "fallback"}.intersection(native)
            and type(maximized) is bool and native.get("expectedInitialSource") in ("saved", "default")
            and (not maximized or native["expectedInitialSource"] == "saved")
            and isinstance(expected, dict) and isinstance(clients, list)
            and ("normalRestored" in native) is maximized and ("normalRestoredClient" in native) is maximized,
            "Incomplete native startup window sequence")
    steps = ["initial", "normalRestored", "minimum", "restored"] if maximized else ["initial", "minimum", "restored"]
    require(len(clients) == len(steps), "Missing native startup client measurements")
    inset = None
    for key, viewport in zip(steps, clients):
        record = native.get(key)
        require(isinstance(record, dict) and same_identity(record.get("schemaVersion"), 1)
                and record.get("status") == "passed" and record.get("processBound") is True
                and "failedCheck" in record and record["failedCheck"] is None and record.get("minimized") is False
                and not {"failureCode", "failureDetail", "reason", "fallback"}.intersection(record),
                f"Failed native startup measurement: {key}")
        scale = _scale(record)
        require(type(record.get("dpi")) is int and record["dpi"] / 96 == scale, "Native startup DPI differs")
        if key in ("minimum", "restored"):
            # Resize emits the same Convert-Evidence result twice, once under
            # readback and once at top level. No DPI tolerance between copies.
            fields = ("window", "client", "workArea", "dpi", "scaleFactor", "maximized", "minimized",
                      "minTrack", "normalizationAvailable", "electronWindow", "electronMinTrack", "frameInsets")
            readback = record.get("readback")
            require(isinstance(readback, dict) and all(name in readback and same_identity(readback[name], record.get(name))
                    for name in fields) and "status" not in readback and "failedCheck" not in readback,
                    f"Contradictory native startup readback: {key}")
        if key == "initial":
            area = _rectangle(record.get("workArea"))
            require(_near(expected.get("minWidth"), min(1280, area["width"] / scale), .001)
                    and _near(expected.get("minHeight"), min(720, area["height"] / scale), .001),
                    "Native startup minimum differs from work area")
        if key == "initial" and maximized:
            _validate_maximized({"native": record})
        else:
            _validate_startup_bounds(record, expected, key == "minimum")
            if key == "normalRestored":
                _validate_caption_change(record.get("interaction"), False)
        client = _rectangle(record.get("client"))
        require(isinstance(viewport, dict) and _near(viewport.get("dpr"), scale, .01)
                and _near(viewport.get("width"), client["width"] / scale, 2)
                and _near(viewport.get("height"), client["height"] / scale, 2) and viewport["height"] > 0
                and (key == "restored" or same_identity(native.get(key + "Client"), viewport)),
                f"Native startup viewport differs: {key}")
        measured = client["height"] / scale - viewport["height"]
        require(inset is None or _near(measured, inset, 2), "Native startup client inset changed")
        inset = measured
    require(_near(native.get("clientChromeInsetDip"), inset, .001), "Native startup client inset differs")


def _validate_maximized(record):
    native = record.get("native") if isinstance(record, dict) else None
    require(isinstance(native, dict) and native.get("status") == "passed"
            and native.get("failedCheck") is None and native.get("processBound") is True
            and native.get("maximized") is True and native.get("minimized") is False
            and native.get("normalizationAvailable") is False
            and all(key in native and native[key] is None for key in ("electronWindow", "electronMinTrack", "frameInsets")),
            "Missing or inconsistent maximized window state")
    scale = _scale(native)
    if "dpi" in native:
        require(type(native["dpi"]) is int and native["dpi"] / 96 == scale, "Maximized window DPI differs")
    area, client, raw = (_rectangle(native.get(key)) for key in ("workArea", "client", "window"))
    # The client fills the work area to within one physical pixel. The HWND includes the thick frame.
    require(all(abs(client[key] - area[key]) <= 1 for key in ("x", "y", "width", "height"))
            and all(raw[pos] <= client[pos] and raw[pos] + raw[size] >= client[pos] + client[size]
                    for pos, size in (("x", "width"), ("y", "height"))), "Maximized window differs from work area")


def _validate_caption_change(action, maximized):
    clicked, observed = (("MaximizeButtonClicked", "MaximizedObserved") if maximized
                         else ("RestoreButtonClicked", "RestoredObserved"))
    require_true(action, ("PointerInputInjected", clicked, observed), "window caption")
    require(action.get("InputSource") == "SendInput-on-bound-visible-caption", "Unexpected window input")
    for phase, expected in (("Before", not maximized), ("After", maximized)):
        state = action.get(phase)
        require(isinstance(state, dict) and state.get("Maximized") is expected and state.get("Minimized") is False,
                "Inconsistent window caption transition")


def _validate_presentation(memory):
    before, changed, saved = (_rectangle(memory.get(key)) for key in ("before", "changed", "savedNormalBounds"))
    require(any(before[key] != changed[key] for key in ("width", "height")), "Installed window did not resize")
    require(abs(saved["x"]) <= 100000 and abs(saved["y"]) <= 100000
            and saved["width"] <= 32768 and saved["height"] <= 32768, "Invalid persisted window bounds")
    first, later, restored = (memory.get(key) for key in ("maximizedBeforeClose", "maximizedAfterRelaunch", "restored"))
    _validate_maximized(first)
    _validate_maximized(later)
    require_true(first, ("persistedNormalBoundsUnchanged",), "before close")
    require_true(later, ("sameUserRestart",), "maximized restart")
    require_true(restored, ("sameUserRestart", "persistedNormalBoundsUnchanged"), "restored window")
    _validate_caption_change(first["native"].get("interaction"), True)
    _validate_caption_change(restored.get("nativeRestore"), False)
    native = _rectangle(restored.get("native"))
    scale, reopened_scale = _scale(memory), _scale(restored)
    # Both projections are from the same CaptionRestore After measurement.
    # Apply DPI tolerance only between separate measurements below.
    after = restored["nativeRestore"]["After"]
    measured = {key.capitalize(): native[key] for key in ("x", "y", "width", "height")}
    require(same_identity(after.get("ElectronWindow"), measured)
            and type(after.get("Dpi")) is int and after["Dpi"] / 96 == reopened_scale,
            "Native restore observation differs from restored bounds")
    # Compare both observations to the original resize, in DIP at each window's own DPI.
    for key in ("x", "y", "width", "height"):
        expected = changed[key] / scale
        require(abs(saved[key] - expected) <= 2 and abs(native[key] / reopened_scale - expected) <= 2,
                f"Installed window restore differs: {key}")
    width = memory.get("expectedSidebarWidth")
    require(_number(width) and width > 0 and _number(restored.get("sidebarWidth"))
            and abs(restored["sidebarWidth"] - width) <= 1, "Restored sidebar width differs")


def _validate_analysis_close(analysis):
    # Only the separate analysis shell may use window.close when native input
    # is unavailable. It must still leave the primary shell and body alive.
    close = analysis.get("nativeClose") if isinstance(analysis, dict) else None
    require(isinstance(close, dict), "Missing analysis close")
    if close.get("status") == "unavailable":
        reason = close.get("reason")
        require(same_identity(close.get("schemaVersion"), 1) and close.get("processBound") is True
                and close.get("failedCheck") == "nativeCaptionInteraction"
                and reason in ("INPUT_DESKTOP_UNAVAILABLE", "INPUT_FOREGROUND_UNAVAILABLE",
                               "INPUT_KEYS_ALREADY_PRESSED", "INPUT_INJECTION_FAILED", "INPUT_CURSOR_UNAVAILABLE")
                and close.get("failureCode") == reason and "interaction" not in close
                and close.get("fallback") == "window.close-on-owning-local-shell; not a native button click",
                "Invalid analysis close fallback")
    else:
        require(valid_native_close(close), "Invalid native analysis close")
    require_true(analysis.get("lifetimeCoupling"), ("analysisBodyGone", "analysisCaptionGone",
                                                  "primaryBodyAlive", "primaryCaptionAlive"), "analysis close")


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
        "minimalCssViewportScreenshot", "installedGraphScreenshot", "workspaceGraphLinkOpened",
        "installedReactWorkspaceOpened", "reactEmptyCaseImportEntry", "installedEmbeddedAnalysisCaseLinked",
        "installedMinimumWorkspaceToolsAndSingleTableScroll", *GRAPH_CHECKS,
    ), "installed application")
    require_true(app.get("workspaceEntry"), ("publicRedirectPreservedCase", "embeddedCasesSurface",
                                            "caseSelectionLinked"), "workspaceEntry")
    titlebar = app.get("titlebar")
    require(isinstance(titlebar, dict), "Missing installed application titlebar")
    require_true(titlebar.get("embeddedAnalysis"), ("sameCase", "returnedToGraph"), "embeddedAnalysis")
    _validate_analysis_close(titlebar.get("analysis"))
    _validate_startup(app)
    if private_update:
        require("installedMaximizedWindowRecovery" not in checks and "presentationMemory" not in app
                and "nativeClose" not in titlebar
                and not any(key.startswith("installedPresentation") for key in app["checks"]),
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
        _validate_presentation(memory)
        close = titlebar.get("nativeClose")
        require(valid_native_close(close),
                "Installed native close not bound to installed process")
        before = close["interaction"].get("Before")
        require(isinstance(before, dict) and before.get("Maximized") is True and before.get("Minimized") is False,
                "Installed native close did not observe a visible maximized window")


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


def _validate_update_close(close, *, production=False):
    flags = UPDATE_CLOSE_CHECKS + (("sameWindowsSession",) if production else ())
    require_true(close, flags, "productionUpdateClose" if production else "updateRelaunchClose")
    # afterTimeout and capture are emitted only on the path that throws after WaitForExit.
    require(not {"afterTimeout", "capture"}.intersection(close), "Update retained a close timeout diagnostic")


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
        # Initial availability, "later" and confirmed restart each observe a new manifest.
        require(requests["manifest"] >= 3, "Missing private update manifest rechecks")
        for kind in ("corrupt", "valid"):
            completed = requests.get(kind + "Completed")
            require(type(completed) is int and 0 < completed <= requests[kind],
                    f"Missing or inconsistent private update completion: {kind}")
        # The fixture cuts the first stream only after 1 MiB. The corrupt and
        # good completions each transfer the entire same-size installer.
        streams = 1 + requests["corruptCompleted"] + requests["validCompleted"]
        require(type(requests.get("transferredBytes")) is int and requests["transferredBytes"] > streams * 1048576,
                "Private update transfer cannot cover truncation and completed downloads")
        require_true(app["checks"], ("installedUpdateAvailableFromTrustedPrivateHttps",), "private update")
        _validate_update_close(app.get("updateRelaunchClose"))


def validate_production_download(update):
    """installed-production-update-journey.cjs allows one recovery via the old client's UI."""
    cycle = update["updateCycle"]
    attempts = cycle.get("downloadAttempts")
    observations = update.get("productionUpdateObservations")
    require(isinstance(attempts, list) and len(attempts) in (1, 2)
            and isinstance(observations, dict) and same_identity(observations.get("downloadAttempts"), attempts),
            "Production download observations differ")
    for attempt in attempts:
        require(isinstance(attempt, dict) and type(attempt.get("durationMs")) is int
                and 0 <= attempt["durationMs"] < 2**53, "Invalid production download duration")
    retry_checks = ("installedProductionFailedDownloadRetainsOldApplication",
                    "installedProductionUpdateRecheckedAfterError")
    if len(attempts) == 2:
        first = attempts[0]
        require(first.get("phase") == "error" and first.get("errorCode") in (
            "UNKNOWN", "ERR_CONNECTION_RESET", "ERR_CONNECTION_CLOSED", "ERR_CONNECTION_REFUSED",
            "ERR_INTERNET_DISCONNECTED", "ERR_NAME_NOT_RESOLVED", "ERR_CONTENT_LENGTH_MISMATCH",
        ), "Invalid production download retry")
        require_true(update["checks"], retry_checks, "production download retry")
    else:
        require(not any(key in update["checks"] for key in retry_checks), "Unrecorded production download retry")
    final = attempts[-1]
    require(final.get("phase") == "ready" and "errorCode" in final and final["errorCode"] is None
            and type(cycle.get("downloadMs")) is int and cycle["downloadMs"] == final["durationMs"],
            "Production download did not finish ready")
    # A fast download may reach ready before the first progress poll.
    observed, percent = cycle.get("downloadProgressObserved"), cycle.get("maxObservedPercent")
    require(type(observed) is bool and _number(percent) and 0 <= percent <= 100 and (observed or percent == 0),
            "Inconsistent production download progress")


def validate_upgrade_checks(installer, app, version, *, private_update, production_update=False, prior_update=False, recovery=None):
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
        # prior_update: the same journey of the prior client, before publication, from the private fixture.
        if production_update or prior_update:
            _passed(checks, ("productionUpdateOfficialFeedConfigured", "productionUpdateAutoRelaunch",
                             "productionUpdateRelaunchClose"))
            _validate_update_close(installer.get("productionUpdateClose"), production=True)
        elif "productionUpdateClose" in installer or any(key.startswith("productionUpdate") for key in checks):
            raise ValueError("Undeclared production update")
    for section in sections:
        require_true(installer.get(section), required, section)


def validate_upgrade_account(read, baseline, sha256, size, *, standard, private_update, production_update=False,
                             prior_update=False):
    """Read one account's own reports, whether loose or in its public evidence ZIP."""
    version = baseline["targetVersion"]
    current = dual_library(version)

    def report(name):
        return passed_report(read(name), name, current=current)

    if standard:
        wrapper = report("compatibility.json")
        require("mode" not in wrapper, "Fresh wrapper cannot prove upgrade")
        if current:
            _validate_standard_user(wrapper, read("standard-user-environment.json"),
                                    production_update=production_update)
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
                            prior_update=prior_update,
                            recovery=report("native-import-recovery-smoke.json") if current else None)
    if private_update:
        require(app["updateCycle"]["installerSha256"] not in (sha256, baseline["prior"]["sha256"]),
                "Private update reuses an earlier EXE")
    return installer, app


def format_backend(candidate, sums):
    """Both paths must come from the same checked candidate, not from the format helper."""
    root = "build/desktop/electron/win-unpacked/resources/backend/"
    files = {item["path"]: item for item in candidate["files"]}
    result = {}
    for name, field in (("build-manifest.json", "backendManifestSha256"),
                        ("funds-trace-backend.exe", "backendExecutableSha256")):
        path = root + name
        record = files.get(path)
        require(record and record["bytes"] > 0 and record["sha256"] == sums.get(path),
                f"Missing or inconsistent packaged backend: {name}")
        result[field] = record["sha256"]
    require(result["backendManifestSha256"] == candidate.get("nativeManifestSha256"),
            "Format backend differs from native build manifest")
    return result


def _validate_format_inputs(report):
    # Transfer has only stdlib, and archive verification must still work after
    # the checkout changes. test_format_generator_receipts replays the real
    # generator against both checkout newlines and both ZIP host systems.
    require(report.get("developmentLockSha256") in (
        "048f252e56d8dea05e0efee5ff5772995a40e962bcd6f81d75359cf5e80fb894",  # requirements-dev.lock LF
        "3f411a3d8a9f7b69ce7be65796ac57057fc11a83f0b116980563ec4e3db703e4",  # CRLF
    ), "Installed formats development lock differs")
    # The installed helper forwards the digest it verified before import.
    # The same generator must account for the complete fixture list.
    source = "46818e3e543fae4350f009f6de38a37a2c0d81b728a14536be3d0b1b2e42d5ea"
    require(report.get("generatorSha256") == source, "Installed formats generator differs")
    files = report.get("fixtureFiles")
    require(isinstance(files, list) and len(files) == 12
            and all(isinstance(item, dict) and isinstance(item.get("name"), str) for item in files),
            "Incomplete installed formats fixtureFiles")
    receipt = {"generatorSha256": source, "versions": report.get("fixtureVersions"),
               "files": sorted(files, key=lambda item: item["name"])}
    digest = hashlib.sha256(json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(digest in {
        "fbe6dbc291a2ee6111db610286f8848d15255c3c1b10b30eb2bfb5af09a30919",  # Windows
        "f68ffd4b0cede611e0c9bd3bc621f33622950df3637f92436d6ceea9a8dd2fc8",  # Unix
    }, f"Installed formats generator, fixtureVersions or fixtureFiles differ: {digest}")


def _validate_formats(report, backend):
    for key in ("backendManifestSha256", "backendExecutableSha256"):
        require(isinstance(backend, dict) and isinstance(backend.get(key), str)
                and re.fullmatch(r"[0-9a-f]{64}", backend[key]) and report.get(key) == backend[key],
                f"Installed formats backend differs: {key}")
    _validate_format_inputs(report)
    # installed-formats-smoke.cjs exports each case, then restores and reimports it.
    # The offsetting source rows survive in the raw packages of both chains. ``reversed``: the six rows the ordinary
    # table pairs by itself, beside those the archive settles by a cancellation reference.
    expected = {
        "four-formats": (3, 3, {"CNY": "125.48", "USD": "4.56"}, 4, 0, 0, 0, 0),
        "chain": (8, 2, {"CNY": "3.00"}, 2, 0, 6, 6, 3),
        "chain-conflict": (8, 2, {"CNY": "3.00"}, 1, 5, 2, 6, 3),
        "suffixless": (1, 1, {"USD": "2.03"}, 1, 0, 0, 0, 0),
    }
    cases = report.get("cases")
    require(isinstance(cases, list) and len(cases) == len(expected), "Incomplete installed formats cases")
    for case in cases:
        label = case.get("label") if isinstance(case, dict) else None
        require(isinstance(label, str) and label in expected, "Duplicate or unknown installed formats case")
        raw, effective, money, replay, unresolved, cancelled, reversed_rows, excluded = expected.pop(label)
        totals = [{"currency": currency, "amount": amount} for currency, amount in money.items()]
        facts = {
            "rawFlows": raw, "effectiveFlows": effective, "rawAmountTotals": totals, "effectiveAmountTotals": totals,
            "restoredFactsAndSources": True, "reimportAddsZero": True, "replayCount": replay,
            "coverage": {"scope": "source_reported_flows", "unresolved_records": unresolved,
                         "non_monetary_records": 0, "cancelled_records": cancelled, "excluded_flows": excluded,
                         **({"reversed_records": reversed_rows} if reversed_rows else {}),
                         "financial_interpretation_complete": unresolved == 0},
        }
        for key, value in facts.items():
            require(same_identity(case.get(key), value), f"Installed formats case differs: {label}.{key}")


def validate_fresh_account(read, baseline, sha256, size, *, backend=None):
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
        app = report("native-installed-app-smoke.json")
        _validate_installed_runtime(fresh, app, report("native-import-recovery-smoke.json"), False)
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
        _validate_formats(formats, backend)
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
        return fresh, app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    package = json.loads(args.package.read_text(encoding="utf-8-sig"))
    print(json.dumps(load_baseline(args.baseline, package["version"]), separators=(",", ":")))


if __name__ == "__main__":
    main()
