"""Archive verified Windows evidence, then upload only its installer to a draft.

This is a manually dispatched transfer, not a build or public-release operation.
GitHub's job token stays in gh's environment; no credentials enter reports.
"""
from pathlib import Path, PurePosixPath
import argparse
import ast
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
import subprocess
import tempfile
import zipfile

if __package__:
    from . import candidate_recheck
    from .release_evidence import llama_declaration, verify_llama_receipt
    from .build_desktop_backend import SOURCE_DOCUMENT_NAMES
    from .release_evidence import prepare_evidence, verify_evidence, standard_evidence_files, fresh_declaration, fresh_evidence_files
    from .upgrade_baseline import parse_baseline, validate_installer_identity
else:
    import candidate_recheck
    from release_evidence import llama_declaration, verify_llama_receipt
    from build_desktop_backend import SOURCE_DOCUMENT_NAMES
    from release_evidence import prepare_evidence, verify_evidence, standard_evidence_files, fresh_declaration, fresh_evidence_files
    from upgrade_baseline import parse_baseline, validate_installer_identity

REPO = "Eysn0130/FundsTrace"
EVIDENCE_BRANCH = "codex/release-evidence"
WINDOWS_RAR_RESOURCES = frozenset({
    "resources/rar-decoder/win32-x64/manifest.json",
    "resources/rar-decoder/win32-x64/7z.exe",
    "resources/rar-decoder/win32-x64/7z.dll",
    "resources/rar-decoder/LICENSE.txt",
    "resources/rar-decoder/LGPL-2.1.txt",
})
KNOWLEDGE_OUTPUTS = frozenset("static/knowledge/" + name for name in (
    "rail.js", "desk.js", "desk.css", "reader.js", "reader.css", "inter.woff2",
    "link-mask.mjs", "THIRD_PARTY_NOTICES.txt",
))
MARKED_SCRIPT = "static/knowledge/marked.umd.js"
KNOWLEDGE_SOURCES = {MARKED_SCRIPT, "static/knowledge/MARKED-LICENSE"}
BACKEND_PREFIX = candidate_recheck.PAYLOAD + "resources/backend/_internal/"
GRAPH_CHECKS = (
    "installedGraphModulesLoaded", "installedCsvPreviewMapping", "installedCsvCommittedExact",
    "installedQueryExact", "installedFirstTrackExact", "installedSecondTrackVisible",
    "installedAutomaticNodeLabelRecovery",
    "installedPartialViewportNodeLabels",
    "installedAnnotationDialogSave", "installedAnnotationUndoRedo", "installedAnnotationOffsetDrag",
    "installedAnnotationNodeFollow", "installedCanvasSaveRestoreAnnotation",
    "installedContextTrackedConsistent", "installedNeighborhoodTrackVisible", "installedCanvasCloneExact",
    "installedCanvasSaveRestoreTypes", "installedCanvasUndoRedoTypes", "installedKeyboardUndoRedoOutsideGraph", "installedCaseIsolationAndReturn",
)


def gh(*args):
    return subprocess.check_output(["gh", *args])


def api(method, endpoint, payload=None):
    """Use gh's existing authentication; public evidence is sent over stdin."""
    command = ["gh", "api", "--method", method, f"repos/{REPO}/{endpoint}"]
    if payload is not None:
        command += ["--input", "-"]
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    return json.loads(subprocess.check_output(command, input=body))


def blob_sha(content):
    return hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()


def archive_tree(commit):
    tree_sha = api("GET", f"git/commits/{commit}")["tree"]["sha"]
    tree = api("GET", f"git/trees/{tree_sha}?recursive=1")
    assert tree.get("truncated") is False, "Evidence tree was truncated"
    return tree_sha, tree["tree"]


def verify_archive_commit(commit, prefix, files):
    """Read immutable Git objects back, including their original file bytes."""
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    _, tree = archive_tree(commit)
    stored = {item["path"]: item for item in tree
              if item["type"] == "blob" and item["path"].startswith(prefix + "/")}
    assert set(stored) == set(files), "Archive file set differs"
    for name, content in files.items():
        assert stored[name]["mode"] == "100644" and stored[name]["sha"] == blob_sha(content)

    def verify_file(item):
        name, content = item
        value = api("GET", f"git/blobs/{stored[name]['sha']}")
        assert value["encoding"] == "base64" and value["size"] == len(content)
        returned = base64.b64decode("".join(value["content"].split()), validate=True)
        assert hashlib.sha256(returned).digest() == hashlib.sha256(content).digest(), name

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(verify_file, files.items()))


def archive_evidence(directory):
    """Append one version on the dedicated branch; never rewrite a version or ref."""
    directory = Path(directory)
    manifest = verify_evidence(directory)
    tag = manifest["tag"]
    prefix = f"releases/{tag}"
    files = {f"{prefix}/{file.relative_to(directory).as_posix()}": file.read_bytes()
             for file in directory.rglob("*") if file.is_file()}
    refs = api("GET", f"git/matching-refs/heads/{EVIDENCE_BRANCH}")
    matches = [item for item in refs if item["ref"] == f"refs/heads/{EVIDENCE_BRANCH}"]
    assert len(matches) <= 1
    head = matches[0]["object"]["sha"] if matches else None
    base_tree = None
    if head:
        base_tree, tree = archive_tree(head)
        if any(item["path"] == prefix or item["path"].startswith(prefix + "/") for item in tree):
            # An interrupted transfer can reuse identical evidence, never replace it.
            verify_archive_commit(head, prefix, files)
            return {"branch": EVIDENCE_BRANCH, "commit": head, "path": prefix,
                    "url": f"https://github.com/{REPO}/tree/{head}/{prefix}",
                    "manifestSha256": digest(directory / "manifest.json")}

    def create_blob(item):
        name, content = item
        value = api("POST", "git/blobs", {
            "encoding": "base64", "content": base64.b64encode(content).decode("ascii")})
        assert value["sha"] == blob_sha(content)
        return {"path": name, "mode": "100644", "type": "blob", "sha": value["sha"]}

    with ThreadPoolExecutor(max_workers=4) as pool:
        entries = list(pool.map(create_blob, sorted(files.items())))
    payload = {"tree": entries}
    if base_tree:
        payload["base_tree"] = base_tree
    tree_sha = api("POST", "git/trees", payload)["sha"]
    commit = api("POST", "git/commits", {
        "message": f"Archive Windows verification for {tag}", "tree": tree_sha,
        "parents": [head] if head else []})["sha"]
    if head:
        api("PATCH", f"git/refs/heads/{EVIDENCE_BRANCH}", {"sha": commit, "force": False})
    else:
        api("POST", "git/refs", {"ref": f"refs/heads/{EVIDENCE_BRANCH}", "sha": commit})
    verify_archive_commit(commit, prefix, files)
    return {"branch": EVIDENCE_BRANCH, "commit": commit, "path": prefix,
            "url": f"https://github.com/{REPO}/tree/{commit}/{prefix}",
            "manifestSha256": digest(directory / "manifest.json")}


def verify_draft_assets(release, name, expected=None):
    """Resume only an unchanged sole EXE; never replace or remove an asset."""
    assert release.get("draft") is True, "Release is no longer a draft"
    assets = release.get("assets")
    assert isinstance(assets, list) and len(assets) <= 1, "Unexpected draft assets"
    if not assets:
        return False
    asset = assets[0]
    assert asset.get("name") == name and asset.get("state") == "uploaded", "Unexpected draft asset"
    assert type(asset.get("size")) is int and asset["size"] > 0
    assert isinstance(asset.get("digest"), str) and re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"])
    if expected is not None:
        assert asset["size"] == expected["bytes"] and asset["digest"] == "sha256:" + expected["sha256"], "Draft installer differs from candidate"
    return True


def verify_draft_identity(release, tag, release_id=None):
    """Bind the selected draft to an exact tag and a stable numeric Release ID."""
    assert isinstance(release, dict), "Invalid Release response"
    assert type(release.get("id")) is int and release["id"] > 0, "Invalid Release identity"
    if release_id is not None:
        assert type(release_id) is int and release_id > 0 and release["id"] == release_id, "Release identity changed"
    assert release.get("tag_name") == tag, "Release tag changed"
    assert release.get("draft") is True, "Release is no longer a draft"


def read_draft_release(tag, release_id):
    assert type(release_id) is int and release_id > 0, "Invalid Release identity"
    release = api("GET", f"releases/{release_id}")
    verify_draft_identity(release, tag, release_id)
    return release


def resolve_draft_release(tag, *, release_id=None):
    """The tag endpoint excludes drafts; list every page, then read the exact ID."""
    matches = []
    page = 1
    while True:
        releases = api("GET", f"releases?per_page=100&page={page}")
        assert isinstance(releases, list) and len(releases) <= 100, "Invalid Release listing"
        assert all(isinstance(release, dict) for release in releases), "Invalid Release listing entry"
        matches.extend(release for release in releases if release.get("tag_name") == tag)
        if len(releases) < 100:
            break
        page += 1
    assert len(matches) == 1, "Expected exactly one Release matching the exact tag"
    verify_draft_identity(matches[0], tag, release_id)
    return read_draft_release(tag, matches[0]["id"])


def upload_verified_installer(installer, tag, source, expected, archive, *, release_id=None):
    """Only a verified permanent archive permits the sole draft asset upload."""
    assert re.fullmatch(r"[0-9a-f]{40}", archive["commit"])
    assert archive["branch"] == EVIDENCE_BRANCH and archive["path"] == f"releases/{tag}"
    assert archive["url"] == f"https://github.com/{REPO}/tree/{archive['commit']}/{archive['path']}"
    release = resolve_draft_release(tag) if release_id is None else read_draft_release(tag, release_id)
    release_id = release["id"]
    existing = verify_draft_assets(release, installer.name, expected)
    assert api("GET", f"commits/{tag}")["sha"] == source, "Tag moved before upload"
    assert installer.name == f"FundsTrace-{tag[1:]}-windows-x64-unsigned.exe"
    assert installer.stat().st_size == expected["bytes"] and digest(installer) == expected["sha256"]
    if not existing:
        # gh's writes resolve by tag. Reconfirm uniqueness and the pinned ID
        # immediately before each write, then verify that ID again afterward.
        ready = resolve_draft_release(tag, release_id=release_id)
        if not verify_draft_assets(ready, installer.name, expected):
            subprocess.run(["gh", "release", "upload", tag, "--repo", REPO, str(installer)], check=True)
    uploaded = read_draft_release(tag, release_id)
    assert verify_draft_assets(uploaded, installer.name, expected)
    # Preserve concurrently edited user notes; never replace them with the
    # snapshot taken before a potentially long upload.
    notes = uploaded.get("body") or ""
    link = f"[验证记录]({archive['url']})"
    if link not in notes:
        ready = resolve_draft_release(tag, release_id=release_id)
        assert verify_draft_assets(ready, installer.name, expected)
        notes = ready.get("body") or ""
    if link not in notes:
        notes = notes.rstrip() + f"\n\n{link}\n"
        with tempfile.TemporaryDirectory(prefix="fundstrace-draft-notes-") as temporary:
            file = Path(temporary) / "notes.md"
            file.write_text(notes, encoding="utf-8")
            subprocess.run(["gh", "release", "edit", tag, "--repo", REPO,
                            "--notes-file", str(file)], check=True)
    final = read_draft_release(tag, release_id)
    assert verify_draft_assets(final, installer.name, expected)
    assert link in (final.get("body") or ""), "Archive link missing after notes update"
    assert api("GET", f"commits/{tag}")["sha"] == source, "Tag moved after upload"


def standard_archive(standard, output, members):
    """Archive only declared evidence, preserving exact bytes and ZIP identity."""
    members = set(members)
    diagnostics = {"native-update-preparation.json", "startup-close.json"}
    assert members.isdisjoint(diagnostics), "Diagnostic files are not public evidence"
    assert standard.is_dir() and not standard.is_symlink()
    files = {file.name: file for file in standard.iterdir()}
    assert members <= set(files), "Missing declared standard-user evidence"
    assert set(files) - members <= diagnostics, "Unexpected standard-user evidence"
    for file in files.values():
        assert file.is_file() and not file.is_symlink() and file.suffix in {".json", ".png"}
    # The installer also keeps the helper's report on success. Its original
    # checksum is checked with the artifact, but only the lifecycle is public.
    if "startup-close.json" in files:
        assert "native-installer-smoke.json" in members, "Missing startup-close lifecycle"
        installer = candidate_recheck.read_json(files["native-installer-smoke.json"])
        assert isinstance(installer, dict) and installer.get("status") == "passed", "Startup-close lifecycle did not pass"
        verify_startup_close_gate(installer)
        verify_startup_close_diagnostic(candidate_recheck.read_json(files["startup-close.json"]))
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(members):
            file = files[name]
            info = zipfile.ZipInfo(file.name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, file.read_bytes())


def data(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def variants(value):
    values = {hashlib.sha256(value).hexdigest()}
    try:
        value.decode("utf-8")
        lf = value.replace(b"\r\n", b"\n")
        values.update(hashlib.sha256(item).hexdigest() for item in (lf, lf.replace(b"\n", b"\r\n")))
    except UnicodeDecodeError:
        pass
    return values


def reviewed_backend_additions(source_file):
    """Read the selected commit's declarations without running its Python code.

    Earlier dual-entry commits at the same version lack one or both groups.
    Their presence cannot be inferred from the candidate's own file list.
    """
    builder = ast.parse(source_file("scripts/build_desktop_backend.py"))
    literals = {node.value for node in ast.walk(builder)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    knowledge = {"static/" + name for name in literals if name.startswith("knowledge/")}
    assert not knowledge or knowledge == KNOWLEDGE_OUTPUTS | KNOWLEDGE_SOURCES, "Unknown knowledge resources"
    skills = {}
    if "review-skills" in literals:
        module = ast.parse(source_file("app/services/decisions/procedures.py"))
        registry, = (node.value for node in module.body if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == "REGISTRY" for target in node.targets))
        assert isinstance(registry, ast.Dict) and registry.keys, "Missing review resource registry"
        entries = ast.literal_eval(registry)
        assert len(entries) == len(registry.keys), "Duplicate review resource registration"
        for name, sha in entries.items():
            assert isinstance(name, str) and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name), "Invalid review resource name"
            assert isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha), "Invalid review resource digest"
            skills[f"resources/review-skills/{name}/SKILL.md"] = sha
    return knowledge, skills


def verify_backend_resources(resources, source_file, *, packaged=None):
    """Bind source bytes and generated outputs to the original Windows payload."""
    knowledge, skills = reviewed_backend_additions(source_file) if packaged is not None else (set(), {})
    additions = {name for name in resources
                 if name.casefold().startswith(("static/knowledge/", "resources/review-skills/"))}
    assert additions == knowledge | skills.keys(), "Backend resources differ from reviewed declarations"
    if packaged is not None:
        # Other PyInstaller dependencies share _internal, outside the application resource trees.
        roots = tuple(BACKEND_PREFIX + root for root in (
            "static/", "frontend/dist/", "resources/review-skills/", "resources/rar-decoder/", "docs/", "licenses/"))
        documents = {BACKEND_PREFIX + name.casefold() for name in SOURCE_DOCUMENT_NAMES}
        actual = {path: item["sha256"] for path, item in packaged.items()
                  if path.casefold().startswith(roots) or path.casefold() in documents}
        expected = {BACKEND_PREFIX + name: sha for name, sha in resources.items()}
        assert actual == expected, "Packaged backend resources differ"
        assert all(packaged[path]["bytes"] > 0 for path in actual), "Empty packaged resource"
    sources_checked = 0
    for name, sha in resources.items():
        path = PurePosixPath(name)
        assert not path.is_absolute() and ".." not in path.parts and str(path) == name
        assert "\\" not in name and ":" not in name
        if name.startswith("frontend/dist/") or name in KNOWLEDGE_OUTPUTS:
            continue  # Built on Windows, not independently readable as source files.
        assert (name in SOURCE_DOCUMENT_NAMES or name in WINDOWS_RAR_RESOURCES
                or name in skills or name.startswith("static/"))
        content = source_file(name)
        if name in skills:
            assert sha == skills[name], "Review resource differs from registry"
        if name in skills or name == MARKED_SCRIPT or (name in WINDOWS_RAR_RESOURCES and name.endswith((".exe", ".dll"))):
            assert sha == hashlib.sha256(content).hexdigest()
            if packaged is not None:
                assert packaged[BACKEND_PREFIX + name]["bytes"] == len(content)
        else:
            assert sha in variants(content)
        sources_checked += 1
    assert "static/graph-selection.js" in resources
    compiled = {name: sha for name, sha in resources.items() if name.startswith("frontend/dist/")}
    if packaged is None:
        # Historical single-entry builds did not declare a standalone import view.
        assert len(compiled) == 3 and "frontend/dist/index.html" in compiled
    else:
        assert {"frontend/dist/index.html", "frontend/dist/assets/import-entry.js"} <= compiled.keys()
        assets = set(compiled) - {"frontend/dist/index.html", "frontend/dist/assets/import-entry.js"}
        assert len(assets) == 4, "Unexpected compiled frontend resource set"
        for entry in ("main", "ImportDialog"):
            for ext in ("js", "css"):
                pattern = rf"frontend/dist/assets/{entry}-[A-Za-z0-9_-]{{8}}\.{ext}"
                assert any(re.fullmatch(pattern, name) for name in assets), f"Missing compiled {entry} {ext}"
    return sources_checked


def source_host_file(commit, name):
    """Read the source location used by the reviewed host packaging declaration."""
    path = "LICENSE" if name == "LICENSE" else f"desktop/{name}"
    return subprocess.check_output(["git", "show", f"{commit}:{path}"])


def verify_host_report(host, version, package, source_file):
    """Bind the versioned host allowlist, updater and raw brand bytes to source."""
    assert host["status"] == "passed" and host["version"] == version
    assert all(value is True for value in host["checks"].values())
    expected = {"main.cjs", "backend.cjs", "host-policy.cjs", "preferences.cjs", "preload.cjs"}
    if package.get("dependencies", {}).get("electron-updater"):
        expected.add("updates.cjs")
    # v0.1.9 first declares both brand assets in electron-builder.files. Older
    # releases retain their original host allowlist; current reports need both.
    icons = {"assets/icon.png", "assets/icon.ico"}
    release_version = tuple(map(int, version.split(".")))
    if release_version >= (0, 1, 9):
        expected.update(icons)
    if release_version >= (0, 1, 10):
        expected.update({"startup.cjs", "window-shell.cjs", "titlebar/index.html", "titlebar/style.css",
                         "titlebar/renderer.js", "titlebar/preload.cjs", "startup/index.html", "startup/style.css",
                         "startup/renderer.js", "startup/preload.cjs", "LICENSE"})
    # A release version can have multiple source revisions. Determine optional
    # modules from the reviewed Main imports and hash-check each one below.
    main_source = source_file("main.cjs")
    # The model download module also loads its reviewed manifest at startup.
    for binding, modules in ((b"appearance", ("appearance.cjs",)), (b"sourceCopies", ("source-copies.cjs",)),
                             (b"models", ("models.cjs", "model-manifest.json"))):
        pattern = (
            rb"(?m)^[ \t]*const[ \t]+%s[ \t]*=[ \t]*"
            rb"require\((['\"])\./%s\1\);[ \t]*\r?$"
            % (binding, re.escape(modules[0].encode("ascii")))
        )
        if re.search(pattern, main_source):
            expected.update(modules)
    # The Harness archive unpacker (Windows, 0.2.x): Main loads it inside a try so earlier packages without it start.
    if re.search(rb"(?m)^[ \t]*try[ \t]*\{[ \t]*unpack[ \t]*=[ \t]*require\('\./runtime-unpack\.cjs'\);[ \t]*\}[ \t]*\r?$",
                 main_source):
        expected.add("runtime-unpack.cjs")
    assert set(host["hostFiles"]) == expected
    for name, sha in host["hostFiles"].items():
        content = main_source if name == "main.cjs" else source_file(name)
        if name in icons:
            assert sha == hashlib.sha256(content).hexdigest()
        else:
            assert sha in variants(content)


def verify_upgrade_origin(candidate, installer, baseline, current_sha256, current_bytes):
    """Require the source baseline, candidate declaration and installed bytes to agree."""
    assert candidate["installerUpgradeFrom"] == baseline["prior"]["version"]
    assert json.dumps(candidate["upgradeBaseline"], sort_keys=True) == json.dumps(baseline, sort_keys=True)
    assert installer["status"] == "passed"
    validate_installer_identity(installer, baseline, current_sha256, current_bytes)
    return baseline["prior"]["version"]


def verify_startup_close_report(installer, version):
    """Bind startup-close evidence to the verified release target."""
    assert installer["currentVersion"] == version
    if tuple(map(int, version.split("."))) < (0, 1, 12):
        return
    verify_startup_close_gate(installer)


def verify_startup_close_gate(installer):
    checks = installer.get("checks")
    assert (isinstance(checks, dict) and checks.get("installedApplicationStartupClose") == "passed"), (
        "Startup-close installer gate did not pass")
    verify_startup_close_checks(installer.get("startupCloseChecks"))


def verify_startup_close_checks(checks):
    assert isinstance(checks, dict), "Startup-close checks are missing or invalid"
    for name in (
        "installedStartupCloseBusinessPaused", "installedStartupCloseNativeCaption",
        "installedStartupCloseCleanExit", "installedStartupCloseBackendReleased",
        "installedStartupCloseNoPageExceptions",
    ):
        assert checks.get(name) is True, f"Startup-close check did not pass: {name}"


def verify_startup_close_diagnostic(helper):
    """Reject a failed or contradictory installed-app-smoke --startup-close report."""
    assert isinstance(helper, dict) and helper.get("status") == "passed" and helper.get("failedCheck") is None
    assert type(helper.get("schemaVersion")) is int and helper["schemaVersion"] == 1
    verify_startup_close_checks(helper.get("checks"))
    assert all(value is True for value in helper["checks"].values()), "Startup-close helper check failed"
    # A late instrumentation error can coexist with the earlier successful checks.
    assert helper.get("instrumentationFailed", False) is False and helper.get("rendererFaults", []) == []
    assert not {"startupNativeFailure", "failure", "failureDetail", "startupFailure"}.intersection(helper)
    markers = helper.get("mainProcessErrorMarkers")
    assert isinstance(markers, dict)
    assert {"objectDestroyed", "javascriptErrorInMainProcess", "uncaughtException"} <= markers.keys()
    assert all(value is False for value in markers.values())
    close = helper.get("startupClose")
    assert isinstance(close, dict) and all(close.get(key) is True for key in (
        "businessRendererPausedBeforeScript", "backendOriginObserved", "keptPausedForNativeClose"))
    caption = close.get("nativeCaption")
    assert isinstance(caption, dict) and caption.get("status") == "passed" and caption.get("failedCheck") is None
    assert type(caption.get("schemaVersion")) is int and caption["schemaVersion"] == 1
    assert caption.get("processBound") is True
    assert not {"failureCode", "failureDetail", "reason"}.intersection(caption)
    interaction = caption.get("interaction")
    assert isinstance(interaction, dict) and all(interaction.get(key) is True for key in (
        "CloseButtonClicked", "WindowClosedObserved"))


def verify_icon_report(icons, candidate, installer, expected_icon_sha):
    """Keep PE evidence tied to the actual candidate files and approved icon."""
    assert icons["status"] == "passed"
    for name in ("application", "installer"):
        icon = icons[name]
        assert icon["status"] == "passed" and icon["selection"] == "default-icon-index-0"
        assert icon["expectedIcoSha256"] == expected_icon_sha
        assert type(icon["verifiedLanguageVariants"]) is int and icon["verifiedLanguageVariants"] > 0 and icon["frames"]
    assert icons["installer"]["executableSha256"] == installer["sha256"]
    applications = [item for item in candidate["files"] if item["path"] == "build/desktop/electron/win-unpacked/FundsTrace.exe"]
    assert len(applications) == 1 and icons["application"]["executableSha256"] == applications[0]["sha256"]


def verify_transfer_identity(run, source, sha256, size):
    """The reviewed installer must have been built from the merged release commit."""
    assert run.get("head_branch") == "main", "Transfer requires a main candidate"
    assert isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256)
    assert type(size) is int and 0 < size <= 1024**3, "Installer outside the updater's size limit"
    comparison = json.loads(gh("api", f"repos/{REPO}/compare/{source}...main?per_page=1"))
    assert comparison["merge_base_commit"]["sha"] == source, "Candidate is not part of main"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--bytes", type=int, required=True)
    args = parser.parse_args()
    assert re.fullmatch(r"[1-9]\d*", args.run_id)
    assert re.fullmatch(r"v0\.([1-9]\d*)\.(0|[1-9]\d*)", args.tag)
    run = json.loads(gh("api", f"repos/{REPO}/actions/runs/{args.run_id}"))
    assert run["conclusion"] == "success" and run["event"] == "workflow_dispatch"
    assert run["path"] == ".github/workflows/windows-candidate.yml"
    source = run["head_sha"]
    assert re.fullmatch(r"[0-9a-f]{40}", source)
    assert json.loads(gh("api", f"repos/{REPO}/commits/{args.tag}"))["sha"] == source
    current = tuple(map(int, args.tag[1:].split("."))) >= (0, 2, 1)
    verify_transfer_identity(run, source, args.sha256, args.bytes)
    release = resolve_draft_release(args.tag)
    approved = {"sha256": args.sha256, "bytes": args.bytes}
    verify_draft_assets(release, f"FundsTrace-{args.tag[1:]}-windows-x64-unsigned.exe", approved)
    subprocess.run(["git", "fetch", "--no-tags", "origin", source], check=True)
    source_package = json.loads(subprocess.check_output(["git", "show", f"{source}:desktop/package.json"]))
    assert source_package["version"] == args.tag[1:]
    baseline = parse_baseline(subprocess.check_output(
        ["git", "show", f"{source}:desktop/upgrade-baseline.json"]), source_package["version"])

    with tempfile.TemporaryDirectory(prefix="fundstrace-verified-transfer-") as temporary:
        download = Path(temporary) / "source"
        candidate_recheck.download_artifact(run, args.run_id, source, download)
        root = download / "artifact"
        if current:
            candidate_recheck.verify_artifact(root, args.tag[1:], args.sha256, args.bytes, baseline)
        candidates = list(root.rglob("windows-candidate.json"))
        assert len(candidates) == 1
        base = candidates[0].parent
        candidate = data(candidates[0])
        assert candidate["candidate"] == "unsigned-installer"
        assert candidate["platform"] == "win32" and candidate["arch"] == "x64"
        assert all(value == "passed" for value in candidate["checks"].values())
        assert all(str(candidate["executableVersion"][key]).split(".")[:3] == args.tag[1:].split(".")
                   for key in ("fileVersion", "productVersion"))
        installer_name = f"FundsTrace-{args.tag[1:]}-windows-x64-unsigned.exe"
        installer_records = [item for item in candidate["files"] if item["path"].endswith("/" + installer_name)]
        assert len(installer_records) == 1
        expected = installer_records[0]
        assert all(expected[key] == value for key, value in approved.items()), "Installer differs from reviewed bytes"
        manifest_path = base / "backend/funds-trace-backend/build-manifest.json"
        manifest = data(manifest_path)
        assert manifest["platform"] == "win32" and manifest["arch"] == "x64" and manifest["protocol"] == 1
        sources_checked = verify_backend_resources(manifest["resources"], lambda name:
            subprocess.check_output(["git", "show", f"{source}:{name}"]),
            packaged=candidate_recheck.records(candidate) if current else None)
        assert manifest["sourceEntrySha256"] in variants(subprocess.check_output(["git", "show", f"{source}:desktop_backend.py"]))

        host_path = base / "packaged-host-resources.json"
        host = data(host_path)
        package = json.loads(subprocess.check_output(["git", "show", f"{source}:desktop/package.json"]))
        verify_host_report(host, args.tag[1:], package,
                           lambda name: source_host_file(source, name))

        icons = data(base / "native-icon-resources.json")
        expected_icon_sha = hashlib.sha256(subprocess.check_output(
            ["git", "show", f"{source}:desktop/assets/icon.ico"])).hexdigest()
        verify_icon_report(icons, candidate, expected, expected_icon_sha)

        reports = {name: data(base / name) for name in (
            "native-backend-smoke.json", "native-installer-smoke.json", "native-installed-app-smoke.json",
            "native-import-recovery-smoke.json")}
        for value in reports.values():
            assert value["status"] == "passed"
        standard = base / "standard-user"
        assert data(standard / "compatibility.json")["status"] == "passed"
        prior_version = verify_upgrade_origin(candidate, reports["native-installer-smoke.json"],
                                               baseline, expected["sha256"], expected["bytes"])
        for folder in (base, standard):
            app = data(folder / "native-installed-app-smoke.json")
            assert app["status"] == "passed" and all(value is True for value in app["checks"].values())
            assert all(app["checks"][name] is True for name in (*GRAPH_CHECKS,
                "installedWorkspaceWindowIcon", "installedAnalysisWindowIcon"))
            installer = data(folder / "native-installer-smoke.json")
            assert verify_upgrade_origin(candidate, installer, baseline, expected["sha256"], expected["bytes"]) == prior_version
            assert all(value == "passed" for value in installer["checks"].values())
            verify_startup_close_report(installer, args.tag[1:])
            assert all(installer["checks"][name] == "passed" for name in (
                "upgradeBaseline", "presentationPreferencesSeeded", "obsoleteInstalledFileRemoved",
                "installedExecutableIcons", "installedShortcutIcons",
                "upgradedPresentationPreferences", "sameVersionReinstalled", "reinstalledResourceIntegrity",
                "reinstalledDataFilesUnchanged", "reinstalledExistingCaseData",
                "reinstalledPresentationPreferences", "presentationPreferencesRetained"))
            assert all(installer["priorDataChecks"][name] is True for name in (
                "priorBackendSeeded", "priorExactMoneyAndCurrency", "priorCanvasAndTracking",
                "priorPackageExported", "priorEofReopened"))
            assert all(installer["upgradedDataChecks"][name] is True for name in (
                "upgradedFactsUnchanged", "upgradedCanvasAndTracking", "legacyPackageRoundTrip",
                "upgradedAnalysisPaths", "upgradedAnalysisCycles", "upgradedAtomicCanvas",
                "upgradedEofReopened", "upgradedSourceFilesUnchanged"))
            assert all(installer["reinstalledDataChecks"][name] is True for name in (
                "upgradedFactsUnchanged", "upgradedCanvasAndTracking", "legacyPackageRoundTrip",
                "upgradedAnalysisPaths", "upgradedAnalysisCycles", "upgradedAtomicCanvas",
                "upgradedEofReopened", "upgradedSourceFilesUnchanged"))
            if candidate.get("inAppUpdateFixture") is True:
                cycle = app["updateCycle"]
                version_parts = [int(part) for part in args.tag[1:].split(".")]
                next_version = f"{version_parts[0]}.{version_parts[1]}.{version_parts[2] + 1}"
                assert cycle["currentVersion"] == args.tag[1:] and cycle["nextVersion"] == next_version
                assert cycle["privateFixtureOnly"] is True and cycle["productionFeedModified"] is False
                assert cycle["tlsVerificationDisabled"] is False
                assert re.fullmatch(r"[0-9a-f]{64}", cycle["installerSha256"])
                assert all(cycle["requests"][name] > 0 for name in ("manifest", "truncate", "corrupt", "valid"))
                assert all(app["checks"][name] is True for name in (
                    "installedInterruptedUpdateRejected", "installedCorruptUpdateRejected",
                    "installedUpdateProgressAndReady", "installedUpdateLaterRetainsApplication",
                    "installedUpdateConfirmedRestart", "installedUpdateAutoRelaunch",
                    "installedUpdateExactResources", "installedUpdateRelaunchNormalClose"))
                assert installer["checks"]["installedInAppUpdate"] == "passed"
                assert all(installer["inAppUpdateDataChecks"][name] is True for name in (
                    "upgradedFactsUnchanged", "upgradedCanvasAndTracking", "legacyPackageRoundTrip",
                    "upgradedAnalysisPaths", "upgradedAnalysisCycles", "upgradedAtomicCanvas",
                    "upgradedEofReopened", "upgradedSourceFilesUnchanged"))
        for key, file in (
            ("nativeManifestSha256", manifest_path), ("hostResourcesReportSha256", host_path),
            ("iconResourcesReportSha256", base / "native-icon-resources.json"),
            ("smokeReportSha256", base / "native-backend-smoke.json"),
            ("installerReportSha256", base / "native-installer-smoke.json"),
            ("installedAppReportSha256", base / "native-installed-app-smoke.json"),
            ("importRecoveryReportSha256", base / "native-import-recovery-smoke.json"),
            ("standardUserCompatibilitySha256", standard / "compatibility.json"),
        ):
            assert digest(file) == candidate[key]
        for file in root.rglob("*"):
            assert not file.is_symlink()
        installers = list(root.rglob(installer_name))
        assert len(installers) == 1
        installer = installers[0]
        assert installer.stat().st_size == expected["bytes"] and digest(installer) == expected["sha256"]
        with installer.open("rb") as stream:
            assert stream.read(2) == b"MZ"
        sums = {}
        for line in (base / "windows-candidate.sha256").read_text(encoding="utf-8-sig").splitlines():
            sha, name = line.split("  ", 1)
            assert re.fullmatch(r"[0-9a-f]{64}", sha) and name not in sums
            sums[name] = sha
        for file in base.rglob("*"):
            if file.is_file() and file.name != "windows-candidate.sha256":
                relative = "build/desktop/" + file.relative_to(base).as_posix()
                assert digest(file) == sums[relative], f"Artifact checksum mismatch: {relative}"
        if llama_declaration(candidate, args.tag):
            verify_llama_receipt(candidate, (base / "llama-receipt.json").read_bytes(), sums,
                                 pin=subprocess.check_output(["git", "show", f"{source}:desktop/llama-runtime.json"]))
        zip_path = base / "standard-user-compatibility.zip"
        standard_archive(standard, zip_path, standard_evidence_files(
            candidate, args.tag, data(standard / "native-installed-app-smoke.json")))
        fresh_zip = None
        if fresh_declaration(candidate, args.tag):
            fresh = base / "fresh-standard-user"
            verify_startup_close_report(data(fresh / "native-installer-smoke.json"), args.tag[1:])
            fresh_zip = base / "fresh-user-compatibility.zip"
            standard_archive(fresh, fresh_zip, fresh_evidence_files(
                candidate, args.tag, data(fresh / "native-installed-app-smoke.json")))
        summary = {"schemaVersion": 1, "status": "passed", "sourceCommit": source,
            "installerUpgradeFrom": prior_version,
            "sourceRun": args.run_id, "tag": args.tag, "installer": expected,
            "upgradeBaseline": baseline,
            "resourceCount": len(manifest["resources"]), "hostFileCount": len(host["hostFiles"]) + 1,
            "sourceResourcesIndependentlyChecked": sources_checked,
            "installedAppChecks": len(reports["native-installed-app-smoke.json"]["checks"]),
            "standardAppChecks": len(data(standard / "native-installed-app-smoke.json")["checks"]),
            "standardUserArchiveSha256": digest(zip_path), "publicReleasePublished": False}
        if fresh_zip is not None:
            summary["freshUserArchiveSha256"] = digest(fresh_zip)
        summary_path = base / "release-verification.json"
        summary_path.write_text(json.dumps(summary, indent=2) + "\n")
        with tempfile.TemporaryDirectory(prefix="fundstrace-evidence-") as evidence_temporary:
            archive_dir = Path(evidence_temporary) / args.tag
            prepare_evidence(base, archive_dir, tag=args.tag, source_commit=source,
                             source_run=args.run_id, installer=expected)
            archive = archive_evidence(archive_dir)
        upload_verified_installer(installer, args.tag, source, expected, archive, release_id=release["id"])
        print(json.dumps({**summary, "evidenceArchive": archive, "uploadedAssets": [installer.name]}))


if __name__ == "__main__":
    main()
