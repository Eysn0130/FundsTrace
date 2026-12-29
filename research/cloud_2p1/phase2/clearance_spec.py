"""Additional development boundary. Oracle quantities never enter the application driver."""
from itertools import product
from pathlib import Path
import subprocess
import sys

from . import composition, fresh, last_reopen, settlement
from .engine import evaluate, require

# Input cents. A fully cleared 10.78 debit includes 3.55 of earlier money.
CASES = dict(cleared=(355,723,1078), penny=(355,723,1077), match=(355,723,723), pure=(0,723,450))
TRUTH = dict(cleared=("destination","10.78","7.23","7.23"), penny=("range","10.77","7.22","7.23"),
             match=("range","7.23","3.68","7.23"), pure=("destination","4.50","4.50","4.50"))
STAGES = ("apply","cold","revoked")


def carrier(opening, credit, debit):
    from .fixtures import carriers
    from ..windows import Line, Window
    ids = ("9482881005010001","9482881005010002")
    total = opening + credit
    rows = (Line(ids[0],"2026-08-05 10:01:01",credit,total,"SYN-H"),
            Line(ids[1],"2026-08-05 10:01:31",debit,total-debit,"SYN-J"))
    files = carriers("window",Window(opening,rows,ids))
    return fresh.Sample("window", files.bodies, files.ids, files.manifest)


def exhaust():
    from .. import holdout, oracle
    count = 0
    for opening, incoming, out in product(range(5),range(1,6),range(1,9)):
        f = carrier(opening, incoming, out)
        result = evaluate("window",f.originals(),ids=f.ids,manifest=f.manifest)
        possibilities = {x for x, in oracle.feasible(opening, incoming, [out])}
        count += 1
        if not possibilities:
            require(result["status"] == "withheld", "overdraft")
            continue
        proof = result["proof"]
        target, = proof["targets"]
        bounds = list(map(holdout.money, (min(possibilities), max(possibilities))))
        require(proof["joint"] == target["bounds"] == bounds and target["amount"] == holdout.money(out)
                and proof["kind"] == ("destination" if len(possibilities)==1 else "range")
                and proof.get("basis") == ("balance_cleared" if possibilities=={incoming} and out>incoming else None),
                "independent allocation differs")
    print("enumerated",count,flush=True)


def run(folder, stage):
    composition.check(folder)
    recorded = {}
    with composition.application(folder, policy="routes") as client:
        from . import routes_audit as audit
        from .readback import normalize
        for label, terms in CASES.items():
            sample = carrier(*terms)
            print(stage,label,flush=True)
            if stage == "apply":
                receipt = audit.apply(client,sample)
                answer = normalize(client,receipt,sample)
            else:
                applied = fresh.read(folder / f"apply-{label}.json")
                prior = applied["audit"]
                answer = applied["answer"]
                if stage == "cold":
                    require(answer == normalize(client,prior,sample), "cold result changed")
                    receipt = audit.cold(client,sample,prior)
                else:
                    require(stage == "revoked" and fresh.read(folder / f"cold-{label}.json")["answer"] == answer,
                            "cold observation missing")
                    receipt = audit.revoked(client,sample,prior)
            record = dict(sources=sample.identity(),answer=answer,audit=receipt)
            recorded[label] = fresh.save(folder / f"{stage}-{label}.json", record)
    fresh.save(folder / (stage+".complete"), recorded)


def verify(folder):
    last = last_reopen.saved(folder)
    require(last["withdrawn"] == last["cases"] == len(TRUTH) and set(CASES)==set(TRUTH), "lost example")
    output = {}
    for label,(kind,amount,lower,upper) in TRUTH.items():
        sample = carrier(*CASES[label])
        for stage in STAGES:
            record = fresh.read(folder / f"{stage}-{label}.json")
            require(fresh.digest(fresh.binary(record)) == fresh.read(folder / (stage+".complete"))[label]
                    and record["sources"] == sample.identity(), "changed identity")
            answer = record["answer"]
            target, = answer["targets"]
            require(answer["kind"] == kind and answer["joint"] == target["bounds"] == [lower,upper]
                    and target["id"] == sample.ids[-1] and target["row"] == 4
                    and target["amount"] == amount and answer["currency"] == "CNY"
                    and output.setdefault(label,answer) == answer, "wrong debit or share")
            if stage == "revoked":
                audit = record["audit"]
                settlement.check(sample,dict(answer=answer,receipt=audit,checks=[*audit["checks"],settlement.LAST]))
                print(label,kind,amount,[lower,upper],flush=True)
    return output


def main():
    sys.path.insert(0,str(Path.cwd()/"tests"))
    if len(sys.argv)==3:
        name,stage = sys.argv[1:]
        require(stage in STAGES, "unexpected stage")
        run(composition.RUNS/name,stage)
        return
    exhaust()
    if sys.argv[1:]==["--engine"]:
        return
    require(len(sys.argv)==1,"unexpected argument")
    folder = composition.create()
    print("application",folder.name,flush=True)
    fresh.save(folder / "cohort.json", dict(kind="window",arm="rules",trial="clearing-development"))
    for stage in STAGES:
        subprocess.run([sys.executable,"-B","-m",__spec__.name,folder.name,stage],check=True)
    subprocess.run([sys.executable,"-B","-m",last_reopen.__name__,folder.name],check=True)
    fresh.save(folder / "verified.json", verify(folder))


if __name__=="__main__":
    main()
