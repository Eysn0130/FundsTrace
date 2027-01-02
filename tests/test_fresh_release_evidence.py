"""Fresh installation evidence is declared, exact, and version compatible."""
import json
import base64
import zipfile

import pytest

from scripts import release_evidence as evidence
from scripts.transfer_windows_candidate import standard_archive
from test_candidate_recheck import (
    APPLICATION_EXE, BACKEND_EXE, BACKEND_OK, CLOSE_FLAGS, ONLINE, PNG, change_report,
    current_reports, icon_report, synthetic_baseline, update_user_reports,
)
from test_release_evidence import (
    ASAR, ASAR_PATH, HOST_REPORT, SOURCE, RUN, candidate, packaged_host, sha, write_json, startup_candidate,
    rebind_candidate, rehash, standard_contents, write_standard, bind_llama,
)


FORMAT_CHECKS = (
    "fourFormatsExact", "deterministicControls", "sourceReportsAndTraces", "publicRawPackageFacts",
    "cancellationChainExact", "lateConflictExact", "suffixlessPackageExact", "cleanProcessRestore",
    "reimportAddsZero", "desktopAuthentication", "activationFree", "ownedRuntime", "eofShutdown", "cleanup",
)


def current_account(files, reports, prefix, *, update=False):
    """Keep each account's icon and screenshot evidence when adding its lifecycle reports."""
    for path, data in reports.items():
        if path.startswith(prefix) and "/" not in path[len(prefix):]:
            name = path[len(prefix):]
            if name in ("native-installer-smoke.json", "native-installed-app-smoke.json"):
                prior, current = json.loads(files[name]), json.loads(data)
                if "startup" in current:
                    current["startup"] = {**prior["startup"], **current["startup"]}
                data = json.dumps({**prior, **current}).encode()
            files[name] = data
    if update:
        installer = json.loads(files["native-installer-smoke.json"])
        app = json.loads(files["native-installed-app-smoke.json"])
        installer["checks"].pop("installedMaximizedWindowRecovery")
        installer["checks"]["installedInAppUpdate"] = "passed"
        installer["inAppUpdateDataChecks"] = installer["upgradedDataChecks"].copy()
        del app["presentationMemory"], app["titlebar"]["nativeClose"]
        del app["checks"]["isolatedPresentationPreferencesRestored"]
        app["checks"] = {k: v for k, v in app["checks"].items() if not k.startswith("installedPresentation")}
        app["checks"].update(dict.fromkeys(("installedUpdateAvailableFromTrustedPrivateHttps",
            "installedInterruptedUpdateRejected",
            "installedCorruptUpdateRejected", "installedUpdateProgressAndReady", "installedUpdateLaterRetainsApplication",
            "installedUpdateConfirmedRestart", "installedUpdateAutoRelaunch", "installedUpdateExactResources",
            "installedUpdateRelaunchNormalClose"), True))
        app["updateRelaunchClose"] = dict.fromkeys(CLOSE_FLAGS, True)
        app["updateCycle"] = {"currentVersion": "0.2.1", "nextVersion": "0.2.2", "privateFixtureOnly": True,
                              "productionFeedModified": False, "tlsVerificationDisabled": False, "installerSha256": "d" * 64,
                              "requests": dict(manifest=5, truncate=1, corrupt=1, valid=1, transferredBytes=5505024,
                                               rejected=0, tlsFailures=0, corruptCompleted=1, validCompleted=1)}
        for name in evidence.UPDATE_SCREENSHOTS:
            files[name] = PNG
        files["native-installer-smoke.json"] = json.dumps(installer).encode()
        files["native-installed-app-smoke.json"] = json.dumps(app).encode()


def fresh_candidate(candidate, *, version="0.1.13", baseline=None, update=True, fault=None, run=RUN):
    base, old = startup_candidate(candidate, update=update)
    installer = {**old, "path": f"build/desktop/electron/FundsTrace-{version}-windows-x64-unsigned.exe"}
    fresh = standard_contents(base)
    for name in evidence.UPDATE_SCREENSHOTS:
        fresh.pop(name, None)
    if version == "0.2.1":
        baseline = baseline or synthetic_baseline(version)
        manifest = (base / "backend/funds-trace-backend/build-manifest.json").read_bytes()
        reports = current_reports(baseline, installer["sha256"], installer["bytes"], sha(manifest),
                                  run=run, commit=SOURCE, taskbar=True)
        write_json(base / "native-icon-resources.json", icon_report(installer["sha256"]))
        write_json(base / HOST_REPORT, packaged_host())
        main = {name: (base / name).read_bytes() for name in reports if "/" not in name}
        main["native-backend-smoke.json"] = json.dumps(BACKEND_OK).encode()
        standard = standard_contents(base)
        current_account(main, reports, "", update=update)
        current_account(standard, reports, "standard-user/", update=update)
        current_account(fresh, reports, "fresh-standard-user/")
        if fault:
            account, name, field, wrong = fault
            files = {"main": main, "standard": standard, "fresh": fresh}[account]
            report = json.loads(files[name])
            change_report(report, field, wrong)
            files[name] = json.dumps(report).encode()
        for name, content in main.items():
            (base / name).write_bytes(content)
        write_standard(base, standard)
    else:
        identity = {"schemaVersion": 1, "status": "passed", "mode": "fresh", "targetVersion": version,
                    "currentInstallerSha256": installer["sha256"], "currentInstallerBytes": installer["bytes"]}
        fresh["compatibility.json"] = json.dumps({**identity, "checks": {"cleanup": True}}).encode()
        lifecycle = json.loads(fresh["native-installer-smoke.json"])
        lifecycle.update(identity, fixtureOrigin="current-seeded")
        preferences = b'{ "fund_window_state": {"x": 7} }\r\n'
        lifecycle.update(firstStartupPreferencesBase64=base64.b64encode(preferences).decode("ascii"),
                         firstStartupPreferencesSha256=sha(preferences), firstStartupPreferencesBytes=len(preferences))
        lifecycle["checks"].update({key: "passed" for key in (
            "freshInstalled", "freshStartup", "frozenBackendFormats", "cleanup")})
        fresh["native-installer-smoke.json"] = json.dumps(lifecycle).encode()
        fresh["fresh-startup-smoke.json"] = json.dumps({
            "schemaVersion": 1, "status": "passed", "mode": "fresh-startup",
            "checks": {key: True for key in (
                "freshStateInitiallyAbsent", "installedExecutableStarted", "authenticatedWorkspaceLoaded",
                "defaultCaseEmpty", "activationFree", "noPageExceptions", "normalClose",
                "backendReleasedAfterClose", "clientCreatedDefaultData")}}).encode()
        fresh["installed-formats-smoke.json"] = json.dumps({
            "schemaVersion": 1, "status": "passed", "checks": dict.fromkeys(FORMAT_CHECKS, True)}).encode()
    rebind_candidate(base, installer, tag="v" + version)
    folder = base / "fresh-standard-user"
    folder.mkdir()
    for name, value in fresh.items():
        (folder / name).write_bytes(value)
    standard_archive(folder, base / evidence.FRESH_ARCHIVE, fresh)
    value = json.loads((base / "windows-candidate.json").read_text())
    if baseline:
        value["files"].append(dict(path=ASAR_PATH, bytes=len(ASAR), sha256=sha(ASAR)))
        value["files"].append(dict(path="build/desktop/electron/win-unpacked/FundsTrace.exe",
                                   bytes=len(APPLICATION_EXE), sha256=sha(APPLICATION_EXE)))
        value["checks"]["nativeBackendSmoke"] = "passed"
        value.update(upgradeBaseline=baseline, installerUpgradeFrom=baseline["prior"]["version"])
        for name, data in (("build-manifest.json", manifest), ("funds-trace-backend.exe", BACKEND_EXE)):
            path = "build/desktop/electron/win-unpacked/resources/backend/" + name
            value["files"].append(dict(path=path, bytes=len(data), sha256=sha(data)))
    value["checks"]["freshInstallerLifecycle"] = "passed"
    value["freshUserCompatibilitySha256"] = sha(fresh["compatibility.json"])
    updated = {}
    if baseline:
        updated = {name.removeprefix("update-user/"): data for name, data in update_user_reports(reports).items()}
        value["checks"]["inAppUpdate"] = "passed"
        value["updateUserCompatibilitySha256"] = sha(updated["compatibility.json"])
        (base / "update-user").mkdir()
        for name, data in updated.items():
            (base / "update-user" / name).write_bytes(data)
        standard_archive(base / "update-user", base / evidence.UPDATE_ARCHIVE, updated)
    write_json(base / "windows-candidate.json", value)
    sums = base / "windows-candidate.sha256"
    with sums.open("a") as output:
        for name, data in updated.items():
            output.write(f"{sha(data)}  build/desktop/update-user/{name}\n")
        for item in value["files"]:
            if item["path"].startswith("build/desktop/electron/win-unpacked/"):
                output.write(f"{item['sha256']}  {item['path']}\n")
        output.write(f"{sha((base / 'windows-candidate.json').read_bytes())}  build/desktop/windows-candidate.json\n")
        for name, contents in fresh.items():
            output.write(f"{sha(contents)}  build/desktop/fresh-standard-user/{name}\n")
    # Replace the earlier candidate hash, while retaining all original-report bindings.
    lines = sums.read_text().splitlines()
    candidate_line = lines[-len(fresh)-1]
    lines = [line for line in lines if not line.endswith("  build/desktop/windows-candidate.json")]
    sums.write_text("\n".join([*lines, candidate_line]) + "\n")
    summary = json.loads((base / "release-verification.json").read_text())
    if baseline:
        summary.update(upgradeBaseline=baseline, installerUpgradeFrom=baseline["prior"]["version"],
                       sourceRun=run, sourceAttempt="1",
                       updateUserArchiveSha256=sha((base / evidence.UPDATE_ARCHIVE).read_bytes()))
    summary["freshUserArchiveSha256"] = sha((base / evidence.FRESH_ARCHIVE).read_bytes())
    write_json(base / "release-verification.json", summary)
    return base, installer, fresh


def test_v021_requires_llama_receipt_alongside_existing_fresh_evidence(candidate, tmp_path):
    base, installer, _ = fresh_candidate(candidate, version="0.2.1")
    params = dict(tag="v0.2.1", source_commit=SOURCE, source_run=RUN, source_attempt="1", installer=installer)
    with pytest.raises(ValueError, match="requires llama"):
        evidence.prepare_evidence(base, tmp_path / "incomplete", **params)
    _, raw, _ = bind_llama(base)
    output = tmp_path / "archive"
    manifest = evidence.prepare_evidence(base, output, **params)
    assert (output / "evidence/llama-receipt.json").read_bytes() == raw
    assert (output / "evidence" / evidence.FRESH_ARCHIVE).read_bytes() == (base / evidence.FRESH_ARCHIVE).read_bytes()
    assert evidence.verify_evidence(output) == manifest
    assert manifest["sourceAttempt"] == "1"
    write_json(output / "manifest.json", {**manifest, "sourceAttempt": "2"})
    with pytest.raises(ValueError, match="sourceAttempt"):
        evidence.verify_evidence(output)


@pytest.mark.parametrize("fault,reason", [
    ("undeclared", "requires in-app update"), ("not-run", "did not run"), ("no-archive", "Missing|regular|exist"),
    ("extra", "update-user ZIP members"), ("missing", "Missing lifecycle report"), ("data", "upgradedFactsUnchanged"),
    ("feed", "Production update"), ("sum", "Update-user ZIP checksum"),
])
def test_the_public_archive_holds_the_in_app_update_and_reads_it_again(candidate, tmp_path, fault, reason):
    base, installer, _ = fresh_candidate(candidate, version="0.2.1")
    bind_llama(base)
    output = tmp_path / "archive"
    params = dict(tag="v0.2.1", source_commit=SOURCE, source_run=RUN, source_attempt="1", installer=installer)
    if fault in ("undeclared", "not-run", "no-archive"):
        path = base / "windows-candidate.json"
        value = json.loads(path.read_text())
        if fault == "undeclared":
            del value["checks"]["inAppUpdate"], value["updateUserCompatibilitySha256"]
        elif fault == "not-run":
            value["checks"]["inAppUpdate"] = "not-run"
        else:
            (base / evidence.UPDATE_ARCHIVE).unlink()
        write_json(path, value)
        with pytest.raises((ValueError, OSError), match=reason):
            evidence.prepare_evidence(base, output, **params)
        return
    evidence.prepare_evidence(base, output, **params)
    root = output / "evidence"
    assert (root / evidence.UPDATE_ARCHIVE).read_bytes() == (base / evidence.UPDATE_ARCHIVE).read_bytes()
    items = evidence._standard_contents(root / evidence.UPDATE_ARCHIVE)
    assert evidence.UPDATE_REPORTS <= set(items)
    if fault == "extra":
        items["other.json"] = b"{}"
    elif fault == "missing":
        del items["native-production-update.json"]
    elif fault in ("data", "feed"):
        name, field, wrong = (("native-installer-smoke.json", "inAppUpdateDataChecks.upgradedFactsUnchanged", False)
                              if fault == "data" else
                              ("native-production-update.json", "updateCycle.privateFixtureOnly", False))
        report = json.loads(items[name])
        change_report(report, field, wrong)
        items[name] = json.dumps(report).encode()
    with zipfile.ZipFile(root / evidence.UPDATE_ARCHIVE, "w") as archive:
        for name, data in items.items():
            archive.writestr(name, data)
    if fault != "sum":
        # Everything around the archive agrees, so only the reading of the reports can refuse it.
        summary = json.loads((root / "release-verification.json").read_text())
        summary["updateUserArchiveSha256"] = sha((root / evidence.UPDATE_ARCHIVE).read_bytes())
        write_json(root / "release-verification.json", summary)
        sums = root / "windows-candidate.sha256"
        lines = [line for line in sums.read_text().splitlines() if "/update-user/" not in line]
        lines += [f"{sha(data)}  build/desktop/update-user/{name}" for name, data in items.items()]
        sums.write_text("\n".join(lines) + "\n")
        rehash(output, "release-verification.json")
        rehash(output, "windows-candidate.sha256")
    rehash(output, evidence.UPDATE_ARCHIVE)
    with pytest.raises(ValueError, match=reason):
        evidence.verify_evidence(output)


@pytest.mark.parametrize("fault", ["other-asar", "missing-check", "failed", "checksum", "duplicate",
                                   "main-png", "standard-png", "fresh-png"])
def test_reopen_rejects_rebound_host_and_screenshot_evidence(candidate, tmp_path, fault):
    base, installer, _ = fresh_candidate(candidate, version="0.2.1")
    bind_llama(base)
    output = tmp_path / "archive"
    evidence.prepare_evidence(base, output, tag="v0.2.1", source_commit=SOURCE,
                              source_run=RUN, source_attempt="1", installer=installer)
    root = output / "evidence"
    sums_path = root / "windows-candidate.sha256"
    sums = {name: digest for digest, name in (line.split("  ", 1) for line in sums_path.read_text().splitlines())}
    manifest = json.loads((root / "windows-candidate.json").read_bytes())
    name = "native-installed-app.graph.png"
    if fault in ("standard-png", "fresh-png"):
        account = "standard-user" if fault == "standard-png" else "fresh-standard-user"
        public = "standard-user-compatibility.zip" if fault == "standard-png" else evidence.FRESH_ARCHIVE
        items = evidence._standard_contents(root / public)
        items[name] = PNG[:9]
        with zipfile.ZipFile(root / public, "w") as archive:
            for member, raw in items.items():
                archive.writestr(member, raw)
        sums[f"build/desktop/{account}/{name}"] = sha(items[name])
        summary = json.loads((root / "release-verification.json").read_bytes())
        summary[fault.split("-")[0] + "UserArchiveSha256"] = sha((root / public).read_bytes())
        write_json(root / "release-verification.json", summary)
        rehash(output, public)
        rehash(output, "release-verification.json")
    elif fault == "main-png":
        (root / name).write_bytes(PNG[:9])
        sums["build/desktop/" + name] = sha(PNG[:9])
        rehash(output, name)
    elif fault == "checksum":
        sums[ASAR_PATH] = sha(b"different archive")
    elif fault == "duplicate":
        manifest["files"].append(dict(path=ASAR_PATH.replace("app.asar", "APP.ASAR"),
                                      bytes=len(ASAR), sha256=sha(ASAR)))
        sums[manifest["files"][-1]["path"]] = sha(ASAR)
    else:
        host = json.loads((root / HOST_REPORT).read_bytes())
        if fault == "other-asar":
            host["appArchiveSha256"] = sha(b"different archive")
        elif fault == "missing-check":
            del host["checks"]["sourceHashes"]
        else:
            host["status"] = "failed"
        write_json(root / HOST_REPORT, host)
        manifest["hostResourcesReportSha256"] = sums["build/desktop/" + HOST_REPORT] = sha((root / HOST_REPORT).read_bytes())
        rehash(output, HOST_REPORT)
    write_json(root / "windows-candidate.json", manifest)
    sums["build/desktop/windows-candidate.json"] = sha((root / "windows-candidate.json").read_bytes())
    sums_path.write_text("".join(f"{digest}  {item}\n" for item, digest in sums.items()))
    for file in ("windows-candidate.json", "windows-candidate.sha256"):
        rehash(output, file)
    with pytest.raises(ValueError, match="PNG" if fault.endswith("-png") else "host|asar"):
        evidence.verify_evidence(output)


@pytest.mark.parametrize("fault,reason", [
    (("main", "native-installed-app-smoke.json", "startup.waiting.screenshots.0.width", 2), "PNG"),
    (("standard", "native-installed-app-smoke.json", "startup.waiting.screenshots.1.deviceScaleFactor", 1.25), "PNG"),
    (("fresh", "native-installed-app-smoke.json", "startup.waiting.matrix", None), "startup"),
    (("main", "native-installed-app-smoke.json", "startup.waiting.matrix.19.resources.iconLoaded", False), "startup"),
    (("standard", "native-installed-app-smoke.json", "startup.waiting.matrix.19.overflow.width", 743), "startup"),
    (("fresh", "native-installed-app-smoke.json", "startup.waiting.matrix.19.surface.height", 240), "startup"),
    (("fresh", "native-installed-app-smoke.json", "workspaceWindowIcons.taskbarCapture.height", 2), "PNG"),
    (("standard", "compatibility.json", "limits.networkIsolation", ONLINE), "network isolation"),
    (("main", "native-installed-app-smoke.json", "updateCycle.requests.manifest", 1), "manifest rechecks"),
    (("standard", "native-installed-app-smoke.json", "updateFixtureDiagnostics", {"lastPhase": "error"}), "Application error"),
    (("main", "native-installed-app-smoke.json", "startup.completion.handoff.targetDisposed", False), "handoff"),
    (("fresh", "native-installed-app-smoke.json", "startup.completion.observation.scriptErrors", 1), "observation"),
    (("fresh", "native-installed-app-smoke.json", "titlebar.nativeClose.interaction.Before.Maximized", False), "maximized"),
    (("standard", "native-import-recovery-smoke.json", "synthetic", None), "synthetic inputs"),
    (("fresh", "native-import-recovery-smoke.json", "limits", None), "import recovery"),
    (("standard", "native-installer-smoke.json", "shortcutIcons.status", "failed"), "icon report"),
    (("main", "native-installer-smoke.json", "lifecycle.testRun", "999"), "Lifecycle identity"),
    (("standard", "native-import-recovery-smoke.json", "lifecycle.accountRole", "main"), "Lifecycle identity"),
    (("fresh", "standard-user-environment.json", "lifecycle.testAttempt", "2"), "Lifecycle identity"),
    (("fresh", "installed-formats-smoke.json", "lifecycle.testCommit", "b" * 40), "Lifecycle identity"),
    (("fresh", "fresh-startup-smoke.json", "lifecycle.targetSha256", "c" * 64), "Lifecycle identity"),
    (("fresh", "installed-formats-smoke.json", "backendExecutableSha256", "e" * 64), "backendExecutableSha256"),
    (("fresh", "installed-formats-smoke.json", "backendManifestSha256", "a" * 64), "backendManifestSha256"),
    (("fresh", "installed-formats-smoke.json", "cases.0.effectiveAmountTotals.0.amount", "1025.48"), "effectiveAmount"),
    (("fresh", "installed-formats-smoke.json", "cases.1.restoredFactsAndSources", False), "restoredFacts"),
    (("fresh", "installed-formats-smoke.json", "cases.2.reimportAddsZero", False), "reimportAddsZero"),
    (("main", "native-installed-app-smoke.json", "privateFixtureCleanupFailed", True), "Application error"),
    (("standard", "native-installed-app-smoke.json", "startup.agent.entered", 3200), "milestones"),
    (("main", "native-backend-smoke.json", "checks.eofShutdown", None), "eofShutdown"),
    (("main", "native-installer-smoke.json", "checks.uninstallRegistrationRemoved", None), "uninstallRegistration"),
    (("standard", "standard-user-environment.json", "standardToken", False), "standardToken"),
    (("standard", "native-import-recovery-smoke.json", "checks.completedReceiptReopened", None), "completedReceipt"),
    (("fresh", "native-installed-app-smoke.json", "checks.normalClose", None), "normalClose"),
    (("fresh", "native-installer-smoke.json", "preferenceBytes", b'{"fund_case":"3"}'), "default case"),
    (("fresh", "native-installer-smoke.json", "currentDataChecks.currentFactsUnchanged", False), "currentFacts"),
    (("fresh", "native-installer-smoke.json", "reinstalledDataChecks.currentPackageRoundTrip", False), "currentPackage"),
])
def test_v021_archive_rechecks_lifecycle_even_with_rebound_zip_and_candidate(candidate, tmp_path, fault, reason):
    base, installer, _ = fresh_candidate(candidate, version="0.2.1", fault=fault)
    bind_llama(base)
    with pytest.raises(ValueError, match=reason):
        evidence.prepare_evidence(base, tmp_path / "archive", tag="v0.2.1", source_commit=SOURCE,
                                  source_run=RUN, source_attempt="1", installer=installer)


def test_fresh_archive_roundtrip_and_historical_contract(candidate, tmp_path):
    base, installer, fresh = fresh_candidate(candidate)
    output = tmp_path / "archive"
    manifest = evidence.prepare_evidence(base, output, tag="v0.1.13", source_commit=SOURCE,
                                         source_run=RUN, installer=installer)
    assert evidence.verify_evidence(output) == manifest
    assert (output / "evidence" / evidence.FRESH_ARCHIVE).read_bytes() == (base / evidence.FRESH_ARCHIVE).read_bytes()
    assert set(evidence._standard_contents(output / "evidence" / evidence.FRESH_ARCHIVE)) == set(fresh)
    assert evidence.fresh_declaration({"checks": {}}, "v0.1.12") is False
    with pytest.raises(ValueError, match="requires fresh"):
        evidence.fresh_declaration({"checks": {}}, "v0.1.13")
    # A v0.2.x release requires every evidence set introduced during v0.1.x.
    with pytest.raises(ValueError, match="requires fresh"):
        evidence.fresh_declaration({"checks": {}}, "v0.2.1")


@pytest.mark.parametrize("field", ["check", "digest"])
def test_fresh_declaration_cannot_be_partial(field):
    value = {"checks": {"freshInstallerLifecycle": "passed"}, "freshUserCompatibilitySha256": "a" * 64}
    if field == "check":
        value["checks"].clear()
    else:
        value.pop("freshUserCompatibilitySha256")
    with pytest.raises(ValueError, match="declaration"):
        evidence.fresh_declaration(value, "v0.1.12")


@pytest.mark.parametrize("attack", ["mode", "sha", "bytes", "version", "cleanup", "format", "prior", "extra", "hash",
                                   "preferences-missing", "preferences-encoding", "preferences-hash", "preferences-size"])
def test_fresh_source_identity_checks_and_allowlist_are_required(candidate, tmp_path, attack):
    base, installer, fresh = fresh_candidate(candidate)
    name = "native-installer-smoke.json"
    value = json.loads(fresh[name])
    if attack == "mode": value["mode"] = "upgrade"
    elif attack == "sha": value["currentInstallerSha256"] = "b" * 64
    elif attack == "bytes": value["currentInstallerBytes"] += 1
    elif attack == "version": value["targetVersion"] = "0.1.12"
    elif attack == "cleanup": value["checks"]["cleanup"] = "failed"
    elif attack == "prior": value["checks"]["priorInstalled"] = "passed"
    elif attack == "preferences-missing": value.pop("firstStartupPreferencesBase64")
    elif attack == "preferences-encoding": value["firstStartupPreferencesBase64"] += "\n"
    elif attack == "preferences-hash": value["firstStartupPreferencesSha256"] = "0" * 64
    elif attack == "preferences-size": value["firstStartupPreferencesBytes"] += 1
    elif attack == "format":
        name = "installed-formats-smoke.json"
        value = json.loads(fresh[name]); value["checks"].pop("cancellationChainExact")
    elif attack == "extra": fresh["unapproved.json"] = b'{}'
    elif attack == "hash": fresh["native-installed-app.png"] += b'changed'
    fresh[name] = json.dumps(value).encode()
    if attack != "hash":
        # Bind the changed reports too: the semantic guard must reject these
        # even when the outer artifact digests have been honestly regenerated.
        sums = base / "windows-candidate.sha256"
        lines = [line for line in sums.read_text().splitlines()
                 if "  build/desktop/fresh-standard-user/" not in line]
        lines.extend(f"{sha(contents)}  build/desktop/fresh-standard-user/{item}"
                     for item, contents in fresh.items())
        sums.write_text("\n".join(lines) + "\n")
    with zipfile.ZipFile(base / evidence.FRESH_ARCHIVE, "w") as archive:
        for item, contents in fresh.items(): archive.writestr(item, contents)
    summary = json.loads((base / "release-verification.json").read_text())
    summary["freshUserArchiveSha256"] = sha((base / evidence.FRESH_ARCHIVE).read_bytes())
    write_json(base / "release-verification.json", summary)
    with pytest.raises(ValueError):
        evidence.prepare_evidence(base, tmp_path / "archive", tag="v0.1.13", source_commit=SOURCE,
                                  source_run=RUN, installer=installer)
