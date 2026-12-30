"""One fresh two-book boundary study, gated by full public exercise of this same program."""
from argparse import ArgumentParser
import os
import re
import sys

from .. import composition, fresh
from ..engine import require
from ..fresh import binary, digest, read, save
from . import data, dual_inputs, dual_reader, guard, opening_history as whole, opening_practice as runner

STAGES = runner.STAGES
FILES = runner.FILES + (
    "opening_history.py", "opening_trial.py", "opening_audit.py", "opening_matrix_checks.py",
    "dual_inputs.py", "dual_reader.py", "dual_study.py", "dual_public.py", "dual_new.py",
    "dual_checks.py", "dual_controls.json", "DUAL_BOOKS.md",
)


class Study:
    def __init__(self, practice):
        self.scope = dual_reader.scope(practice)
        self.practice = practice
        name = "dual_public" if practice else "dual_new"
        self.root = data.ROOT / (name+"-v1")
        self.source = self.root / "inputs.json"
        self.reference = self.root / "journal.json"
        self.start = self.root / "registered.json"
        self.capture = self.root / "capture.json"
        self.plan = data.HERE / (name+"_plan.json")
        self.marker = data.HERE / (name+"_observations.json")
        self.metrics = data.HERE / (name+"_metrics.json")
        self.files = FILES if practice else FILES + ("dual_public_plan.json",
                                                    "dual_public_observations.json","dual_public_metrics.json")

    def protocol(self, revision, inputs, reference):
        return dict(schema=dual_reader.PROFILE, source=revision, build=guard.build(self.files),
                    population=self.scope, inputs=inputs, reference=reference, stages=list(STAGES),
                    steps=20, amounts=5, streams=2, **dual_reader.FLAGS)

    def prepare(self):
        head = guard.public_head()
        require(not any(p.exists() or p.is_symlink() for p in (self.root,self.plan,self.marker,self.metrics)),
                "duplicate registration")
        controls = guard.committed(data.HERE/"dual_controls.json",head)
        require(controls["books"]==36 and controls["matrix_denials"]==24
                and controls["inference"] is False, "missing open controls")
        if not self.practice:
            # Exercise the exact committed publisher, reference gate and scorer on open data first.
            public = Study(True)
            verified = public.compare(record=False)
            require(verified["passed"] is True and verified["population"]==dual_reader.scope(True),
                    "public workflow failed")
        build = guard.build(self.files)
        require(head==guard.public_head() and self.root.resolve()==self.root,"changed environment")
        self.root.mkdir(mode=0o700)
        seed = dual_inputs.PUBLIC_SEED if self.practice else os.urandom(32)
        pairs = dual_inputs.draw(seed,practice=self.practice)
        sources = [raw for raw,_ in pairs]
        labels = [dict(source=digest(raw.encode()),expected=value) for raw,value in pairs]
        inputs = save(self.source,sources)
        reference = save(self.reference,dict(salt=os.urandom(32).hex(),entries=labels))
        require(digest(self.source.read_bytes())==inputs and digest(self.reference.read_bytes())==reference,
                "incomplete storage")
        plan = self.protocol(head,inputs,reference)
        self.packets(plan)
        require(plan["build"]==build and guard.public_head()==head,"changed enrollment")
        return guard.record(self.plan,plan)

    def packets(self,plan):
        require(self.root.is_dir() and self.root.resolve()==self.root and self.root.stat().st_uid==os.getuid()
                and not self.root.stat().st_mode & 0o077 and self.source.resolve()==self.source,
                "storage scope")
        source = read(self.source)
        require(type(source) is list and len(source)==self.scope["positions"] and
                self.source.read_bytes()==binary(source) and digest(binary(source))==plan["inputs"],
                "changed sources")
        year = "2023-" if self.practice else "2024-"
        distinct = set()
        for text in source:
            lines = text.splitlines()
            require(lines[0]==dual_inputs.HEADER and text.endswith("\n") and len(lines) in (22,23)
                    and all(r.startswith(year) and len(r.split(","))==8 for r in lines[1:]),"scope drift")
            key = sorted([[r.split(",")[i] for i in (0,1,3,4,5,6)] for r in lines[1:]])
            distinct.add(digest(binary(key)))
        require(len(distinct)==len(source),"repeated book")
        return [t.encode() for t in source]

    def bound(self):
        require(self.start.is_file() and self.start.resolve()==self.start,"missing registration")
        state = read(self.start)
        plan = guard.check_lock(self.plan,state["revision"],state["stamp"],guard.build(self.files))
        require(binary(plan)==binary(self.protocol(plan["source"],plan["inputs"],plan["reference"])),
                "changed acceptance")
        folder = composition.RUNS/state["application"]
        composition.check(folder)
        return state,plan,folder,self.packets(plan)

    def available(self):
        require(not any(p.exists() or p.is_symlink() for p in (self.marker,self.metrics,self.capture)),
                "already closed")

    def run(self,stage,command):
        head = guard.public_head()
        self.available()
        if stage=="apply":
            require(not self.start.exists() and not self.start.is_symlink(),"previous attempt")
            plan = guard.committed(self.plan,head)
            require(binary(plan)==binary(self.protocol(plan["source"],plan["inputs"],plan["reference"])),
                    "unpublished design")
            self.packets(plan)
            folder = composition.create()
            save(self.start,dict(application=folder.name,revision=head,stamp=digest(binary(plan))))
        state,_,folder,packets = self.bound()
        for earlier in STAGES[:STAGES.index(stage)]:
            runner.earlier(folder,earlier,packets,state["stamp"])
        require(head==guard.public_head(),"different publication")
        runner.execute(folder,stage,command)
        runner.earlier(folder,stage,packets,state["stamp"])
        return stage+" checked "+str(len(packets))

    def worker(self,stage):
        self.available()
        state,_,folder,packets = self.bound()
        runner.run_stage(folder,stage,packets,state["stamp"])

    def verify(self,*,observe=False):
        head = guard.public_head()
        if observe:
            self.available()
        else:
            publication = guard.committed(self.marker,head)
        state,plan,folder,packets = self.bound()
        receipt,rows = whole.history(folder,packets,state["stamp"])
        verified = whole.inventory(packets,rows,self.scope["positions"])
        require(verified==receipt["archive"],"changed financial history")
        marker = dict(schema=dual_reader.PROFILE+"/observations",plan=state["stamp"],revision=state["revision"],
                      population=self.scope,**receipt,**dual_reader.FLAGS)
        if observe:
            require(save(self.capture,rows)==verified and guard.public_head()==head,"different capture")
            guard.record(self.marker,marker)
        else:
            require(binary(marker)==binary(publication) and self.capture.resolve()==self.capture
                    and self.capture.read_bytes()==binary(rows) and guard.public_head()==head,
                    "missing or changed publication")
        return plan,marker,packets,rows

    def compare(self,*,record):
        head = guard.public_head()
        if record:
            require(not self.metrics.exists() and not self.metrics.is_symlink(),"already recorded")
        else:
            published = guard.committed(self.metrics,head)
        plan,marker,packets,rows = self.verify()
        # This is the sole evaluation read. No execution stage receives these inputs.
        require(head==guard.public_head() and self.reference.resolve()==self.reference,"scope changed")
        raw = self.reference.read_bytes()
        require(digest(raw)==plan["reference"],"different journal")
        import json
        truth = json.loads(raw)
        require(binary(truth)==raw and set(truth)=={"salt","entries"}
                and re.fullmatch("[0-9a-f]{64}",truth["salt"]), "incomplete reference")
        report = dual_reader.measure(self.practice,packets,truth["entries"],rows,marker)
        require(head==guard.public_head(),"publication changed")
        if record:
            guard.record(self.metrics,report)
        else:
            require(binary(published)==binary(report),"different aggregate")
        return report


def main(practice,command):
    os.umask(0o077)
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    study = Study(practice)
    parser = ArgumentParser()
    action = parser.add_mutually_exclusive_group(required=True)
    for mode in ("prepare","observe","verify","report","check"):
        action.add_argument("--"+mode,action="store_true")
    for mode in ("run","worker"):
        action.add_argument("--"+mode,choices=STAGES)
    args = parser.parse_args()
    if args.worker:
        study.worker(args.worker)
        return
    if args.prepare:
        result = study.prepare()
    elif args.run:
        result = study.run(args.run,command)
    elif args.observe or args.verify:
        result = digest(binary(study.verify(observe=args.observe)[1]))
    else:
        result = digest(binary(study.compare(record=args.report)))
    print("RESULT",result)
