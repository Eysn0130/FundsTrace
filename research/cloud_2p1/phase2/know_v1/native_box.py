"""Narrow Linux application projection for independent public replay and native controls.

Only fixture bytes and the registered roles are projected. No Git database, other
worktree, previous response, scoring key, host token or live case is available to the
child. Source staging and evaluation run outside the child at separate boundaries.
"""
from argparse import ArgumentParser
from pathlib import Path
import os
import re
import subprocess
import sys
from time import monotonic

from .. import fresh, linux_pins
from ..engine import BINARY, PRIVATE, require
from . import data, peer_package, peer_recheck

LAB=Path("/lab")
EXT=LAB/"research/cloud_2p1"
WORK=EXT/".local/phase2"
OUT=Path("/results")
ROLES=("d1-2b","d3-nano","qwen35-9b")
MOUNT=("app","desktop/harness/runtime","desktop/review-runtime/profile","desktop/model-manifest.json",
       "resources/review-skills/import-column/SKILL.md","resources/review-skills/pair-correspondence/SKILL.md",
       "frontend/knowledge/rail.mjs")
FOLLOW=("readiness.py","local_library.py","delivery.py","projection.py","project_run.py")
BASE=("__init__.py","books.py","examples.py","chronology.py","lifecycle.py","mapping.py")
EXCLUDE={"columns_audit.py","issuer_audit.py","routes_audit.py","holdbacks.py","commitment.json",
         "scoring.py","candidate.py","observe.py","readback.py"}
ORIGINAL=tuple(x for x in fresh.AUTH if x not in EXCLUDE)


def scratch(label):
    require(re.fullmatch("[a-z][a-z0-9-]{2,49}",label),"unsafe label")
    dest=data.ROOT/("box-"+label)
    require(dest.resolve()==dest and dest.parent==data.ROOT, "unsafe scratch")
    return dest


def safe(p):
    require(p.is_absolute() and p.exists() and p.resolve()==p,"bad read-only projection")
    return p


def shared():
    files=fresh.git("ls-files","--",*MOUNT).splitlines()
    require(len(files)>200 and not fresh.git("status","--porcelain","--",*MOUNT) and
            not fresh.git("diff","--name-only","684989fb989ea63aede81f09e6a9888ba464d489","--",*MOUNT),
            "changed product")
    return files


def sources(*,measurement=False):
    out=shared()
    prefix="research/cloud_2p1/"
    out.extend(prefix+x for x in BASE)
    out.extend(prefix+"phase2/"+x for x in ORIGINAL)
    out.extend(prefix+"phase2/know_v1/"+x for x in FOLLOW)
    if measurement:
        out.append(prefix+"phase2/know_v1/subject_tap.py")
    require(len(set(out))==len(out),"duplicate mount")
    return sorted(out)


def identifies_measurement(stage,mode):
    return stage=="measure" and mode in ("registered","reference","pinned")


def identities(*,measurement=False):
    return {p:fresh.digest(safe(fresh.ROOT/p).read_bytes()) for p in sources(measurement=measurement)}


def command(folder,*,stage,mode):
    require(stage in ("probe","measure","withdraw","empty") and mode in ("registered","reference","pinned","rehearsal"),
            "unregistered projection")
    safe(folder)
    for p in (folder,folder/"cases",folder/"result"):
        require(safe(p).is_dir() and p.stat().st_uid==os.getuid() and not p.stat().st_mode & 0o077,"ownership")
    args=["/usr/bin/bwrap","--die-with-parent","--unshare-all","--new-session","--clearenv","--cap-drop","ALL",
          "--ro-bind","/usr","/usr","--symlink","usr/lib","/lib","--symlink","usr/lib64","/lib64",
          "--symlink","usr/bin","/bin","--proc","/proc","--dev","/dev","--tmpfs","/tmp"]
    for k,v in dict(PATH="/usr/bin:/bin", HOME="/tmp", LANG="C.UTF-8", TZ="UTC",
                    OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
                    TMPDIR=str(WORK/"tmp"), PYTHONDONTWRITEBYTECODE="1").items():
        args.extend(["--setenv",k,v])

    def expose(source,target=None):
        args.extend(["--ro-bind",safe(source),target or source])

    for item in ("memory.max","memory.stat","memory.events","cpu.max"):
        expose(Path("/sys/fs/cgroup")/item)
    parent=data.HERE.parents[1]
    package=parent/".venv"
    python=parent/".local/python"
    require((package/"bin/python").resolve().is_relative_to(python) and
            Path(sys.executable)==package/"bin/python", "unverified interpreter")
    expose(package)
    expose(python)
    measurement=identifies_measurement(stage,mode)
    for relative in sources(measurement=measurement):
        expose(fresh.ROOT/relative,LAB/relative)
    for p in (LAB/"static",LAB/"tests",WORK/"tmp",WORK/"models"):
        args.extend(["--dir",p])
    expose(BINARY, WORK/BINARY.relative_to(PRIVATE))
    args.extend(["--bind",folder/"cases",WORK/"runs","--bind",folder/"result",OUT])
    expose(folder/"questions.json",LAB/"questions.json")
    if stage in ("probe","measure"):
        expose(linux_pins.NODE,WORK/"pins/node")
        expose(linux_pins.TREE,WORK/"review-tree")
        expose(PRIVATE/"pins"/linux_pins.ARCHIVE,WORK/"pins"/linux_pins.ARCHIVE)
        expose(linux_pins.SERVER.parent,WORK/"llama")
        pins=linux_pins.entries()
        require(tuple(pins)==ROLES,"wrong subject")
        for item in pins.values():
            f=item["name"]
            expose(PRIVATE/"models"/f,WORK/"models"/f)
        expose(PRIVATE/"models/verified.json",WORK/"models/verified.json")
        peer_package.verify()
        expose(peer_package.HOOKS/"source/clock_v1.py",LAB/"clock_v1.py")
        if mode in ("reference","pinned") or stage=="probe":
            peer_recheck.verify()
            expose(peer_recheck.executable("first"),LAB/"ft25-runtime")
            expose(peer_package.HOOKS/"source/bridge_v2.py",LAB/"bridge_v2.py")
    entry=".subject_tap" if measurement else ".projection"
    args.extend(["--chdir",LAB,package/"bin/python","-B","-u","-m",__package__+entry,stage,mode])
    return args


def create(label):
    folder=scratch(label)
    folder.mkdir(mode=0o700)
    for part in ("cases","result"):
        (folder/part).mkdir(mode=0o700)
    return folder


def execute(folder,stage,mode):
    require(folder.name.startswith("box-") and folder==scratch(folder.name[4:]),"unknown experiment")
    if mode=="rehearsal":
        from . import native_practice
        require(stage!="probe" and fresh.binary(native_practice.public())==(folder/"questions.json").read_bytes(),
                "not the public rehearsal")
    elif stage!="probe":
        from . import native_lock
        native_lock.check_permit(folder,stage,mode)
    args=command(folder,stage=stage,mode=mode)
    measurement=identifies_measurement(stage,mode)
    manifest=identities(measurement=measurement)
    mark=dict(stage=stage,mode=mode,mount=fresh.digest(fresh.binary(manifest)),
              cases=fresh.digest((folder/"questions.json").read_bytes()),
              command=fresh.digest(fresh.binary(list(map(str,args)))))
    fresh.save(folder/(stage+"-start.json"),mark)
    with (folder/(stage+".log")).open("xb") as logfile:
        start=monotonic()
        trial=subprocess.run(args,env={},stdout=logfile,stderr=subprocess.STDOUT)
        elapsed=round(monotonic()-start,3)
    require(identities(measurement=measurement)==manifest and
            fresh.digest((folder/"questions.json").read_bytes())==mark["cases"],
            "mounted file changed while running")
    if stage=="probe" or mode in ("reference","pinned"):
        peer_recheck.verify()
    receipt=dict(**mark,elapsed=elapsed,exit=trial.returncode,
                 log=fresh.digest((folder/(stage+".log")).read_bytes()))
    fresh.save(folder/(stage+"-exit.json"),receipt)
    print(stage,trial.returncode,flush=True)
    require(trial.returncode==0, "failed private projection, inspect the preserved stage log")


def main():
    os.umask(0o077)
    p=ArgumentParser()
    p.add_argument("--probe",required=True)
    args=p.parse_args()
    folder=create(args.probe)
    fresh.save(folder/"questions.json",dict(probe=True,questions=[]))
    execute(folder,"probe","registered")


if __name__=="__main__":
    main()
