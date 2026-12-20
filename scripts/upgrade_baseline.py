"""Validate the explicit, source-controlled Windows installer upgrade pair."""
import argparse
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
UPGRADE_DATA_CHECKS = (
    "upgradedFactsUnchanged", "upgradedCanvasAndTracking", "legacyPackageRoundTrip",
    "upgradedAnalysisPaths", "upgradedAnalysisCycles", "upgradedAtomicCanvas",
    "upgradedEofReopened", "upgradedSourceFilesUnchanged",
)
UPDATE_CLOSE_CHECKS = (
    "windowPresent", "workspaceTitle", "windowEnabled", "windowVisible", "responding",
    "requestSent", "exited", "processExitedZero", "backendReleased",
)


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
            raise ValueError("Duplicate upgrade baseline field")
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


def valid_startup_close_diagnostic(helper):
    """Optional copy of --startup-close. Late errors can coexist with earlier successful checks."""
    if not isinstance(helper, dict) or helper.get("status") != "passed" or helper.get("failedCheck") is not None:
        return False
    flags = helper.get("checks")
    markers = helper.get("mainProcessErrorMarkers")
    close = helper.get("startupClose")
    return (type(helper.get("schemaVersion")) is int and helper["schemaVersion"] == 1
            and isinstance(flags, dict) and flags.keys() >= set(STARTUP_CLOSE_CHECKS)
            and all(value is True for value in flags.values())
            and helper.get("instrumentationFailed", False) is False and helper.get("rendererFaults", []) == []
            and not {"startupNativeFailure", "failure", "failureDetail", "startupFailure"}.intersection(helper)
            and isinstance(markers, dict) and markers.keys() >= {
                "objectDestroyed", "javascriptErrorInMainProcess", "uncaughtException"}
            and all(value is False for value in markers.values())
            and isinstance(close, dict) and all(close.get(key) is True for key in (
                "businessRendererPausedBeforeScript", "backendOriginObserved", "keptPausedForNativeClose"))
            and valid_native_close(close.get("nativeCaption")))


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


def validate_upgrade_checks(installer, app, version, *, private_update, production_update=False):
    """Verify one already identity-bound account. Only the declared journey may supply update evidence."""
    current = dual_library(version)
    checks = installer.get("checks")
    _passed(checks, (
        "upgradeBaseline", "presentationPreferencesSeeded", "obsoleteInstalledFileRemoved",
        "installedExecutableIcons", "installedShortcutIcons", "upgradedPresentationPreferences",
        "sameVersionReinstalled", "reinstalledResourceIntegrity", "reinstalledDataFilesUnchanged",
        "reinstalledExistingCaseData", "reinstalledPresentationPreferences", "presentationPreferencesRetained",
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
            "installedApplicationStarted", "installedApplicationNormalClose",
            "priorLibraryRetained", "syntheticDataRetained", "cleanup",
        ))
        validate_startup_close(installer)
        _validate_prior_preferences(installer)
        required += ("upgradedRereadSettled", "upgradedDefaultLibraryVerified")
        require_true(app.get("checks"), (
            "installedExecutableStarted", "authenticatedWorkspaceLoaded", "activationFree",
            "noPageExceptions", "normalClose", "backendReleasedAfterClose",
        ), "installed application")
        if not private_update:
            if ("installedInAppUpdate" in checks or "inAppUpdateDataChecks" in installer
                    or "updateCycle" in app or "updateRelaunchClose" in app):
                raise ValueError("Undeclared private update")
            _passed(checks, ("installedMaximizedWindowRecovery",))
            memory = app.get("presentationMemory")
            if not isinstance(memory, dict) or memory.get("windowStateRendererReadable") is not False:
                raise ValueError("Installed window state was not private to Main")
            require_true(app["checks"], (
                "installedPresentationUserResize", "installedPresentationMaximizedBeforeClose",
                "installedPresentationMaximizedAfterRelaunch", "installedPresentationRestoredAfterRelaunch",
            ), "installed presentation")
        if production_update:
            _passed(checks, ("productionUpdateOfficialFeedConfigured", "productionUpdateAutoRelaunch",
                             "productionUpdateRelaunchClose"))
            require_true(installer.get("productionUpdateClose"), (*UPDATE_CLOSE_CHECKS, "sameWindowsSession"),
                         "productionUpdateClose")
        elif "productionUpdateClose" in installer or any(key.startswith("productionUpdate") for key in checks):
            raise ValueError("Undeclared production update")
    for section in sections:
        require_true(installer.get(section), required, section)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    package = json.loads(args.package.read_text(encoding="utf-8-sig"))
    print(json.dumps(load_baseline(args.baseline, package["version"]), separators=(",", ":")))


if __name__ == "__main__":
    main()
