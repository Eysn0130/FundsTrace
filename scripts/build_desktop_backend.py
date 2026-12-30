"""Create a native, console PyInstaller backend from an explicit source/resource boundary.

Run with the Python 3.11 environment synced to requirements-desktop.lock, and rustup
for the Rust module (scripts/build_native.py). This does not cross-compile, install
dependencies, sign, publish, or use application data.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import platform
import re
import shutil
from pathlib import Path
import subprocess
import struct
import sys

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "desktop"
# Both packaging and release transfer consume this reviewed document boundary.
SOURCE_DOCUMENT_NAMES = (
    "LICENSE", "THIRD_PARTY_NOTICES.md", "LICENSES/MIT.txt",
    "docs/licensing.md", "docs/licensing.en.md",
)
UI_ICON_NAMES = (
    "device-floppy", "file-plus", "file-export", "arrow-back-up", "arrow-forward-up",
    "layout-distribute-horizontal", "arrows-maximize", "refresh", "chevron-left",
    "chevron-right", "chevron-up", "chevron-down", "trash", "settings", "upload",
    "archive", "download", "user-search", "copy", "pencil", "search", "filter", "x",
    "layout-sidebar-left-collapse", "layout-sidebar-left-expand", "check", "dots", "info-circle", "grip-vertical",
    "network", "selection", "selection-clear", "swap", "list", "group", "link",
    "layers", "chart", "route", "play", "star", "shape", "photo", "align-left",
    "align-top", "distribute-vertical", "lock", "focus", "zoom-out", "zoom-in",
    "zoom-reset", "eye", "eye-off", "eye-restore", "legend", "map", "calendar",
    "target", "font-text", "home", "folder", "minimap-map", "minimap-minus", "minimap-plus",
    "folder-plus", "hash", "external-open", "withdraw-batch",
    "rail-navigation", "rail-update", "rail-model", "sun", "messages", "keyboard",
    "import-file-type-xls", "import-file-type-csv", "import-file-type-tsv", "import-file-type-txt", "import-file-type-generic", "import-file-type-pdf", "import-file-zip",
    "import-circle-check", "import-circle-x", "import-circle-alert", "import-circle-filled", "import-circle-minus", "import-circle", "import-circle-dot", "import-clock", "import-loader",
)
STATIC_NAMES = (
    "file-transfer.js", "file-transfer.css", "optical-volumes.js", "transfer-art.svg", "transfer-mini-code.jpg", "transfer-worker.js", "transfer-engine.wasm", "zstd-encoder.wasm", "fast-grid.js", "fast-prism.js", "fast-pipe.js", "fast-send.js", "transform.js", "ftgrid.wasm", "ftbands.wasm", "fast-bands.js", "fttiles.wasm", "fast-tiles.js", "ftxform.wasm", "rank.js", "rank.wasm", "ftsq.wasm", "rank-square.wasm", "rank-volume.wasm",
    "navigation.css", "appearance.css", "appearance.js", "conversation-settings.css", "conversation-settings.js", "provider-options.js", "conversation-shortcuts.js", "agent-global-search.js", "session-history.js", "session-history-entry.js", "archived-conversations.js", "session-history.css", "analysis-link.js", "import-workflow.js", "unified-import.js", "import-workspace.css",
    "workspace-drafts.js", "workspace-session.js", "account-workspace.js", "app-navigation.js",
    "feedback-core.mjs", "feedback-ui.mjs", "feedback-viewport.mjs", "feedback-workspace.js", "feedback-dialogs.js", "feedback.css",
    "index.html", "analysis.html", "license.html", "license.js", "app.js",
    "analysis.js", "analysis.css", "principal-analysis.js", "case-workspace.js", "table-scroll.js", "style.css", "money.js", "graph-view.js", "graph-layout.js", "graph-layout-worker.js", "graph-layout-quality.js", "graph-layout-motion.js", "graph-routing.js", "graph-route-quality.js",
    "graph-labels.js", "graph-gpu.js", "graph-viewport.js", "graph-scene.js", "graph-metrics-worker.js", "graph-minimap.js", "minimap-navigation.js", "graph-selection.js", "logo.png", "favicon.ico", "favicon-32.png",
    "vendor/g6.min.js", "vendor/G6-PATCH.md", "vendor/G6-LICENSE",
    "workspace-shell.js", "canvas-history.js", "canvas-editor.js", "canvas-investigation.js", "desktop-updates.js", "desktop-updates.css",
    "desktop-models.js", "desktop-models.css", "desktop-links.js", "early-navigation.js",
    "graph-relations.js", "graph-presentation.js", "graph-label-geometry.js", "graph-export-geometry.js", "ribbon.js", "ribbon-commands.js",
    "graph-radial-menu.js",
    "toolbar-menu.js", "relation-filter.js", "neighborhood.js", "node-finder.js", "canvas-workspace.js", "data-tools.js", "workspace-camera.js", "main-accounts.js", "main-accounts-view.js",
    "table-workspace.js", "ui-dialogs.js", "workflow-ui.js", "ui-icons/LICENSE",
    "entity-picker.js", "entity-picker.css", "entity-search.js", "entity-search.css",
    *(f"ui-icons/{name}.svg" for name in UI_ICON_NAMES),
    # The knowledge page: the vendored Marked, and the desk built from frontend/knowledge into static/knowledge.
    "knowledge/marked.umd.js", "knowledge/MARKED-LICENSE", "knowledge/rail.js", "knowledge/desk.js", "knowledge/desk.css",
    "knowledge/reader.js", "knowledge/reader.css", "knowledge/inter.woff2", "knowledge/link-mask.mjs",
    "knowledge/THIRD_PARTY_NOTICES.txt",
)


def native_arch() -> str:
    if struct.calcsize("P") != 8:
        raise SystemExit("Use a native 64-bit Python build")
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64"):
        return "x64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    raise SystemExit(f"Unsupported native architecture: {machine}")


def resource_files() -> list[tuple[Path, str]]:
    resources = [(ROOT / name, name) for name in SOURCE_DOCUMENT_NAMES]
    resources += [(ROOT / "static" / name, str(Path("static") / name)) for name in STATIC_NAMES]
    public_key = ROOT / "activation-public-key.pem"
    if public_key.exists():
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        if public_key.is_symlink() or not public_key.is_file() or public_key.stat().st_size > 4096:
            raise SystemExit("Invalid activation public key file")
        pem = public_key.read_bytes().strip()
        if not re.fullmatch(rb"-----BEGIN PUBLIC KEY-----\r?\n(?:[A-Za-z0-9+/=]+\r?\n)+-----END PUBLIC KEY-----", pem):
            raise SystemExit("Activation resource must contain only one public key and no extra content")
        try:
            key = serialization.load_pem_public_key(pem)
        except (ValueError, TypeError, UnsupportedAlgorithm):
            raise SystemExit("Activation configuration must contain an Ed25519 public key, never a private key")
        if not isinstance(key, Ed25519PublicKey):
            raise SystemExit("Only an Ed25519 activation public key is supported")
        resources.append((public_key, "activation-public-key.pem"))
    # The review's investigation procedures, read by the host and checked against their registered digests.
    resources += [(source, str(source.relative_to(ROOT)))
                  for source in sorted((ROOT / "resources" / "review-skills").glob("*/SKILL.md"))]
    dist = ROOT / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("Build frontend/dist before packaging the desktop backend")
    for source in sorted(dist.rglob("*")):
        if source.is_symlink():
            raise SystemExit("Frontend resource symlinks are not accepted")
        if source.is_file():
            if source.suffix not in {".html", ".js", ".css", ".svg", ".woff", ".woff2", ".png", ".ico"}:
                raise SystemExit(f"Unexpected frontend build resource: {source.relative_to(ROOT)}")
            resources.append((source, str(source.relative_to(ROOT))))
    for source, _ in resources:
        if source.is_symlink() or not source.is_file():
            raise SystemExit(f"Missing or unsafe distribution resource: {source.relative_to(ROOT)}")
    return resources


def copy_decoder_resources(resources, backend_root):
    # Keep the external decoder's pinned bytes and executable mode. PyInstaller
    # can thin or re-sign collected Mach-O binaries, changing their digest.
    for source, relative in resources:
        target = backend_root / "_internal" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def main() -> None:
    if sys.version_info[:2] != (3, 11):
        raise SystemExit("Use Python 3.11 with requirements-desktop.lock")
    if sys.platform not in {"win32", "darwin", "linux"}:
        raise SystemExit("Unsupported native build platform")
    if importlib.metadata.version("pyinstaller") != "6.22.3":
        raise SystemExit("Sync the pinned requirements-desktop.lock first")
    entry = ROOT / "desktop_backend.py"
    if not entry.is_file():
        raise SystemExit("desktop_backend.py is missing")
    arch = native_arch()
    resources = resource_files()
    # Direct script execution puts scripts/ on sys.path instead of the source root.
    sys.path.insert(0, str(ROOT))
    from app.rar_archive import decoder_resources
    from scripts import build_native
    decoder_files = decoder_resources()
    resources.extend(decoder_files)
    # The Rust module; PyInstaller collects it with the import in app/native.py.
    module = build_native.build()
    for location in (BUILD, BUILD / "backend", BUILD / "work", BUILD / "spec"):
        if location.is_symlink():
            raise SystemExit("Desktop build paths must not be symlinks")
    # The packaged backend has no sources: it reads the program identity that
    # decides whether an interrupted import is redone as frozen from this file.
    # It is generated, not a project file, so it is listed apart from the resources.
    from app import code_identity
    BUILD.mkdir(parents=True, exist_ok=True)
    program = code_identity.build_manifest(ROOT)
    identity = BUILD / code_identity.MANIFEST
    identity.write_text(json.dumps(program, sort_keys=True) + "\n", encoding="utf-8")
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--console",
            "--name", "funds-trace-backend", "--distpath", str(BUILD / "backend"),
            "--workpath", str(BUILD / "work"), "--specpath", str(BUILD / "spec"), "--paths", str(ROOT),
            "--collect-all", "duckdb", "--collect-all", "uvicorn", "--collect-data", "matplotlib",
            "--hidden-import", "app.analysis_routes", "--hidden-import", "openpyxl",
            # The knowledge base's document parsing: PDFium's library and python-docx's templates.
            "--collect-all", "pypdfium2_raw", "--collect-data", "docx",
            "--exclude-module", "desktop_synthetic", "--exclude-module", "scripts.preview_synthetic"]
    for package in ("duckdb", "fastapi", "uvicorn", "pandas", "openpyxl", "xlrd", "olefile", "rarfile", "python-multipart", "matplotlib", "cryptography",
                    "python-docx", "pypdfium2"):
        args.extend(["--recursive-copy-metadata", package])
    for source, relative in resources:
        destination = str(Path(relative).parent)
        binary = source.name in {"7zz", "7z.exe", "7z.dll"}
        args.extend(["--add-binary" if binary else "--add-data", f"{source}:{destination}"])
    args.extend(["--add-data", f"{identity}:."])
    args.append(str(entry))
    subprocess.run(args, cwd=ROOT, check=True)
    copy_decoder_resources(decoder_files, BUILD / "backend" / "funds-trace-backend")
    if not (BUILD / "backend/funds-trace-backend/_internal/app" / module.name).is_file():
        raise SystemExit("The packaged backend lacks the Rust module")
    manifest = {"protocol": 1, "platform": sys.platform, "arch": arch,
                "python": platform.python_version(), "pyinstaller": "6.22.3",
                "sourceEntrySha256": hashlib.sha256(entry.read_bytes()).hexdigest(), "codeIdentity": program,
                "resources": {relative.replace("\\", "/"): hashlib.sha256(source.read_bytes()).hexdigest()
                              for source, relative in resources}}
    target = BUILD / "backend" / "funds-trace-backend" / "build-manifest.json"
    target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Native backend created: {target.parent}")


if __name__ == "__main__":
    main()
