"""Windows-only interrupted-stage recovery; use a new synthetic workspace for every run."""
from pathlib import Path
import os
import re
import secrets
import subprocess
import sys
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import library
import runtime as rt
import staging


def abandon(label, token):
    if not re.fullmatch("testinterrupted[a-f0-9]{6}", label):
        raise ValueError("Use a disposable recovery exercise")
    root = rt.ROOT / label
    with library.own(root):
        _, folder = library.stage(root, None, token)
        (folder/"data").mkdir()
        (folder/"data/partial").write_bytes(b"interrupted")
        os._exit(29)


def run():
    root = rt.ROOT / ("testinterrupted"+secrets.token_hex(3))
    library.seed(root)
    checks = []

    def passed(value, label):
        assert value, label
        checks.append(label)

    # The subprocess owns just this private trial and exits without Python cleanup.
    token = secrets.token_hex(16)
    pointer = rt.digest(root/"current.json")
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), root.name, token], timeout=25)
    receipt, candidate = staging.paths(root, token)
    passed(result.returncode == 29 and receipt.is_file() and (candidate/"data/partial").is_file(), "abrupt_exit")
    with library.own(root):
        unregistered = root/("edition-"+secrets.token_hex(6))
        unregistered.mkdir()
        (unregistered/"keep").write_text("separate", encoding="ascii")
        outcome = staging.reconcile(root)
        passed(outcome == {"discarded":1,"retained":0} and not candidate.exists() and
               rt.digest(root/"current.json") == pointer, "discard_only_interrupted")
        passed((unregistered/"keep").read_text("ascii") == "separate", "unknown_untouched")
        passed(not any(staging.reconcile(root).values()), "restart_idempotent")
        with mock.patch.object(library.shutil, "disk_usage", return_value=type("Disk", (), {"free": 1024})()):
            try:
                library.stage(root, None, secrets.token_hex(16))
            except ValueError as exc:
                passed(str(exc).startswith("Insufficient space") and rt.digest(root/"current.json")==pointer
                       and not list(root.glob(".preparing-*")), "refuse_low_space_before_copy")
            else:
                raise AssertionError("Unexpected staging on a full drive")
        base = library.state(root)
        bad = secrets.token_hex(16)
        unknown = staging.reserve(root, bad, base)
        rt.write(unknown / ".preparing.json", {"operation":"mismatch"})
        passed(staging.reconcile(root, bad)["retained"] == 1 and unknown.is_dir(), "mismatched_claim_retained")
        stale = secrets.token_hex(16)
        other = staging.reserve(root, stale, base)
        for kind in ["lineage","undone","branches"]:
            current = library.state(root)
            op = secrets.token_hex(16)
            folder = staging.reserve(root,op,current)
            (folder/"keep").write_text("published",encoding="ascii")
            item = [folder.name]
            history = [*current["lineage"], *item] if kind=="lineage" else current["lineage"]
            branches = [{"number":7,"lineage":item}] if kind=="branches" else []
            library.switch(root,current,history,item if kind=="undone" else current.get("undone",[]),branches)
            passed(staging.finish(root,op)=="published" and (folder/"keep").read_text("ascii")=="published",
                   "preserved_"+kind)
        passed(staging.reconcile(root,stale)["retained"]==1 and other.exists(),"changed_base_retained")
        passed(not (root / "current.json").read_text("utf8").count(candidate.name), "no_partial_publication")
    print("Interrupted staging",len(checks),"passed",root.name,flush=True)
    rt.write(rt.ROOT / "logs" / (root.name+".json"),dict(workspace=root.name,complete=True,checks=checks))


if __name__=="__main__":
    rt.check_target()
    if len(sys.argv)==3:
        abandon(*sys.argv[1:])
    else:
        run()
