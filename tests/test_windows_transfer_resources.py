"""Offline Windows transfer from a reviewed source and a synthetic original artifact."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import shutil
import zipfile

import pytest

from scripts import build_desktop_backend as builder
from scripts import transfer_windows_candidate as transfer
from test_candidate_recheck import (
    CLOSE_FLAGS, FRESH_FAULTS, ONLINE, PNG, UPGRADE_FAULTS, change_report, current_lifecycle, make_artifact, rebind_original,
    replace_normal_with_small,
)
from test_fresh_release_evidence import fresh_candidate
from test_release_evidence import (
    CANDIDATE_REPORTS, EVIDENCE_FILES, LLAMA_PIN, bind_llama, candidate as release_candidate,
    sha, standard_contents, write_json,
)
from test_release_transfer import MemoryGitHub, startup_close_diagnostic
from test_windows_transfer import SHELL_HOST_FILES, fixture as host_fixture


ROOT = Path(__file__).resolve().parents[1]
PREFIX = transfer.candidate_recheck.PAYLOAD + "resources/backend/_internal/"
SKILL = "resources/review-skills/trace-counterparty/SKILL.md"
PROCEDURES = "app/services/decisions/procedures.py"
VENDOR = {"static/knowledge/marked.umd.js", "static/knowledge/MARKED-LICENSE"}
# frontend/knowledge/build.mjs outputs and a production Vite dual-entry build.
GENERATED = {"static/knowledge/" + name for name in (
    "rail.js", "desk.js", "desk.css", "reader.js", "reader.css", "inter.woff2",
    "link-mask.mjs", "THIRD_PARTY_NOTICES.txt",
)}
FRONTEND = {"frontend/dist/" + name for name in (
    "index.html", "assets/import-entry.js", "assets/main-DHm_BBqu.css", "assets/main-DRq2bLOB.js",
    "assets/ImportDialog-DKk9_yD9.css", "assets/ImportDialog-BcXbd9pt.js",
)}


@pytest.fixture(scope="module")
def collected(tmp_path_factory):
    # Exercise the actual collector in isolation, with no activation material.
    root = tmp_path_factory.mktemp("transfer-resources")
    skills = {path.relative_to(ROOT).as_posix() for path in (ROOT / "resources/review-skills").glob("*/SKILL.md")}
    for name in (*builder.SOURCE_DOCUMENT_NAMES, *("static/" + name for name in builder.STATIC_NAMES),
                 *skills, *FRONTEND):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes((ROOT / name).read_bytes() if name in VENDOR | skills else name.encode())
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(builder, "ROOT", root)
        files = {name.replace("\\", "/"): path.read_bytes() for path, name in builder.resource_files()}
    assert {name for name in files if name.startswith("static/knowledge/")} == GENERATED | VENDOR
    sources = {name: content for name, content in files.items() if name not in GENERATED | FRONTEND}
    for name in ("scripts/build_desktop_backend.py", PROCEDURES):
        sources[name] = (ROOT / name).read_bytes()
    resources = {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}
    payload = {PREFIX + name: {"path": PREFIX + name, "bytes": len(files[name]), "sha256": sha}
               for name, sha in resources.items()}
    return sources, resources, payload


@pytest.fixture
def candidate(collected):
    return deepcopy(collected)


def test_current_transfer_counts_only_files_read_from_reviewed_sources(candidate):
    sources, resources, payload = candidate
    checked = []

    def source_file(name):
        checked.append(name)
        return sources[name]

    count = transfer.verify_backend_resources(resources, source_file, packaged=payload)
    assert set(checked) == set(sources)
    assert count == len(resources) - len(GENERATED | FRONTEND)


@pytest.mark.parametrize("fault", [None, "missing", "stale", "invalid-digest", "duplicate", "unsafe-name"])
def test_reviewed_registry_controls_every_skill_in_the_selected_revision(candidate, fault):
    sources, resources, payload = candidate
    key = "../outside" if fault == "unsafe-name" else "synthetic-review"
    name = f"resources/review-skills/{key}/SKILL.md"
    sources[name] = b"synthetic approved review\n"
    sha = hashlib.sha256(sources[name]).hexdigest()
    registry = {path.split("/")[2]: digest for path, digest in resources.items()
                if path.startswith("resources/review-skills/")}
    registry[key] = {"stale": "a" * 64, "invalid-digest": "invalid"}.get(fault, sha)
    declaration = repr(registry)
    if fault == "duplicate":
        declaration = declaration[:-1] + f", {key!r}: {sha!r}}}"
    sources[PROCEDURES] = f"REGISTRY = {declaration}\n".encode()
    if fault != "missing":
        resources[name] = sha
        payload[PREFIX + name] = {"sha256": sha, "bytes": len(sources[name])}
    if fault is None:
        assert transfer.verify_backend_resources(resources, sources.__getitem__, packaged=payload)
    else:
        with pytest.raises(AssertionError, match="resource"):
            transfer.verify_backend_resources(resources, sources.__getitem__, packaged=payload)


# Include the shipped transfer files in all four absence and substitution cases.
TRANSFER = {"static/" + name for name in builder.STATIC_NAMES if
            name.startswith(("transfer-", "file-transfer.", "optical-volumes.", "fast-", "rank.", "rank-", "ft", "zstd-", "transform."))}


@pytest.mark.parametrize("name", sorted(GENERATED | VENDOR | {SKILL} | TRANSFER))
@pytest.mark.parametrize("fault", ["missing-in-both", "payload-missing", "payload-changed", "manifest-missing"])
def test_transfer_binds_each_declared_resource_to_its_packaged_path(candidate, name, fault):
    sources, resources, payload = candidate
    if fault in {"missing-in-both", "manifest-missing"}:
        del resources[name]
    if fault in {"missing-in-both", "payload-missing"}:
        del payload[PREFIX + name]
    elif fault == "payload-changed":
        payload[PREFIX + name]["sha256"] = "b" * 64
    with pytest.raises(AssertionError):
        transfer.verify_backend_resources(resources, sources.__getitem__, packaged=payload)


@pytest.mark.parametrize("name", [
    "static/knowledge/backup.js", "static/knowledge/Desk.js", "static/knowledge/other/desk.js",
    "resources/review-skills/extra/SKILL.md", "resources/review-skills/trace-counterparty/other.md",
])
@pytest.mark.parametrize("both", [False, True])
def test_transfer_rejects_unapproved_additions_even_if_the_source_exists(candidate, name, both):
    sources, resources, payload = candidate
    sources[name] = b"extra"
    sha = hashlib.sha256(sources[name]).hexdigest()
    payload[PREFIX + name] = {"sha256": sha, "bytes": len(sources[name])}
    if both:
        resources[name] = sha
    with pytest.raises(AssertionError):
        transfer.verify_backend_resources(resources, sources.__getitem__, packaged=payload)


@pytest.mark.parametrize("name", sorted(VENDOR | {SKILL}))
def test_package_and_manifest_agreement_cannot_replace_a_source_check(candidate, name):
    sources, resources, payload = candidate
    resources[name] = payload[PREFIX + name]["sha256"] = "c" * 64
    with pytest.raises(AssertionError):
        transfer.verify_backend_resources(resources, sources.__getitem__, packaged=payload)


@pytest.mark.parametrize("fault", ["modified-skill", "crlf-skill", "crlf-marked", "skill-size",
                                   "entire-desk-missing", "empty-output"])
def test_transfer_cannot_downgrade_the_approved_declarations(candidate, fault):
    sources, resources, payload = candidate
    if fault == "entire-desk-missing":
        for name in GENERATED | VENDOR:
            del resources[name], payload[PREFIX + name]
    elif fault == "empty-output":
        payload[PREFIX + "static/knowledge/desk.js"]["bytes"] = 0
    elif fault == "skill-size":
        payload[PREFIX + SKILL]["bytes"] += 1
    elif fault == "crlf-marked":
        name = "static/knowledge/marked.umd.js"
        content = sources[name].replace(b"\n", b"\r\n")
        resources[name] = payload[PREFIX + name]["sha256"] = hashlib.sha256(content).hexdigest()
        payload[PREFIX + name]["bytes"] = len(content)
    else:
        content = sources[SKILL]
        content = content.replace(b"\n", b"\r\n") if fault == "crlf-skill" else content + b"change"
        sources[SKILL] = content
        resources[SKILL] = payload[PREFIX + SKILL]["sha256"] = hashlib.sha256(content).hexdigest()
        payload[PREFIX + SKILL]["bytes"] = len(content)
    with pytest.raises(AssertionError):
        transfer.verify_backend_resources(resources, sources.__getitem__, packaged=payload)


def stage_lifecycle_reports(artifact, original, sources, release_candidate, fault):
    """Populate both synthetic accounts in the layout uploaded by the Windows workflow."""
    base = artifact["base"]
    identity = {"bytes": artifact["bytes"], "sha256": artifact["sha"]}
    private = fault != "without-update"
    reports, _, fresh = fresh_candidate((release_candidate[0], identity), version="0.2.1",
                                        baseline=artifact["baseline"], update=private, run="123")
    formats = json.loads(fresh["installed-formats-smoke.json"])
    formats["backendManifestSha256"] = original["nativeManifestSha256"]
    fresh["installed-formats-smoke.json"] = json.dumps(formats).encode()
    standard = standard_contents(reports)
    for file in reports.glob("native-*"):
        (base / file.name).write_bytes(file.read_bytes())
    for account, files in (("standard-user", standard), ("fresh-standard-user", fresh)):
        folder = base / account
        folder.mkdir(exist_ok=True)
        for name, content in files.items():
            (folder / name).write_bytes(content)
        if fault != "historical":
            helper = startup_close_diagnostic()
            helper["lifecycle"] = json.loads(files["native-installer-smoke.json"])["lifecycle"]
            if fault == "failed-" + account:
                helper["checks"]["installedStartupCloseCleanExit"] = False
            write_json(folder / "startup-close.json", helper)

    files, host, package = host_fixture(True, version="0.2.1", brand=True)
    files["assets/icon.ico"] = (ROOT / "desktop/assets/icon.ico").read_bytes()
    files.update({name: name.encode() for name in SHELL_HOST_FILES})
    files["LICENSE"] = sources["LICENSE"]
    sources.update({"desktop/" + name: value for name, value in files.items() if name != "LICENSE"})
    sources["desktop/package.json"] = json.dumps({**package, "version": "0.2.1"}).encode()
    sources["desktop/llama-runtime.json"] = LLAMA_PIN
    host["hostFiles"] = {name: sha(content) for name, content in files.items()}
    write_json(base / "packaged-host-resources.json", host)

    for folder in (base, base / "standard-user", base / "fresh-standard-user"):
        file = folder / "native-installer-smoke.json"
        installer = transfer.data(file)
        if fault == "bad-gate-" + folder.name:
            installer["startupCloseChecks"]["installedStartupCloseCleanExit"] = False
            write_json(file, installer)
    if fault == "normal-is-small":
        replace_normal_with_small(base / "standard-user")
    if isinstance(fault, tuple):
        folder, name, *fields, wrong = fault
        path = base / folder / name
        if name.endswith(".png"):
            if wrong is None:
                path.unlink()
            else:
                path.write_bytes(wrong)
        else:
            report = transfer.data(path)
            change_report(report, ".".join(fields), wrong)
            write_json(path, report)
    original["checks"]["nativeIconResources"] = "passed"
    original.update(inAppUpdateFixture=private, iconResourcesReportSha256=transfer.digest(base / "native-icon-resources.json"),
                    standardUserCompatibilitySha256=transfer.digest(base / "standard-user/compatibility.json"),
                    freshUserCompatibilitySha256=transfer.digest(base / "fresh-standard-user/compatibility.json"))
    for key, name in CANDIDATE_REPORTS.items():
        original[key] = transfer.digest(base / EVIDENCE_FILES[name])
    return {"standard-user-compatibility.zip": ("standard-user", set(standard)),
            "fresh-user-compatibility.zip": ("fresh-standard-user", set(fresh))}


@pytest.mark.parametrize("account", ["", "standard-user", "fresh-standard-user"])
def test_recheck_rejects_contradictory_optional_startup_diagnostics(current_lifecycle, account):
    root, source = current_lifecycle
    helper = startup_close_diagnostic()
    helper["lifecycle"] = transfer.data(root / account / "native-installer-smoke.json")["lifecycle"]
    path = root / account / "startup-close.json"
    write_json(path, helper)
    assert transfer.candidate_recheck.collect_reports(root, source)
    write_json(path, {**helper, "lifecycle": {**helper["lifecycle"], "testAttempt": "1"}})
    with pytest.raises(ValueError, match="Lifecycle identity differs"):
        transfer.candidate_recheck.collect_reports(root, source)
    helper["startupClose"]["nativeCaption"]["processBound"] = 1
    write_json(path, helper)
    with pytest.raises(ValueError, match="Startup-close"):
        transfer.candidate_recheck.collect_reports(root, source)


def test_legacy_transfer_keeps_the_original_data_contract_without_dual_library_proofs():
    installer = {"checks": dict.fromkeys((
        "upgradeBaseline", "presentationPreferencesSeeded", "obsoleteInstalledFileRemoved",
        "installedExecutableIcons", "installedShortcutIcons", "upgradedPresentationPreferences",
        "sameVersionReinstalled", "reinstalledResourceIntegrity", "reinstalledDataFilesUnchanged",
        "reinstalledExistingCaseData", "reinstalledPresentationPreferences", "presentationPreferencesRetained",
    ), "passed")}
    installer["priorDataChecks"] = dict.fromkeys(("priorBackendSeeded", "priorExactMoneyAndCurrency",
        "priorCanvasAndTracking", "priorPackageExported", "priorEofReopened"), True)
    for key in ("upgradedDataChecks", "reinstalledDataChecks"):
        installer[key] = dict.fromkeys(("upgradedFactsUnchanged", "upgradedCanvasAndTracking",
            "legacyPackageRoundTrip", "upgradedAnalysisPaths", "upgradedAnalysisCycles",
            "upgradedAtomicCanvas", "upgradedEofReopened", "upgradedSourceFilesUnchanged"), True)
    transfer.validate_upgrade_checks(installer, {}, "0.1.17", private_update=False)
    installer["reinstalledDataChecks"]["legacyPackageRoundTrip"] = 1
    with pytest.raises(ValueError, match="legacyPackageRoundTrip"):
        transfer.validate_upgrade_checks(installer, {}, "0.1.17", private_update=False)


@pytest.mark.parametrize("fault", [
    None, "historical", "wrong-payload", "missing-from-both", "failed-standard-user", "failed-fresh-standard-user",
    "replayed-attempt", "normal-is-small",
    ("", "packaged-host-resources.json", "appArchiveSha256", sha(b"another archive")),
    ("", "packaged-host-resources.json", "checks", "packageIdentity", None),
    ("", "packaged-host-resources.json", "checks", "preferencesAndPreloadIncluded", False),
    ("", "packaged-host-resources.json", "checks", {}),
    ("", "native-installed-app.startup-small.png", PNG[:9]),
    ("standard-user", "native-installed-app.graph.png", PNG[:9]),
    ("fresh-standard-user", "native-installed-app.png", PNG[:-12]),
    ("fresh-standard-user", "native-installed-app.png", PNG),
    ("standard-user", "native-installed-app.graph.png", PNG),
    ("standard-user", "native-installed-app-smoke.json", "workspaceWindowIcons.taskbarCapture.width", 2),
    *UPGRADE_FAULTS, *FRESH_FAULTS,
    *[(account, "native-installed-app.update-" + phase + ".png", None)
      for account in ("", "standard-user") for phase in ("downloading", "ready")],
    ("fresh-standard-user", "native-installed-app.taskbar.png", None),
    ("standard-user", "compatibility.json", "limits.networkIsolation", ONLINE),
    ("standard-user", "native-installed-app-smoke.json", "updateCycle.requests.manifest", 2),
    ("", "native-installed-app-smoke.json", "updateCycle.requests.transferredBytes", 1),
    ("standard-user", "native-installed-app-smoke.json", "updateFixtureDiagnostics", {"lastPhase": "error"}),
    ("", "native-backend-smoke.json", "checks", "syntheticCasePersistedAfterCrash", None),
    "bad-gate-standard-user", "bad-gate-fresh-standard-user", "changed-after-checksum",
    ("fresh-standard-user", "fresh-startup-smoke.json", "checks", "firstWorkspaceEntered", None),
    ("fresh-standard-user", "fresh-startup-smoke.json", "checks", "defaultCaseSelected", None),
    *[(account, "native-installer-smoke.json", section, key, wrong)
      for account in ("", "standard-user") for section, key, wrong in (
          ("checks", "upgradeFirstStartup", None), ("checks", "priorLibraryRetained", None),
          ("checks", "priorUiPresentationBaseline", None), ("priorUiPresentationBaseline", "processExitedZero", False),
          ("priorUiPresentationBaseline", "priorVersion", "0.1.16"), ("upgradedDataChecks", "upgradedRereadSettled", False),
          ("upgradedDataChecks", "upgradedDefaultLibraryVerified", False),
          ("reinstalledDataChecks", "upgradedDefaultLibraryVerified", False),
          ("inAppUpdateDataChecks", "upgradedDefaultLibraryVerified", False),
          ("inAppUpdateDataChecks", "upgradedRereadSettled", None))],
    *[(account, "native-installed-app-smoke.json", "updateRelaunchClose", key, 1)
      for account in ("", "standard-user") for key in CLOSE_FLAGS],
    *[("standard-user", "native-installed-app-smoke.json", field, wrong) for field, wrong in (
        ("updateCycle.requests.validCompleted", 0), ("updateCycle.requests.corruptCompleted", 0),
        ("updateCycle.requests.validCompleted", 2), ("updateCycle.requests.corruptCompleted", True),
        ("privateFixtureCleanupFailed", True), ("wrapperFailedCheck", "privateFixtureCleanup"),
    )],
    ("standard-user", "native-installed-app-smoke.json", "updateCycle", "installerSha256", "c" * 64),
    ("", "native-installed-app-smoke.json", "updateCycle", "nextVersion", "0.2.1"),
    "without-update",
    ("", "native-installed-app-smoke.json", "updateCycle", "productionFeed", True),
    ("standard-user", "native-installed-app-smoke.json", "updateRelaunchClose", "requestSent", None),
    ("", "native-installed-app-smoke.json", "updateRelaunchClose", "processExitedZero", False),
    ("", "native-installer-smoke.json", "inAppUpdateDataChecks", "legacyPackageRoundTrip", None),
])
def test_transfer_entry_uses_the_selected_commit_and_original_artifact(candidate, release_candidate, tmp_path,
                                                                      monkeypatch, fault):
    sources, resources, payload = candidate
    artifact = make_artifact(tmp_path, "0.2.1")
    base = artifact["base"]
    original, _, _ = bind_llama(base)
    commit = "a" * 40
    sources["desktop/upgrade-baseline.json"] = json.dumps({
        key: artifact["baseline"][key] for key in ("schemaVersion", "targetVersion", "prior")}).encode()
    sources["desktop_backend.py"] = b"# synthetic source"
    if fault == "wrong-payload":
        payload[PREFIX + "static/knowledge/desk.css"]["sha256"] = "f" * 64
    if fault == "missing-from-both":
        del resources[SKILL], payload[PREFIX + SKILL]
    native = base / "backend/funds-trace-backend/build-manifest.json"
    native.write_text(json.dumps({**transfer.data(native), "resources": resources,
                                 "sourceEntrySha256": hashlib.sha256(sources["desktop_backend.py"]).hexdigest()}))
    record = next(item for item in original["files"] if item["path"].endswith("/backend/build-manifest.json"))
    record["sha256"] = original["nativeManifestSha256"] = transfer.digest(native)
    record["bytes"] = native.stat().st_size
    original["files"].extend(payload.values())
    archives = stage_lifecycle_reports(artifact, original, sources, release_candidate, fault)
    rebind_original(base, original)
    if fault == "changed-after-checksum":
        (base / "standard-user/startup-close.json").write_bytes(b"{}")

    def gh(method, endpoint):
        assert method == "api"
        return json.dumps({
            f"repos/{transfer.REPO}/actions/runs/123": {"head_sha": commit, "head_branch": "main",
                "run_attempt": 2 if fault == "replayed-attempt" else 1,
                "event": "workflow_dispatch", "conclusion": "success", "path": transfer.candidate_recheck.WORKFLOW},
            f"repos/{transfer.REPO}/commits/v0.2.1": {"sha": commit},
            f"repos/{transfer.REPO}/compare/{commit}...main?per_page=1": {"merge_base_commit": {"sha": commit}},
        }[endpoint])

    def fetch(command, *, check):
        assert check and command == ["git", "fetch", "--no-tags", "origin", commit]

    def read(command):
        assert command[:2] == ["git", "show"] and command[2].startswith(commit + ":")
        return sources[command[2].split(":", 1)[1]]

    def download(run, run_id, source, directory):
        assert run_id == "123" and run["head_sha"] == source == commit
        shutil.copytree(base, directory / "artifact")

    server = MemoryGitHub()
    uploads = []

    def record_upload(installer, tag, source, expected, archive, *, release_id):
        assert archive["commit"] == server.head and release_id == 1234
        uploads.append((tag, source, transfer.digest(installer)))

    monkeypatch.setattr("sys.argv", ["transfer_windows_candidate.py", "--run-id", "123", "--tag", "v0.2.1",
                                    "--sha256", artifact["sha"], "--bytes", str(artifact["bytes"])])
    monkeypatch.setattr(transfer, "gh", gh)
    monkeypatch.setattr(transfer, "resolve_draft_release", lambda tag: {"id": 1234, "draft": True, "assets": []})
    monkeypatch.setattr(transfer.subprocess, "run", fetch)
    monkeypatch.setattr(transfer.subprocess, "check_output", read)
    monkeypatch.setattr(transfer.candidate_recheck, "download_artifact", download)
    monkeypatch.setattr(transfer, "api", server.api)
    monkeypatch.setattr(transfer, "upload_verified_installer", record_upload)
    if fault not in (None, "historical", "without-update"):
        message = ("Lifecycle identity" if fault == "replayed-attempt" else
                   "PNG" if fault == "normal-is-small" else
                   None if isinstance(fault, tuple) else "resource" if fault in ("wrong-payload", "missing-from-both")
                   else "checksum" if fault == "changed-after-checksum" else "Startup-close")
        with pytest.raises((AssertionError, ValueError), match=message):
            transfer.main()
        assert not uploads and not server.writes
        return
    transfer.main()
    assert uploads == [("v0.2.1", commit, artifact["sha"])]
    stored = server.files_at(server.head)
    prefix = "releases/v0.2.1/evidence/"
    assert json.loads(stored[prefix + "release-verification.json"])["sourceAttempt"] == "1"
    assert stored[prefix + "windows-candidate.sha256"] == (base / "windows-candidate.sha256").read_bytes()
    for name, (account, members) in archives.items():
        with zipfile.ZipFile(io.BytesIO(stored[prefix + name])) as archive:
            expected_count = 11 if fault == "without-update" and account == "standard-user" else 13
            assert set(archive.namelist()) == members and len(members) == expected_count
            for member in members:
                assert archive.read(member) == (base / account / member).read_bytes()


@pytest.mark.parametrize("name", ["static/transfer-mini-code.jpg", "static/ftgrid.wasm"])
@pytest.mark.parametrize("fault", ["text-normalization", "length"])
def test_transfer_binary_is_bound_to_exact_source_bytes(candidate, name, fault):
    sources, resources, payload = candidate
    # Even an entirely UTF-8-compatible binary must bypass Git's text variants.
    sources[name] = b"SYNTHETIC\nBINARY"
    value = sources[name].replace(b"\n", b"\r\n") if fault == "text-normalization" else sources[name]
    if fault == "text-normalization":
        assert value != sources[name]
        assert hashlib.sha256(value).hexdigest() in transfer.variants(sources[name])
    resources[name] = payload[PREFIX + name]["sha256"] = hashlib.sha256(value).hexdigest()
    payload[PREFIX + name]["bytes"] = len(value) + int(fault == "length")
    with pytest.raises(AssertionError):
        transfer.verify_backend_resources(resources, sources.__getitem__, packaged=payload)
