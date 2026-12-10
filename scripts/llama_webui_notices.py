"""Generate and check the npm notices of llama-server's built-in web interface.

The pinned llama.cpp server (desktop/llama-runtime.json) carries the compiled web
interface (ui/apps/chat) even though FundsTrace runs it with --no-webui. Its npm
packages are listed, with their license files, in a generated section at the end
of desktop/licenses/llama-runtime-NOTICE.txt, and recorded in
desktop/licenses/llama-webui-packages.json for the same release as the pin.

The list is a superset of what the bundle holds: every package the interface's
own source imports (type-only imports and tests excluded), the runtime
dependencies of those packages, and the code vendored in src/lib/vendors. It is
read from files only; nothing upstream is built or run.

    # in a llama.cpp checkout at the pinned commit, once:
    #   cd ui/apps/chat && npx npm@11 ci --ignore-scripts
    python scripts/llama_webui_notices.py generate <llama.cpp checkout>
    python scripts/llama_webui_notices.py check
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "desktop" / "llama-runtime.json"
NOTICE = ROOT / "desktop" / "licenses" / "llama-runtime-NOTICE.txt"
MANIFEST = ROOT / "desktop" / "licenses" / "llama-webui-packages.json"
BEGIN = "BEGIN GENERATED WEB INTERFACE PACKAGES"
END = "END GENERATED WEB INTERFACE PACKAGES"
RULE = "-" * 78
SOURCES = {".ts", ".js", ".mjs", ".svelte", ".css"}
SKIP = re.compile(r"\.(spec|test|stories)\.|\.d\.ts$")
IMPORT = re.compile(r"""(?:^|[\s;}])(?:import|export)\s+(?!type\b)(?:[^'";]*?\sfrom\s*)?['"]([^'"]+)['"]"""
                    r"""|import\(\s*['"]([^'"]+)['"]\s*\)""", re.M)
CSS_IMPORT = re.compile(r"""@(?:import|plugin)\s+['"]([^'"./][^'"]*)['"]""")
LICENSE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|notice)([.-].*)?$")
# Packages of the interface's own monorepo, under the interface's MIT license already in the NOTICE.
OWN = {"@ggml-org/llama-ui"}
# Terms a package keeps outside its top-level license file: llama-brand's logo permission and its CSS and font licenses.
EXTRA_TERMS = {"@ggml-org/llama-brand": ["BRAND-USAGE.md", "css/LICENSE", "fonts/OFL.txt"]}


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def package_name(specifier):
    parts = specifier.split("/")
    return "/".join(parts[:2]) if specifier.startswith("@") else parts[0]


def imported_packages(app):
    roots = set()
    for path in sorted((app / "src").rglob("*")):
        if not path.is_file() or path.suffix not in SOURCES or SKIP.search(path.name) or "vendors" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for found in IMPORT.findall(text):
            specifier = found[0] or found[1]
            if specifier.startswith(("$app/", "$env/", "$service-worker")):
                roots.add("@sveltejs/kit")
            elif not specifier.startswith((".", "/", "#", "$", "node:", "virtual:", "~")):
                roots.add(package_name(specifier))
        if path.suffix == ".css":
            roots.update(package_name(specifier) for specifier in CSS_IMPORT.findall(text))
    return roots - OWN


def resolve(name, start, app):
    # Node's lookup: the nearest node_modules/<name> going up from the importing package, ending at the app.
    folder = start
    while True:
        candidate = folder / "node_modules" / name
        if (candidate / "package.json").is_file():
            return candidate
        if folder == app:
            raise SystemExit(f"{name} is not installed (from {start.relative_to(app)})")
        folder = folder.parent
        while folder.name == "node_modules" or (folder.parent.name == "node_modules" and folder.name.startswith("@")):
            folder = folder.parent


def clean(text):
    # Line endings and trailing spaces only; the words are kept as the package ships them.
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n")).strip()


def license_texts(folder):
    files = sorted(path for path in folder.iterdir() if path.is_file() and LICENSE_FILE.match(path.name))
    return [(path.name, clean(path.read_text(encoding="utf-8"))) for path in files]


def collect(app):
    found, pending = {}, [(name, app) for name in sorted(imported_packages(app))]
    while pending:
        name, start = pending.pop()
        folder = resolve(name, start, app)
        if folder in found:
            continue
        package = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        found[folder] = package
        # Runtime dependencies only: optional ones here are native Node builds (e.g. canvas) a browser bundle never holds.
        pending.extend((dependency, folder) for dependency in sorted(package.get("dependencies", {})))
    entries = []
    for folder, package in found.items():
        declared = package.get("license") or package.get("licenses")
        texts = license_texts(folder) + [(name, clean((folder / name).read_text(encoding="utf-8")))
                                         for name in EXTRA_TERMS.get(package["name"], [])]
        if not texts and not isinstance(declared, str):
            raise SystemExit(f"{package['name']} has neither a license file nor a license field")
        entries.append({"name": package["name"], "version": package["version"],
                        "license": declared if isinstance(declared, str) else None,
                        "source": f"https://www.npmjs.com/package/{package['name']}/v/{package['version']}",
                        "texts": texts})
    vendors = app / "src" / "lib" / "vendors"
    for folder in sorted(path for path in vendors.iterdir() if path.is_dir()):
        texts = license_texts(folder)
        if not texts:
            raise SystemExit(f"Vendored {folder.name} has no license file")
        entries.append({"name": folder.name, "version": "vendored", "license": None,
                        "source": f"ui/apps/chat/src/lib/vendors/{folder.name}", "texts": texts})
    return sorted(entries, key=lambda entry: (entry["name"], entry["version"]))


def render(entries, release, commit):
    lines = [BEGIN, "",
             f"npm packages of the web interface compiled into llama-server (llama.cpp {release}, {commit}),",
             "with the license files they carry. The list is a superset of the bundle: every package the",
             "interface's source imports, their runtime dependencies, and the code vendored in",
             "ui/apps/chat/src/lib/vendors. Generated by scripts/llama_webui_notices.py; do not edit by hand.", ""]
    for entry in entries:
        lines += [RULE, f"{entry['name']} {entry['version']}", f"License: {entry['license'] or 'see the license file'}",
                  f"Source: {entry['source']}", ""]
        if not entry["texts"]:
            lines += [f"The package carries no license file; its package.json declares {entry['license']}.", ""]
        for name, text in entry["texts"]:
            lines += [f"[{name}]", "", text, ""]
    return "\n".join(lines + [RULE, END]) + "\n"


def manifest_of(entries, release, commit, section):
    return {"release": release, "commit": commit, "sectionSha256": sha256(section),
            "packages": [{"name": entry["name"], "version": entry["version"], "license": entry["license"],
                          "files": {name: sha256(text) for name, text in entry["texts"]}} for entry in entries]}


def split_notice(text):
    start = text.find(BEGIN)
    if start < 0 or text.count(BEGIN) != 1 or text.count(END) != 1 or not text.endswith(END + "\n"):
        raise SystemExit("The NOTICE must end with exactly one generated web interface section")
    return text[:start], text[start:]


def generate(upstream):
    upstream = Path(upstream).resolve()
    pin = json.loads(PIN.read_text(encoding="utf-8"))
    commit = subprocess.run(["git", "-C", str(upstream), "rev-parse", "HEAD"], check=True,
                            capture_output=True, text=True).stdout.strip()
    tag = subprocess.run(["git", "-C", str(upstream), "rev-parse", f"{pin['release']}^{{commit}}"],
                         capture_output=True, text=True).stdout.strip()
    if tag and tag != commit:
        raise SystemExit(f"The checkout is {commit}, not {pin['release']} ({tag})")
    entries = collect(upstream / "ui" / "apps" / "chat")
    section = render(entries, pin["release"], commit)
    head, _ = split_notice(NOTICE.read_text(encoding="utf-8"))
    notice = head + section
    NOTICE.write_bytes(notice.encode("utf-8"))
    MANIFEST.write_text(json.dumps(manifest_of(entries, pin["release"], commit, section), indent=1, ensure_ascii=False)
                        + "\n", encoding="utf-8")
    # The NOTICE is pinned like the other shipped files.
    raw = PIN.read_text(encoding="utf-8")
    entry = pin["files"]["NOTICE.txt"]
    data = notice.encode("utf-8")
    raw = re.sub(rf'("NOTICE\.txt": \{{\s*"bytes": ){entry["bytes"]}(,\s*"sha256": "){entry["sha256"]}"',
                 rf'\g<1>{len(data)}\g<2>{hashlib.sha256(data).hexdigest()}"', raw, count=1)
    PIN.write_text(raw, encoding="utf-8")
    if json.loads(raw)["files"]["NOTICE.txt"]["sha256"] != hashlib.sha256(data).hexdigest():
        raise SystemExit("Could not update the NOTICE pin")
    print(f"{len(entries)} packages")


def check():
    pin = json.loads(PIN.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if manifest["release"] != pin["release"]:
        raise SystemExit(f"Web interface notices are for {manifest['release']}, the pin is {pin['release']}: regenerate")
    _, section = split_notice(NOTICE.read_text(encoding="utf-8"))
    if sha256(section) != manifest["sectionSha256"]:
        raise SystemExit("The generated web interface section was edited or is stale: regenerate")
    named = re.findall(rf"^{re.escape(RULE)}\n(\S+) (\S+)\n", section, re.M)
    if named != [(package["name"], package["version"]) for package in manifest["packages"]]:
        raise SystemExit("The NOTICE and the package record name different packages")
    return len(named)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("generate").add_argument("upstream")
    commands.add_parser("check")
    args = parser.parse_args(argv)
    if args.command == "generate":
        generate(args.upstream)
    else:
        print(f"{check()} web interface packages match the pin")


if __name__ == "__main__":
    sys.exit(main())
