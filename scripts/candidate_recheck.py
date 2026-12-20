"""Read-only acquisition and exact-byte checks for a second run of one Windows EXE.

This module never imports the transfer entry point or writes to GitHub.  The
download command is the only operation needing a token; later commands are local.
"""
from pathlib import Path, PurePosixPath
import argparse
import base64
import hashlib
import json
import re
import stat
import subprocess
import zipfile

if __package__:
    from .release_evidence import LLAMA_RECEIPT, LLAMA_ROOT, llama_declaration, verify_llama_receipt
    from .upgrade_baseline import (dual_library, load_baseline, require_true, same_identity, validate_installer_identity,
                                   valid_native_close, valid_startup_close_diagnostic, validate_startup_close,
                                   validate_upgrade_checks)
else:
    from release_evidence import LLAMA_RECEIPT, LLAMA_ROOT, llama_declaration, verify_llama_receipt
    from upgrade_baseline import (dual_library, load_baseline, require_true, same_identity, validate_installer_identity,
                                  valid_native_close, valid_startup_close_diagnostic, validate_startup_close,
                                  validate_upgrade_checks)

REPOSITORY = "Eysn0130/FundsTrace"
WORKFLOW = ".github/workflows/windows-candidate.yml"
PREFIX = "build/desktop/"
PAYLOAD = PREFIX + "electron/win-unpacked/"
SOURCE_KIND = "same candidate Actions artifact"
FRESH_STARTUP_CHECKS = frozenset({
    "freshStateInitiallyAbsent", "installedExecutableStarted", "authenticatedWorkspaceLoaded", "defaultCaseEmpty",
    "activationFree", "noPageExceptions", "normalClose", "backendReleasedAfterClose", "clientCreatedDefaultData",
})
FORMAT_CHECKS = frozenset({
    "fourFormatsExact", "deterministicControls", "sourceReportsAndTraces", "publicRawPackageFacts",
    "cancellationChainExact", "lateConflictExact", "suffixlessPackageExact", "cleanProcessRestore",
    "reimportAddsZero", "desktopAuthentication", "activationFree", "ownedRuntime", "eofShutdown", "cleanup",
})


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    def unique(items):
        value = {}
        for key, item in items:
            require(key not in value, "Duplicate JSON key")
            value[key] = item
        return value
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8", newline="\n") as output:
        json.dump(value, output, indent=2, ensure_ascii=False)
        output.write("\n")


def safe_name(value):
    require(isinstance(value, str) and value and "\\" not in value and ":" not in value,
            "Invalid artifact path")
    path = PurePosixPath(value)
    require(not path.is_absolute() and str(path) == value and
            all(part not in {".", ".."} for part in path.parts), "Unsafe artifact path")
    return value


def validate_source(run, artifacts, run_id, commit):
    """Bind exactly one original artifact ID to this repository and commit."""
    require(re.fullmatch(r"[1-9][0-9]*", str(run_id)) and
            re.fullmatch(r"[0-9a-f]{40}", commit), "Invalid source identity")
    require(run.get("id") == int(run_id) and run.get("event") == "workflow_dispatch" and
            run.get("status") == "completed" and run.get("conclusion") == "success" and
            run.get("path") == WORKFLOW and run.get("head_sha") == commit,
            "Source run must be a successful exact workflow dispatch at the checked-out commit")
    require(run.get("repository", {}).get("full_name") == REPOSITORY and
            run.get("head_repository", {}).get("full_name") == REPOSITORY,
            "Source repository differs")
    require(isinstance(artifacts, list) and all(isinstance(item, dict) for item in artifacts),
            "Invalid artifact listing")
    ids = [item.get("id") for item in artifacts]
    require(all(type(item) is int and item > 0 for item in ids) and len(ids) == len(set(ids)),
            "Duplicate or invalid artifact IDs")
    name = f"fundstrace-windows-x64-candidate-{run_id}"
    matches = [item for item in artifacts if item.get("name") == name]
    require(len(matches) == 1, "Expected exactly one original candidate artifact")
    artifact = matches[0]
    origin = artifact.get("workflow_run", {})
    require(artifact.get("expired") is False and type(artifact.get("size_in_bytes")) is int and
            artifact["size_in_bytes"] > 0 and origin.get("id") == int(run_id) and
            origin.get("head_sha") == commit, "Artifact expired or has a different source")
    return {"sourceRun": str(run_id), "sourceCommit": commit,
            "artifactId": artifact["id"], "artifactName": name,
            "artifactDigest": artifact.get("digest")}


def extract_artifact(archive, destination):
    """Only plain unique files under an exclusive directory; no extractall."""
    destination = Path(destination)
    destination.mkdir()
    with zipfile.ZipFile(archive) as zipped:
        names = set()
        folded = set()
        for item in zipped.infolist():
            require(item.orig_filename == item.filename, "Artifact member name was normalized")
            name = item.filename.rstrip("/") if item.is_dir() else item.filename
            safe_name(name)
            require(name not in names and name.casefold() not in folded,
                    "Duplicate or case-colliding artifact member")
            names.add(name)
            folded.add(name.casefold())
            mode = item.external_attr >> 16
            require(not stat.S_ISLNK(mode), "Artifact links are forbidden")
            target = destination.joinpath(*PurePosixPath(name).parts)
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(item) as source, target.open("xb") as output:
                    while block := source.read(1024 * 1024):
                        output.write(block)


def records(candidate):
    values = candidate.get("files")
    require(isinstance(values, list) and values, "Candidate file records missing")
    result = {}
    folded = set()
    for value in values:
        require(isinstance(value, dict), "Invalid candidate file record")
        name = safe_name(value.get("path"))
        require(name not in result and name.casefold() not in folded and
                type(value.get("bytes")) is int and value["bytes"] >= 0 and
                isinstance(value.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", value["sha256"]),
                "Duplicate or malformed candidate file record")
        result[name] = value
        folded.add(name.casefold())
    return result


def verify_file(path, expected):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and
            path.stat().st_size == expected["bytes"] and digest(path) == expected["sha256"],
            f"File bytes or SHA differ: {expected['path']}")


def verify_artifact(root, version, target_sha256, target_bytes, baseline):
    root = Path(root)
    manifests = list(root.rglob("windows-candidate.json"))
    require(len(manifests) == 1, "Expected one original candidate manifest")
    base = manifests[0].parent
    require(all(file.is_relative_to(base) for file in root.rglob("*") if file.is_file()),
            "Artifact has files outside its evidence root")
    candidate = read_json(manifests[0])
    require(type(candidate.get("schemaVersion")) is int and candidate["schemaVersion"] == 1 and
            candidate.get("candidate") == "unsigned-installer" and
            candidate.get("platform") == "win32" and candidate.get("arch") == "x64",
            "Candidate platform or kind differs")
    checks = candidate.get("checks", {})
    require(checks and all(value == "passed" for value in checks.values()) and
            checks.get("installerLifecycle") == "passed", "Original candidate checks are incomplete")
    require(all(str(candidate.get("executableVersion", {}).get(key, "")).split(".")[:3] == version.split(".")
                for key in ("fileVersion", "productVersion")), "Candidate version differs")
    require(baseline.get("targetVersion") == version and
            same_identity(candidate.get("upgradeBaseline"), baseline) and
            candidate.get("installerUpgradeFrom") == baseline["prior"]["version"],
            "Candidate upgrade baseline differs")
    expected = records(candidate)
    installer_name = f"FundsTrace-{version}-windows-x64-unsigned.exe"
    installer_path = PREFIX + "electron/" + installer_name
    require(set(expected) == {installer_path} | {name for name in expected if name.startswith(PAYLOAD)} and
            PAYLOAD + "FundsTrace.exe" in expected and
            PAYLOAD + "resources/backend/build-manifest.json" in expected,
            "Candidate payload or installer set differs")
    installer_record = expected[installer_path]
    require(installer_record["sha256"] == target_sha256 and installer_record["bytes"] == target_bytes,
            "Original installer differs from the frozen inputs")
    sums = {}
    for line in (base / "windows-candidate.sha256").read_text(encoding="utf-8-sig").splitlines():
        parts = line.split("  ", 1)
        require(len(parts) == 2 and re.fullmatch(r"[0-9a-f]{64}", parts[0]), "Malformed original checksum")
        name = safe_name(parts[1])
        require(name.startswith(PREFIX) and name not in sums, "Duplicate or outside checksum path")
        sums[name] = parts[0]
    actual = {}
    for file in base.rglob("*"):
        require(not file.is_symlink(), "Artifact links forbidden")
        if file.is_file() and file != base / "windows-candidate.sha256":
            name = PREFIX + file.relative_to(base).as_posix()
            require(name in sums and digest(file) == sums[name], "Original artifact checksum mismatch")
            actual[name] = file
    # Installer artifacts deliberately omit win-unpacked; all other checksum
    # records must be physically present before NSIS preparation starts.
    require(set(sums) - set(actual) == {name for name in sums if name.startswith(PAYLOAD)},
            "Original artifact evidence is incomplete")
    require(all(sums.get(name) == item["sha256"] for name, item in expected.items()),
            "Candidate files and original checksums differ")
    require({name for name in sums if name.startswith(PAYLOAD)} == {name for name in expected if name.startswith(PAYLOAD)},
            "Payload checksum set differs")
    receipt = actual.get(PREFIX + LLAMA_RECEIPT)
    if llama_declaration(candidate, "v" + version):
        require(receipt is not None, "Original llama receipt missing")
        verify_llama_receipt(candidate, receipt.read_bytes(), sums)
    else:
        require(receipt is None and not any(name.lower().startswith(LLAMA_ROOT) for name in expected),
                "Undeclared llama runtime evidence")
    installer = base / "electron" / installer_name
    verify_file(installer, installer_record)
    with installer.open("rb") as stream:
        require(stream.read(2) == b"MZ", "Original installer is not a PE file")
    native = base / "backend/funds-trace-backend/build-manifest.json"
    packaged = expected[PAYLOAD + "resources/backend/build-manifest.json"]
    native_sha256 = digest(native)
    require(native_sha256 == candidate.get("nativeManifestSha256") == packaged["sha256"]
            and native.stat().st_size == packaged["bytes"], "Original native manifest differs")
    native_value = read_json(native)
    require(native_value.get("platform") == "win32" and native_value.get("arch") == "x64" and
            native_value.get("protocol") == 1, "Original backend identity differs")
    require(checks.get("freshInstallerLifecycle") == "passed" and
            digest(base / "fresh-standard-user/compatibility.json") == candidate.get("freshUserCompatibilitySha256"),
            "Original fresh-user declaration or digest missing")
    fresh = read_json(base / "fresh-standard-user/compatibility.json")
    require(fresh.get("status") == "passed" and fresh.get("mode") == "fresh" and
            fresh.get("targetVersion") == version and fresh.get("currentInstallerSha256") == target_sha256 and
            fresh.get("currentInstallerBytes") == target_bytes, "Original fresh-user identity differs")
    if dual_library(version):
        for key, name in (("installerReportSha256", "native-installer-smoke.json"),
                          ("installedAppReportSha256", "native-installed-app-smoke.json"),
                          ("standardUserCompatibilitySha256", "standard-user/compatibility.json")):
            require(PREFIX + name in actual and candidate.get(key) == sums[PREFIX + name],
                    f"Original candidate report digest differs: {name}")
        verify_upgrade_reports(base, baseline, target_sha256, target_bytes,
                               private_update=candidate.get("inAppUpdateFixture"))
        verify_fresh_reports(base, baseline, target_sha256, target_bytes)
    return {"evidenceRoot": str(base), "installerPath": str(installer),
            "originalManifestSha256": digest(manifests[0]),
            "originalChecksumsSha256": digest(base / "windows-candidate.sha256"),
            "nativeManifestSha256": native_sha256, "targetVersion": version,
            "targetSha256": target_sha256, "targetBytes": target_bytes,
            "upgradeBaseline": baseline}


def verify_payload(source, payload_root):
    base = Path(source["evidenceRoot"])
    require(digest(base / "windows-candidate.json") == source["originalManifestSha256"] and
            digest(base / "windows-candidate.sha256") == source["originalChecksumsSha256"],
            "Original manifests changed after download")
    candidate = read_json(base / "windows-candidate.json")
    expected = {name[len(PAYLOAD):]: value for name, value in records(candidate).items() if name.startswith(PAYLOAD)}
    root = Path(payload_root)
    actual = {}
    for file in root.rglob("*"):
        require(not file.is_symlink(), "Payload links forbidden")
        if file.is_file():
            actual[file.relative_to(root).as_posix()] = file
    require(set(actual) == set(expected), "Unpacked payload exact file set differs")
    for name, file in actual.items():
        verify_file(file, expected[name])
    require(candidate["nativeManifestSha256"] == source["nativeManifestSha256"] ==
            digest(base / "backend/funds-trace-backend/build-manifest.json") ==
            digest(root / "resources/backend/build-manifest.json"), "The three native manifests differ")
    return {"status": "passed", "fileCount": len(actual), "nativeManifestSha256": source["nativeManifestSha256"]}


def validate_receipt(value):
    require(value.get("source") == SOURCE_KIND and value.get("rebuilt") is False and
            "targetReleaseTag" not in value and "productionInAppUpdate" not in value and
            value.get("sourceCommit") == value.get("testCommit"), "Recheck receipt source semantics differ")
    require(re.fullmatch(r"[0-9a-f]{40}", value.get("testCommit", "")) and
            re.fullmatch(r"[1-9][0-9]*", value.get("sourceRun", "")) and
            re.fullmatch(r"[1-9][0-9]*", value.get("testRun", "")) and
            value["sourceRun"] != value["testRun"] and type(value.get("artifactId")) is int and
            value["artifactId"] > 0 and value.get("artifactName") ==
            f"fundstrace-windows-x64-candidate-{value['sourceRun']}", "Recheck receipt identity differs")
    require(value.get("status") == "passed" and value.get("reports") and
            all(re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) and type(item["bytes"]) is int
                for item in value["reports"].values()), "Recheck subreport digests missing")
    require(all(isinstance(value.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", value[key]) for key in
                ("targetSha256", "originalManifestSha256", "originalChecksumsSha256", "nativeManifestSha256")) and
            type(value.get("targetBytes")) is int and value["targetBytes"] > 0 and
            value.get("upgradeBaseline", {}).get("targetVersion") == value.get("targetVersion"),
            "Recheck receipt EXE, manifest or baseline identity missing")
    return value


def verify_preparation(root, receipt):
    """The verified unpack and both lifecycles must belong to this recheck run."""
    require("preparation.json" in receipt["reports"], "Recheck preparation missing")
    prepared = read_json(Path(root) / "preparation.json")
    fields = ("schemaVersion", "status", "source", "rebuilt", "sourceRun", "sourceCommit", "artifactId",
              "artifactName", "testRun", "testCommit", "targetVersion", "targetSha256", "targetBytes",
              "originalManifestSha256", "originalChecksumsSha256", "upgradeBaseline")
    require(isinstance(prepared, dict) and all(same_identity(prepared.get(k), receipt[k]) for k in fields),
            "Recheck preparation differs from source or run")
    candidate = read_json(Path(receipt["evidenceRoot"]) / "windows-candidate.json")
    require(prepared.get("extractedApplicationSha256") == records(candidate)[PAYLOAD + "FundsTrace.exe"]["sha256"],
            "Recheck preparation differs from original application")


def verify_first_preferences(fresh):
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
        value = json.loads(original.decode("utf-8-sig"), parse_constant=reject_constant)
        require(isinstance(value, dict), "First startup preferences must be a JSON object")
    except (ValueError, UnicodeError) as error:
        raise ValueError("First startup preferences original JSON is invalid") from error


def passed_report(folder, name, *, installer=False):
    path = folder / name
    require(path.is_file() and not path.is_symlink(), f"Missing lifecycle report: {name}")
    report = read_json(path)
    require(isinstance(report, dict) and report.get("status") == "passed" and report.get("failedCheck") is None,
            f"Failed lifecycle report: {name}")
    flags = report.get("checks")
    require(isinstance(flags, dict) and flags and
            all((value == "passed" if installer else value is True) for value in flags.values()),
            f"Incomplete lifecycle checks: {name}")
    return report


def verify_optional_close(folder):
    helper = folder / "startup-close.json"
    if helper.exists():
        require(helper.is_file() and not helper.is_symlink() and valid_startup_close_diagnostic(read_json(helper)),
                "Startup-close diagnostic contradicts installer")


def verify_production_update(folder, installer):
    # Only the published-release journey retains both old-client helpers.
    prior = passed_report(folder, "native-prior-presentation-baseline.json")
    update = passed_report(folder, "native-production-update.json")
    require(same_identity(prior.get("presentationBaseline"), installer["priorUiPresentationBaseline"]),
            "Production update prior preferences differ")
    for helper in (prior, update):
        checkpoint = helper.get("priorCheckpointSha256")
        require(isinstance(checkpoint, str) and re.fullmatch(r"[0-9a-f]{64}", checkpoint),
                "Prior checkpoint missing")
    require_true(prior["checks"], (
        "priorCaseSelected", "priorPresentationStartupCompleted", "priorPresentationPreferencesBefore",
        "priorPresentationNativeUserResize", "priorPresentationWindowPersisted", "priorPresentationNativeCaptionClose",
        "priorPresentationCleanExit", "priorPresentationBackendReleased", "priorPresentationBaselineBytes",
        "priorPresentationNoPageExceptions",
    ), "prior presentation")
    require_true(update["checks"], (
        "priorCaseSelected", "installedProductionUpdateConfiguration", "installedProductionUpgradePreferencesBefore",
        "installedProductionUpdateAvailable", "installedProductionUpdateCacheInitiallyEmpty",
        "installedProductionUpdateDownloadedAndReady", "installedProductionDownloadedInstallerIntegrity",
        "installedProductionUpdateLaterRetainsApplication", "installedProductionUpdateConfirmedRestart",
        "productionUpdateOldBackendReleased", "productionUpdateNoPageExceptions",
    ), "production update")
    cycle = update.get("updateCycle")
    require(isinstance(cycle, dict) and cycle.get("currentVersion") == installer["priorVersion"] and
            cycle.get("nextVersion") == installer["currentVersion"] and
            cycle.get("installerSha256") == installer["currentInstallerSha256"] and
            type(cycle.get("installerBytes")) is int and cycle["installerBytes"] == installer["currentInstallerBytes"] and
            cycle.get("productionFeed") is True and cycle.get("privateFixtureOnly") is False and
            cycle.get("productionFeedModified") is False and cycle.get("tlsVerificationDisabled") is False and
            cycle.get("cacheInitiallyEmpty") is True and cycle.get("downloadedInstallerIntegrityVerified") is True and
            isinstance(cycle.get("installerSha512"), str) and re.fullmatch(r"[A-Za-z0-9+/]{86}==", cycle["installerSha512"]),
            "Production update identity differs")
    return cycle["installerSha512"]


def verify_upgrade_reports(root, baseline, sha256, size, *, private_update=False, production_update=False,
                           published_commit=None):
    """Read both accounts for a known journey. Rechecks never replay the original update fixture."""
    root = Path(root)
    version = baseline["targetVersion"]
    require(type(private_update) is bool and type(production_update) is bool and
            not (private_update and production_update), "Invalid update mode")
    if production_update or published_commit is not None:
        require(not private_update, "A private fixture is not a published installer")
        path = root / "published-upgrade-inputs.json"
        require(path.is_file() and not path.is_symlink(), "Missing published upgrade inputs")
        inputs = read_json(path)
        require(isinstance(inputs, dict) and inputs.get("source") == "published GitHub Release installer" and
                inputs.get("rebuilt") is False and
                inputs.get("productionInAppUpdate") is production_update and inputs.get("targetVersion") == version and
                inputs.get("targetReleaseTag") == "v" + version and inputs.get("targetSha256") == sha256 and
                type(inputs.get("targetBytes")) is int and inputs["targetBytes"] == size and
                same_identity(inputs.get("upgradeBaseline"), baseline),
                "Published upgrade inputs differ")
        if published_commit is not None:
            require(re.fullmatch(r"[0-9a-f]{40}", published_commit) and inputs.get("testCommit") == published_commit
                    and type(inputs.get("schemaVersion")) is int and inputs["schemaVersion"] == 1,
                    "Published upgrade test identity differs")
            installer = root / "published-upgrade-inputs" / f"FundsTrace-{version}-windows-x64-unsigned.exe"
            app = root / "electron/win-unpacked/FundsTrace.exe"
            require(installer.is_file() and not installer.is_symlink() and installer.stat().st_size == size and
                    digest(installer) == sha256 and app.is_file() and not app.is_symlink() and
                    digest(app) == inputs.get("extractedApplicationSha256"), "Published installer or application changed")
            if production_update:
                with installer.open("rb") as stream:
                    expected = base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode("ascii")
    else:
        require(not (root / "published-upgrade-inputs.json").exists(), "Unexpected published upgrade inputs")
    standard = root / "standard-user"
    wrapper = passed_report(standard, "compatibility.json")
    require("mode" not in wrapper, "Fresh wrapper cannot prove upgrade")
    require_true(wrapper["checks"], ("standardAccount", "standardUserLifecycle", "cleanup"), "standard-user")
    update_digests = set()
    for folder in (root, standard):
        installer = passed_report(folder, "native-installer-smoke.json", installer=True)
        app = passed_report(folder, "native-installed-app-smoke.json")
        require("mode" not in installer and "fixtureOrigin" not in installer, "Fresh installer cannot prove upgrade")
        validate_installer_identity(installer, baseline, sha256, size)
        validate_upgrade_checks(installer, app, version, private_update=private_update, production_update=production_update)
        verify_optional_close(folder)
        if private_update:
            observed = app["updateCycle"]["installerSha256"]
            require(observed not in (sha256, baseline["prior"]["sha256"]), "Private update reuses an earlier EXE")
            update_digests.add(observed)
        if production_update:
            update_digests.add(verify_production_update(folder, installer))
        else:
            require(not (folder / "native-production-update.json").exists() and
                    not (folder / "native-prior-presentation-baseline.json").exists(), "Unexpected production update report")
    require(len(update_digests) <= 1, "Update installer differs between accounts")
    if published_commit is not None and production_update:
        require(update_digests == {expected}, "Production update digest differs from frozen installer")


def collect_reports(report_root, source):
    """Bind this run's completed lifecycles, including their safe screenshots."""
    report_root = Path(report_root)
    reports = {}
    for folder in (report_root, report_root / "standard-user", report_root / "fresh-standard-user"):
        for file in sorted(folder.iterdir()):
            require(not file.is_symlink(), "Recheck output links forbidden")
            if file.is_dir():
                continue
            require(not file.is_symlink() and file.suffix in {".json", ".png"}, "Unexpected recheck output file")
            if file.suffix == ".json":
                parsed = read_json(file)
                if "status" in parsed:
                    require(parsed["status"] == "passed", "Recheck child report did not pass")
            reports[file.relative_to(report_root).as_posix()] = {"bytes": file.stat().st_size, "sha256": digest(file)}
    required = {"native-installer-smoke.json", "native-installed-app-smoke.json", "native-import-recovery-smoke.json",
                "standard-user/compatibility.json", "standard-user/native-installer-smoke.json",
                "fresh-standard-user/compatibility.json", "fresh-standard-user/native-installer-smoke.json",
                "fresh-standard-user/fresh-startup-smoke.json", "fresh-standard-user/installed-formats-smoke.json"}
    require(required <= set(reports), "Recheck lifecycle reports missing")
    version, baseline = source["targetVersion"], source["upgradeBaseline"]
    require(baseline.get("targetVersion") == version, "Recheck version differs from upgrade pair")
    if dual_library(version):
        verify_upgrade_reports(report_root, baseline, source["targetSha256"], source["targetBytes"])
    else:
        for prefix in ("", "standard-user/"):
            installer = read_json(report_root / (prefix + "native-installer-smoke.json"))
            validate_installer_identity(installer, baseline, source["targetSha256"], source["targetBytes"])
            require(installer.get("checks", {}).get("cleanup") == "passed", "Upgrade lifecycle cleanup missing")
        wrapper = passed_report(report_root / "standard-user", "compatibility.json")
        require(wrapper["checks"].get("cleanup") is True, "User cleanup incomplete")
    verify_fresh_reports(report_root, baseline, source["targetSha256"], source["targetBytes"])
    return reports


def verify_fresh_reports(report_root, baseline, sha256, size):
    version = baseline["targetVersion"]
    folder = report_root / "fresh-standard-user"
    fresh = passed_report(folder, "native-installer-smoke.json", installer=True)
    wrapper = passed_report(folder, "compatibility.json")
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
    verify_first_preferences(fresh)
    startup = passed_report(folder, "fresh-startup-smoke.json")
    formats = passed_report(folder, "installed-formats-smoke.json")
    require(startup.get("mode") == "fresh-startup", "Fresh first startup evidence incomplete")
    require_true(startup["checks"], FRESH_STARTUP_CHECKS, "fresh startup")
    require_true(formats["checks"], FORMAT_CHECKS, "frozen formats")
    if dual_library(version):
        require(fresh.get("currentVersion") == version and same_identity(fresh.get("upgradeBaseline"), baseline),
                "Fresh installed version or baseline differs")
        fixture = fresh.get("presentationPreferenceFixture")
        require(isinstance(fixture, dict) and fixture.get("beforeSha256") == fresh["firstStartupPreferencesSha256"]
                and isinstance(fixture.get("afterSha256"), str) and re.fullmatch(r"[a-f0-9]{64}", fixture["afterSha256"])
                and fixture["afterSha256"] != fixture["beforeSha256"] and fixture.get("otherClientKeysPreserved") is True
                and fixture.get("mergedKeys") == ["fund_case", "fund_edge_labels", "fund_edge_type",
                                                  "fund_show_ids", "fund_show_photos"],
                "Fresh presentation fixture differs from first startup")
        validate_startup_close(fresh)
        verify_optional_close(folder)
        require_true(startup["checks"], ("firstWorkspaceEntered", "defaultCaseSelected"), "fresh startup")
        require(valid_native_close(startup.get("nativeClose")),
                "Fresh native close not bound to installed process")


def gh_json(endpoint):
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{REPOSITORY}/{endpoint}"]))


def download_artifact(run, run_id, commit, source_root):
    """Acquire one immutable candidate, checking its identity before extraction."""
    artifacts = []
    page = 1
    while True:
        listing = gh_json(f"actions/runs/{run_id}/artifacts?per_page=100&page={page}")
        batch = listing["artifacts"]
        artifacts.extend(batch)
        if len(batch) < 100:
            require(len(artifacts) == listing["total_count"], "Incomplete artifact listing")
            break
        page += 1
    origin = validate_source(run, artifacts, run_id, commit)
    source_root.mkdir(parents=True)
    archive = source_root / "original-artifact.zip"
    with archive.open("xb") as output:
        subprocess.run(["gh", "api", f"repos/{REPOSITORY}/actions/artifacts/{origin['artifactId']}/zip"],
                       stdout=output, check=True)
    artifact_digest = origin["artifactDigest"]
    require(isinstance(artifact_digest, str) and artifact_digest == "sha256:" + digest(archive),
            "Downloaded artifact digest differs from the selected artifact ID")
    extract_artifact(archive, source_root / "artifact")
    return origin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    download = commands.add_parser("download")
    for key in ("run-id", "commit", "source-root", "project-root", "sha256"):
        download.add_argument("--" + key, required=True)
    download.add_argument("--bytes", type=int, required=True)
    payload = commands.add_parser("verify-payload")
    payload.add_argument("--source", required=True)
    payload.add_argument("--payload-root", required=True)
    published = commands.add_parser("verify-published")
    for key in ("project-root", "report-root", "commit", "sha256"):
        published.add_argument("--" + key, required=True)
    published.add_argument("--bytes", type=int, required=True)
    published.add_argument("--mode", choices=("overwrite", "in-app"), required=True)
    receipt = commands.add_parser("receipt")
    for key in ("source", "report-root", "commit", "test-run", "output"):
        receipt.add_argument("--" + key, required=True)
    args = parser.parse_args()
    if args.command in ("download", "verify-published"):
        require(re.fullmatch(r"[0-9a-f]{64}", args.sha256) and 0 < args.bytes <= 2**53 - 1,
                "Frozen installer digest and byte count required")
        project = Path(args.project_root)
        version = read_json(project / "desktop/package.json")["version"]
        baseline = load_baseline(project / "desktop/upgrade-baseline.json", version)
        if args.command == "verify-published":
            verify_upgrade_reports(args.report_root, baseline, args.sha256, args.bytes,
                                   production_update=args.mode == "in-app", published_commit=args.commit)
            return
        source_root = Path(args.source_root)
        require(not source_root.exists(), "SourceRoot must be new and exclusive")
        run = gh_json(f"actions/runs/{args.run_id}")
        origin = download_artifact(run, args.run_id, args.commit, source_root)
        origin.update(verify_artifact(source_root / "artifact", version, args.sha256, args.bytes, baseline))
        origin.update(source=SOURCE_KIND, rebuilt=False)
        write_json(source_root / "source.json", origin)
    elif args.command == "verify-payload":
        value = verify_payload(read_json(args.source), args.payload_root)
        print(json.dumps(value))
    else:
        value = read_json(args.source)
        current = verify_artifact(value["evidenceRoot"], value["targetVersion"], value["targetSha256"],
                                  value["targetBytes"], value["upgradeBaseline"])
        require(all(current[key] == value[key] for key in current), "Original evidence changed during recheck")
        value.update(schemaVersion=1, status="passed", testRun=args.test_run, testCommit=args.commit,
                     reports=collect_reports(args.report_root, value))
        validate_receipt(value)
        if dual_library(value["targetVersion"]):
            verify_preparation(args.report_root, value)
        write_json(args.output, value)


if __name__ == "__main__":
    main()
