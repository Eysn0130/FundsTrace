"""Score only after committing, pushing and checking the complete public commitments.

The author key, individual answers, case and worker identifiers, tool content and
source records stay local. A model response cannot authorize an application change.
"""
from argparse import ArgumentParser
from collections import Counter,defaultdict
import re

from .. import fresh,scoring
from ..engine import require
from ..fresh import binary,digest
from . import data,guard,native_facts as facts,native_lock as lock,outcomes,raw_assess

OUTPUT=data.HERE/"native_results.json"


def resolve(sample,model,label,*,historical):
    if historical:
        target=(dict(label["proof"],status="supported") if label["status"]=="supported"
                else {"status":"withheld"})
    elif label["claim"]=="unknown":
        target={"status":"withheld"}
    elif sample.kind=="direction":
        require(label["claim"]=="direction","wrong assignment")
        target=dict(status="supported",column=label["column"])
    elif sample.kind=="issuer":
        require(label["claim"]=="event","not an event")
        target=dict(status="supported",receiver=label["receiver"])
    else:
        require(label["claim"]=="range","not an interval")
        target=dict(status="supported",kind="range")
    if not model:
        return target["status"]=="supported",None
    return target["status"]=="supported",scoring.expected(sample,model,target)


def report_reason(value):
    if value is None:
        return "absent"
    # Never propagate arbitrary error messages or local metadata.
    require(type(value) is str and re.fullmatch("[A-Za-z][A-Za-z_]{0,63}",value),"unregistered reason")
    return value


def proof_passed(pair):
    """Diagnostic only. Missing calibration leaves the release count at zero."""
    return (not pair.get("failure") and not pair.get("stopped") and
            (pair.get("review_gate") or {}).get("passed") is True and
            (pair.get("program_gate") or {}).get("passed") is True and
            (pair.get("proof") or {}).get("assessed") is True)


def columns(sample,label,metrics):
    inspected=metrics.get("two",{}).get("tools",{}).get("columns",[])
    require(sample.kind=="direction" or not inspected,"column outside import")
    result=Counter(target_columns=0,other_columns=0,unresolved_columns=0)
    for col in inspected:
        require(type(col) is int and 0<col<=len(sample.bodies[0].splitlines()[0].split(b",")),
                "unregistered citation")
        if label["claim"]!="direction":
            result["unresolved_columns"]+=1
        elif col==label["column"]:
            result["target_columns"]+=1
        else:
            result["other_columns"]+=1
    return result


def diagnosis(sample,record,metrics,label,historical):
    kind=sample.kind
    model=record["model"]
    item=record["item"]
    supported,expected=resolve(sample,model,label,historical=historical)
    if historical:
        physical=record["challenge"]["status"]=="supported"
    else:
        goal=label if supported else {"claim":"unknown"}
        physical=bool(supported and binary(record["challenge"]["conclusion"])==binary(goal))
    rule=item.get("rules",{})
    metadata=Counter(original_challenge_exact=int(physical),supported=int(supported),unknown=int(not supported),
                     attempted=int(bool(model)),rule_present=int(item["admission"]=="rule_present"),
                     unavailable=int(item["admission"]=="unavailable"),
                     program_rule=int(rule.get("frozen",{}).get("status")=="supported"),
                     both_correct_without_correct_terminal=0,review_terminal_correct=0,review_added_correct=0,
                     review_added_with_proof=0,review_policy_release=0,model_adoptions=0,
                     terminal_regression=0,missed_by_both_recovered=0)
    if not historical:
        metadata.update(columns(sample,label,metrics))
    if not model:
        require(not metrics and item["admission"] in ("unavailable","rule_present"),"missing vote")
        return outcomes.unavailable(supported,item["admission"]),metadata
    require(set(metrics)==set(facts.ARMS),"missing arm")
    return model_assessment(kind,model,expected,physical,metadata)


def model_assessment(kind,model,expected,physical,metadata):
    row=outcomes.row(kind,model,expected)
    pair=model["two"]
    verdict=row["votes"]
    correct_pair=verdict["unanimous"]=="correct_supported"
    correct_terminal=verdict["terminal"]=="correct_supported"
    gained=correct_terminal and not correct_pair
    recovered=gained and bool(row["events"]["both_missed_recovered"])
    passed=proof_passed(pair)
    metadata.update(both_correct_without_correct_terminal=int(correct_pair and not correct_terminal),
                    review_terminal_correct=int(correct_terminal),review_added_correct=int(gained),
                    review_added_with_proof=int(gained and physical and passed),
                    review_policy_release=int(passed),missed_by_both_recovered=int(recovered),
                    terminal_regression=int(correct_pair and verdict["terminal"]=="wrong_supported"))
    return row,metadata


def timing(entry):
    """Export public, non-authorizing role and stage totals. Never include arguments or results."""
    total=Counter()
    for arm,record in entry.items():
        for key in ("calls","completed","headers","chats","tokenizer","pre_host","first","first_posts",
                    "blind","handoff","closed"):
            total[arm+"_"+key]+=record[key]
        total[arm+"_maximum_bytes"]=record["maximum"]
        total[arm+"_last_bytes_sum"]=record["last"]
        for field,value in record["milliseconds"].items():
            total[arm+"_"+field]+=value
        chats=0
        for turn in record["timings"]:
            if turn["route"]=="/v1/systemone":
                phase=turn["role"]
            elif turn["route"]=="/tokenize":
                phase="tokenizer"
            else:
                require(turn["route"]=="/v1/chat/completions","unrecognized observation")
                phase="investigation" if chats else "blind"
                chats+=1
            total[arm+"_"+phase+"_answered"]+=int(turn["answered"])
            if turn["milliseconds"] is not None:
                total[arm+"_"+phase+"_http_ms"]+=turn["milliseconds"]
            else:
                total[arm+"_"+phase+"_unmeasured"]+=1
        require(chats==record["chats"],"lost chat time")
        for key,value in record["tools"]["counts"].items():
            total[arm+"_tools_"+key]+=value
    return total


def group(samples,labels,source,*,historical=False):
    cases,measurements=source
    require(set(cases)==set(measurements)==set(samples)==set(labels),"lost domain denominator")
    rows=defaultdict(list)
    distribution=defaultdict(Counter)
    clock=defaultdict(Counter)
    reasons=defaultdict(Counter)
    for key,sample in samples.items():
        key_kind=sample.kind
        entry=cases[key]
        facts.same(entry["item"]["sources"],sample.identity(),"different question source")
        row,totals=diagnosis(sample,entry,measurements[key],labels[key],historical)
        gates=entry["item"]
        reasons[key_kind]["admission_"+report_reason(gates["admission"])]+=1
        if "reason" in gates:
            reasons[key_kind]["unavailable_"+report_reason(gates["reason"])]+=1
        for field in ("first_gate","review_gate","stage","program"):
            if field in row:
                reasons[key_kind][field+"_"+report_reason(row[field])]+=1
        rows[key_kind].append(row)
        distribution[key_kind].update(totals)
        for field,value in timing(measurements[key]).items():
            if field.endswith("_maximum_bytes"):
                clock[key_kind][field]=max(clock[key_kind][field],value)
            else:
                clock[key_kind][field]+=value
    by_domain={k:dict(outcomes=outcomes.counts(records),review=distribution[k],
                      sources=reasons[k],observation=clock[k]) for k,records in rows.items()}
    require(sum(o["outcomes"]["events"]["positions"] for o in by_domain.values())==len(samples)
            and all(not c["review"]["model_adoptions"] for c in by_domain.values()),"false adoption credit")
    return by_domain


def validate(samples,truth,history):
    answer=raw_assess.score(samples,truth,history)
    require(set(answer["counts"])==set(fresh.POLICY) and all(
        row["positions"]==2 and row["supported"]==row["unknown"]==1
        for row in answer["counts"].values()),"lost control")
    return dict(complete=answer["complete"],counts=answer["counts"])


def final():
    # This is the only route to the private control key. Publication is revalidated first.
    from . import native_observation
    history,sources=native_observation.published()
    design=lock.commitment()
    questions=lock.inputs()
    secret=lock.QUESTIONS.parent
    nonce=fresh.read(secret/"nonce.json")
    recorded=fresh.read(secret/"truth.json")
    require(digest(binary(nonce))==design["nonce"] and digest(binary(recorded))==design["truth"],
            "wrong key")
    from . import native_author
    materials,truth=native_author.generate(nonce)
    facts.same(materials,questions,"changed authoring")
    facts.same(recorded,truth,"changed labels")
    samples=lock.samples()
    deterministic=validate(samples,truth,history)
    reports={}
    for name,run in sources.items():
        if name=="historical":
            from . import readiness
            public=readiness.samples(lock.original()["questions"])
            labels={k:facts.archived(s) for k,s in public.items()}
            reports[name]=group(public,labels,run,historical=True)
        else:
            reports[name]=group(samples,truth,run)
    return dict(schema=lock.PROTOCOL,observation=digest(lock.OBSERVED.read_bytes()),positions=len(samples),
                deterministic=deterministic,diagnostic=reports,synthetic_only=True,production=False,
                activation=False,windows_acceptance=False,model_write_credit=0)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--score",action="store_true")
    args=cli.parse_args()
    result=final()
    if args.score:
        guard.record(OUTPUT,result)
    require(OUTPUT.read_bytes()==binary(result),"unpublished summary changed")
    print("verified",digest(binary(result)),result["deterministic"]["complete"])
    require(result["deterministic"]["complete"],"incorrect or incomplete product evidence")
