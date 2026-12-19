"""Frozen build inputs. Uses git objects, never a dirty checkout or Windows data folders."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "upstream.json").read_text(encoding="utf8"))


def digest(items):
    """Sort on POSIX names so Windows and preparation hosts obtain identical receipts."""
    records = [f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in items]
    return hashlib.sha256("".join(sorted(records, key=lambda line: line[66:])).encode()).hexdigest()


def take(n):
    return (n.startswith(("cmd/", "internal/", "config/", "migrations/sqlite/", "third_party/", "licenses/",
                          "client/", "cli/")) or n.startswith("docreader/") and n.endswith(".go") or
            n.startswith("website-docs/") and n.endswith((".go", ".md")) or
            n in ("docs/docs.go", "docs/swagger.json", ".env.lite.example", "LICENSE", "Makefile",
                  "THIRD_PARTY_NOTICES.md", "go.mod", "go.sum"))


def selected(folder):
    return ((f.relative_to(folder).as_posix(), f.read_bytes()) for f in folder.rglob("*") if f.is_file())


def check(items, name):
    receipt = digest(items.items())
    if len(items) != LOCK[name]["inputFiles"] or receipt != LOCK[name]["inputsSha256"]:
        raise ValueError(f"Unexpected {name} tree ({len(items)} files, {receipt})")
    return receipt


def weknora(archive, name="weknora"):
    spec = LOCK[name]
    if hashlib.sha256(archive).hexdigest() != spec["archiveSha256"]:
        raise ValueError("Unrecognized upstream archive")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        if z.comment.decode() != spec["commit"]:
            raise ValueError("Wrong commit")
        files = {n.split("/", 1)[1]: z.read(n) for n in z.namelist()
                 if not n.endswith("/") and take(n.split("/", 1)[1])}
    check(files, name)
    prefix = "previous/" if name == "previous" else ""
    return {prefix + "weknora/" + n: body for n, body in files.items()}


def host(repo):
    spec = LOCK["fundstrace"]
    result = subprocess.check_output(["git", "archive", "--format=zip", spec["commit"], "--",
        "app", "desktop", "frontend", "contracts", "static", "resources", "desktop_backend.py",
        "desktop_synthetic.py", "scripts/preview_synthetic.py", "requirements-dev.lock", "LICENSE",
        "THIRD_PARTY_NOTICES.md"], cwd=repo)
    with zipfile.ZipFile(io.BytesIO(result)) as z:
        files = {"host/" + n: z.read(n) for n in z.namelist() if not n.endswith("/") and
                 not n.startswith(("desktop/issuer/", "desktop/tests/", "desktop/harness/",
                                   "desktop/review-runtime/", "frontend/tests/")) and
                 n.split("/")[-1] not in ("AGENTS.md", "CLAUDE.md")}
        for dest, src, names in (
            ("profile", "desktop/review-runtime/profile", ("package.json", "cordis.patch.yml")),
            ("harness", "desktop/harness/runtime", ("package.json", "package-lock.json", "stage.py",
                                                      "verify.cjs", "reviewed.json")),
            ("pins", "desktop", ("llama-runtime.json", "model-manifest.json"))):
            files.update({dest + "/" + n: z.read(src + "/" + n) for n in names})
    check(files, "fundstrace")
    return files


def menu_inputs(archive):
    """Upstream MenuView and its actual dependencies. No changes to the pinned DSH source."""
    if hashlib.sha256(archive).hexdigest() != LOCK["dsh"]["sourceSha256"]:
        raise ValueError("Unexpected Harness menu archive")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        if z.comment.decode() != LOCK["dsh"]["commit"]:
            raise ValueError("Unexpected Harness commit")
        members = {}
        for n in z.namelist():
            name = n.split("/",1)[1]
            if n.endswith("/"):
                continue
            if (name == "LICENSE" or name.startswith("tsconfig") and name.endswith(".json")
                    or name.startswith(("packages/client/ui-primitives/src/client/icons/",
                                        "packages/client/ui-input-trigger/src/"))
                    or name.startswith("packages/client/ui-primitives/src/client/") and Path(name).name in
                       ("ReferenceIcon.tsx","MenuSurface.tsx","MenuSurface.module.css",
                        "useAnchoredMaxHeight.ts","overlay-top-margin.ts")
                    or name in ("packages/client/ui-primitives/package.json",
                                "packages/client/ui-input-trigger/package.json")):
                members[name]=z.read(n)
        return members


def home_inputs(repo):
    """The shipping workbench and native command-menu builder from the identical frozen checkout."""
    raw = subprocess.check_output(["git", "archive", "--format=zip", LOCK["fundstrace"]["commit"], "--",
        "desktop/harness", "docs/prototypes/agent-workbench", "scripts/agent_preview/native-ui"], cwd=repo)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files = {}
        for n in z.namelist():
            if n.endswith("/") or "/review/" in n or "/tests/" in n or n.endswith((".md",".gitignore")):
                continue
            if n.startswith("desktop/harness/runtime/") and Path(n).name not in ("verify.cjs", "reviewed.json"):
                continue
            if n.startswith("desktop/harness/client/") and Path(n).name not in ("client.js","package.json","index.js"):
                continue
            if n.startswith("docs/") and n.endswith(("desktop-preview.html","preview-fixture.tsx")):
                continue
            files[n]=z.read(n)
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Create an isolated source zip at a new path")
    parser.add_argument("--repo", type=Path, default=HERE.parents[1])
    parser.add_argument("--weknora-zip", type=Path)
    parser.add_argument("--dsh-zip", type=Path, help="Official GitHub codeload ZIP at the locked DSH commit")
    parser.add_argument("--previous-zip", type=Path, help="Also stage the v0.9.0 to v0.9.1 migration trial")
    args = parser.parse_args()
    spec = LOCK["weknora"]
    if args.weknora_zip:
        raw = args.weknora_zip.read_bytes()
    else:
        url = f"https://codeload.github.com/{spec['repo']}/zip/{spec['commit']}"
        with urllib.request.urlopen(url, timeout=180) as response:
            raw = response.read()
    panel=home_inputs(args.repo)
    check(panel, "home")
    files = {**host(args.repo), **weknora(raw), **{"panel/"+key: data for key,data in panel.items()}}
    if args.dsh_zip:
        raw_menu = args.dsh_zip.read_bytes()
    else:
        with urllib.request.urlopen("https://codeload.github.com/" + LOCK["dsh"]["repo"] +
                                    "/zip/" + LOCK["dsh"]["commit"], timeout=600) as response:
            raw_menu = response.read()
    menu=menu_inputs(raw_menu)
    check(menu,"menu")
    files.update({"dsh-menu/"+name: data for name,data in menu.items()})
    if args.previous_zip:
        files.update(weknora(args.previous_zip.read_bytes(), "previous"))
    for item in HERE.rglob("*"):
        if ("node_modules" not in item.parts and item.is_file() and not item.is_symlink()
                and item.suffix in (".py", ".cmd", ".txt", ".json", ".md", ".js", ".css", ".jsx", ".mjs", ".ts")):
            files["lab/" + item.relative_to(HERE).as_posix()] = item.read_bytes()
    files["launcher.cmd"] = files["lab/launcher.cmd"]
    files["setup.cmd"] = files["lab/setup.cmd"]
    with zipfile.ZipFile(args.output, "x", compression=zipfile.ZIP_DEFLATED) as out:
        for name in sorted(files):
            out.writestr(name, files[name])
    print(len(files), hashlib.sha256(args.output.read_bytes()).hexdigest())
