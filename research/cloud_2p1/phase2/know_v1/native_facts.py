"""Independent fact binding for FT25 v1. No hidden labels or runtime control.

Only the two public development cases use their published author functions.
For new controls reconstruct each question from the original bytes, compare
every rival, run the frozen verifier and a second physical challenge before
ever reading an answer key. Application credit is verified separately.
"""
import ast
import re

from .. import fresh, intake, packet_audit, seal
from ..engine import evaluate, require
from ..fresh import binary, digest
from . import challenge, data, native_box, readiness

ARMS=("single","two")
REGISTRATION={"case","sources","revision","registered","ready","admission"}


def same(first,second,why):
    require(binary(first)==binary(second),why)


def edition(kind):
    """Bind the actual publication to the reviewed public text, without opening any host."""
    syntax=ast.parse((data.HERE/"local_library.py").read_bytes())
    target,=(v for v in syntax.body if isinstance(v,ast.Assign) and
             any(isinstance(k,ast.Name) and k.id=="TEXTS" for k in v.targets))
    title,text=ast.literal_eval(target.value)[kind]
    require(title and text,"missing reviewed text")
    return digest(text.encode())


def frozen(sample):
    return evaluate(sample.kind,sample.originals(),ids=sample.ids,manifest=sample.manifest)


def archived(sample):
    """Known development replay only. Bind the actual deck selection, independent proof and Rust result."""
    from ... import challenges
    from .. import differential, fixtures
    kind=sample.kind
    generate,score={"issuer":(challenges.issuer_deck,differential.issuer),
                    "window":(challenges.window_deck,differential.window)}[kind]
    cases,labels=generate(seed=503174)
    for key,case in cases.items():
        original=fixtures.carriers(kind,case)
        if kind=="window" and original.ids!=original.manifest:
            continue
        same(sample.identity(),fresh.Sample(kind,original.bodies,original.ids,original.manifest).identity(),
             "wrong development case")
        proof=score(case,labels[key])
        result=frozen(sample)
        same(proof,result.get("proof"),"different public accounting proof")
        return result
    raise ValueError("no public case")


def gate(sample,initial,admission):
    kind=sample.kind
    live=frozen(sample)
    same(live,initial["frozen"],"changed rules")
    if admission=="unavailable":
        return
    if kind=="direction":
        alternatives=[initial["extension"],initial["mapping"]]
        if not any(alternatives):
            alternatives.append(initial["settled_balance"])
        require(all(type(x) is bool for x in alternatives),"invalid rule")
    else:
        require(initial["registered"] is True and type(initial["rows"]) is int and
                initial["rows"]==sum(len(b.splitlines())-1 for b in sample.bodies),"missing payment")
        alternatives=[initial["native"],initial["extension"]]
        require(all(type(x) is bool for x in alternatives),"invalid rule")
        if kind=="issuer":
            require(type(initial["folded"]) is int and initial["folded"]>=0,"invalid merge")
            alternatives.append(initial["folded"]>0)
        else:
            require(kind=="window","unsupported ledger")
            alternatives.extend((initial["settled_range"],initial["rule"]=="destination",initial["ledger"]=="proven"))
    require(("rule_present" if any(alternatives) else "open")==admission,"bypassed native rule")
    if admission=="open":
        require(live["status"]=="withheld","dispatch after proof")


def binding(sample,item,prior=None):
    """Require one unchanged case and a full register in publication order."""
    same(item["sources"],sample.identity(),"different source")
    case=intake.case_id(item["case"])
    require(re.fullmatch("[0-9a-f]{32}",item["revision"]),"missing application revision")
    ready=item["ready"]
    require(type(ready) is list and len(ready)==int(sample.kind=="direction") and
            all(re.fullmatch("[a-f0-9]{32}",r) for r in ready),"preview mismatch")
    registered=[intake.Source(**r) for r in item["registered"]]
    uploads=[r.upload for r in registered]+ready
    require(all(r.case==case for r in registered) and
            [r.digest for r in registered]==([] if ready else item["sources"]["digests"]) and
            len(set(uploads))==len(uploads)==len(sample.bodies),"persistence scope")
    fields=REGISTRATION.copy()
    state=item["admission"]
    if prior is not None:
        require(state=="replay" and sample.kind in ("issuer","window"),"wrong replay")
        same(prior,{k:item["packet"][k] for k in prior},"different historical packet")
        proof=archived(sample)
    else:
        require(state in ("open","rule_present","unavailable"),"undocumented admission")
        fields.add("rules")
        gate(sample,item["rules"],state)
        proof=challenge.inspect(sample)
        if state=="unavailable":
            fields.add("reason")
            require(type(item["reason"]) is str and item["reason"],"silent refusal")
        if state=="open":
            fields.add("edition")
            require(edition(sample.kind)==item["edition"],"different knowledge")
    if state in ("open","replay"):
        fields.add("packet")
        packet=item["packet"]
        same(packet["sources"],item["sources"],"stale question")
        seal.question(packet)
        packet_audit.check(packet,sample)
        require(packet["threshold"]==.75 and packet["abstain"] in packet["options"]
                and set(packet["targets"])<=set(packet["options"]),"different gate")
    require(set(item)==fields,"unexpected evidence")
    return dict(case=case,uploads=uploads,proof=proof,admission=state)


def stages(root,cohort):
    same(fresh.read(root/"questions.json"),cohort,"different input")
    info=fresh.read(root/"result/application.json")
    stamp=digest(binary(cohort))
    require(info["mode"]==cohort["mode"] and info["source"]==stamp and
            re.fullmatch("isolated-[a-z0-9_]{8}",info["application"]),"different installation")
    history={}
    standard=digest(binary(native_box.identities()))
    for stage in ("measure","withdraw","empty"):
        start=fresh.read(root/(stage+"-start.json"))
        cmd=native_box.command(root,stage=stage,mode=cohort["mode"])
        measured=native_box.identifies_measurement(stage,cohort["mode"])
        inventory=digest(binary(native_box.identities(measurement=True))) if measured else standard
        expected=dict(stage=stage,mode=cohort["mode"],mount=inventory,cases=stamp,
                      command=digest(binary(list(map(str,cmd)))))
        same(expected,start,"wrong projection")
        result=fresh.read(root/(stage+"-exit.json"))
        require(type(result["elapsed"]) in (int,float) and result["elapsed"]>0,"missing duration")
        same(result,dict(**start,elapsed=result["elapsed"],exit=0,
                         log=digest((root/(stage+".log")).read_bytes())),"failed or altered stage")
        history[stage]=digest(binary(result))
    return history


def retirement(sample,item,withdraw,cold):
    expected=dict(empty=True,retired=len(item["registered"]),reopened=False,
                  publication=item["admission"]=="open",preview=sample.kind=="direction")
    same(expected,withdraw,"unretired publication or decision")
    same(dict(expected,reopened=True),cold,"cold rollback drift")


def collect(root,cohort):
    stage_hashes=stages(root,cohort)
    home=root/"result"
    samples=readiness.samples(cohort["questions"])
    summary=fresh.read(home/"complete.json")
    population=set(samples)
    require(summary["mode"]==cohort["mode"] and summary["cohort"]==cohort["kind"]
            and sorted(cohort["order"])==sorted(samples),"unregistered cohort")
    retired=fresh.read(home/"withdraw.json")
    cold=fresh.read(home/"empty.json")
    require(set(summary["completed"])==set(retired)==set(cold)==population,"lost receipt")
    allowed={"application.json","complete.json","withdraw.json","empty.json","timeline"}
    if cohort["mode"] in ("pinned","reference"):
        allowed.add("rust_trace")
    seen_cases=set()
    seen_uploads=set()
    result={}
    for key,sample in samples.items():
        filename=key+"-case.json"
        allowed.add(filename)
        item=fresh.read(home/filename)
        require(summary["completed"][key]==digest(binary(item)),"unbound decision")
        facts=binding(sample,item,cohort.get("bindings",{}).get(key))
        require(facts["case"] not in seen_cases and not seen_uploads.intersection(facts["uploads"]),
                "shared application identity")
        seen_cases.add(facts["case"])
        seen_uploads.update(facts["uploads"])
        retirement(sample,item,retired[key],cold[key])
        arms={}
        model=None
        if "packet" in item:
            allowed.add(key+"-bound.json")
            same(fresh.read(home/(key+"-bound.json")),item,"changed binding in flight")
            if cohort["mode"]!="rehearsal":
                for name in ARMS:
                    allowed.add(key+"-"+name+".json")
                    arms[name]=fresh.read(home/(key+"-"+name+".json"))
                model=dict(item["packet"],**{k:arm["native"] for k,arm in arms.items()})
                seal.check_model(model,sample)
        result[key]=dict(item=item,arms=arms,model=model,challenge=facts["proof"])
    require(allowed=={p.name for p in home.iterdir()} and
            all(p.is_file() and not p.is_symlink() for p in home.iterdir()),"extra or missing files")
    return result,stage_hashes


if __name__=="__main__":
    from argparse import ArgumentParser
    from . import native_practice
    cli=ArgumentParser()
    cli.add_argument("--practice",required=True)
    args=cli.parse_args()
    root=native_box.scratch(args.practice)
    exercise=native_practice.inspect(root)
    require(binary(exercise)==native_practice.OUTPUT.read_bytes(),"unexpected public rehearsal")
    rows,hashes=collect(root,native_practice.public())
    for kind,row in rows.items():
        require(not row["arms"] and row["model"] is None and kind==row["item"]["sources"]["kind"],
                "model observation during rehearsal")
    print("verified",digest(binary(exercise)),len(rows),len(hashes))
