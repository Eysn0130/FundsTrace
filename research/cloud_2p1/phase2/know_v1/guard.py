"""Publication barriers shared by follow-up trials. Reads only this dedicated Git ref."""
import json
import re
import subprocess

from .. import fresh
from ..engine import require
from ..fresh import binary, digest
from . import data

BRANCH = "codex/cloud-2p1-evidence"
LINK = "https://github.com/Eysn0130/FundsTrace.git"


def public_head():
    revision = fresh.git("rev-parse", "HEAD")
    require(fresh.git("branch","--show-current") == BRANCH and fresh.git("remote","get-url","origin") == LINK,
            "wrong branch or remote")
    require(fresh.git("ls-remote","--exit-code","origin","refs/heads/"+BRANCH).split() ==
            [revision, "refs/heads/"+BRANCH], "verify exact publication first")
    return revision


def name(file):
    require(file.is_file() and file.parent == data.HERE and file.resolve() == file, "unexpected scope")
    return str(file.relative_to(fresh.ROOT))


def committed(file, revision="HEAD"):
    require(revision == "HEAD" or re.fullmatch("[a-f0-9]{40}",revision), "invalid publication commit")
    raw = file.read_bytes()
    checked = subprocess.check_output(["git","show",revision+":"+name(file)],cwd=fresh.ROOT)
    require(checked == raw, "unpublished or changed observation")
    item = json.loads(raw)
    require(binary(item) == raw, "partial or noncanonical publication")
    return item


def record(path,item):
    require(path.parent == data.HERE and not path.is_symlink(), "wrong scope")
    raw = binary(item)
    with path.open("xb") as output:
        output.write(raw)
    return digest(raw)


def files(names):
    paths = [data.HERE/f for f in sorted(set(names))]
    require(not fresh.git("status","--porcelain","--",*(name(f) for f in paths)), "unpublished changes")
    return {f.name:digest(f.read_bytes()) for f in paths}


def build(names):
    extra = ("resources", "frontend")
    require(not fresh.git("status","--porcelain","--",*extra) and
            not fresh.git("diff","--name-only","684989fb989ea63aede81f09e6a9888ba464d489","--",*extra),
            "shared resources changed")
    return dict(implementation=files(names), original=fresh.fingerprint(),
                resources={k:fresh.git("rev-parse","HEAD:"+k) for k in extra})


def check_lock(path, revision, stamp, build_id):
    plan = committed(path, revision)
    require(plan["build"] == build_id and digest(binary(plan)) == stamp, "plan drift")
    require(fresh.git("merge-base",plan["source"],revision) == plan["source"] and
            fresh.git("merge-base",revision,"HEAD") == revision, "unrelated lock")
    return plan
