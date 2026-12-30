"""Independent lifecycle and one-use cold starts for the three demonstrably untouched positions."""
from argparse import ArgumentParser
import os
import re
import secrets
import shutil
import subprocess
import sys
from time import monotonic

from .. import fresh
from ..engine import require
from ..fresh import binary, digest, read, save
from . import data, guard, native_box as box, native_facts as facts, native_lock as lock
from . import native_prefix as prefix, native_stop as stopped

REVIEWED = ("native_stop.py", "native_prefix.py", "native_recovery.py", "native_recovery_worker.py",
            "native_recovery_spec.py", "NATIVE_RECOVERY.md", "native_stop.json")
WORKER = data.HERE/"native_recovery_worker.py"
PROFILE = "ft25-native-recovery/1"
ROOT = stopped.ROOT
SLOTS = ("restore","fourth","fifth","sixth")
PHASES = ("measure","withdraw","empty")
PLAN = data.HERE/"native_recovery_plan.json"
AUTH = ROOT/"authorization.json"


def tail(cohort, slot):
    require(slot in SLOTS[1:] and cohort["mode"] == "registered" and cohort["kind"] == "controls",
            "wrong treatment or reserved slot")
    order = cohort["order"]
    require(type(order) is list and order == sorted(order), "not the enrolled order")
    require(len(set(order)) == len(order) == 6 and set(order) == set(cohort["questions"]), "incomplete order")
    key = order[SLOTS.index(slot)+2]
    require(key not in order[:3], "already measured")
    return dict(kind="controls",mode="registered",order=[key],questions={key:cohort["questions"][key]})


def protocol(head):
    require(fresh.git("merge-base",prefix.PUBLISHED,head) == prefix.PUBLISHED, "different failed run")
    return dict(schema=PROFILE, source=head, build=guard.build(REVIEWED), original=stopped.PLAN,
                incident=prefix.PIN, original_positions=6, observed_prefix=3, original_completed=2,
                original_incomplete_pair=1, untouched=3, cold_remaining_stores=3, treatment="registered",
                deadlines=lock.verify()["budgets"], recovery_operations=["withdraw","empty"],
                residual_operations=list(PHASES), **prefix.LIMITS)


def prepare():
    require(not PLAN.exists() and not AUTH.exists(), "duplicate registration")
    head = guard.public_head()
    root,cohort = prefix.frozen()
    prefix.probe(root,cohort)
    plan = protocol(head)
    require(head == guard.public_head(), "publication moved")
    print("RESULT", guard.record(PLAN,plan))


def authorize():
    require(not AUTH.exists(), "already enrolled")
    head = guard.public_head()
    declaration = guard.committed(PLAN,head)
    require(binary(protocol(declaration["source"])) == binary(declaration), "unpublished protocol")
    root,cohort = prefix.frozen()
    prefix.probe(root,cohort)
    names = {slot:"stop-"+secrets.token_hex(12) for slot in SLOTS}
    require(len(set(names.values())) == 4 and not any(box.scratch(name).exists() for name in names.values()),
            "target already occupied")
    require(guard.public_head() == head, "different publication")
    save(AUTH,dict(revision=head,plan=digest(binary(declaration)),names=names))
    print("RESULT enrolled", digest(binary(declaration)))


def scope(slot, name):
    require(slot in SLOTS and re.fullmatch(r"stop-[a-f0-9]{24}", name), "unexpected context")
    return "restore" if slot == "restore" else "remaining"


def unique(names):
    require(set(names) == set(SLOTS) and len(set(names.values())) == len(SLOTS)
            and all(scope(s,n) for s,n in names.items()), "not separate applications")


def locked():
    enrollment = read(AUTH)
    binding = guard.check_lock(PLAN,enrollment["revision"],enrollment["plan"],guard.build(REVIEWED))
    require(binary(binding) == binary(protocol(binding["source"])), "changed protocol")
    names = enrollment["names"]
    unique(names)
    original,cohort = prefix.frozen()
    population = {"restore":cohort, **{slot:tail(cohort,slot) for slot in SLOTS[1:]}}
    require([population[s]["order"][0] for s in SLOTS[1:]] == cohort["order"][3:], "repeated or missing")
    targets = {s:box.scratch(name) for s,name in names.items()}
    require(original not in targets.values(), "original application")
    return enrollment,targets,population


def stages(slot):
    require(slot in SLOTS, "unknown slot")
    return PHASES[1:] if slot == "restore" else PHASES


def command(folder, stage, which):
    require(stage in PHASES and which in ("remaining","restore") and (which == "remaining" or stage != "measure"),
            "original cannot be measured")
    cmd = box.command(folder, stage=stage, mode="registered")
    expected = __package__ + (".subject_tap" if stage == "measure" else ".projection")
    require(cmd[-9] == "--chdir" and cmd[-4:] == ["-m", expected, stage, "registered"], "changed mount")
    # Keep every original file and flag. Mount only the separate composition root.
    dest = box.LAB/WORKER.relative_to(fresh.ROOT)
    return [*cmd[:-9], "--ro-bind", box.safe(WORKER), dest, *cmd[-9:-3],
            __package__+".native_recovery_worker",stage,which,digest((folder/"questions.json").read_bytes())]


def virgin(occupied, prior):
    require(occupied is False and not any(prior), "prior receipt, reservation or application")


def reserve(folder, slot):
    scope(slot,folder.name[4:])
    require(folder == box.scratch(folder.name[4:]), "wrong location")
    virgin(folder.exists(), ROOT.glob(slot+"-*"))


def prepared(folder,slot,questions):
    reserve(folder,slot)
    if slot == "restore":
        require(read(stopped.COPY/"questions.json") == questions, "wrong restored questions")
        shutil.copytree(stopped.COPY,folder,symlinks=True)
        require(stopped.inventory(folder) == stopped.inventory(stopped.COPY), "restore not exact")
    else:
        require(slot in SLOTS[1:] and len(questions["questions"]) == 1 and questions == tail(lock.cohort("registered"),slot), "not a remaining subject")
        box.create(folder.name[4:])
        save(folder/"questions.json",questions)
    save(ROOT/(slot+"-prepared.json"),dict(initial=digest(binary(stopped.inventory(folder))),
                                          cohort=digest(binary(questions)),folder=folder.name))


def descriptor(folder,slot,stage,questions):
    require(stage in stages(slot) and binary(read(folder/"questions.json")) == binary(questions),
            "different registration or step")
    launch = command(folder, stage, scope(slot,folder.name[4:]))
    signature = dict(schema=PROFILE, slot=slot, stage=stage, cohort=digest(binary(questions)),
                     authorization=digest(AUTH.read_bytes()), worker=digest(WORKER.read_bytes()),
                     invocation=digest(binary(list(map(str,launch)))),
                     mount=digest(binary(box.identities(measurement=stage == "measure"))))
    return launch, signature


def history(folder,slot,questions,until=None):
    started = read(ROOT/(slot+"-prepared.json"))
    require(started["folder"] == folder.name and started["cohort"] == digest(binary(questions)),
            "unbound store")
    previous = started["initial"]
    if slot == "restore":
        require(previous == digest(binary(stopped.inventory(stopped.COPY))), "different protected copy")
    records = {}
    for stage in stages(slot):
        if stage == until:
            break
        _,stamp = descriptor(folder,slot,stage,questions)
        mark = ROOT/(slot+"-"+stage)
        start = read(mark.with_suffix(".start"))
        checked = read(mark.with_suffix(".exit"))
        facts.same(start,dict(**stamp,before=previous),"different launch")
        require(type(checked["elapsed"]) in (float,int) and checked["elapsed"] > 0 and
                type(checked["exit"]) is int and checked["exit"] == 0, "unsuccessful execution")
        expected = dict(**start,log=digest(mark.with_suffix(".log").read_bytes()), after=checked["after"],
                        exit=0,elapsed=checked["elapsed"])
        facts.same(checked,expected,"wrong launch receipt")
        previous = checked["after"]
        records[stage] = digest(binary(checked))
    require(digest(binary(stopped.inventory(folder))) == previous, "changed workspace")
    return previous,records


def restored(folder,cohort):
    location = folder/"result"
    old = stopped.COPY/"result"
    require({p.name for p in location.iterdir()} ==
            {p.name for p in old.iterdir()} | {"restored-withdraw.json","restored-empty.json"}
            and all(p.read_bytes() == (location/p.name).read_bytes() for p in old.iterdir()),
            "changed original record")
    withdraw = read(location/"restored-withdraw.json")
    empty = read(location/"restored-empty.json")
    keys = set(cohort["order"][:3])
    require(set(withdraw) == set(empty) == keys, "different registrations")
    samples = lock.samples()
    for key in keys:
        item = read(location/(key+"-bound.json"))
        facts.binding(samples[key],item)
        facts.retirement(samples[key],item,withdraw[key],empty[key])
    return dict(restored=len(keys), publications=sum(r["publication"] for r in empty.values()),
                previews=sum(r["preview"] for r in empty.values()),
                retired=sum(r["retired"] for r in empty.values()), empty=sum(r["empty"] for r in empty.values()))


def completed(folder,slot,questions):
    _, receipts = history(folder,slot,questions)
    if slot == "restore":
        require(restored(folder,questions)["empty"] == 3, "incomplete retirement")
    else:
        key, = questions["order"]
        directory = folder/"result"
        sample = lock.samples()[key]
        item = read(directory/(key+"-case.json"))
        facts.binding(sample,item)
        summary = read(directory/"complete.json")
        facts.same(summary, dict(completed={key:digest(binary(item))},mode="registered",cohort="controls"),
                   "different measurement")
        results = [read(directory/(name+".json")) for name in ("withdraw","empty")]
        require(all(set(r) == {key} for r in results), "unmeasured position")
        facts.retirement(sample,item,results[0][key],results[1][key])
    return receipts


def execute(slot,begin):
    require(begin in stages(slot), "stage outside enrollment")
    head = guard.public_head()
    _,targets,cases = locked()
    for prior in SLOTS[:SLOTS.index(slot)]:
        completed(targets[prior],prior,cases[prior])
    folder = targets[slot]
    questions = cases[slot]
    require(head == guard.public_head(), "unpublished start")
    if begin == stages(slot)[0]:
        prepared(folder,slot,questions)
    for stage in stages(slot)[stages(slot).index(begin):]:
        before,_ = history(folder,slot,questions,until=stage)
        args,stamp = descriptor(folder,slot,stage,questions)
        mark = ROOT/(slot+"-"+stage)
        require(not any(mark.with_suffix(s).exists() for s in (".start",".log",".exit")), "already attempted")
        opening = dict(**stamp, before=before)
        save(mark.with_suffix(".start"),opening)
        require(descriptor(folder,slot,stage,questions)[1] == stamp
                and before == digest(binary(stopped.inventory(folder))), "pre-flight changed")
        with mark.with_suffix(".log").open("xb") as output:
            start = monotonic()
            result = subprocess.run(args,env={},stdout=output,stderr=subprocess.STDOUT)
            elapsed = round(monotonic()-start,3)
        save(mark.with_suffix(".exit"),dict(**opening,elapsed=elapsed,exit=result.returncode,
                                           log=digest(mark.with_suffix(".log").read_bytes()),
                                           after=digest(binary(stopped.inventory(folder)))))
        print("stage",slot,stage,result.returncode,flush=True)
        require(result.returncode == 0, "stage stopped, preserve all observations")
        require(descriptor(folder,slot,stage,questions)[1] == stamp, "changed mount or cohort")
    completed(folder,slot,questions)
    prefix.frozen()
    print("RESULT",slot,"complete")


if __name__ == "__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    os.umask(0o077)
    parser = ArgumentParser()
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--prepare", action="store_true")
    action.add_argument("--authorize", action="store_true")
    action.add_argument("--run", nargs=2)
    action.add_argument("--check", choices=SLOTS)
    args = parser.parse_args()
    if args.prepare:
        prepare()
    elif args.authorize:
        authorize()
    elif args.run:
        execute(*args.run)
    else:
        _,targets,cases = locked()
        completed(targets[args.check],args.check,cases[args.check])
        print("RESULT",args.check,"rechecked")
