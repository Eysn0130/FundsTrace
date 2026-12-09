"""Build a local acceptance copy from an isolated, script-free, lockfile installation."""
import argparse
import hashlib
import json
import os
import platform as host_platform
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
LOCK = HERE / "package-lock.json"
UPSTREAM = "da0d9842537f4ce472691d53ad9467eaa5a0b0a8"
CLI = "node_modules/@deepseek-ai/dsh/lib/bin.js"
TARGETS = ("darwin-arm64", "linux-x64-glibc", "win32-x64")
LICENSES = {
    "MIT", "ISC", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "BlueOak-1.0.0",
    "0BSD", "Python-2.0", "(BSD-2-Clause AND MIT)", "(MIT OR CC0-1.0)",
}
# These locked npm publications declare their license but ship no separate license text.
# They may only be used in the internal acceptance copy. External delivery needs notices.
DECLARATION_ONLY = {
    "@aws-sdk/credential-provider-http", "@aws-sdk/credential-provider-login",
    "@aws-sdk/nested-clients", "@earendil-works/pi-ai", "@earendil-works/pi-telemetry",
    "@xterm/addon-serialize", "@xterm/headless", "brotli", "data-uri-to-buffer",
    "dfa", "fontkit", "proxy-agent-negotiate", "saxes",
}
NOTICE = re.compile(r"^(?:licen[cs]es?|copying|notices?|copyright|attributions?|third[-_ ]party(?:[-_ ]notices?)?)(?:$|[._ -])", re.I)
POLICY_MARKER = re.compile(rb"claude[-_ /]?agent[-_ /]?sdk|anthropic commercial terms", re.I)
OFFICE_MARKER = re.compile(rb"libreoffice[-_ ]?kit", re.I)
# Published adapters, examples and manifests refer to the absent optional product by name.
OFFICE_REFERENCES = {
    "@deepseek-ai/dsh", "@deepseek-ai/dsh-client-ui-office-frame-forwarding",
    "@deepseek-ai/dsh-cordis-host-runner", "@deepseek-ai/dsh-frame-forwarding",
    "@deepseek-ai/dsh-office-kit", "@deepseek-ai/dsh-sdk-app", "@deepseek-ai/dsh-skill-office",
    "@deepseek-ai/dsh-tool-document", "@deepseek-ai/dsh-web-app",
}
NATIVE_HEADERS = tuple(bytes.fromhex(s) for s in (
    "7f454c46", "4d5a", "cffaedfe", "cefaedfe", "feedfacf", "feedface", "cafebabe",
    "bebafeca", "cafebabf", "bfbafeca", "0061736d", "504b0304", "504b0506",
    "1f8b08", "377abcaf271c", "fd377a585a00", "213c617263683e0a"))
NATIVE_SUFFIXES = {".node", ".dylib", ".dll", ".exe", ".so", ".wasm", ".zip", ".tgz",
                   ".gz", ".xz", ".bz2", ".tar", ".cab", ".7z", ".pdb", ".lib", ".a", ".asar"}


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
    return "claude-agent-sdk" in value or value.startswith("@deepseek-ai/libreoffice-kit")


def excluded(name):
    if forbidden(name):
        return "restricted package family"
    if name.startswith(("@img/sharp-", "sherpa-onnx-", "@koromix/koffi-")):
        return "optional native components outside this acceptance copy"
    if name in {"@deepseek-ai/dsh-cua-macos", "@deepseek-ai/dsh-cua-windows",
                "@deepseek-ai/dsh-experimental-inspector"}:
        return "bundled native or third-party developer resources outside acceptance"
    # The optional Agent terminal tools (the plugin page's terminal bundle) stay out: only the user's own terminal tab ships.
    if name in {"@deepseek-ai/dsh-experimental-terminal-bundle", "@deepseek-ai/dsh-terminal-panel",
                "@deepseek-ai/dsh-tool-terminal"}:
        return "Agent terminal tools outside this copy"
    return None


def permitted_binary(name, rel, platform, arch):
    tag = f"{platform}-{arch}"
    if name.startswith("node-addon-require-builtin-" + tag):
        suffix = {"win32": "-msvc", "linux": "-gnu", "darwin": ""}[platform]
        return rel == f"prebuilt/{tag}{suffix}-napi-v9.node"
    if name == "@deepseek-ai/node-addon-system-" + tag:
        return rel == ("bin/glibc/system.node" if platform == "linux" else "bin/system.node")
    if name == "@vscode/ripgrep-" + tag:
        return rel == ("bin/rg.exe" if platform == "win32" else "bin/rg")
    # node-pty (MIT) runs the user's own terminal tab: only this target's prebuilt addon and its helpers.
    if name == "node-pty":
        allowed = {
            "darwin": {"pty.node", "spawn-helper"},
            "linux": {"pty.node"},
            "win32": {"conpty.node", "conpty_console_list.node", "conpty/conpty.dll", "conpty/OpenConsole.exe"},
        }[platform]
        return rel in {f"prebuilds/{tag}/{file}" for file in allowed}
    return False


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
    platform, arch, *_ = target.split("-")
    lock = read_json(LOCK)["packages"]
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
                require(meta["license"] in LICENSES, f"license requires review: {loc}")
                row["notices"] = []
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
                    if OFFICE_MARKER.search(data):
                        require(name in OFFICE_REFERENCES and not is_notice, f"unexpected Office content: {key}")
                    if POLICY_MARKER.search(rel.encode()) or OFFICE_MARKER.search(rel.encode()):
                        raise ValueError(f"restricted payload name: {key}")
                    if filename == "package.json" and folder != package:
                        nested = json.loads(data)
                        if nested.get("name"):
                            require(not forbidden(nested["name"]), f"restricted embedded manifest: {key}")
                            # Record embedded entry points, starter templates and benchmark manifests
                            # separately from packages installed under node_modules.
                            embedded[key] = {"name": nested["name"], "license": nested.get("license")}
                    binary = data.startswith(NATIVE_HEADERS) or path.suffix.lower() in NATIVE_SUFFIXES
                    if binary and not permitted_binary(name, rel, platform, arch):
                        omissions[key] = digest(data)
                        continue
                    if is_notice:
                        row["notices"].append(rel)
                    if binary:
                        native[key] = digest(data)
                    target_path = dest / key
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, target_path)
                    if binary and path.stat().st_mode & 0o111:
                        target_path.chmod(0o755)
                    files[key] = digest(data)
            if not reason:
                row["notices"].sort()
                require(row["notices"] or name in DECLARATION_ONLY, f"missing license evidence: {loc}")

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
