"""Four-process raw replay for the separately versioned deterministic policy.

The application worker loads only inputs. It never sees a judge response, score file,
answer key, explanation or username. The product reads original native bytes directly.
"""
from argparse import ArgumentParser
import os
import subprocess
import sys

from .. import composition, fresh
from ..engine import require
from . import raw_application, readiness, workflow

VERSION = "raw-books/1"


def enroll(folder, mode):
    composition.check(folder)
    require(mode in ("open","locked"), "unregistered mode")
    fresh.save(folder/"raw-protocol.json",dict(mode=mode,version=VERSION))


def inventory(folder):
    composition.check(folder)
    design = fresh.read(folder/"raw-protocol.json")
    require(design["version"] == VERSION, "different build")
    if design["mode"]=="open":
        return readiness.public()
    from . import native_lock
    require(design["mode"]=="locked" and native_lock.application("business")==folder,"unbound protocol")
    return native_lock.samples()


def worker(folder,stage):
    require(stage in workflow.ORDER,"unknown stage")
    questions = inventory(folder)
    done = {}
    if stage!="apply":
        workflow.previous(folder,workflow.ORDER[workflow.ORDER.index(stage)-1],questions)
        first = workflow.previous(folder,"apply",questions)
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    with raw_application.session(folder) as client:
        for key,sample in questions.items():
            print("start",stage,"raw",sample.kind,flush=True)
            if stage=="apply":
                result = raw_application.apply(client,sample)
            else:
                result = raw_application.restart(client,sample,first[key],stage)
            done[key] = fresh.save(folder/(stage+"-"+key+".json"),result)
            print("done",stage,"raw",sample.kind,flush=True)
    fresh.save(folder/(stage+".complete"),done)


def entries(folder):
    questions = inventory(folder)
    groups = [workflow.previous(folder,s,questions) for s in workflow.ORDER]
    result = {}
    for key,sample in questions.items():
        first,cold,after,last = (g[key] for g in groups)
        adopted = first["adopted"]
        physical = sample.identity()
        n = len(first["sources"])
        require(first["report"]["source"]==physical and n==(
                int(adopted) if sample.kind=="direction" else len(sample.bodies))
                and (not n or [v["digest"] for v in first["sources"]]==physical["digests"])
                and cold==dict(cold=True,repeat=True,withdrawal=bool(n)) and
                after==last==dict(empty=True,withdrawn=n), "incomplete application lifecycle")
        require(adopted==(first["readback"]["answer"]["claim"]!="unknown"),"unreported action")
        checks = ["physical_source","readback","repeat","cold","cold_repeat","cold_after_retirement","empty"]
        if n:
            checks.extend(["stale_withdrawal","withdraw","withdraw_all","repeated_withdrawal"])
        if adopted:
            checks.extend(["rollback","stale","scope","transaction","rule_origin"])
        result[key] = dict(source=physical,challenge=first["report"],read=first["readback"],
                           adopted=adopted,checks=checks,retired=n,model=False)
    return dict(version=VERSION,positions=result)


def run(folder,begin="apply"):
    print("application",folder.name,flush=True)
    for stage in workflow.ORDER[workflow.ORDER.index(begin):]:
        require(not (folder/(stage+".complete")).exists() and not list(folder.glob(stage+"-*.json")),
                "protect existing records")
        subprocess.run([sys.executable,"-B","-u","-m",__spec__.name,"--worker",folder.name,stage],check=True)
    print("observations",fresh.save(folder/"observations.json",entries(folder)))


def main():
    parser = ArgumentParser()
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--open",action="store_true")
    choice.add_argument("--worker",nargs=2)
    choice.add_argument("--continue-open",nargs=2)
    args = parser.parse_args()
    os.umask(0o077)
    if args.worker:
        return worker(composition.RUNS/args.worker[0],args.worker[1])
    if args.continue_open:
        name,stage = args.continue_open
        folder = composition.RUNS/name
        composition.check(folder)
        require(fresh.read(folder/"raw-protocol.json")["mode"]=="open" and stage in workflow.ORDER[1:],
                "open restart only")
        return run(folder,begin=stage)
    folder=composition.create()
    enroll(folder,"open")
    run(folder)


if __name__=="__main__":
    main()
