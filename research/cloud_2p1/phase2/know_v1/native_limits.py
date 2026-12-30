"""Evidence sufficiency against the stricter written limits. No changes to runtime behavior."""
from argparse import ArgumentParser
from collections import Counter
from math import isfinite
import sys

from .. import fresh
from ..engine import require
from ..fresh import binary, digest
from . import data, guard, native_archive as archive, native_lock as lock, native_transport as audit
from . import native_wire as wire, outcomes

OUTPUT = data.HERE/"native_limit_checks.json"


def exposure(duration, answered, limit):
    """A complete in-time response is necessary, never sufficient, for a passing turn."""
    require(type(answered) is bool and type(limit) is int and limit in (180,240,360), "wrong allowance")
    if duration is None:
        require(not answered, "answered with no clock")
        return "unknown"
    require(type(duration) in (float,int) and isfinite(duration) and duration>=0, "bad time")
    if duration >= limit:
        return "at_or_over"
    return "within" if answered else "incomplete"


def observe(row,arm,events,requests,bound):
    entry = row["arms"][arm]
    native = entry["native"]
    evidence = entry["evidence"]
    kind = row["item"]["sources"]["kind"]
    terminal = arm=="two" and outcomes.final_vote(kind,native) is not None
    reference = wire.one(events,"decision")["offset"]
    sends = wire.selected(events,"send")
    chats = [s for s in sends if s["path"]==wire.calls.CHAT]
    results = Counter()
    turns = []
    for event,post,logged in zip(sends,native["posts"],evidence["sends"],strict=True):
        worker = evidence["workers"][logged["worker"]]
        report = wire.inspect_http(requests[event["seq"]],worker,post,reference)
        route = event["path"]
        if route==wire.calls.TOKEN:
            continue
        if route==wire.calls.FIRST:
            stage = "first"
        elif event==chats[0]:
            stage = "blind"
        else:
            # A tool-free request during investigation has no opportunity to consult another tool.
            stage = "turn" if event["has_tools"] else "final"
            results["investigative_requests"] += 1
            results["sent_below_reserve"] += int(event["overall_left_s"]<bound["turn"]+bound["final"])
            results["granted_over_written"] += int(event["stage_left_s"]>bound[stage])
        state = exposure(report["elapsed"],report["answered"],bound[stage])
        results[stage+"_"+state] += 1
        turns.append(state)
        # Also test the actual matched last model turn against the final allowance
        # even if tools were still offered. Do not count this overlap as an extra send.
        if terminal and route==wire.calls.CHAT and event==chats[-1]:
            verdict = exposure(report["elapsed"],report["answered"],bound["final"])
            results["matched_last_"+verdict] += 1
            turns.append(verdict)
    if terminal:
        require(chats and sum(n for k,n in results.items() if k.startswith("matched_last_"))==1,
                "unmeasured final turn")
        results["valid_votes"] += 1
        results["votes_meeting_http_limits"] += int(set(turns)=={"within"})
    return results


def check():
    from app.services import official_review_wire as settings
    marker,units,rows = archive.checked()
    saved = guard.committed(audit.OUTPUT)
    checked,partial = audit.validate(rows,units)
    require(saved["bindings"]==digest(binary(marker)) and saved["validation"]==digest(binary(checked))
            and digest(binary(partial))==marker["partial_validation"],"unmatched transport")
    budget = lock.verify()["budgets"]
    require((budget["turn"],budget["final"],budget["decision"],budget["first"],budget["blind"])==
            (settings.TURN_SECONDS,settings.FINAL_SECONDS,settings.DECISION_SECONDS,
             settings.FIRST_SECONDS,settings.REVIEW_SECONDS)==(240,180,1800,180,360),"changed limits")
    total = Counter()
    saved_arms = 0
    for i,(root,cohort) in enumerate(units):
        events = wire.load(root/"result/timeline")
        order = cohort["order"] if i else cohort["order"][:3]
        if i:
            groups,requests = wire.roster(events,order,rows)
        else:
            groups,requests,_ = archive.prefix.interrupted(events,order)
        for key in order:
            for arm in rows[key]["arms"]:
                total.update(observe(rows[key],arm,groups[key,arm],requests,budget))
                saved_arms += 1
    transport = saved["saved_arm_transport"]
    generations = sum(v for k,v in total.items() if k.startswith(("first_","turn_","blind_","final_")))
    require(generations==sum(transport.get(a+"_"+k,0) for k in ("chats","first_posts")
                             for a in ("single","two"))
            and total["valid_votes"]==saved["totals"].get("valid_terminal",0)
            and saved_arms==saved["totals"]["open"]*2-1, "incomplete saved-arm limits")
    return dict(schema="ft25-native-limits/1", transport=digest(binary(saved)),counts=dict(total),
                written=budget, positions=6, generations=generations, saved_arms=saved_arms,
                interrupted_pair="unverified", score=None, credit=0, evidence_only=True,
                synthetic_only=True, production=False, activation=False)


def examples():
    for limit in (180,240,360):
        for seconds,answered,expected in ((limit-0.001,True,"within"),(limit,True,"at_or_over"),
                                         (limit+1,False,"at_or_over"),(0,False,"incomplete"),
                                         (None,False,"unknown")):
            require(exposure(seconds,answered,limit)==expected, "incorrect public boundary")
        for invalid,received in ((-1,False),(None,True),(True,True),(1,1),(float("inf"),False)):
            try:
                exposure(invalid,received,limit)
            except ValueError:
                continue
            raise ValueError("invalid timing counted")
    print("RESULT public controls 30")


if __name__=="__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("mode",choices=("examples","record","check"))
    args = parser.parse_args()
    if args.mode=="examples":
        examples()
    else:
        head = guard.public_head()
        result = check()
        require(head==guard.public_head(),"publication changed")
        if args.mode=="record":
            guard.record(OUTPUT,result)
        else:
            require(guard.committed(OUTPUT,head)==result,"different timing check")
        print("RESULT",digest(binary(result)))
