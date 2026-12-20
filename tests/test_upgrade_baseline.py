"""Fail closed when release-pair inputs or installed evidence drift."""
from copy import deepcopy
from functools import cache
import hashlib
import json
import os
import tempfile
import textwrap
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import upgrade_baseline
from test_candidate_recheck import published_upgrade
from test_release_evidence import candidate as release_candidate


ROOT = Path(__file__).resolve().parents[1]
PRIOR_SHA256 = "fc9c6513079b0ac456b0dabe47b0f8a175eaf9b3b62eceda77a8abddaf6776aa"
CURRENT_SHA256 = "e" * 64


@pytest.fixture
def baseline():
    return {"schemaVersion": 1, "targetVersion": "0.1.7", "prior": {
        "version": "0.1.6", "sha256": PRIOR_SHA256, "bytes": 160013027}}


def test_checked_in_pair_and_cli_are_bound_to_the_target_desktop_package():
    result = subprocess.run([sys.executable, str(ROOT / "scripts/upgrade_baseline.py"),
                             "--baseline", str(ROOT / "desktop/upgrade-baseline.json"),
                             "--package", str(ROOT / "desktop/package.json")],
                            text=True, capture_output=True, check=True)
    value = json.loads(result.stdout)
    package = json.loads((ROOT / "desktop/package.json").read_text(encoding="utf-8"))
    declared = json.loads((ROOT / "desktop/upgrade-baseline.json").read_text(encoding="utf-8"))
    assert value["targetVersion"] == package["version"] == declared["targetVersion"]
    assert value["prior"] == declared["prior"]


def test_sample_pair_uses_only_the_owned_release_url(baseline):
    value = upgrade_baseline.validate_baseline(baseline, "0.1.7")
    assert value["priorInstallerUrl"] == ("https://github.com/Eysn0130/FundsTrace/releases/download/"
                                          "v0.1.6/FundsTrace-0.1.6-windows-x64-unsigned.exe")


def test_portable_baseline_identity_ignores_json_whitespace_and_checkout_newlines(baseline, tmp_path):
    one = tmp_path / "lf.json"
    two = tmp_path / "crlf.json"
    one.write_text(json.dumps(baseline) + "\n", encoding="utf-8")
    two.write_bytes(("\ufeff" + json.dumps(baseline, indent=2) + "\n").replace("\n", "\r\n").encode("utf-8"))
    assert upgrade_baseline.load_baseline(one, "0.1.7") == upgrade_baseline.load_baseline(two, "0.1.7")


def test_missing_malformed_and_duplicate_baseline_files_are_rejected(tmp_path):
    file = tmp_path / "baseline.json"
    with pytest.raises(FileNotFoundError):
        upgrade_baseline.load_baseline(file, "0.1.7")
    for content in ["{", '{"schemaVersion":1,"schemaVersion":2,"targetVersion":"0.1.7","prior":{}}']:
        file.write_text(content, encoding="utf-8")
        with pytest.raises(ValueError):
            upgrade_baseline.load_baseline(file, "0.1.7")


@pytest.mark.parametrize("change", [
    lambda b: b.pop("prior"),
    lambda b: b.update(extra="unreviewed"),
    lambda b: b.update(schemaVersion=True),
    lambda b: b.update(schemaVersion=2),
    lambda b: b.update(targetVersion="0.1.6"),
    lambda b: b.update(targetVersion="0.1.7-beta.1"),
    lambda b: b["prior"].pop("bytes"),
    lambda b: b["prior"].update(url="https://example.invalid/installer.exe"),
    lambda b: b["prior"].update(version="0.1.7"),
    lambda b: b["prior"].update(version="0.1.8"),
    lambda b: b["prior"].update(version="00.1.6"),
    lambda b: b["prior"].update(version="0.1.1\u0666"),
    lambda b: b["prior"].update(sha256="A" * 64),
    lambda b: b["prior"].update(sha256="a" * 63),
    lambda b: b["prior"].update(sha256=123),
    lambda b: b["prior"].update(bytes=True),
    lambda b: b["prior"].update(bytes=0),
    lambda b: b["prior"].update(bytes=-1),
    lambda b: b["prior"].update(bytes=160013027.0),
    lambda b: b["prior"].update(bytes=2**53),
])
def test_incomplete_invalid_or_unreviewed_baseline_is_rejected(baseline, change):
    change(baseline)
    with pytest.raises(ValueError):
        upgrade_baseline.validate_baseline(baseline, "0.1.7")


def test_bumping_the_package_requires_an_explicit_baseline_update(baseline, tmp_path):
    file = tmp_path / "baseline.json"
    file.write_text(json.dumps(baseline), encoding="utf-8")
    package = tmp_path / "package.json"
    package.write_text('{"version":"0.1.8"}', encoding="utf-8")
    result = subprocess.run([sys.executable, str(ROOT / "scripts/upgrade_baseline.py"),
                             "--baseline", str(file), "--package", str(package)],
                            text=True, capture_output=True)
    assert result.returncode != 0 and not result.stdout


def test_release_order_uses_numeric_versions_instead_of_lexical_order(baseline):
    baseline["targetVersion"] = "0.1.10"
    baseline["prior"]["version"] = "0.1.9"
    assert upgrade_baseline.validate_baseline(baseline, "0.1.10")["prior"]["version"] == "0.1.9"


def test_transfer_report_identity_rejects_another_pair_installer_or_missing_evidence(baseline):
    identity = upgrade_baseline.validate_baseline(baseline, "0.1.7")
    report = {"upgradeBaseline": identity, "priorVersion": "0.1.6", "currentVersion": "0.1.7",
              "priorInstallerSha256": PRIOR_SHA256, "priorInstallerBytes": 160013027,
              "currentInstallerSha256": CURRENT_SHA256, "currentInstallerBytes": 160000000}
    upgrade_baseline.validate_installer_identity(report, identity, CURRENT_SHA256, 160000000)
    for field, wrong in [("priorVersion", "0.1.5"), ("currentVersion", "0.1.8"),
                         ("priorInstallerSha256", "f" * 64), ("priorInstallerBytes", 160013026),
                         ("currentInstallerSha256", "a" * 64), ("currentInstallerBytes", 160000001)]:
        changed = {**report, field: wrong}
        with pytest.raises(ValueError):
            upgrade_baseline.validate_installer_identity(changed, identity, CURRENT_SHA256, 160000000)
    missing = dict(report)
    del missing["upgradeBaseline"]
    with pytest.raises(ValueError):
        upgrade_baseline.validate_installer_identity(missing, identity, CURRENT_SHA256, 160000000)
    changed = deepcopy(report)
    changed["upgradeBaseline"]["schemaVersion"] = True
    with pytest.raises(ValueError):
        upgrade_baseline.validate_installer_identity(changed, identity, CURRENT_SHA256, 160000000)


TRANSFER = {"TRANSFER_RUN_ID": "123", "DRAFT_TAG": "v0.2.1", "TRANSFER_SHA256": "a" * 64,
            "TRANSFER_BYTES": "1234", "GITHUB_REF": "refs/heads/main", "GITHUB_REF_PROTECTED": "true"}


@pytest.mark.parametrize("inputs,accepted", [
    ({}, True),
    ({"BUILD_INSTALLER": "true"}, True),
    ({"BUILD_INSTALLER": "true", "IN_APP_UPDATE": "true"}, True),
    ({"IN_APP_UPDATE": "true"}, False),
    ({"UPDATE_FIXTURE_PROBE": "tls"}, True),
    ({"UPDATE_FIXTURE_PROBE": "dialog", "BUILD_INSTALLER": "true"}, False),
    (dict(TRANSFER, DRAFT_TAG="v0.1.9"), True),
    (TRANSFER, True),
    ({"TRANSFER_RUN_ID": "123", "DRAFT_TAG": "v0.2.1"}, False),
    (dict(TRANSFER, GITHUB_REF="refs/heads/codex/test"), False),
    (dict(TRANSFER, GITHUB_REF_PROTECTED="false"), False),
    (dict(TRANSFER, TRANSFER_SHA256="wrong"), False),
    (dict(TRANSFER, TRANSFER_BYTES=str(1024**3 + 1)), False),
    (dict(TRANSFER, TARGET_BYTES="1234", TARGET_SHA256="c"*64), False),
    (dict(TRANSFER, IN_APP_UPDATE="true"), False),
    ({"TRANSFER_SHA256": "b"*64}, False),
    ({"TRANSFER_BYTES": "1234"}, False),
    (dict(TRANSFER, DRAFT_TAG="v0.02.1"), False),
    (dict(TRANSFER, DRAFT_TAG="v1.0.0"), False),
    (dict(TRANSFER, DRAFT_TAG="v0.0.5"), False),
    ({"TRANSFER_RUN_ID": "123"}, False),
    ({"DRAFT_TAG": "v0.1.9"}, False),
    ({"TARGET_SHA256": "a" * 64, "TARGET_BYTES": "1234"}, True),
    ({"TARGET_SHA256": "a" * 64}, False),
    ({"TARGET_BYTES": "1234"}, False),
    ({"TARGET_SHA256": "a" * 64, "TARGET_BYTES": str(2**53)}, False),
    ({"TARGET_SHA256": "a" * 64, "TARGET_BYTES": "1234", "BUILD_INSTALLER": "true"}, False),
    ({"TARGET_SHA256": "a" * 64, "TARGET_BYTES": "1234", "IN_APP_UPDATE": "true"}, True),
    ({"TARGET_SHA256": "a" * 64, "IN_APP_UPDATE": "true"}, False),
    ({"TRANSFER_RUN_ID": "123", "DRAFT_TAG": "v0.1.9", "IN_APP_UPDATE": "true"}, False),
    ({"UPDATE_FIXTURE_PROBE": "tls", "IN_APP_UPDATE": "true"}, False),
    ({"TARGET_SHA256": "a" * 64, "TARGET_BYTES": "1234", "UPDATE_FIXTURE_PROBE": "tls"}, False),
    ({"TARGET_SHA256": "a" * 64, "TARGET_BYTES": "1234", "TRANSFER_RUN_ID": "123", "DRAFT_TAG": "v0.1.9"}, False),
])
def test_workflow_rejects_mixed_or_incomplete_manual_modes_before_windows_jobs(inputs, accepted):
    workflow = (ROOT / ".github/workflows/windows-candidate.yml").read_text(encoding="utf-8")
    validation = workflow.split("        shell: python\n        run: |\n", 1)[1].split("  update-fixture-probe:", 1)[0]
    environment = {**os.environ, "BUILD_INSTALLER": "false", "IN_APP_UPDATE": "false",
                   "UPDATE_FIXTURE_PROBE": "none", "TRANSFER_RUN_ID": "", "DRAFT_TAG": "",
                   "TARGET_SHA256": "", "TARGET_BYTES": "", "TRANSFER_SHA256": "", "TRANSFER_BYTES": "", **inputs}
    result = subprocess.run([sys.executable, "-c", textwrap.dedent(validation)], env=environment,
                            text=True, capture_output=True)
    assert (result.returncode == 0) is accepted


def startup_layout(width, height, dpr):
    # Synthetic CSS rectangles. The Node producer independently checks these below.
    scale = min(1.12, (height - 48) / 351)
    top = min(height / 2 - 66 * scale, height - 24 - 351 * scale)

    def box(w, h, y):
        return dict(x=(width - w * scale) / 2, y=top + y * scale, width=w * scale, height=h * scale)

    return dict(width=width, height=height, deviceScaleFactor=dpr, phase="waiting", motion="full",
                viewport=dict(width=width, height=height, dpr=dpr), overflow=dict(width=width, height=height),
                surface=dict(x=0, y=0, width=width, height=height), intrinsic=dict(width=380, height=351),
                brand=box(380, 351, 0), scale=scale, fonts=dict(cn=44, en=17.5), loadingSlot=54,
                resources=dict(iconLoaded=True, stylesheetLoaded=True, rendererInitialized=True),
                boxes={"mark": box(132, 132, 0), "caption": box(240, 111, 156), "cn-name": box(106, 49, 156),
                       "wordmark": box(128, 24, 213), "subtitle": box(240, 18, 249), "wait": box(320, 54, 297),
                       "wait-track": box(320, 32, 297), "wait-telemetry": box(180, 18, 333)})


def startup_evidence(app):
    """Complete the shared current_reports journey, leaving capture declarations intact."""
    app["checks"].update(installedReactWorkspaceOpened=True, installedEmbeddedAnalysisCaseLinked=True,
                         reactEmptyCaseImportEntry=True, installedMinimumWorkspaceToolsAndSingleTableScroll=True)
    app["workspaceEntry"] = dict(publicRedirectPreservedCase=True, embeddedCasesSurface=True, caseSelectionLinked=True)
    app["titlebar"]["embeddedAnalysis"] = dict(sameCase=True, returnedToGraph=True)
    app["titlebar"]["analysis"] = dict(
        nativeClose=dict(schemaVersion=1, status="passed", failedCheck=None, processBound=True,
                         interaction=dict(CloseButtonClicked=True, WindowClosedObserved=True)),
        lifetimeCoupling=dict(analysisBodyGone=True, analysisCaptionGone=True, primaryBodyAlive=True,
                              primaryCaptionAlive=True))
    startup = app["startup"]
    viewports = [(1440, 880), (1302, 604), (960, 580), (960, 440), (683, 284)]
    startup["waiting"].update(simulatedCssViewportOnly=True, actualSystemDpiValidated=False,
                              matrix=[startup_layout(w, h, dpr) for w, h in viewports for dpr in (1, 1.25, 1.5, 2)])
    native = startup["nativeWindows"]

    def window(width, height):
        # 125% DPI, with the invisible resize frame outside the Electron bounds.
        bounds = dict(x=10, y=0, width=width * 5 // 4, height=height * 5 // 4)
        return dict(schemaVersion=1, status="passed", failedCheck=None, processBound=True,
                    scaleFactor=1.25, dpi=120, minimized=False, maximized=False, normalizationAvailable=True,
                    workArea=dict(x=0, y=0, width=2400, height=1300),
                    window=dict(x=0, y=0, width=bounds["width"] + 20, height=bounds["height"] + 10),
                    frameInsets=dict(left=10, top=0, right=10, bottom=10),
                    minTrack=dict(width=1620, height=910), electronMinTrack=dict(width=1600, height=900),
                    client=bounds.copy(), electronWindow=bounds)

    normal = dict(width=1440, height=808, dpr=1.25)
    small = dict(width=1280, height=720, dpr=1.25)
    native.update(initial=window(1440, 808), minimum=window(1280, 720), restored=window(1440, 808),
                  initialClient=normal.copy(), minimumClient=small.copy(), expectedInitialSource="saved",
                  expectedInitialDip=dict(width=1440, height=808, minWidth=1280, minHeight=720),
                  expectedInitialMaximized=False, clientChromeInsetDip=0,
                  clientMeasurements=[normal.copy(), small, normal])
    for name in ("minimum", "restored"):
        measurement = native[name]
        measurement["readback"] = {key: deepcopy(value) for key, value in measurement.items()
                                   if key not in ("schemaVersion", "status", "failedCheck", "processBound")}
    # The CDP stream appends the handoff to the last waiting observation. Keep
    # sample 2 as the midpoint for the shared mutation tests.
    obs = startup["completion"]["observation"]
    obs["installedAt"] = 500
    frames = obs["samples"]
    frames[:2] = [dict(frames[0], time=2200, phase="waiting", progress=.5), frames[0]]
    frames.insert(-1, dict(frames[-1], time=4420, exitOpacity=.7))
    startup["waiting"]["waiting"] = dict(initialOpaqueObserved=True, initialOpaqueCoverage="early-attach",
                                         finalBackdropOpacity=1, finalProgress=.5, reducedMotion=False)


@cache
def _generated_receipt(platform=None):
    # As in test-windows-installer.ps1, run the generator in a fresh interpreter.
    # Importing app here would change openpyxl's XML writer via OPENPYXL_LXML.
    env = {key: value for key, value in os.environ.items() if key != "OPENPYXL_LXML"}
    env.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    command = [sys.executable, "scripts/windows_import_fixtures.py"]
    if platform:
        # Change only zipfile's choice of the central-directory host byte.
        command = [sys.executable, "-c", """
import sys, types, zipfile
from scripts.windows_import_fixtures import main
zipfile.sys = types.SimpleNamespace(platform=sys.argv.pop(1))
main()
""", platform]
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([*command, "--output-dir", folder], cwd=ROOT, env=env, capture_output=True, check=True)
        receipt = json.loads((Path(folder) / "fixture-receipt.json").read_bytes())
        generator = (ROOT / "scripts/windows_import_fixtures.py").read_bytes()
        lock = (ROOT / "requirements-dev.lock").read_bytes()
        assert receipt["generatorSha256"] == hashlib.sha256(generator).hexdigest()
        assert receipt["developmentLockSha256"] == hashlib.sha256(lock).hexdigest()
        for name, version in receipt["versions"].items():
            assert f"\n{name}=={version} ".encode() in lock
        assert len(receipt["files"]) == 12
        for item in receipt["files"]:
            data = (Path(folder) / item["name"]).read_bytes()
            assert (item["bytes"], item["sha256"]) == (len(data), hashlib.sha256(data).hexdigest())
    return receipt


def format_fixture_evidence(platform=None):
    """Use the actual 12 inputs without carrying local paths into the synthetic report."""
    receipt = deepcopy(_generated_receipt(platform))
    return dict(fixtureVersions=receipt["versions"], fixtureFiles=receipt["files"],
                developmentLockSha256=receipt["developmentLockSha256"], generatorSha256=receipt["generatorSha256"])


@pytest.fixture
def installed_reports():
    from test_candidate_recheck import current_reports, synthetic_baseline
    baseline = synthetic_baseline("0.2.1")
    reports = current_reports(baseline, CURRENT_SHA256, 1234, "b" * 64)
    values = {key: json.loads(data) for key, data in reports.items() if key.endswith(".json")}
    formats = values["fresh-standard-user/installed-formats-smoke.json"]
    backend = {name: formats[name] for name in ("backendExecutableSha256", "backendManifestSha256")}

    def verify(prefix=""):
        def read(name):
            return values[prefix + name]

        if prefix == "fresh-standard-user/":
            return upgrade_baseline.validate_fresh_account(read, baseline, CURRENT_SHA256, 1234, backend=backend)
        return upgrade_baseline.validate_upgrade_account(read, baseline, CURRENT_SHA256, 1234,
                                                        standard=bool(prefix), private_update=False)

    return values, verify


def test_startup_matrix_matches_installed_probe(installed_reports):
    _, verify = installed_reports
    _, app = verify()
    stage = app["startup"]["waiting"]
    last = stage["matrix"][-1]
    # Legitimate fractional CSS geometry, scroll rounding and measured DPR drift.
    last["surface"].update(x=-.25, height=283.75)
    last["viewport"]["dpr"] = 1.9995
    last["overflow"]["height"] = 285
    last["boxes"]["wordmark"]["y"] += .4
    last["scale"] = round(last["scale"], 5)
    verify()
    script = """
    const assert = require('node:assert/strict');
    const {assertLayout, VIEWPORTS, DEVICE_SCALES} = require('./desktop/tests/installed-startup-journey.cjs');
    const matrix = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
    let reference, i = 0;
    for (const [width, height] of VIEWPORTS) for (const dpr of DEVICE_SCALES) {
      const row = matrix[i++];
      assert.deepEqual([row.width, row.height, row.deviceScaleFactor], [width, height, dpr]);
      const result = assertLayout(row, {width, height, dpr, reference});
      reference ||= result;
    }
    assert.equal(i, matrix.length);
    const last = matrix.at(-1);
    for (const change of [v => v.resources.iconLoaded = false, v => v.overflow.width += 60,
                          v => v.surface.height -= 44, v => v.boxes.wordmark.y += 4]) {
      const row = structuredClone(last);
      change(row);
      assert.throws(() => assertLayout(row, {width:683, height:284, dpr:2, reference}), /STARTUP_/);
    }
    """
    subprocess.run(["node", "-e", script], cwd=ROOT, input=json.dumps(stage["matrix"]), text=True, check=True)


@pytest.mark.parametrize("field,wrong", [
    ("phase", "complete"), ("deviceScaleFactor", 1.5), ("viewport.width", 684), ("viewport.dpr", 1.998),
    ("resources.stylesheetLoaded", 1), ("resources.rendererInitialized", False), ("overflow.height", 286),
    ("surface.x", 2), ("surface.width", 1366), ("scale", 1.12), ("intrinsic.width", 381),
    ("brand.y", 12), ("boxes.mark.height", 132), ("boxes.wordmark.y", 168), ("boxes.cn-name", None),
    ("boxes.wait-telemetry.x", False), ("fonts.cn", 38), ("fonts.en", 18), ("loadingSlot", 0),
])
def test_startup_matrix_rejects_bad_measurement(installed_reports, field, wrong):
    from test_candidate_recheck import change_report
    values, verify = installed_reports
    stage = values["fresh-standard-user/native-installed-app-smoke.json"]["startup"]["waiting"]
    change_report(stage["matrix"][-1], field, wrong)
    with pytest.raises(ValueError, match="startup"):
        verify("fresh-standard-user/")


def test_startup_matrix_requires_each_combination_once(installed_reports):
    _, verify = installed_reports
    _, app = verify()
    stage = app["startup"]["waiting"]
    rows = stage["matrix"]
    for invalid in (rows[:-1], rows + rows[:1], rows[:-1] + rows[:1]):
        stage["matrix"] = invalid
        with pytest.raises(ValueError, match="startup"):
            verify()


def test_format_generator_receipts(installed_reports):
    values, verify = installed_reports
    report = values["fresh-standard-user/installed-formats-smoke.json"]
    lock = (ROOT / "requirements-dev.lock").read_bytes().replace(b"\r\n", b"\n")
    for platform, data in (("win32", lock.replace(b"\n", b"\r\n")), ("linux", lock)):
        receipt = format_fixture_evidence(platform)
        report.update(receipt, developmentLockSha256=hashlib.sha256(data).hexdigest())
        report["fixtureFiles"].reverse()
        verify("fresh-standard-user/")
    def archive(files):
        return next(item for item in files if item["name"] == "formats.zip")

    archive(report["fixtureFiles"]).update(archive(format_fixture_evidence("win32")["fixtureFiles"]))
    with pytest.raises(ValueError, match="fixtureFiles"):
        verify("fresh-standard-user/")


@pytest.mark.parametrize("field,wrong", [
    ("brandPresent", False), ("brandVisible", False), ("captionOpacity", 0), ("waitOpacity", .4),
    ("brandOpacity", .8), ("brand.x", 528), ("mark.y", 305), ("mark.width", 127),
    ("caption.x", 602), ("wait.y", 605), ("time", 3700),
])
def test_handoff_replays_installed_renderer_assertions(installed_reports, field, wrong):
    from test_candidate_recheck import change_report
    values, verify = installed_reports
    _, app = verify()
    obs = app["startup"]["completion"]["observation"]
    change_report(obs["samples"][2], field, wrong)
    # Run the actual JS producer's assertion on both the reference and the counterexample.
    script = """
    const {assertHandoffObservation} = require('./desktop/tests/installed-startup-journey.cjs');
    const [ok, bad] = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
    assertHandoffObservation(ok, {targetGone:true});
    require('node:assert/strict').throws(() => assertHandoffObservation(bad, {targetGone:true}), /STARTUP_HANDOFF/);
    """
    good = values["standard-user/native-installed-app-smoke.json"]["startup"]["completion"]["observation"]
    subprocess.run(["node", "-e", script], cwd=ROOT, input=json.dumps([good, obs]), text=True, check=True)
    with pytest.raises(ValueError):
        verify()


@pytest.mark.parametrize("field,wrong", [
    ("workspaceEntry.caseSelectionLinked", False), ("workspaceEntry.publicRedirectPreservedCase", 1),
    ("workspaceEntry.embeddedCasesSurface", None), ("checks.installedReactWorkspaceOpened", None),
    ("checks.installedEmbeddedAnalysisCaseLinked", None), ("titlebar.embeddedAnalysis.sameCase", False),
    ("startup.nativeWindows.initial.status", "failed"), ("startup.nativeWindows.minimum.processBound", False),
    ("startup.nativeWindows.minimum.failedCheck", "nativeWindowResize"),
    ("startup.nativeWindows.minimum.readback.client.width", 1601),
    ("startup.nativeWindows.restored.status", "unavailable"), ("startup.nativeWindows.minimum", None),
    ("startup.nativeWindows.minimum.electronWindow.width", 1595),
    ("startup.nativeWindows.clientMeasurements.2.dpr", 1.5),
    ("startup.nativeWindows.initial.fallback", True), ("titlebar.nativeClose.fallback", "window.close"),
    ("titlebar.analysis.nativeClose.status", "failed"), ("titlebar.analysis.lifetimeCoupling.primaryBodyAlive", False),
    ("startup.completion.observation.samples.0.brandVisible", False),
    ("startup.completion.observation.samples.0.progress", .1),
    ("startup.waiting.waiting.finalProgress", .6),
])
def test_startup_evidence_cannot_contradict_passed_checks(installed_reports, field, wrong):
    from test_candidate_recheck import change_report
    _, verify = installed_reports
    for prefix in ("standard-user/", "fresh-standard-user/"):
        _, app = verify(prefix)
        change_report(app, field, wrong)
        with pytest.raises(ValueError):
            verify(prefix)


@pytest.mark.parametrize("field,wrong", [
    ("fixtureVersions.duckdb", "1.5.6"), ("fixtureVersions.openpyxl", None), ("fixtureVersions.xlwt", "1.2.0"),
    ("developmentLockSha256", "0" * 64), ("fixtureFiles", []), ("fixtureFiles.0.bytes", 0),
    ("fixtureFiles.1.bytes", 704), ("fixtureFiles.0.name", "chain.csv"), ("fixtureFiles.6.sha256", "a" * 64),
    ("fixtureFiles.11.name", "../typed-controls.xls"), ("generatorSha256", "0" * 64), ("generatorSha256", None),
])
def test_fresh_requires_exact_generator_inputs(installed_reports, field, wrong):
    from test_candidate_recheck import change_report
    values, verify = installed_reports
    verify("fresh-standard-user/")
    change_report(values["fresh-standard-user/installed-formats-smoke.json"], field, wrong)
    with pytest.raises(ValueError):
        verify("fresh-standard-user/")


def test_handoff_uses_raf_clock_and_preserves_legal_fallbacks(installed_reports):
    _, verify = installed_reports
    _, app = verify()
    startup = app["startup"]
    completion = startup["completion"]
    waiting, *frames = completion["observation"]["samples"]
    # No complete frame, the callback ran late and the child uses brand opacity.
    for frame in frames[1:]:
        frame.pop("contentOpacity")
        frame.update(source="raf", rafTime=frame["time"], time=frame["time"] + 420)
    verify()
    # Reduced motion fades the parent. A disposed final group is allowed only
    # after the handoff, and the reduced path does not use a veil mask.
    waiting["motion"] = "reduce"
    startup["waiting"]["waiting"]["reducedMotion"] = True
    completion["observation"]["samples"] = [waiting] + [
        dict(frames[0], time=3000 + ms, motion="reduce", exitOpacity=opacity, veilMasked=False,
             phase="complete" if ms == 140 else "handoff", brandVisible=ms < 140)
        for ms, opacity in [(0, 1), (35, .917), (70, .5), (105, .083), (140, 0)]
    ]
    completion["handoff"].update(reducedMotion=True, expectedDurationMs=140, observedSpanMs=140,
                                  lastObservedOpacity=0, completePhaseObserved=True)
    verify()
    completion["observation"]["samples"][2]["exitOpacity"] = .6
    with pytest.raises(ValueError, match="curve"):
        verify()


def test_saved_maximized_startup_restores_before_resizing(installed_reports):
    _, verify = installed_reports
    _, app = verify()
    native = app["startup"]["nativeWindows"]
    restored = native["initial"]
    restored["interaction"] = app["presentationMemory"]["restored"]["nativeRestore"]
    initial = dict(restored, maximized=True, normalizationAvailable=False, frameInsets=None,
                   electronWindow=None, electronMinTrack=None, client=restored["workArea"],
                   window=dict(x=-10, y=0, width=2420, height=1310))
    initial.pop("interaction")
    viewport = dict(width=1920, height=1040, dpr=1.25)
    native.update(expectedInitialMaximized=True, initial=initial, normalRestored=restored,
                  normalRestoredClient=native["initialClient"], initialClient=viewport)
    native["clientMeasurements"].insert(0, viewport)
    native["clientMeasurements"][-1]["width"] += 2
    verify()
    native["normalRestored"]["status"] = "unavailable"
    with pytest.raises(ValueError, match="normalRestored"):
        verify()


def test_only_analysis_close_can_use_the_declared_fallback(installed_reports):
    _, verify = installed_reports
    _, app = verify()
    reason = "INPUT_DESKTOP_UNAVAILABLE"
    close = dict(schemaVersion=1, status="unavailable", failedCheck="nativeCaptionInteraction",
                 processBound=True, failureCode=reason, reason=reason,
                 fallback="window.close-on-owning-local-shell; not a native button click")
    app["titlebar"]["analysis"]["nativeClose"] = close
    verify()
    app["titlebar"]["nativeClose"] = close
    with pytest.raises(ValueError, match="native close"):
        verify()
    close["reason"] = "OWNED_WINDOW_COUNT"
    with pytest.raises(ValueError, match="analysis close fallback"):
        verify()


@pytest.fixture
def current_lifecycle(tmp_path):
    from scripts import candidate_recheck
    from test_candidate_recheck import COMMIT, current_reports, make_artifact, rebind_original, verify
    from test_release_evidence import bind_llama

    artifact = make_artifact(tmp_path, "0.2.1")
    root, out = artifact["base"], tmp_path / "recheck"
    manifest, _, _ = bind_llama(root)
    app_name = "native-installed-app-smoke.json"
    for folder, run, attempt in ((root, "123", "1"), (out, "999", "2")):
        reports = current_reports(artifact["baseline"], artifact["sha"], artifact["bytes"],
                                    manifest["nativeManifestSha256"], run=run, attempt=attempt)
        for name, content in reports.items():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    manifest["installedAppReportSha256"] = candidate_recheck.digest(root / app_name)
    rebind_original(root, manifest)
    source = verify(artifact, "0.2.1")
    source.update(sourceRun="123", sourceAttempt="1", sourceCommit=COMMIT,
                  testRun="999", testAttempt="2", testCommit=COMMIT)
    return out, source


def test_recheck_replays_before_accepting_fresh_and_upgrade_reports(current_lifecycle):
    from scripts import candidate_recheck
    from test_candidate_recheck import change_report, rebind_original

    out, source = current_lifecycle
    root = Path(source["evidenceRoot"])
    manifest = candidate_recheck.read_json(root / "windows-candidate.json")
    app_name = "native-installed-app-smoke.json"
    formats = root / "fresh-standard-user/installed-formats-smoke.json"
    assert candidate_recheck.collect_reports(out, source)
    for path, key, wrong, reason in (
        (root / "standard-user" / app_name, "workspaceEntry.caseSelectionLinked", False, "caseSelectionLinked"),
        (root / "standard-user" / app_name, "startup.nativeWindows.minimum.status", "failed", "minimum"),
        (formats, "fixtureVersions.duckdb", "1.5.6", "fixtureVersions"),
        (formats, "fixtureFiles.0.bytes", 0, "fixtureFiles"),
    ):
        second = out / path.relative_to(root)
        originals = {item: item.read_bytes() for item in (path, second)}
        for item, data in originals.items():
            changed = json.loads(data)
            change_report(changed, key, wrong)
            item.write_text(json.dumps(changed))
        rebind_original(root, manifest)
        with pytest.raises(ValueError, match=reason):
            candidate_recheck.verify_artifact(root, "0.2.1", source["targetSha256"], source["targetBytes"],
                                              source["upgradeBaseline"], origin=source)
        with pytest.raises(ValueError, match=reason):
            candidate_recheck.collect_reports(out, source)
        for item, data in originals.items():
            item.write_bytes(data)


def test_published_upgrade_checks_workbench_after_update(published_upgrade):
    from scripts import candidate_recheck
    root, baseline, digest, size = published_upgrade

    def verify():
        candidate_recheck.verify_upgrade_reports(root, baseline, digest, size, production_update=True)

    verify()
    path = root / "standard-user/native-installed-app-smoke.json"
    app = candidate_recheck.read_json(path)
    del app["checks"]["installedReactWorkspaceOpened"]
    path.write_text(json.dumps(app))
    with pytest.raises(ValueError, match="installedReactWorkspaceOpened"):
        verify()


@pytest.mark.parametrize("fault,reason", [
    (None, None),
    (("standard", "native-installed-app-smoke.json", "startup.completion.observation.samples.2.brandVisible", False),
     "child fade"),
    (("main", "native-installed-app-smoke.json", "workspaceEntry.caseSelectionLinked", False), "caseSelectionLinked"),
    (("fresh", "installed-formats-smoke.json", "developmentLockSha256", "0" * 64), "development lock"),
    (("fresh", "installed-formats-smoke.json", "fixtureFiles", []), "fixtureFiles"),
])
def test_private_update_and_fresh_archive_recheck_inputs(release_candidate, tmp_path, fault, reason):
    import test_fresh_release_evidence as fixtures
    from scripts import release_evidence
    from test_release_evidence import RUN, SOURCE, bind_llama

    base, installer, _ = fixtures.fresh_candidate(release_candidate, version="0.2.1", update=True, fault=fault)
    bind_llama(base)
    output = tmp_path / "archive"
    args = dict(tag="v0.2.1", source_commit=SOURCE, source_run=RUN, source_attempt="1", installer=installer)
    if fault:
        with pytest.raises(ValueError, match=reason):
            release_evidence.prepare_evidence(base, output, **args)
    else:
        manifest = release_evidence.prepare_evidence(base, output, **args)
        assert release_evidence.verify_evidence(output) == manifest
