"""Build the knowledge-base engine (WeKnora Lite) from its locked commit and check what goes in.

The lock is scripts/knowledge/upstream.json: the upstream commit, the reviewed
file replacements applied with Go's own -overlay (the upstream tree is never
edited), the Windows Go and GCC archives by SHA-256, and the license policy.

    python scripts/knowledge/build_engine.py build --work <dir> --out <dir> [--twice]

`build` fetches the commit with git (the commit id is the integrity check),
compiles with -mod=readonly (go.sum is the integrity check for modules),
asserts that every replaced module is absent (module list and symbol
strings), classifies the license of every linked module, and stages the
engine, its jieba dictionary, config, migrations and license texts with a
receipt of sizes and SHA-256. `--twice` builds again in a fresh cache and
compares the engine digest.

On Windows the pinned Go and GCC archives are used. Elsewhere (only for local
checks, never for a package) the `go` on PATH fetches the pinned Go version
through the checksum database and the system C compiler is used.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "upstream.json").read_text("utf-8"))
WINDOWS = os.name == "nt"
DENIED = re.compile(r"\b(?:A|L)?GPL\b")


def sha256_file(path):
    with open(path, "rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def need(path, expected, what):
    actual = sha256_file(path)
    if actual != expected:
        raise SystemExit(f"{what}: SHA-256 {actual} does not match the lock {expected}")


def run(args, cwd, env, capture=False):
    args = [str(a) for a in args]
    # Windows resolves a bare program name with this process's PATH, not env's: name the tool exactly.
    found = shutil.which(args[0], path=env.get("PATH")) if env else None
    if found:
        args[0] = found
    result = subprocess.run(args, cwd=cwd, env=env, check=True, text=True,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout


def fetch(url, expected, dest):
    if not dest.is_file():
        part = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(url, timeout=600) as response, open(part, "wb") as out:
            shutil.copyfileobj(response, out)
        need(part, expected, dest.name)
        part.rename(dest)
    need(dest, expected, dest.name)
    return dest


def toolchain(work):
    """Return the environment with the pinned Go and C compiler on PATH."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GO", "CGO_"))}
    if WINDOWS:
        cache = work / "downloads"
        cache.mkdir(parents=True, exist_ok=True)
        for name, folder in (("go", "go"), ("gcc", "mingw64")):
            pin = LOCK["toolchain"][name]["windows-amd64"]
            archive = fetch(pin["url"], pin["sha256"], cache / Path(pin["url"]).name)
            if not (work / folder).is_dir():
                with zipfile.ZipFile(archive) as z:
                    z.extractall(work)
        env["PATH"] = os.pathsep.join([str(work / "go" / "bin"), str(work / "mingw64" / "bin"), env["PATH"]])
        env.update(GOTOOLCHAIN="local", CC="gcc", CXX="g++")
    else:
        env["GOTOOLCHAIN"] = LOCK["toolchain"]["go"]["version"]
    env.update(GOFLAGS="-mod=readonly", GOPROXY="https://proxy.golang.org", GOENV="off", CGO_ENABLED="1",
               GOPATH=str(work / "gopath"), GOCACHE=str(work / "gocache"),
               CGO_CFLAGS="-Wno-deprecated-declarations")
    version = run(["go", "env", "GOVERSION"], work, env, capture=True).strip()
    if version != LOCK["toolchain"]["go"]["version"]:
        raise SystemExit(f"Go {version} is not the locked {LOCK['toolchain']['go']['version']}")
    return env


def source(work, env):
    src = work / "src"
    commit = LOCK["weknora"]["commit"]
    if not (src / ".git").is_dir():
        src.mkdir(parents=True)
        run(["git", "init", "-q"], src, env)
        # The lock pins upstream bytes; a Windows checkout must not rewrite line endings.
        run(["git", "config", "core.autocrlf", "false"], src, env)
        run(["git", "fetch", "-q", "--depth", "1", LOCK["weknora"]["repo"], commit], src, env)
        run(["git", "checkout", "-q", "FETCH_HEAD"], src, env)
    head = run(["git", "rev-parse", "HEAD"], src, env, capture=True).strip()
    if head != commit or run(["git", "status", "--porcelain"], src, env, capture=True).strip():
        raise SystemExit("The engine source is not the clean locked commit")
    need(src / "LICENSE", LOCK["weknora"]["licenseSha256"], "WeKnora LICENSE")
    need(src / "THIRD_PARTY_NOTICES.md", LOCK["weknora"]["noticesSha256"], "WeKnora notices")
    return src


def overlay(src, work):
    replace = {}
    for item in LOCK["overlay"]:
        original = src / item["path"]
        need(original, item["upstreamSha256"], item["path"])
        replacement = HERE / item["replacement"]
        need(replacement, item["replacementSha256"], item["replacement"])
        replace[str(original.resolve())] = str(replacement.resolve())
    path = work / "overlay.json"
    path.write_text(json.dumps({"Replace": replace}), "utf-8")
    return path


def compile_engine(src, env, overlay_file, target):
    if WINDOWS:
        # sqlite-vec's cgo code includes <sqlite3.h>; go-sqlite3 ships it as sqlite3-binding.h.
        include = Path(env["GOPATH"]).parent / "include"
        include.mkdir(exist_ok=True)
        run(["go", "mod", "download", "github.com/mattn/go-sqlite3"], src, env)
        sqlite = Path(run(["go", "list", "-m", "-f", "{{.Dir}}", "github.com/mattn/go-sqlite3"], src, env,
                          capture=True).strip())
        shutil.copyfile(sqlite / "sqlite3-binding.h", include / "sqlite3.h")
        env = dict(env, CGO_CPPFLAGS="-I" + include.as_posix())
    w = LOCK["weknora"]
    flags = ["-s", "-w", "-X", "github.com/Tencent/WeKnora/internal/handler.Edition=" + w["edition"],
             "-X", "github.com/Tencent/WeKnora/internal/handler.Version=" + w["tag"],
             "-X", "github.com/Tencent/WeKnora/internal/handler.CommitID=" + w["commit"],
             "-X", "google.golang.org/protobuf/reflect/protoregistry.conflictPolicy=warn"]
    if WINDOWS:
        flags.append("-extldflags=-static")
    run(["go", "build", "-trimpath", "-overlay", overlay_file, "-tags", w["tags"], "-ldflags", " ".join(flags),
         "-o", target, w["package"]], src, env)
    return target


def linked_modules(binary, env, cwd):
    out = run(["go", "version", "-m", binary], cwd, env, capture=True)
    modules = {}
    last = None
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0] == "dep":
            last = parts[1]
            modules[last] = {"version": parts[2], "sum": parts[3] if len(parts) > 3 else ""}
        elif parts and parts[0] == "=>":
            # A replace directive in upstream go.mod (checked by go.sum like any module).
            # Local directory replacements carry no version and are refused.
            if last is None or len(parts) < 4:
                raise SystemExit("Unversioned module replacement: " + line.strip())
            modules[last] = {"version": parts[2], "sum": parts[3], "replacedBy": parts[1]}
    return modules


def assert_removed(binary, modules):
    data = Path(binary).read_bytes()
    for item in LOCK["overlay"]:
        name = item["removes"]
        if name in modules or name.encode() in data:
            raise SystemExit(f"{name} is still linked into the engine")


def classify(text):
    t = " ".join(text.lower().split())
    if "mozilla public license" in t and "version 2.0" in t:
        return "MPL-2.0"
    if "gnu affero general public license" in t:
        return "AGPL"
    if "gnu lesser general public license" in t or "gnu library general public license" in t:
        return "LGPL"
    if "gnu general public license" in t:
        return "GPL"
    if "apache license" in t and "version 2.0" in t:
        return "Apache-2.0"
    if "permission is hereby granted, free of charge" in t:
        return "MIT"
    if "redistribution and use in source and binary forms" in t:
        return "BSD-3-Clause" if "endorse or promote" in t else "BSD-2-Clause"
    if "permission to use, copy, modify, and/or distribute" in t or "permission to use, copy, modify, and distribute" in t:
        return "PostgreSQL" if "postgresql" in t or "regents of the university of california" in t else "ISC"
    if "creative commons" in t:
        return "CC-BY-SA-4.0 (documentation only)"
    if "this is free and unencumbered software released into the public domain" in t:
        return "Unlicense"
    return "unknown"


LICENSE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|notice)([-._].*)?$")


def module_dirs(src, env, overlay_file):
    out = run(["go", "list", "-deps", "-overlay", overlay_file, "-tags", LOCK["weknora"]["tags"],
               "-f", "{{with .Module}}{{.Path}}\t{{.Version}}\t{{.Dir}}{{end}}", LOCK["weknora"]["package"]],
              src, env, capture=True)
    dirs = {}
    for line in out.splitlines():
        if line.strip():
            path, version, folder = line.split("\t")
            dirs[path] = (version, folder)
    return dirs


def licenses(modules, dirs, staging):
    """Classify every linked module. Denied or unknown (without an exact exception) fails the build."""
    exceptions = {(e["module"], e["version"]): e for e in LOCK["licenses"]["exceptions"]}
    allowed = set(LOCK["licenses"]["allowed"])
    report, failures = [], []
    folder = staging / "licenses" / "go"
    folder.mkdir(parents=True, exist_ok=True)
    for path, info in sorted(modules.items()):
        version = info["version"]
        exception = exceptions.get((path, version))
        if exception:
            if exception["goSum"] != info["sum"]:
                failures.append(f"{path} {version}: go.sum {info['sum']} is not the reviewed {exception['goSum']}")
                continue
            texts = []
            for name, digest in zip(exception["texts"], exception["textSha256"]):
                need(HERE / name, digest, name)
                texts.append((HERE / name).read_text("utf-8"))
            kinds = [exception["license"]]
        else:
            _, module_dir = dirs.get(path, (None, None))
            texts = []
            if module_dir and Path(module_dir).is_dir():
                texts = [f.read_text("utf-8", errors="replace") for f in sorted(Path(module_dir).iterdir())
                         if f.is_file() and LICENSE_FILE.match(f.name)]
            kinds = sorted({classify(t) for t in texts} - {"unknown"}) or ["unknown"]
            bad = [k for k in kinds if DENIED.search(k) or k not in allowed]
            if bad or not texts:
                failures.append(f"{path} {version}: {', '.join(kinds) if texts else 'no license file'}")
                continue
        (folder / (re.sub(r"[^A-Za-z0-9._-]", "_", path) + ".txt")).write_text(
            f"{path} {version}\n\n" + "\n\n----\n\n".join(texts), "utf-8")
        report.append({"module": path, "version": version, "license": " AND ".join(kinds),
                       "presumed": bool(exception)})
    if failures:
        raise SystemExit("License policy failed:\n  " + "\n  ".join(failures))
    return report


def stage(src, engine, dirs, staging):
    shutil.copyfile(engine, staging / LOCK["engine"]["name"])
    shutil.copytree(src / "config", staging / "config")
    shutil.copytree(src / "migrations", staging / "migrations")
    _, jieba = dirs["github.com/yanyiwu/gojieba"]
    shutil.copytree(Path(jieba) / "deps" / "cppjieba" / "dict", staging / "dict")
    shutil.copyfile(src / "LICENSE", staging / "licenses" / "WeKnora-LICENSE.txt")
    shutil.copyfile(src / "THIRD_PARTY_NOTICES.md", staging / "licenses" / "WeKnora-THIRD_PARTY_NOTICES.md")
    files = {}
    for path in sorted(staging.rglob("*")):
        if path.is_file():
            files[path.relative_to(staging).as_posix()] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
    return files


def build(work, out, twice):
    work = work.resolve()
    out = out.resolve()
    if out.exists():
        raise SystemExit("The output folder must not exist yet")
    work.mkdir(parents=True, exist_ok=True)
    env = toolchain(work)
    src = source(work, env)
    overlay_file = overlay(src, work)
    engine = compile_engine(src, env, overlay_file, work / "first" / LOCK["engine"]["name"])
    modules = linked_modules(engine, env, src)
    assert_removed(engine, modules)
    dirs = module_dirs(src, env, overlay_file)
    out.mkdir(parents=True)
    report = licenses(modules, dirs, out)
    digest = sha256_file(engine)
    repeat = None
    if twice:
        again = dict(env, GOCACHE=str(work / "gocache-second"))
        second = compile_engine(src, again, overlay_file, work / "second" / LOCK["engine"]["name"])
        repeat = sha256_file(second)
    files = stage(src, engine, dirs, out)
    receipt = {"engine": {"name": LOCK["engine"]["name"], "sha256": digest, "bytes": engine.stat().st_size,
                          "secondBuildSha256": repeat, "reproducible": None if repeat is None else repeat == digest,
                          "lockedSha256": LOCK["engine"]["sha256"]},
               "weknora": {k: LOCK["weknora"][k] for k in ("tag", "commit")},
               "go": run(["go", "env", "GOVERSION"], src, env, capture=True).strip(),
               "platform": sys.platform, "removed": [o["removes"] for o in LOCK["overlay"]],
               "modules": report, "files": files}
    (out / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), "utf-8")
    if LOCK["engine"]["sha256"] and WINDOWS and digest != LOCK["engine"]["sha256"]:
        raise SystemExit(f"Engine {digest} is not the locked {LOCK['engine']['sha256']}")
    print(json.dumps({"sha256": digest, "bytes": engine.stat().st_size, "secondBuildSha256": repeat,
                      "modules": len(report)}))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--work", type=Path, required=True)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--twice", action="store_true")
    args = parser.parse_args()
    build(args.work, args.out, args.twice)


if __name__ == "__main__":
    main()
