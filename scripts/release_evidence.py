"""Create and independently verify a local, public-only Windows evidence archive.

No Git or network operations are performed here.  Callers publish the verified
directory to the dedicated evidence branch before changing Release assets.
"""
from pathlib import Path, PurePosixPath
import hashlib
import json
import re
import shutil
import stat
import struct
import tempfile
import zipfile
import zlib

if __package__:
    from . import upgrade_baseline
else:
    import upgrade_baseline


REPO = "Eysn0130/FundsTrace"
HOST_REPORT = "packaged-host-resources.json"
HOST_ARCHIVE = "build/desktop/electron/win-unpacked/resources/app.asar"
HOST_CHECKS = {"exactHostAllowlist", "packageIdentity", "sourceHashes", "preferencesAndPreloadIncluded"}
HOST_ICONS = {"assets/icon.png", "assets/icon.ico"}
EVIDENCE_FILES = {
    "build-manifest.json": "backend/funds-trace-backend/build-manifest.json",
    HOST_REPORT: HOST_REPORT,
    "windows-candidate.json": "windows-candidate.json",
    "windows-candidate.sha256": "windows-candidate.sha256",
    "native-installed-app.png": "native-installed-app.png",
    "native-installed-app.graph.png": "native-installed-app.graph.png",
    "standard-user-compatibility.zip": "standard-user-compatibility.zip",
    "release-verification.json": "release-verification.json",
    "native-backend-smoke.json": "native-backend-smoke.json",
    "native-installer-smoke.json": "native-installer-smoke.json",
    "native-installed-app-smoke.json": "native-installed-app-smoke.json",
    "native-import-recovery-smoke.json": "native-import-recovery-smoke.json",
}
STANDARD_FILES = {
    "compatibility.json", "native-import-recovery-smoke.json",
    "native-installed-app-smoke.json", "native-installed-app.graph.png",
    "native-installed-app.png", "native-installer-smoke.json",
    "standard-user-environment.json",
}
FRESH_ARCHIVE = "fresh-user-compatibility.zip"
UPDATE_ARCHIVE = "update-user-compatibility.zip"
UPDATE_REPORTS = {"native-prior-presentation-baseline.json", "native-production-update.json"}
FRESH_REPORTS = {"fresh-startup-smoke.json", "installed-formats-smoke.json"}
CANDIDATE_REPORTS = {
    "nativeManifestSha256": "build-manifest.json",
    "hostResourcesReportSha256": HOST_REPORT,
    "smokeReportSha256": "native-backend-smoke.json",
    "installerReportSha256": "native-installer-smoke.json",
    "installedAppReportSha256": "native-installed-app-smoke.json",
    "importRecoveryReportSha256": "native-import-recovery-smoke.json",
}
ICON_REPORT = "native-icon-resources.json"
LLAMA_RECEIPT = "llama-receipt.json"
LLAMA_ROOT = "build/desktop/electron/win-unpacked/resources/llama/"
LLAMA_CRT = {"msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"}
TASKBAR_SCREENSHOT = "native-installed-app.taskbar.png"
APP_SCREENSHOTS = {name for name in EVIDENCE_FILES if name.endswith(".png")}
UPDATE_SCREENSHOTS = {
    "native-installed-app.update-downloading.png", "native-installed-app.update-ready.png",
}
STARTUP_RENDERER_SCREENSHOTS = {
    "normal": "native-installed-app.startup-normal.png",
    "minimum": "native-installed-app.startup-minimum.png",
    "small": "native-installed-app.startup-small.png",
}
STARTUP_NATIVE_SCREENSHOTS = {
    "initialCapture": "native-installed-app.startup-native-default.png",
    "minimumCapture": "native-installed-app.startup-native-minimum.png",
}
OPTIONAL_EVIDENCE_FILES = {name: name for name in (
    {ICON_REPORT, LLAMA_RECEIPT, TASKBAR_SCREENSHOT, FRESH_ARCHIVE, UPDATE_ARCHIVE} | UPDATE_SCREENSHOTS
    | set(STARTUP_RENDERER_SCREENSHOTS.values()) | set(STARTUP_NATIVE_SCREENSHOTS.values()))}
TASKBAR_UNAVAILABLE_REASONS = {"SHELL_TASKBAR_UNAVAILABLE", "TASKBAR_CAPTURE_FAILED"}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _json_value(value):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            _require(key not in result, f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    return json.loads(value.decode("utf-8-sig"), object_pairs_hook=unique)


def _json(path):
    return _json_value(path.read_bytes())


def _relative(value):
    _require(isinstance(value, str) and value and "\\" not in value and "\0" not in value, "Invalid relative path")
    path = PurePosixPath(value)
    _require(not path.is_absolute() and path.as_posix() == value
             and all(part not in {".", ".."} and ":" not in part for part in path.parts),
             "Unsafe or noncanonical relative path")
    return path


def _regular(root, relative):
    path = root
    _require(root.is_dir() and not root.is_symlink(), "Evidence root must be a real directory")
    parts = _relative(relative).parts
    for part in parts:
        path = path / part
        _require(not path.is_symlink(), f"Symlink is not allowed: {relative}")
    _require(path.is_file() and stat.S_ISREG(path.stat().st_mode), f"Missing regular file: {relative}")
    return path


_TAG = re.compile(r"v0\.([1-9]\d*)\.(0|[1-9]\d*)")


def _version(tag):
    """(0, minor, patch) of a stable v0.x tag; evidence gates compare these."""
    match = _TAG.fullmatch(tag) if isinstance(tag, str) else None
    _require(match is not None, "Invalid release tag")
    return 0, int(match[1]), int(match[2])


def _identity(tag, source_commit, source_run):
    _version(tag)
    _require(isinstance(source_commit, str) and re.fullmatch(r"[0-9a-f]{40}", source_commit), "Invalid source commit")
    _require(isinstance(source_run, str) and re.fullmatch(r"[1-9]\d*", source_run), "Invalid source run")


def _installer(value, tag, *, manifest=False):
    _require(isinstance(value, dict), "Invalid installer metadata")
    expected = f"FundsTrace-{tag[1:]}-windows-x64-unsigned.exe"
    name_field = "name" if manifest else "path"
    expected_path = expected if manifest else f"build/desktop/electron/{expected}"
    _require(value.get(name_field) == expected_path, "Installer does not match release tag")
    _require(type(value.get("bytes")) is int and value["bytes"] > 0, "Invalid installer size")
    _require(_sha(value.get("sha256")), "Invalid installer digest")
    if manifest:
        _require(set(value) == {"name", "bytes", "sha256"}, "Unexpected installer metadata")
    return {"name": expected, "bytes": value["bytes"], "sha256": value["sha256"]}


def _checksums(path):
    sums = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line:
            continue
        _require("  " in line, "Invalid candidate checksum line")
        sha, name = line.split("  ", 1)
        _relative(name)
        _require(_sha(sha) and name.startswith("build/desktop/") and name not in sums,
                 "Invalid or duplicate candidate checksum")
        sums[name] = sha
    _require(sums, "Empty candidate checksums")
    return sums


def required_host_files(version, *, updater):
    """Versioned minimum. Transfer also checks optional modules against the selected Main source."""
    files = {"main.cjs", "backend.cjs", "host-policy.cjs", "preferences.cjs", "preload.cjs"}
    if updater:
        files.add("updates.cjs")
    release = _version("v" + version)
    if release >= (0, 1, 9):
        files.update(HOST_ICONS)
    if release >= (0, 1, 10):
        files.update({"startup.cjs", "window-shell.cjs", "titlebar/index.html", "titlebar/style.css",
                      "titlebar/renderer.js", "titlebar/preload.cjs", "startup/index.html", "startup/style.css",
                      "startup/renderer.js", "startup/preload.cjs", "LICENSE"})
    return files


def validate_host_report(host, version):
    """Check the verdict produced by desktop/tests/package-resources.cjs."""
    _require(isinstance(host, dict) and type(host.get("schemaVersion")) is int and host["schemaVersion"] == 1
             and host.get("version") == version and host.get("status") == "passed"
             and host.get("failedCheck") is None and host.get("failureCode") is None
             and _sha(host.get("appArchiveSha256")), "Invalid packaged host report")
    checks = host.get("checks")
    _require(isinstance(checks, dict) and HOST_CHECKS <= checks.keys()
             and all(value is True for value in checks.values()), "Missing or failed packaged host checks")
    files = host.get("hostFiles")
    _require(isinstance(files, dict) and all(_sha(value) for value in files.values()),
             "Invalid packaged host file list")
    for name in files:
        _relative(name)


def verify_host_archive(root, candidate, version, sums=None):
    """Tie the checked archive to the unique Windows payload path, even without win-unpacked."""
    if sums is None:
        sums = _checksums(_regular(root, "windows-candidate.sha256"))
    raw = _regular(root, HOST_REPORT).read_bytes()
    _require(hashlib.sha256(raw).hexdigest() == candidate.get("hostResourcesReportSha256")
             == sums.get("build/desktop/" + HOST_REPORT), "Packaged host report checksum mismatch")
    host = _json_value(raw)
    validate_host_report(host, version)
    _require(required_host_files(version, updater=True) <= host["hostFiles"].keys(),
             "Incomplete packaged host file list")
    records = [item for item in candidate["files"] if item["path"].casefold() == HOST_ARCHIVE]
    _require(len(records) == 1 and records[0]["path"] == HOST_ARCHIVE and records[0]["bytes"] > 0
             and [path for path in sums if path.casefold() == HOST_ARCHIVE] == [HOST_ARCHIVE]
             and host["appArchiveSha256"] == records[0]["sha256"] == sums[HOST_ARCHIVE],
             "Packaged host does not match resources/app.asar")


def _standard_contents(path):
    """Read only canonical, distinct regular ZIP members before interpreting reports."""
    contents = {}
    with zipfile.ZipFile(path) as archive:
        for item in archive.infolist():
            _require(item.orig_filename == item.filename and "\0" not in item.orig_filename,
                     "Unsafe standard-user ZIP member name")
            _relative(item.filename)
            mode = item.external_attr >> 16
            _require(not item.is_dir() and stat.S_IFMT(mode) in {0, stat.S_IFREG}
                     and not item.flag_bits & 1, "Unsafe standard-user ZIP member")
            _require(item.filename not in contents, "Duplicate standard-user ZIP member")
            contents[item.filename] = archive.read(item)
    return contents


def _icon_declaration(candidate, tag):
    _require(isinstance(candidate, dict) and isinstance(candidate.get("checks"), dict),
             "Invalid Windows candidate checks")
    has_check = "nativeIconResources" in candidate["checks"]
    has_digest = "iconResourcesReportSha256" in candidate
    _require(has_check == has_digest, "Native icon declaration must include its check and report digest")
    _require(_version(tag) < (0, 1, 9) or has_check,
             "This candidate version requires native icon evidence")
    if has_check:
        _require(candidate["checks"]["nativeIconResources"] == "passed"
                 and _sha(candidate["iconResourcesReportSha256"]), "Invalid native icon declaration")
    if "inAppUpdateFixture" in candidate:
        _require(type(candidate["inAppUpdateFixture"]) is bool, "Update fixture declaration must be boolean")
    return has_check


def _passed_icon_report(report, description, *, checks=(), mode=None):
    _require(isinstance(report, dict) and type(report.get("schemaVersion")) is int
             and report["schemaVersion"] == 1 and report.get("status") == "passed"
             and report.get("failedCheck") is None and report.get("failureCode") is None,
             f"Native icon report did not pass: {description}")
    if mode is not None:
        _require(report.get("mode") == mode, f"Native icon report mode mismatch: {description}")
    if checks:
        values = report.get("checks")
        _require(isinstance(values, dict) and all(values.get(name) == "passed" for name in checks)
                 and all(value == "passed" for value in values.values()),
                 f"Native icon checks did not pass: {description}")


def validate_executable_icon(report, description, executable_sha, ico_sha):
    _passed_icon_report(report, description)
    _require(_sha(executable_sha) and report.get("executableSha256") == executable_sha
             and _sha(ico_sha) and report.get("expectedIcoSha256") == ico_sha
             and report.get("selection") == "default-icon-index-0"
             and type(report.get("verifiedLanguageVariants")) is int and report["verifiedLanguageVariants"] > 0
             and isinstance(report.get("frames"), list) and report["frames"]
             and all(isinstance(frame, dict) and _sha(frame.get("sha256"))
                     and all(type(frame.get(key)) is int and frame[key] > 0 for key in ("width", "height", "bytes"))
                     for frame in report["frames"]),
             f"Executable icon evidence differs: {description}")


def validate_candidate_icons(candidate, report, sums, installer_sha):
    """Bind the original PE checks to the same installer and unpacked application."""
    _passed_icon_report(report, ICON_REPORT)
    path = "build/desktop/electron/win-unpacked/FundsTrace.exe"
    _require(isinstance(candidate.get("files"), list), "Missing candidate files")
    applications = [item for item in candidate["files"] if isinstance(item, dict) and item.get("path") == path]
    _require(candidate["checks"].get("nativeIconResources") == "passed"
             and _sha(candidate.get("iconResourcesReportSha256"))
             and candidate["iconResourcesReportSha256"] == sums.get("build/desktop/" + ICON_REPORT)
             and len(applications) == 1 and type(applications[0].get("bytes")) is int and applications[0]["bytes"] > 0
             and applications[0].get("sha256") == sums.get(path) and _sha(sums.get(path)), "Missing or inconsistent original icon evidence")
    application = report.get("application")
    ico_sha = application.get("expectedIcoSha256") if isinstance(application, dict) else None
    validate_executable_icon(application, "application", applications[0]["sha256"], ico_sha)
    validate_executable_icon(report.get("installer"), "installer", installer_sha, ico_sha)
    _require(upgrade_baseline.same_identity(report["installer"]["frames"], application["frames"]),
             "Installer and application icon frames differ")
    return application


def _validate_icon_pixels(report, description, minimum_windows=0):
    comparisons = report.get("iconComparisons")
    _require(isinstance(comparisons, list) and comparisons and all(
        isinstance(item, dict) and item.get("Matched") is True and _sha(item.get("ActualSha256"))
        and item["ActualSha256"] == item.get("ExpectedSha256") for item in comparisons
    ), f"Icon comparisons failed: {description}")
    if minimum_windows:
        count = report.get("visibleWindowCount")
        _require(type(count) is int and minimum_windows <= count <= len(comparisons),
                 f"Missing visible window icons: {description}")
    else:
        shortcuts = ("desktopShortcut", "startMenuShortcut")
        expected = sorted(f"{name}/shell-{size}" for name in shortcuts for size in ("small", "large"))
        bindings = report.get("pathBindings")
        _require(isinstance(bindings, dict) and all(isinstance(bindings.get(name), dict)
                 and bindings[name].get("targetFileMatch") is True
                 and bindings[name].get("iconLocationFileMatch", True) is True for name in shortcuts)
                 and all(isinstance(item.get("Source"), str) for item in comparisons)
                 and sorted(item["Source"] for item in comparisons) == expected,
                 f"Shortcut icon bindings differ: {description}")


def validate_account_icons(app, installer, account, application_icon=None):
    _require(isinstance(app, dict) and app.get("status") == "passed"
             and isinstance(app.get("checks"), dict)
             and all(app["checks"].get(name) is True for name in (
                 "installedWorkspaceWindowIcon", "installedAnalysisWindowIcon"))
             and all(value is True for value in app["checks"].values()),
             f"Installed application icon checks did not pass: {account}")
    _require(isinstance(installer, dict) and installer.get("status") == "passed"
             and isinstance(installer.get("checks"), dict)
             and all(installer["checks"].get(name) == "passed" for name in (
                 "installedExecutableIcons", "installedShortcutIcons"))
             and all(value == "passed" for value in installer["checks"].values()),
             f"Installed executable icon checks did not pass: {account}")
    resources = installer.get("iconResources")
    _require(isinstance(resources, dict) and set(resources) == {"FundsTrace.exe", "Uninstall FundsTrace.exe"},
             f"Installed executable icon reports are missing: {account}")
    for name, report in resources.items():
        if application_icon is None:
            _passed_icon_report(report, f"{account}/{name}")
        else:
            expected = application_icon["executableSha256"] if name == "FundsTrace.exe" else (
                report.get("executableSha256") if isinstance(report, dict) else None)
            validate_executable_icon(report, f"{account}/{name}", expected, application_icon["expectedIcoSha256"])
            _require(upgrade_baseline.same_identity(report["frames"], application_icon["frames"]),
                     f"Installed icon frames differ: {account}/{name}")
    _passed_icon_report(installer.get("shortcutIcons"), f"{account}/shortcuts", mode="shortcuts",
                        checks=("inputBinding", "nativeIconReader", "desktopShortcut", "startMenuShortcut"))
    if application_icon is not None:
        _validate_icon_pixels(installer["shortcutIcons"], f"{account}/shortcuts")
    for name, minimum in (("workspaceWindowIcons", 1), ("analysisWindowIcons", 2)):
        _passed_icon_report(app.get(name), f"{account}/{name}", mode="visibleWindowIcons",
                            checks=("inputBinding", "nativeIconReader", "installedProcessBinding", "visibleWindowIcons"))
        if application_icon is not None:
            _validate_icon_pixels(app[name], f"{account}/{name}", minimum)


def _taskbar_capture(app, *, required, account):
    _require(isinstance(app, dict), f"Invalid installed application report: {account}")
    window = app.get("workspaceWindowIcons")
    if not required and (not isinstance(window, dict) or "taskbarCapture" not in window):
        return None
    capture = window.get("taskbarCapture") if isinstance(window, dict) else None
    _require(isinstance(capture, dict), f"Taskbar capture report is missing: {account}")
    if capture.get("status") == "unavailable":
        _require(set(capture) == {"status", "reason"} and isinstance(capture["reason"], str)
                 and capture["reason"] in TASKBAR_UNAVAILABLE_REASONS,
                 f"Invalid unavailable taskbar capture report: {account}")
        return None
    _require(set(capture) == {"status", "width", "height", "sha256", "reviewed"}
             and capture.get("status") == "captured" and capture.get("reviewed") is False
             and type(capture.get("width")) is int and capture["width"] > 0
             and type(capture.get("height")) is int and capture["height"] > 0
             and _sha(capture.get("sha256")), f"Invalid taskbar capture report: {account}")
    return capture


def _startup_captures(app, tag, account):
    """Bind the v0.1.10 startup capture set to each installed account's report."""
    if _version(tag) < (0, 1, 10):
        return {}
    current = upgrade_baseline.dual_library(tag[1:])
    _require(isinstance(app, dict) and isinstance(app.get("startup"), dict),
             f"Startup report is missing: {account}")
    startup = app["startup"]
    waiting = startup.get("waiting")
    screenshots = waiting.get("screenshots") if isinstance(waiting, dict) else None
    _require(isinstance(screenshots, list) and len(screenshots) == len(STARTUP_RENDERER_SCREENSHOTS),
             f"Startup renderer capture declarations are missing: {account}")
    files = {}
    for capture in screenshots:
        _require(isinstance(capture, dict) and isinstance(capture.get("label"), str),
                 f"Invalid startup renderer capture declaration: {account}")
        label = capture["label"]
        _require(label in STARTUP_RENDERER_SCREENSHOTS and STARTUP_RENDERER_SCREENSHOTS[label] not in files
                 and capture.get("path") == STARTUP_RENDERER_SCREENSHOTS[label]
                 and capture.get("rendererSurfaceOnly") is True,
                 f"Invalid startup renderer capture declaration: {account}")
        if current:
            # The PNG and its declaration can be swapped together. Bind both to
            # the DPR 1 viewport selected for this label by the installed probe.
            _require((capture.get("width"), capture.get("height")) == upgrade_baseline.STARTUP_CAPTURE_SIZES[label]
                     and type(capture.get("deviceScaleFactor")) in (int, float) and capture["deviceScaleFactor"] == 1,
                     f"Unexpected startup PNG dimensions or DPR: {account}/{label}")
        files[capture["path"]] = capture
    native = startup.get("nativeWindows")
    _require(isinstance(native, dict), f"Startup native capture declarations are missing: {account}")
    for key, name in STARTUP_NATIVE_SCREENSHOTS.items():
        report = native.get(key)
        capture = report.get("screenshot") if isinstance(report, dict) else None
        _require(isinstance(capture, dict) and type(capture.get("captured")) is bool,
                 f"Invalid startup native capture declaration: {account}/{key}")
        if current:
            expected = ("passed", None) if capture["captured"] else ("unavailable", "nativeWindowCapture")
            _require((report.get("status"), report.get("failedCheck")) == expected
                     and report.get("processBound") is True and capture.get("reviewed") is False
                     and capture.get("source") == "native-window-screen-composite"
                     and (capture["captured"] or "sha256" not in capture),
                     f"Contradictory native startup capture: {account}/{key}")
        if capture["captured"]:
            _require(_sha(capture.get("sha256")), f"Invalid startup native capture digest: {account}/{key}")
            files[name] = capture
    return files


def account_screenshots(app, tag, account, *, private_update, icons=True):
    """Map required files to their fixed viewport or measured capture metadata."""
    files = dict.fromkeys(APP_SCREENSHOTS)
    if upgrade_baseline.dual_library(tag[1:]):
        # installed-app-smoke and installed-graph-journey capture these two
        # renderer surfaces under separate DPR 1 overrides, before clearing them.
        files["native-installed-app.png"] = dict(width=960, height=500)
        files["native-installed-app.graph.png"] = dict(width=1600, height=1000)
    files.update(_startup_captures(app, tag, account))
    if private_update:
        files.update(dict.fromkeys(UPDATE_SCREENSHOTS))
    taskbar = _taskbar_capture(app, required=icons, account=account)
    if taskbar is not None:
        files[TASKBAR_SCREENSHOT] = taskbar
    return files


def _png_rows(width, height, bits, interlace):
    # Adam7 passes each start on a new byte and each scanline has one filter byte.
    passes = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
              (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)) if interlace else ((0, 0, 1, 1),)
    for x, y, dx, dy in passes:
        columns = len(range(x, width, dx))
        if columns:
            for _ in range(y, height, dy):
                yield 1 + (columns * bits + 7) // 8


def validate_png(raw, name, capture=None):
    """Decode the entire PNG scanline stream with the transfer job's standard library."""
    error = f"Invalid PNG evidence: {name}"
    _require(raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) >= 33, error)
    data = memoryview(raw)
    offset = 8
    palette = started = ended = False
    decoder = zlib.decompressobj()
    remaining = 0
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        _require(end + 4 <= len(data) and re.fullmatch(rb"[A-Za-z]{2}[A-Z][A-Za-z]", kind)
                 and zlib.crc32(data[offset + 4:end]) == struct.unpack_from(">I", data, end)[0], error)
        content = data[offset + 8:end]
        if offset == 8:
            _require(kind == b"IHDR" and length == 13, error)
            w, h, depth, color, compression, filters, interlace = struct.unpack(">IIBBBBB", content)
            depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
            _require(0 < w < 2**31 and 0 < h < 2**31 and depth in depths.get(color, ())
                     and compression == filters == 0 and interlace in (0, 1), error)
            if capture is not None:
                _require(type(capture.get("width")) is int and type(capture.get("height")) is int
                         and (w, h) == (capture["width"], capture["height"]), f"PNG dimensions differ: {name}")
            rows = _png_rows(w, h, depth * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color], interlace)
        elif kind == b"PLTE":
            _require(not started and not palette and color not in (0, 4) and length % 3 == 0
                     and 0 < length <= 3 * (2**depth if color == 3 else 256), error)
            palette = True
        elif kind == b"IDAT":
            _require(not ended and (color != 3 or palette), error)
            started = True
            while content:
                try:
                    block = decoder.decompress(content, 65536)
                except zlib.error as exc:
                    raise ValueError(error) from exc
                _require(not decoder.unused_data, error)
                content = decoder.unconsumed_tail
                # All five PNG filters are reversible for arbitrary sample bytes.
                # Validate the filter and exact length of every decoded row.
                pos = 0
                while pos < len(block):
                    if not remaining:
                        remaining = next(rows, 0)
                        _require(remaining and block[pos] <= 4, error)
                    used = min(remaining, len(block) - pos)
                    pos += used
                    remaining -= used
        elif kind == b"IEND":
            _require(length == 0 and end + 4 == len(data) and started and decoder.eof
                     and not remaining and next(rows, None) is None, error)
            return
        else:
            _require(kind[:1].islower(), error)  # Unknown critical chunk.
            ended = started
        offset = end + 4
    raise ValueError(error)


def validate_screenshot(raw, name, capture, *, current):
    if capture is not None and "sha256" in capture:
        _require(hashlib.sha256(raw).hexdigest() == capture["sha256"], f"{name} capture checksum mismatch")
    if current:
        validate_png(raw, name, capture)


def standard_evidence_files(candidate, tag, app):
    """Return the exact public standard-user file set declared by these reports."""
    screenshots = account_screenshots(app, tag, "standard-user", icons=_icon_declaration(candidate, tag),
                                      private_update=candidate.get("inAppUpdateFixture") is True)
    return STANDARD_FILES | set(screenshots)


def fresh_declaration(candidate, tag):
    """New candidates declare fresh evidence; historical archives stay readable."""
    _require(isinstance(candidate, dict) and isinstance(candidate.get("checks"), dict),
             "Invalid Windows candidate checks")
    checks = candidate.get("checks", {})
    has_check = "freshInstallerLifecycle" in checks
    has_digest = "freshUserCompatibilitySha256" in candidate
    _require(has_check == has_digest, "Fresh declaration requires its check and report digest")
    _require(_version(tag) < (0, 1, 13) or has_check,
             "This candidate version requires fresh-user evidence")
    if has_check:
        _require(checks["freshInstallerLifecycle"] == "passed"
                 and _sha(candidate["freshUserCompatibilitySha256"]), "Invalid fresh-user declaration")
    return has_check


def fresh_evidence_files(candidate, tag, app):
    _require(fresh_declaration(candidate, tag), "Fresh-user evidence is not declared")
    # FreshInstallOnly is a separate lifecycle and never runs an update fixture.
    return standard_evidence_files({**candidate, "inAppUpdateFixture": False}, tag, app) | FRESH_REPORTS


def update_declaration(candidate, tag):
    """The account that updated inside the app, from the prior release and on to the next one."""
    _require(isinstance(candidate, dict) and isinstance(candidate.get("checks"), dict),
             "Invalid Windows candidate checks")
    has_check = "inAppUpdate" in candidate["checks"]
    _require(has_check == ("updateUserCompatibilitySha256" in candidate),
             "In-app update declaration requires its check and report digest")
    _require(_version(tag) < (0, 2, 1) or has_check, "This candidate version requires in-app update evidence")
    if has_check:
        _require(candidate["checks"]["inAppUpdate"] == "passed" and _sha(candidate["updateUserCompatibilitySha256"]),
                 "The in-app update check did not run in this build")
    return has_check


def update_evidence_files(candidate, tag, app, images):
    """images: the prior client's own screenshots, as candidate_recheck.verify_update_user returns them."""
    _require(update_declaration(candidate, tag), "In-app update evidence is not declared")
    return STANDARD_FILES | UPDATE_REPORTS | set(images) | set(account_screenshots(
        app, tag, "update-user", private_update=True, icons=_icon_declaration(candidate, tag)))


def _update_reports(candidate, summary, contents, installer, sums, application_icon):
    """Read the archived account with the rules that let its build pass."""
    try:
        from . import candidate_recheck
    except ImportError:
        import candidate_recheck
    version = summary["tag"][1:]
    identity = upgrade_baseline.lifecycle_identity(summary["sourceRun"], summary.get("sourceAttempt"),
                                                   summary["sourceCommit"], installer["sha256"])
    pair = candidate.get("upgradeBaseline")
    _require(isinstance(pair, dict), "Missing candidate upgrade baseline")
    baseline = upgrade_baseline.validate_baseline(
        {key: pair.get(key) for key in ("schemaVersion", "targetVersion", "prior")}, version)
    with tempfile.TemporaryDirectory(prefix="fundstrace-update-evidence-") as temporary:
        folder = Path(temporary)
        for name, value in contents.items():
            _require("/" not in name, "Unsafe update-user ZIP member name")
            (folder / name).write_bytes(value)
        images = candidate_recheck.verify_update_user(folder, baseline, installer["sha256"], installer["bytes"],
                                                      identity=identity, application_icon=application_icon)
    app = _json_value(contents["native-installed-app-smoke.json"])
    _require(set(contents) == update_evidence_files(candidate, summary["tag"], app, images),
             "Unexpected or missing update-user ZIP members")
    for name, value in contents.items():
        _require(hashlib.sha256(value).hexdigest() == sums.get("build/desktop/update-user/" + name),
                 f"Update-user original checksum mismatch: {name}")
    _require(candidate["updateUserCompatibilitySha256"] == sums.get("build/desktop/update-user/compatibility.json"),
             "Update-user candidate checksum mismatch")


def llama_declaration(candidate, tag):
    """The first shipped model runtime requires its own build receipt."""
    _require(isinstance(candidate, dict), "Invalid llama candidate")
    declared = "llamaRuntimeReceiptSha256" in candidate
    _require(_version(tag) < (0, 2, 1) or declared, "This candidate version requires llama evidence")
    if declared:
        _require(_sha(candidate["llamaRuntimeReceiptSha256"]), "Invalid llama receipt digest")
    return declared


def _crt_version(value):
    _require(isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", value),
             "Invalid llama CRT file version")
    return tuple(map(int, value.split(".")))


def verify_llama_receipt(candidate, raw, sums, *, pin=None):
    """Bind the public receipt to the packed runtime. Transfer also supplies the exact source pin."""
    digest = hashlib.sha256(raw).hexdigest()
    _require(candidate.get("llamaRuntimeReceiptSha256") == digest == sums.get("build/desktop/" + LLAMA_RECEIPT),
             "Candidate llama receipt checksum mismatch")
    try:
        report = _json_value(raw)
    except ValueError:
        raise ValueError("Invalid llama receipt JSON") from None
    _require(isinstance(report, dict) and set(report) == {"version", "pin_sha256", "archive", "crt", "files"}
             and type(report["version"]) is int and report["version"] == 1
             and _sha(report["pin_sha256"]) and _sha(report["archive"]), "Invalid llama receipt")
    crt, files = report["crt"], report["files"]
    _require(isinstance(crt, dict) and set(crt) == {"redist", "folder", "visualStudio", "minVersion"}
             and all(isinstance(value, str) for value in crt.values())
             and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", crt["redist"])
             and re.fullmatch(r"Microsoft\.VC[0-9]+\.CRT", crt["folder"])
             and re.fullmatch(r"18\.[0-9]+(?:\.[0-9]+)?", crt["visualStudio"]), "Invalid llama CRT source")
    minimum = _crt_version(crt["minVersion"])
    _require(isinstance(files, dict) and LLAMA_CRT | {"funds-trace-llama-server.exe"} <= files.keys(),
             "Missing llama runtime files")
    versions = set()
    expected = {}
    for name, entry in files.items():
        fields = {"bytes", "sha256", "crt", "version"} if name in LLAMA_CRT else {"bytes", "sha256"}
        _require(re.fullmatch(r"[A-Za-z0-9_-]+\.(?:exe|dll|txt)", name)
                 and isinstance(entry, dict) and set(entry) == fields
                 and type(entry["bytes"]) is int and entry["bytes"] > 0 and _sha(entry["sha256"]),
                 "Invalid public llama file metadata")
        if name in LLAMA_CRT:
            version = _crt_version(entry["version"])
            _require(entry["crt"] is True and version >= minimum, "Invalid llama CRT version")
            versions.add(version)
        expected[LLAMA_ROOT + name] = (entry["bytes"], entry["sha256"])
    _require(len(versions) == 1, "Mixed llama CRT file versions")
    _require(isinstance(candidate.get("files"), list), "Missing llama candidate file list")
    packed = {}
    for entry in candidate["files"]:
        _require(isinstance(entry, dict) and isinstance(entry.get("path"), str), "Invalid llama candidate file")
        path = entry["path"]
        if path.lower().startswith(LLAMA_ROOT):
            _require(path not in packed and type(entry.get("bytes")) is int, "Invalid or duplicate llama file")
            packed[path] = (entry["bytes"], entry.get("sha256"))
    _require(packed == expected, "Candidate llama runtime differs from receipt")
    _require({path: digest for path, digest in sums.items() if path.lower().startswith(LLAMA_ROOT)}
             == {path: item[1] for path, item in expected.items()}, "Original llama runtime checksum mismatch")

    if pin is not None:
        source = _json_value(pin)
        _require(report["pin_sha256"] == hashlib.sha256(pin).hexdigest()
                 and report["archive"] == source["archive"]["sha256"]
                 and crt["minVersion"] == source["crt"]["minVersion"]
                 and set(source["crt"]["files"]) == LLAMA_CRT
                 and set(files) == source["files"].keys() | LLAMA_CRT
                 and all(expected[LLAMA_ROOT + name] == (entry["bytes"], entry["sha256"])
                         for name, entry in source["files"].items()), "Source llama runtime pin mismatch")


def _lifecycle_reports(candidate, summary, evidence, standard, contents, installer, sums):
    """Verify the archived reports again, without trusting the transfer's verdict."""
    version = summary["tag"][1:]
    baseline = {"targetVersion": version}
    backend = None

    def fresh_report(name):
        return _json_value(contents[name])

    if upgrade_baseline.dual_library(version):
        identity = upgrade_baseline.lifecycle_identity(summary["sourceRun"], summary.get("sourceAttempt"),
                                                       summary["sourceCommit"], installer["sha256"])
        fresh_report = upgrade_baseline.lifecycle_reader(fresh_report, identity, "fresh-standard-user")
        backend = upgrade_baseline.format_backend(candidate, sums)
        pair = candidate.get("upgradeBaseline")
        _require(isinstance(pair, dict), "Missing candidate upgrade baseline")
        baseline = upgrade_baseline.validate_baseline(
            {key: pair.get(key) for key in ("schemaVersion", "targetVersion", "prior")}, version)
        _require(all(upgrade_baseline.same_identity(record.get("upgradeBaseline"), baseline)
                     and record.get("installerUpgradeFrom") == baseline["prior"]["version"]
                     for record in (candidate, summary)) and candidate["checks"].get("installerLifecycle") == "passed",
                 "Upgrade baseline or lifecycle differs from candidate")
        private = candidate.get("inAppUpdateFixture")
        _require(type(private) is bool, "Invalid update declaration")
        upgrade_baseline.validate_packaged_backend(candidate, _json(evidence / "native-backend-smoke.json"))
        updates = set()
        for account, read in ((False, lambda name: _json(evidence / name)),
                              (True, lambda name: _json_value(standard[name]))):
            read = upgrade_baseline.lifecycle_reader(read, identity, "standard-user" if account else "main")
            _, app = upgrade_baseline.validate_upgrade_account(
                read, baseline, installer["sha256"], installer["bytes"], standard=account, private_update=private)
            if private:
                updates.add(app["updateCycle"]["installerSha256"])
        _require(len(updates) <= 1, "Update installer differs between accounts")
    upgrade_baseline.validate_fresh_account(fresh_report, baseline, installer["sha256"], installer["bytes"], backend=backend)
    for name, value in contents.items():
        _require(hashlib.sha256(value).hexdigest() == sums.get("build/desktop/fresh-standard-user/" + name),
                 f"Fresh-user original checksum mismatch: {name}")
    _require(candidate["freshUserCompatibilitySha256"] == sums.get(
        "build/desktop/fresh-standard-user/compatibility.json"), "Fresh-user candidate checksum mismatch")


def _required_files(candidate, tag, app, installer, standard, fresh, *, root, installer_sha):
    """Use the same per-account declarations before copying and when reopening the archive."""
    icons = _icon_declaration(candidate, tag)
    current = upgrade_baseline.dual_library(tag[1:])
    private = candidate.get("inAppUpdateFixture") is True
    files = dict(EVIDENCE_FILES)
    if llama_declaration(candidate, tag):
        files[LLAMA_RECEIPT] = LLAMA_RECEIPT
    application = None
    if icons:
        files[ICON_REPORT] = ICON_REPORT
        if current:
            application = validate_candidate_icons(candidate, _json(_regular(root, ICON_REPORT)),
                                                   _checksums(_regular(root, "windows-candidate.sha256")), installer_sha)
        validate_account_icons(app, installer, "main", application)
    captures = account_screenshots(app, tag, "main", private_update=private, icons=icons)
    files.update({name: name for name in captures})

    def check_account(contents, account, required, update):
        _require(isinstance(contents, dict) and required <= set(contents), f"Missing {account} ZIP members")
        installed_app = _json_value(contents["native-installed-app-smoke.json"])
        if icons:
            validate_account_icons(installed_app, _json_value(contents["native-installer-smoke.json"]), account, application)
        images = account_screenshots(installed_app, tag, account, private_update=update, icons=icons)
        _require(set(contents) == required | set(images), f"Unexpected or missing {account} ZIP members")
        for name, capture in images.items():
            validate_screenshot(contents[name], f"{account}/{name}", capture, current=current)

    check_account(standard, "standard-user", STANDARD_FILES, private)
    if fresh_declaration(candidate, tag):
        check_account(fresh, "fresh-user", STANDARD_FILES | FRESH_REPORTS, False)
        files[FRESH_ARCHIVE] = FRESH_ARCHIVE
    if update_declaration(candidate, tag):
        files[UPDATE_ARCHIVE] = UPDATE_ARCHIVE
    return files, captures, icons


def _snapshot(snapshot, tag, installer, files):
    _require(isinstance(snapshot, dict) and snapshot.get("tag_name", snapshot.get("tagName")) == tag,
             "Original Release snapshot has another tag")
    _require(isinstance(snapshot.get("body"), str), "Original Release body is missing")
    assets = snapshot.get("assets")
    _require(isinstance(assets, list), "Original Release assets are missing")
    expected = {**files, installer["name"]: installer}
    _require(len(assets) == len(expected), "Original Release asset set is incomplete")
    seen = set()
    for asset in assets:
        _require(isinstance(asset, dict), "Invalid original Release asset")
        name = asset.get("name")
        _require(isinstance(name, str) and name in expected and name not in seen,
                 "Unexpected or duplicate original Release asset")
        seen.add(name)
        info = expected[name]
        _require(type(asset.get("size")) is int and asset["size"] == info["bytes"],
                 f"Original Release asset size mismatch: {name}")
        _require(asset.get("digest") == "sha256:" + info["sha256"],
                 f"Original Release asset digest mismatch: {name}")


def _readme(manifest):
    files = "\n".join(f"- [{item['path'].removeprefix('evidence/')}](./{item['path']})" for item in manifest["files"])
    installer = manifest["installer"]
    return (f"# FundsTrace {manifest['tag']} 验证归档\n\n"
            f"源码提交：`{manifest['sourceCommit']}`。\n\n"
            f"[原生 Windows 验证运行](https://github.com/{REPO}/actions/runs/{manifest['sourceRun']})。\n\n"
            f"安装包：`{installer['name']}`，{installer['bytes']} 字节；SHA-256：`{installer['sha256']}`。"
            "安装包保留在原 Release，本归档不复制安装包。\n\n"
            "证据来自 Windows Server 2022 自动化与合成案件，包含安装、升级和卸载保留数据检查。"
            "安装包未签名；这些结果不等于 Windows 10/11 实机、DPI、原生对话框或 SmartScreen 验收。\n\n"
            "归档文件的字节数与 SHA-256 记录在 [manifest.json](./manifest.json)。\n\n"
            f"{files}\n")


def prepare_evidence(base: Path, output: Path, *, tag: str, source_commit: str,
                     source_run: str, installer: dict, source_attempt: str | None = None,
                     release_snapshot: dict | None = None) -> dict:
    """Copy the public evidence set declared by this candidate into a new directory.

    The original files are copied byte-for-byte.  ``installer`` is the candidate
    manifest's path/bytes/sha256 entry; the executable itself is never copied.
    Invalid inputs raise ValueError, OSError or a JSON/ZIP decoding error.
    """
    base, output = Path(base), Path(output)
    _identity(tag, source_commit, source_run)
    installer = _installer(installer, tag)
    current = upgrade_baseline.dual_library(tag[1:])
    if current:
        upgrade_baseline.lifecycle_identity(source_run, source_attempt, source_commit, installer["sha256"])
    _require(not output.exists() and not output.is_symlink(), "Output directory must be new")
    _require(not output.parent.is_symlink() and output.parent.is_dir(), "Output parent must be a real directory")
    candidate = _json(_regular(base, EVIDENCE_FILES["windows-candidate.json"]))
    app = _json(_regular(base, EVIDENCE_FILES["native-installed-app-smoke.json"]))
    installed = _json(_regular(base, EVIDENCE_FILES["native-installer-smoke.json"]))
    standard = _standard_contents(_regular(base, EVIDENCE_FILES["standard-user-compatibility.zip"]))
    fresh = _standard_contents(_regular(base, FRESH_ARCHIVE)) if fresh_declaration(candidate, tag) else None
    required, _, _ = _required_files(candidate, tag, app, installed, standard, fresh,
                                     root=base, installer_sha=installer["sha256"])
    sources = {name: _regular(base, relative) for name, relative in required.items()}
    if LLAMA_RECEIPT in sources:
        receipt = sources.pop(LLAMA_RECEIPT).read_bytes()
        verify_llama_receipt(candidate, receipt, _checksums(sources["windows-candidate.sha256"]))
    for name, relative in OPTIONAL_EVIDENCE_FILES.items():
        _require(name in required or not ((base / relative).exists() or (base / relative).is_symlink()),
                 f"Undeclared public evidence source: {name}")
    _require(base.resolve() not in output.resolve().parents and output.resolve() not in base.resolve().parents,
             "Evidence output and source must be separate directories")
    output.mkdir()
    (output / "evidence").mkdir()
    if LLAMA_RECEIPT in required:
        (output / "evidence" / LLAMA_RECEIPT).write_bytes(receipt)
    for name, path in sources.items():
        shutil.copyfile(path, output / "evidence" / name)
    if release_snapshot is not None:
        (output / "evidence/release.original.json").write_text(
            json.dumps(release_snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    files = []
    for path in sorted((output / "evidence").iterdir()):
        files.append({"path": path.relative_to(output).as_posix(), "bytes": path.stat().st_size,
                      "sha256": _digest(path)})
    manifest = {"schemaVersion": 1, "tag": tag, "sourceCommit": source_commit,
                "sourceRun": source_run, "installer": installer, "files": files}
    if current:
        manifest["sourceAttempt"] = source_attempt
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "README.md").write_text(_readme(manifest), encoding="utf-8")
    return verify_evidence(output)


def verify_evidence(directory: Path) -> dict:
    """Verify the complete archive without consulting original files or network."""
    directory = Path(directory)
    manifest = _json(_regular(directory, "manifest.json"))
    _require(isinstance(manifest, dict) and isinstance(manifest.get("tag"), str), "Invalid evidence manifest")
    keys = {"schemaVersion", "tag", "sourceCommit", "sourceRun", "installer", "files"}
    if _version(manifest["tag"]) >= (0, 2, 1):
        keys.add("sourceAttempt")
    _require(set(manifest) == keys, "Invalid evidence manifest")
    _require(type(manifest["schemaVersion"]) is int and manifest["schemaVersion"] == 1, "Unsupported evidence schema")
    _identity(manifest["tag"], manifest["sourceCommit"], manifest["sourceRun"])
    installer = _installer(manifest["installer"], manifest["tag"], manifest=True)
    entries = manifest["files"]
    _require(isinstance(entries, list), "Invalid evidence file list")
    files = {}
    allowed = {"evidence/" + name for name in EVIDENCE_FILES}
    possible = allowed | {"evidence/" + name for name in OPTIONAL_EVIDENCE_FILES}
    optional = "evidence/release.original.json"
    for entry in entries:
        _require(isinstance(entry, dict) and set(entry) == {"path", "bytes", "sha256"}, "Invalid evidence file entry")
        relative = entry["path"]
        _relative(relative)
        _require(relative in possible | {optional} and relative not in files, "Unexpected or duplicate evidence path")
        _require(type(entry["bytes"]) is int and entry["bytes"] >= 0 and _sha(entry["sha256"]), "Invalid evidence file metadata")
        path = _regular(directory, relative)
        _require(path.stat().st_size == entry["bytes"] and _digest(path) == entry["sha256"],
                 f"Evidence checksum mismatch: {relative}")
        files[relative] = entry
    _require(allowed <= set(files), "Evidence file set is incomplete")
    evidence = directory / "evidence"
    candidate = _json(evidence / "windows-candidate.json")
    app = _json(evidence / "native-installed-app-smoke.json")
    installed = _json(evidence / "native-installer-smoke.json")
    standard = _standard_contents(evidence / "standard-user-compatibility.zip")
    fresh = _standard_contents(_regular(evidence, FRESH_ARCHIVE)) if fresh_declaration(candidate, manifest["tag"]) else None
    required, captures, icons = _required_files(candidate, manifest["tag"], app, installed, standard, fresh,
                                                root=evidence, installer_sha=installer["sha256"])
    allowed = {"evidence/" + name for name in required}
    _require(set(files) in (allowed, allowed | {optional}), "Unexpected or missing evidence files")
    if icons:
        report = _json(evidence / ICON_REPORT)
        _passed_icon_report(report, ICON_REPORT)
        for name in ("application", "installer"):
            _passed_icon_report(report.get(name), f"{ICON_REPORT}/{name}")
        _require(candidate["iconResourcesReportSha256"] == files["evidence/" + ICON_REPORT]["sha256"],
                 "Candidate icon resource report checksum mismatch")
    for name, capture in captures.items():
        validate_screenshot((evidence / name).read_bytes(), f"main/{name}", capture,
                            current=upgrade_baseline.dual_library(manifest["tag"][1:]))
    expected_paths = set(files) | {"manifest.json", "README.md", "evidence"}
    actual_paths = set()
    for path in directory.rglob("*"):
        _require(not path.is_symlink(), "Symlinks are not allowed in evidence")
        relative = path.relative_to(directory).as_posix()
        _require(relative in expected_paths, f"Unexpected archive entry: {relative}")
        actual_paths.add(relative)
    _require(actual_paths == expected_paths, "Archive entries are incomplete")
    _require(_regular(directory, "README.md").read_text(encoding="utf-8") == _readme(manifest), "Evidence README differs from manifest")
    summary = _json(evidence / "release-verification.json")
    _require(isinstance(candidate, dict) and isinstance(summary, dict), "Invalid candidate or release verification object")
    _require(type(candidate.get("schemaVersion")) is int and candidate["schemaVersion"] == 1
             and candidate.get("candidate") == "unsigned-installer"
             and candidate.get("platform") == "win32" and candidate.get("arch") == "x64", "Invalid Windows candidate")
    _require(isinstance(candidate.get("checks"), dict) and candidate["checks"]
             and all(value == "passed" for value in candidate["checks"].values()), "Windows candidate did not pass")
    for key in ("fileVersion", "productVersion"):
        value = candidate.get("executableVersion", {}).get(key)
        _require(isinstance(value, str) and value in {manifest["tag"][1:], manifest["tag"][1:] + ".0"}, "Candidate version mismatch")
    _require(summary.get("schemaVersion") == 1 and summary.get("status") == "passed", "Release verification did not pass")
    for key in ("tag", "sourceCommit", "sourceRun"):
        _require(summary.get(key) == manifest[key], f"Release verification {key} mismatch")
    if "sourceAttempt" in manifest:
        _require(summary.get("sourceAttempt") == manifest["sourceAttempt"], "Release verification sourceAttempt mismatch")
    _require(_installer(summary.get("installer"), manifest["tag"]) == installer, "Release verification installer mismatch")
    candidates = candidate.get("files")
    _require(isinstance(candidates, list), "Candidate files are missing")
    candidate_paths = set()
    for entry in candidates:
        _require(isinstance(entry, dict), "Invalid candidate file entry")
        relative = entry.get("path")
        _relative(relative)
        _require(relative.startswith("build/desktop/") and relative not in candidate_paths
                 and type(entry.get("bytes")) is int and entry["bytes"] >= 0 and _sha(entry.get("sha256")),
                 "Invalid or duplicate candidate file metadata")
        candidate_paths.add(relative)
    installer_entries = [item for item in candidates if isinstance(item, dict)
                         and str(item.get("path", "")).endswith("/" + installer["name"])]
    _require(len(installer_entries) == 1 and _installer(installer_entries[0], manifest["tag"]) == installer,
             "Candidate installer mismatch")
    sums = _checksums(evidence / "windows-candidate.sha256")
    if upgrade_baseline.dual_library(manifest["tag"][1:]):
        verify_host_archive(evidence, candidate, manifest["tag"][1:], sums)
    if LLAMA_RECEIPT in required:
        verify_llama_receipt(candidate, (evidence / LLAMA_RECEIPT).read_bytes(), sums)
    else:
        _require("build/desktop/" + LLAMA_RECEIPT not in sums
                 and not any(path.lower().startswith(LLAMA_ROOT) for path in candidate_paths | sums.keys()),
                 "Undeclared llama runtime evidence")
    installer_path = f"build/desktop/electron/{installer['name']}"
    _require(sums.get(installer_path) == installer["sha256"], "Installer candidate checksum mismatch")
    for name, source_path in required.items():
        if name not in {"windows-candidate.sha256", "standard-user-compatibility.zip", FRESH_ARCHIVE, UPDATE_ARCHIVE,
                        "release-verification.json"}:
            _require(sums.get("build/desktop/" + source_path) == files["evidence/" + name]["sha256"],
                     f"Original artifact checksum mismatch: {name}")
    for key, name in CANDIDATE_REPORTS.items():
        _require(candidate.get(key) == files["evidence/" + name]["sha256"], f"Candidate report checksum mismatch: {name}")
    zip_path = evidence / "standard-user-compatibility.zip"
    _require(_sha(summary.get("standardUserArchiveSha256"))
             and _digest(zip_path) == summary["standardUserArchiveSha256"], "Standard-user ZIP checksum mismatch")
    for name, value in standard.items():
        _require(hashlib.sha256(value).hexdigest() == sums.get("build/desktop/standard-user/" + name),
                 f"Standard-user original checksum mismatch: {name}")
    _require(candidate.get("standardUserCompatibilitySha256") == sums.get("build/desktop/standard-user/compatibility.json"),
             "Standard-user candidate checksum mismatch")
    if fresh is not None:
        _require(_sha(summary.get("freshUserArchiveSha256"))
                 and _digest(evidence / FRESH_ARCHIVE) == summary["freshUserArchiveSha256"],
                 "Fresh-user ZIP checksum mismatch")
        _lifecycle_reports(candidate, summary, evidence, standard, fresh, installer, sums)
    if UPDATE_ARCHIVE in required:
        path = _regular(evidence, UPDATE_ARCHIVE)
        _require(_sha(summary.get("updateUserArchiveSha256")) and _digest(path) == summary["updateUserArchiveSha256"],
                 "Update-user ZIP checksum mismatch")
        _update_reports(candidate, summary, _standard_contents(path), installer, sums,
                        _json(evidence / ICON_REPORT)["application"])
    if optional in files:
        _snapshot(_json(evidence / "release.original.json"), manifest["tag"], installer,
                  {name: files["evidence/" + name] for name in required})
    return manifest
