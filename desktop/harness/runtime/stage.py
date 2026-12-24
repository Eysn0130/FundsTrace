"""Build a local acceptance copy from an isolated, script-free, lockfile installation."""
import argparse
import hashlib
import io
import json
import os
import platform as host_platform
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
LOCK = HERE / "package-lock.json"
UPSTREAM = "da0d9842537f4ce472691d53ad9467eaa5a0b0a8"
CLI = "node_modules/@deepseek-ai/dsh/lib/bin.js"
TARGETS = ("darwin-arm64", "linux-x64-glibc", "win32-x64")
LICENSES = {
    "MIT", "ISC", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "BlueOak-1.0.0",
    "0BSD", "Python-2.0", "(BSD-2-Clause AND MIT)", "(MIT OR CC0-1.0)",
    # LibreOffice Kit (document previews, shipped as upstream ships it).
    "MPL-2.0",
}
NOTICE = re.compile(r"^(?:licen[cs]es?|copying|notices?|copyright|attributions?|third[-_ ]party(?:[-_ ]notices?)?)(?:$|[._ -])", re.I)
POLICY_MARKER = re.compile(rb"claude[-_ /]?agent[-_ /]?sdk|anthropic commercial terms", re.I)
NATIVE_HEADERS = tuple(bytes.fromhex(s) for s in (
    "7f454c46", "4d5a", "cffaedfe", "cefaedfe", "feedfacf", "feedface", "cafebabe",
    "bebafeca", "cafebabf", "bfbafeca", "0061736d", "504b0304", "504b0506",
    "1f8b08", "377abcaf271c", "fd377a585a00", "213c617263683e0a"))
NATIVE_SUFFIXES = {".node", ".dylib", ".dll", ".exe", ".so", ".wasm", ".zip", ".tgz",
                   ".gz", ".xz", ".bz2", ".tar", ".cab", ".7z", ".pdb", ".lib", ".a", ".asar"}

# The npm build of sherpa-onnx's Windows library links espeak-ng (GPL-3.0-or-later) for its text to speech, which the
# Harness never calls. Upstream releases the same version without text to speech, with the same onnxruntime.dll and
# every function sherpa-onnx.node imports. Its two DLLs take the place of the npm ones; nothing else changes.
REPLACED = {"win32-x64": {
    "package": "node_modules/sherpa-onnx-win-x64",
    "version": "1.13.8",
    "source": "https://github.com/k2-fsa/sherpa-onnx/releases/download/v1.13.8/"
              "sherpa-onnx-v1.13.8-win-x64-shared-MT-Release-no-tts.tar.bz2",
    "sha256": "4b0a94f7b5c606b1b64a19a831c2127559e4b3d34e195465ebc7be73d9ed4783",
    "folder": "sherpa-onnx-v1.13.8-win-x64-shared-MT-Release-no-tts/lib/",
    "files": ("sherpa-onnx-c-api.dll", "sherpa-onnx-cxx-api.dll"),
}}
# The text to speech engine's own names, which no staged file of a target with a replacement may carry.
SPEECH_ENGINE = re.compile(rb"espeak-ng|piper-phonemize")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def forbidden(name):
    value = name.lower()
    return "claude-agent-sdk" in value


def excluded(name):
    # Everything upstream installs ships, as in upstream's own desktop app (optional bundles stay switched off until the
    # user turns them on in the plugin manager). Only the restricted package family stays out (its own terms).
    if forbidden(name):
        return "restricted package family"
    return None


# libvips (dynamically loaded by sharp, unmodified) is LGPL-3.0-or-later; it is the only LGPL component admitted
# (on Windows it ships inside @img/sharp-win32-x64, hence that package's combined licence).
def license_ok(name, license):
    return license in LICENSES or (name.startswith("@img/sharp-libvips-") and license == "LGPL-3.0-or-later") \
        or (name == "@img/sharp-win32-x64" and license == "Apache-2.0 AND LGPL-3.0-or-later")


def download(url):
    with urlopen(url, timeout=120) as response:
        return response.read()


def replace_files(root, target, fetch=download):
    """Put upstream's build without text to speech in place of the npm files it stands for."""
    swap = REPLACED.get(target)
    if not swap:
        return
    package = root / swap["package"]
    require(read_json(package / "package.json")["version"] == swap["version"], "replacement is for another version")
    data = fetch(swap["source"])
    require(digest(data) == swap["sha256"], "replacement archive differs from upstream's published digest")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:bz2") as archive:
        # The same runtime library, byte for byte, is what lets the other build stand in for the npm one.
        for name in ("onnxruntime.dll", *swap["files"]):
            content = archive.extractfile(swap["folder"] + name).read()
            require((package / name).is_file(), f"nothing to replace: {name}")
            if name in swap["files"]:
                (package / name).write_bytes(content)
            require((package / name).read_bytes() == content, f"replacement needs another runtime: {name}")


def package_dirs(modules):
    """Read actual npm directory boundaries. Unknown entries and links are never followed."""
    for child in sorted(modules.iterdir()):
        require(not child.is_symlink(), f"link in npm installation: {child.name}")
        if child.name == ".package-lock.json" and child.is_file():
            continue
        require(child.is_dir() and not child.name.startswith("."), f"unexpected npm entry: {child.name}")
        if child.name.startswith("@"):
            for scoped in sorted(child.iterdir()):
                require(not scoped.is_symlink() and scoped.is_dir(), f"invalid scoped package: {scoped}")
                yield scoped
        else:
            yield child


def inventory(source, dest, target):
    lock = read_json(LOCK)["packages"]
    swap = REPLACED.get(target)
    packages = {}
    files = {}
    native = {}
    embedded = {}
    omissions = {}
    actual = set()

    def visit_modules(modules, blocked_parent=False):
        for package in package_dirs(modules):
            loc = package.relative_to(source).as_posix()
            actual.add(loc)
            entry = lock.get(loc)
            require(entry and not entry.get("link"), f"not a locked npm installation: {loc}")
            manifest = package / "package.json"
            require(manifest.is_file() and not manifest.is_symlink(), f"invalid manifest: {loc}")
            meta = read_json(manifest)
            name = loc.rsplit("node_modules/", 1)[1]
            require((meta.get("name"), meta.get("version"), meta.get("license")) ==
                    (name, entry["version"], entry.get("license")), f"npm identity or license drift: {loc}")
            require(entry["integrity"].startswith("sha512-") and
                    entry["resolved"].startswith("https://registry.npmjs.org/"), f"unverified origin: {loc}")
            reason = "inside excluded npm package" if blocked_parent else excluded(name)
            row = {"version": meta["version"], "license": meta["license"], "integrity": entry["integrity"]}
            packages[loc] = row
            if reason:
                row["excluded"] = reason
            else:
                require(license_ok(name, meta["license"]), f"license requires review: {loc}")
                row["notices"] = []
                if swap and loc == swap["package"]:
                    row["replaced"] = {key: swap[key] for key in ("source", "sha256", "files")}
            for folder, dirs, entries in os.walk(package, followlinks=False):
                folder = Path(folder)
                dirs.sort()
                for child in dirs + entries:
                    require(not (folder / child).is_symlink(), f"link in npm content: {loc}/{child}")
                if "node_modules" in dirs:
                    dirs.remove("node_modules")
                    visit_modules(folder / "node_modules", blocked_parent or bool(reason))
                if reason:
                    continue
                for filename in sorted(entries):
                    path = folder / filename
                    rel = path.relative_to(package).as_posix()
                    key = path.relative_to(source).as_posix()
                    require(stat.S_ISREG(path.lstat().st_mode), f"special npm file: {key}")
                    data = path.read_bytes()
                    notice_folder = any(part.upper() in {"LICENSES", "LICENCES", "THIRD_PARTY_NOTICES"}
                                        for part in PurePosixPath(rel).parts[:-1])
                    is_notice = (notice_folder or NOTICE.match(filename) or filename.upper().endswith("-LICENSE"))
                    is_notice = bool(is_notice) and path.suffix not in {".js", ".ts", ".map"}
                    require(not POLICY_MARKER.search(data), f"restricted SDK/terms in content: {key}")
                    if POLICY_MARKER.search(rel.encode()):
                        raise ValueError(f"restricted payload name: {key}")
                    if filename == "package.json" and folder != package:
                        nested = json.loads(data)
                        if nested.get("name"):
                            require(not forbidden(nested["name"]), f"restricted embedded manifest: {key}")
                            # Record embedded entry points, starter templates and benchmark manifests
                            # separately from packages installed under node_modules.
                            embedded[key] = {"name": nested["name"], "license": nested.get("license")}
                    binary = data.startswith(NATIVE_HEADERS) or path.suffix.lower() in NATIVE_SUFFIXES
                    if is_notice:
                        row["notices"].append(rel)
                    if binary:
                        require(not swap or not SPEECH_ENGINE.search(data), f"text to speech engine in content: {key}")
                        native[key] = digest(data)
                    target_path = dest / key
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, target_path)
                    if binary and path.stat().st_mode & 0o111:
                        target_path.chmod(0o755)
                    files[key] = digest(data)
            if not reason:
                row["notices"].sort()
                # Packages that declare their licence in package.json only are listed as such in the manifest;
                # THIRD_PARTY_NOTICES.md carries the licence texts for them.
                if not row["notices"]:
                    row["declarationOnly"] = True

    visit_modules(source / "node_modules")
    missing = sorted(k for k, v in lock.items() if k and k not in actual and not v.get("optional"))
    require(not missing, f"missing required npm packages: {missing}")
    require(CLI in files and "node_modules/@deepseek-ai/dsh-web-frontend/dist/index.html" in files,
            "missing shared CLI or official frontend")
    require(any("node-addon-require-builtin-" in k for k in native), "missing native CLI loader")
    result = {"scope": "local-development-acceptance", "upstream": UPSTREAM, "target": target,
              "node": "24.22.3", "npm": "11.19.1", "lockSha256": digest(LOCK.read_bytes()),
              "cli": CLI, "packages": packages, "files": files, "native": native,
              "omittedBinaries": omissions, "embeddedManifests": embedded}
    data = encoded(result)
    (dest / "manifest.json").write_bytes(data)
    return digest(data)


def tools_for(node):
    node = node.resolve(strict=True)
    candidates = (node.parent.parent / "lib/node_modules/npm/bin/npm-cli.js",
                  node.parent / "node_modules/npm/bin/npm-cli.js")
    npm = next((p for p in candidates if p.is_file()), None)
    require(npm, "use the official Node 24.22.3 distribution with its bundled npm")
    return node, npm


def build(node, target):
    node, npm = tools_for(node)
    approved = read_json(HERE / "reviewed.json")
    require(target in approved and digest(LOCK.read_bytes()) == approved["lockSha256"],
            "unreviewed target or lock")
    arch = {"aarch64": "arm64", "arm64": "arm64", "amd64": "x64", "x86_64": "x64"}.get(host_platform.machine().lower())
    host = f"{sys.platform}-{arch}" + ("-glibc" if sys.platform == "linux" else "")
    with node.open("rb") as executable:
        require(host in approved and hashlib.file_digest(executable, "sha256").hexdigest() == approved[host]["nodeSha256"],
                "unreviewed Node executable for the build host")
    dest = Path(tempfile.mkdtemp(prefix="fundstrace-harness-stage-"))
    try:
        with tempfile.TemporaryDirectory(prefix="fundstrace-harness-npm-") as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            # Keep download cache, npm config, profile and lifecycle state inside this run.
            env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "ComSpec") if k in os.environ}
            env.update({"HOME": str(home), "USERPROFILE": str(home), "PATH": str(node.parent) + os.pathsep + os.defpath,
                        "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp, "npm_config_cache": str(root / "cache"),
                        "npm_config_userconfig": str(home / "empty.npmrc"),
                        "npm_config_globalconfig": str(home / "global.npmrc")})
            def tool_version(*argv):
                return subprocess.check_output(argv, cwd=root, env=env, text=True).strip()
            require(tool_version(node, "--version") == "v24.22.3" and tool_version(node, npm, "--version") == "11.19.1",
                    "requires official Node 24.22.3 with npm 11.19.1")
            for filename in ("package.json", "package-lock.json"):
                shutil.copyfile(HERE / filename, root / filename)
            platform, arch, *libc = target.split("-")
            args = [node, npm, "ci", "--ignore-scripts", "--no-bin-links", "--include=optional",
                    "--no-audit", "--no-fund", "--registry=https://registry.npmjs.org",
                    f"--os={platform}", f"--cpu={arch}"]
            if libc:
                args.append(f"--libc={libc[0]}")
            subprocess.run(args, cwd=root, env=env, stdout=sys.stderr, check=True)
            replace_files(root, target)
            receipt = inventory(root, dest, target)
            require(receipt == approved[target]["manifestSha256"], "staged bytes differ from reviewed inventory")
        return dest
    except BaseException:
        shutil.rmtree(dest)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", type=Path, required=True, help="absolute path to the official Node 24.22.3 executable")
    parser.add_argument("--target", choices=TARGETS, required=True)
    args = parser.parse_args()
    print(build(args.node, args.target))
