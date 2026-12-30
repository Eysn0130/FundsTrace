"""Distribution resources must cover runtime pages and contain no secret tail."""
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from scripts import build_desktop_backend as builder


def test_dynamic_import_controls_are_in_the_packaged_icon_list():
    required = {"dots", "copy", "file-plus", "folder", "folder-plus", "hash", "external-open", "withdraw-batch",
                "info-circle", "grip-vertical", "chevron-left", "chevron-right", "import-circle-alert", "import-circle-filled"}
    assert required <= set(builder.UI_ICON_NAMES)
    for name in required:
        assert (builder.ROOT / "static/ui-icons" / f"{name}.svg").is_file()


@pytest.mark.parametrize("collected", [True, False])
def test_direct_build_entry_packages_its_own_sources_and_the_rust_module(tmp_path, collected):
    import subprocess
    import sys
    import textwrap

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    entry = scripts / "build_desktop_backend.py"
    entry.write_bytes((builder.ROOT / "scripts/build_desktop_backend.py").read_bytes())
    (scripts / "build_native.py").write_text(
        "from pathlib import Path\n"
        "def build():\n"
        "    module = Path(__file__).resolve().parent.parent / 'app' / '_native.pyd'\n"
        "    module.touch()\n"
        "    return module\n", encoding="utf-8")
    (tmp_path / "desktop_backend.py").touch()
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "rar_archive.py").write_text("def decoder_resources(): return []\n", encoding="utf-8")
    (package / "code_identity.py").write_text(
        "MANIFEST = 'code-identity.json'\ndef build_manifest(root): return {'version': '0', 'sources': '0' * 64}\n",
        encoding="utf-8")
    probe = textwrap.dedent("""
        import importlib.metadata, runpy, sys
        from pathlib import Path
        namespace = runpy.run_path(sys.argv[1])
        scope = namespace['main'].__globals__
        scope['resource_files'] = lambda: []
        scope['native_arch'] = lambda: 'x64'
        importlib.metadata.version = lambda name: '6.22.3'
        def pyinstaller(command, cwd, check):
            # The packaged backend carries the program identity it cannot compute itself.
            assert any(item.endswith('code-identity.json:.') for item in command), command
            # PyInstaller finds the Rust module by its import, so it is built by now.
            assert (Path(cwd) / 'app/_native.pyd').is_file()
            packaged = scope['BUILD'] / 'backend/funds-trace-backend/_internal/app'
            packaged.mkdir(parents=True)
            if sys.argv[2] == 'True':
                (packaged / '_native.pyd').touch()
        scope['subprocess'].run = pyinstaller
        scope['main']()
    """)
    result = subprocess.run([sys.executable, "-I", "-c", probe, str(entry), str(collected)],
                            cwd=scripts, text=True, capture_output=True)
    if collected:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode == 1 and "lacks the Rust module" in result.stderr


def test_feedback_modules_override_non_javascript_system_mime(tmp_path):
    import os
    import subprocess
    import sys
    import textwrap

    probe = textwrap.dedent("""
        import mimetypes, sys
        sys.path.insert(0, sys.argv[1])
        mimetypes.add_type('application/octet-stream', '.mjs')
        from app.main import app
        from fastapi.testclient import TestClient
        client = TestClient(app)
        for name in ('feedback-ui.mjs', 'feedback-core.mjs', 'feedback-viewport.mjs'):
            response = client.get('/static/' + name)
            assert response.status_code == 200
            assert 'javascript' in response.headers['content-type'], response.headers['content-type']
    """)
    environment = {**os.environ, "FUND_DATA_DIR": str(tmp_path / "data"),
                   "MPLCONFIGDIR": str(tmp_path / "matplotlib")}
    result = subprocess.run([sys.executable, "-I", "-c", probe, str(builder.ROOT)],
                            env=environment, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(__import__('sys').platform not in {'darwin', 'win32'}, reason='RAR decoder resources currently target macOS and Windows x64')
def test_external_rar_decoder_copy_preserves_pinned_bytes_and_executable_mode(tmp_path, monkeypatch):
    import hashlib
    import os
    from app import rar_archive
    resources = rar_archive.decoder_resources()
    builder.copy_decoder_resources(resources, tmp_path)
    for source, relative in resources:
        target = tmp_path / "_internal" / relative
        assert hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(source.read_bytes()).digest()
        assert os.access(target, os.X_OK) == os.access(source, os.X_OK)
    monkeypatch.setattr(rar_archive, "RESOURCE_ROOT", tmp_path / "_internal/resources/rar-decoder")
    assert rar_archive._decoder().is_file()


def test_resource_boundary_includes_runtime_html_scripts(tmp_path, monkeypatch):
    class ScriptSources(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == 'script':
                source = dict(attrs).get('src')
                if source:
                    references.add(urlsplit(source).path.lstrip('/'))

    references = set()
    for page in ('index.html', 'analysis.html', 'license.html'):
        parser = ScriptSources()
        parser.feed((builder.ROOT / 'static' / page).read_text(encoding='utf-8'))
        parser.close()
    assert references
    # The knowledge page's entry is a backend route that serves the packaged static/knowledge/desk.js.
    assert 'api/knowledge/rail.js' in references
    references.discard('api/knowledge/rail.js')
    assert all(name.startswith('static/') for name in references)
    # Exercise the actual resource collector with synthetic files, so this does
    # not read local activation material or require an existing frontend build.
    names = {'LICENSE', 'THIRD_PARTY_NOTICES.md', 'LICENSES/MIT.txt',
             'docs/licensing.md', 'docs/licensing.en.md', 'frontend/dist/index.html',
             *('static/' + name for name in builder.STATIC_NAMES), *references}
    for name in names:
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text('synthetic resource', encoding='utf-8')
    monkeypatch.setattr(builder, 'ROOT', tmp_path)
    packaged = {relative.replace('\\', '/') for _, relative in builder.resource_files()}
    assert references <= packaged, f'Runtime scripts missing from desktop resources: {sorted(references - packaged)}'
    assert {'static/logo.png', 'static/favicon.ico', 'static/favicon-32.png'} <= packaged
    assert not {'static/logo.svg', 'static/favicon.svg'} & packaged


def test_all_retained_html_dependencies_are_packaged():
    from html.parser import HTMLParser
    from urllib.parse import unquote, urlsplit
    from xml.etree.ElementTree import parse

    required = set()
    svg_references = {}

    class Dependencies(HTMLParser):
        def handle_starttag(self, tag, attrs):
            for key, value in attrs:
                if key in {"src", "href"} and value and value.startswith("/static/"):
                    url = urlsplit(value)
                    path = unquote(url.path.removeprefix("/static/"))
                    required.add(path)
                    if tag == "use" and url.fragment:
                        svg_references.setdefault(path, set()).add(unquote(url.fragment))

    for page in (builder.ROOT / "static").glob("*.html"):
        Dependencies().feed(page.read_text(encoding="utf-8"))
    assert "graph-selection.js" in required
    assert "graph-gpu.js" in required
    assert "graph-scene.js" in required
    # Both workers load at runtime, outside the HTML script list.
    scene = (builder.ROOT / "static" / "graph-scene.js").read_text(encoding="utf-8")
    assert "new root.Worker('/static/graph-metrics-worker.js?" in scene
    required.update(("graph-layout-worker.js", "graph-metrics-worker.js"))
    # HTML only names the entry point. Check its local module dependencies
    # against the frozen backend's allowlist as well.
    import re
    feedback_ui = (builder.ROOT / "static" / "feedback-ui.mjs").read_text(encoding="utf-8")
    assert "from './feedback-core.mjs'" in feedback_ui
    assert "from './feedback-viewport.mjs'" in feedback_ui
    required.update(re.findall(r"""from\s+['"]\./([^'"]+\.mjs)['"]""", feedback_ui))
    worker = (builder.ROOT / "static" / "graph-layout-worker.js").read_text(encoding="utf-8")
    for kernel in ("graph-layout.js", "graph-layout-quality.js", "graph-routing.js"):
        assert f"/static/{kernel}?v=" in worker
        required.add(kernel)
    navigation_css = (builder.ROOT / "static" / "navigation.css").read_text(encoding="utf-8")
    assert "/static/ui-icons/rail-update.svg" in navigation_css
    required.add("ui-icons/rail-update.svg")
    models_css = (builder.ROOT / "static" / "desktop-models.css").read_text(encoding="utf-8")
    assert "/static/ui-icons/rail-model.svg" in models_css
    required.add("ui-icons/rail-model.svg")
    assert required <= set(builder.STATIC_NAMES), f"Unpackaged UI dependencies: {required - set(builder.STATIC_NAMES)}"
    assert all((builder.ROOT / "static" / name).is_file() for name in required)
    for path, fragments in svg_references.items():
        ids = {element.get("id") for element in parse(builder.ROOT / "static" / path).iter()}
        assert fragments <= ids, f"Missing SVG targets in {path}: {fragments - ids}"


@pytest.mark.parametrize('tail,accepted', [
    (b'', True),
    (b'\nnot-a-public-key', False),
    (b'\n-----BEGIN PRIVATE KEY-----\nU1lOVEhFVElD\n-----END PRIVATE KEY-----\n', False),
])
def test_resource_boundary_accepts_only_a_complete_public_key(tmp_path, monkeypatch, tail, accepted):
    monkeypatch.setattr(builder, 'ROOT', tmp_path)
    for name in ('LICENSE', 'THIRD_PARTY_NOTICES.md', 'LICENSES/MIT.txt',
                 'docs/licensing.md', 'docs/licensing.en.md',
                 *('static/' + n for n in builder.STATIC_NAMES), 'frontend/dist/index.html'):
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text('synthetic resource')
    public = Ed25519PublicKey.from_public_bytes(bytes.fromhex('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a'))
    key = tmp_path / 'activation-public-key.pem'
    key.write_bytes(public.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo) + tail)
    if accepted:
        assert (key, 'activation-public-key.pem') in builder.resource_files()
    else:
        with pytest.raises(SystemExit):
            builder.resource_files()


def test_license_resources_preserve_both_languages_and_historical_notices(tmp_path, monkeypatch):
    names = ('LICENSE', 'LICENSES/MIT.txt', 'THIRD_PARTY_NOTICES.md',
             'docs/licensing.md', 'docs/licensing.en.md')
    contents = {name: (builder.ROOT / name).read_bytes() for name in names}
    assert '循迹 FundsTrace'.encode() in contents['LICENSE']
    assert b'I. Scope and Existing Rights' in contents['LICENSE']
    assert b'XI. Miscellaneous' in contents['LICENSE']
    assert contents['LICENSES/MIT.txt'].splitlines()[0] == b'MIT License'
    assert contents['LICENSE'] != contents['LICENSES/MIT.txt']
    for name, content in contents.items():
        source = tmp_path / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(content)
    dist = tmp_path / 'frontend' / 'dist'
    dist.mkdir(parents=True)
    (dist / 'index.html').write_text('synthetic frontend')
    monkeypatch.setattr(builder, 'ROOT', tmp_path)
    monkeypatch.setattr(builder, 'STATIC_NAMES', ())

    resources = {relative: source for source, relative in builder.resource_files()}

    for name, content in contents.items():
        assert resources[name] == tmp_path / name
        assert resources[name].read_bytes() == content


def test_transfer_encoder_and_notices_ship_with_the_workbench():
    files = {'file-transfer.js', 'file-transfer.css', 'optical-volumes.js', 'transfer-art.svg',
             'transfer-worker.js', 'transfer-engine.wasm', 'zstd-encoder.wasm', 'fast-grid.js', 'fast-prism.js', 'fast-pipe.js', 'fast-send.js', 'transform.js', 'ftgrid.wasm', 'ftbands.wasm', 'fast-bands.js', 'fttiles.wasm', 'fast-tiles.js', 'ftxform.wasm', 'rank.js', 'rank.wasm',
             'rank-square.wasm', 'rank-volume.wasm', 'ftsq.wasm'}
    assert files <= set(builder.STATIC_NAMES)
    for filename in files:
        packed = builder.ROOT / 'static' / filename
        assert packed.is_file(), filename
        if packed.suffix == '.wasm':
            assert packed.read_bytes()[:8] == bytes.fromhex("0061736d01000000"), filename
    assert (builder.ROOT / 'static/zstd-encoder.wasm').read_bytes()[:4] == b'\0asm'
    assert (builder.ROOT / 'static/transfer-engine.wasm').read_bytes()[:4] == b'\0asm'
    assert 'THIRD_PARTY_NOTICES.md' in builder.SOURCE_DOCUMENT_NAMES
    notices = (builder.ROOT / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8')
    licenses = sorted((builder.ROOT / 'transfer-rs/licenses').glob('*-MIT.txt'))
    assert len(licenses) == 3
    for source in licenses:
        assert source.read_text(encoding='utf-8').strip() in notices


def test_transfer_history_has_one_native_file_entry():
    static = builder.ROOT / 'static'
    html = (static / 'index.html').read_text(encoding='utf-8')
    source = (static / 'file-transfer.js').read_text(encoding='utf-8')
    assert 'outputs.openTransfer(file,owner)' in source
    assert 'FundsTransferReader' not in source
    assert 'ft-in-place' not in source
    for name in ('transfer-viewer.js', 'transfer-viewer.css'):
        assert name not in builder.STATIC_NAMES
        assert name not in html
        assert not (static / name).exists()


def test_transfer_entry_ships_the_provided_code_and_no_mode_controls():
    import hashlib

    src = builder.ROOT / 'static'
    entry = 'transfer-mini-code.jpg'
    assert entry in builder.STATIC_NAMES
    assert hashlib.sha256((src / entry).read_bytes()).hexdigest() == (
        'af411a44f3f813eb04a5b504eadcb388e6d3599cc4819244951e5c84698b5d79')
    page = (src / 'index.html').read_text(encoding='utf-8').split('id="transferPage"')[1].split('</section>')[0]
    assert '/static/' + entry in page
    assert 'id="sendRemove"' in page and 'id="sendNow"' in page
    assert 'sendClear' not in page and '离线' not in page
