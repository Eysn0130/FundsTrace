"""Pack the Harness and review trees as archives for the Windows installer, with their receipt.

NSIS writes the Harness tree's ~42k files in about 4 minutes; the installed app unpacks one archive in under a
minute (desktop/runtime-unpack.cjs for the Agent panel, app/services/official_review_host.py for the review).

    python scripts/runtime_archive.py OUT --harness STAGE --review REVIEW [--tar TAR]

writes OUT/harness-runtime.tar, OUT/review-runtime.tar and OUT/runtime-archives.json. Each archive holds regular
files only (folders come from their paths), in sorted order with fixed owner and time, so the same tree gives the
same bytes. The build stops when a name is not plain ASCII, an entry is a link, or the deepest name leaves too little
room for the user's folder below MAX_PATH. With --tar, each archive is unpacked once with that program (the system
tar.exe the app uses) and compared file by file with its source.
"""
import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services import official_review_runtime  # noqa: E402

# Room left for C:\Users\<name>\AppData\Local\FundsTrace\r\h-xxxxxxxx\ below MAX_PATH (259): 72 characters.
DEEPEST = {"harness": 186, "review": 186}
REVIEW_NODE = "fundstrace-review-node.exe"
CHUNK = 1 << 20


class ArchiveError(Exception):
    pass


def _files(source, skip=()):
    out = []
    for folder, dirs, names in os.walk(source):
        for name in dirs + names:
            info = os.lstat(Path(folder, name))
            # Symbolic links, and junctions and other reparse points on Windows (Python 3.11 has no is_junction).
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ArchiveError("link in tree")
        dirs.sort()
        for name in names:
            relative = Path(folder, name).relative_to(source).as_posix()
            if relative in skip:
                continue
            if not relative.isascii() or not relative.isprintable():
                raise ArchiveError("name is not plain ASCII")
            if not stat.S_ISREG(os.lstat(Path(folder, name)).st_mode):
                raise ArchiveError("entry is not a regular file")
            out.append(relative)
    if not out:
        raise ArchiveError("empty tree")
    return sorted(out)


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pack(source, archive, kind, skip=()):
    files = _files(source, skip)
    deepest = max(len(name) for name in files)
    if deepest > DEEPEST[kind]:
        raise ArchiveError(f"{kind} name of {deepest} characters exceeds {DEEPEST[kind]}")
    size = 0
    # dereference: a hard-linked file goes in as a regular file with its data (symbolic links were refused above).
    with tarfile.open(archive, "w", format=tarfile.PAX_FORMAT, dereference=True) as tar:
        for name in files:
            info = tar.gettarinfo(Path(source, name), arcname=name)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = 0
            info.mode = 0o644
            info.pax_headers = {}
            size += info.size
            with open(Path(source, name), "rb") as handle:
                tar.addfile(info, handle)
    return {"archive": Path(archive).name, "sha256": _sha256(archive), "bytes": size, "entries": len(files),
            "deepest": deepest}, files


def check(tar_program, archive, source, files):
    """Unpack as the app does (archive on stdin, folder as working directory) and compare every file."""
    with tempfile.TemporaryDirectory() as folder:
        with open(archive, "rb") as handle:
            subprocess.run([tar_program, "-xf", "-"], stdin=handle, cwd=folder, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        unpacked = _files(folder)
        if unpacked != files:
            raise ArchiveError("unpacked file set differs")
        for name in files:
            if _sha256(Path(folder, name)) != _sha256(Path(source, name)):
                raise ArchiveError("unpacked file differs")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("out")
    parser.add_argument("--harness", required=True)
    parser.add_argument("--review", required=True)
    parser.add_argument("--target", default="win32-x64")
    parser.add_argument("--tar")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = Path(args.harness, "manifest.json").read_bytes()
    receipts = {}
    harness, harness_files = pack(args.harness, out / "harness-runtime.tar", "harness")
    receipts["harness"] = {"id": hashlib.sha256(manifest).hexdigest()[:8], **harness}
    # The review's Node stays beside the archive: afterPack checks it against the reviewed digest.
    review, review_files = pack(args.review, out / "review-runtime.tar", "review", skip=(REVIEW_NODE,))
    receipts["review"] = {"id": official_review_runtime.archive_id(args.target), **review}
    if args.tar:
        check(args.tar, out / "harness-runtime.tar", args.harness, harness_files)
        check(args.tar, out / "review-runtime.tar", args.review, review_files)
    (out / "runtime-archives.json").write_text(json.dumps(receipts, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({kind: {k: v for k, v in r.items() if k != "archive"} for kind, r in receipts.items()}))


if __name__ == "__main__":
    try:
        main()
    except ArchiveError as error:
        print(f"runtime archive refused: {error}", file=sys.stderr)
        sys.exit(1)
