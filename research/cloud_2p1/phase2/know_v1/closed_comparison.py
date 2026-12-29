"""Read-only, label-free cross-check for the frozen comparison.

Never release a prompt, answer, business receipt, execution identity or key.
This is not the original publication and cannot unlock the original scorer.
"""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
import json
import os

from .. import compare, fresh, observe, pilots, review_audit, seal, settlement, transport
from ..engine import require
from ..fresh import binary,digest
from . import data, guard, outcomes, timing

PROFILE = "ft2-blind-audit/1"
PILOTS = "f350067927b182d4336ed4cd9f149023aa82895803ab9e53d6fa15fdb84e23d8"
PRIVATE = data.ROOT/"closed-comparison-v1.json"
RECEIPT = data.HERE/"closed_commitments.json"
REPORT = data.HERE/"closed_totals.json"
RULES = "741d3741345cce19673fbc7c0d36c6652ee65c190e34ffc8e79e0e6ecc40931f"


def events(sample,model):
    claimed = model.get("two",{}).get("review",{})
    if claimed.get("terminal_match"):
        require(seal.hash_ok(claimed.get("native_response_sha256")) and
                isinstance(claimed.get("terminal"),dict),"missing terminal material")
    seal.check_model(model,sample)
    counts = Counter(positions=1, unavailable=0, packets=0, single_complete=0, pair_complete=0,
                     single_failed=0,pair_failed=0,first_gate=0,agreement=0,routed=0,blind_sent=0,
                     investigation_sent=0,terminal_receipt=0,terminal_readable=0,review_passed=0,
                     review_failed=0,proof_failed=0,unmeasured=0,program_refusals=0,blind_only=0,
                     out_of_budget=0,timeouts=0,tools_attempted=0,tools_forwarded=0,tools_delivered=0,
                     repeated_arguments=0,repeated_results=0,original_reads=0,source_reads=0)
    if "unavailable" in model:
        require(model["unavailable"] in ("Unavailable","Incomplete"),"unknown refusal")
        counts["unavailable"] += 1
        return counts
    counts["packets"] += 1
    one,both = model["single"],model["two"]
    for name,arm in (("single",one),("pair",both)):
        review_audit.budgets(arm)
        counts[name+("_failed" if "failure" in arm else "_complete")] += 1
    if "first" in both:
        counts["agreement"] += int(len({both["first"][k]["choice"] for k in seal.ROLES})==1)
    review = both.get("review",{})
    counts["first_gate"] += int((both.get("first_gate") or {}).get("passed") is True)
    counts["routed"] += int(both.get("review_eligible") is True)
    counts["blind_sent"] += int(review.get("blind_delivered") is True)
    counts["investigation_sent"] += int(review.get("disclosed_after_blind") is True)
    sent = bool(counts["investigation_sent"])
    counts["blind_only"] += int(review.get("blind") is not None and not sent)
    counts["terminal_receipt"] += int(sent and review.get("terminal_match") is True)
    counts["out_of_budget"] += int(any(a["elapsed_s"]>1800 for a in (one,both)))
    terminal = outcomes.final_vote(sample.kind,both) is not None
    counts["terminal_readable"] += int(terminal)
    counts["review_passed"] += int((both.get("review_gate") or {}).get("passed") is True)
    indicators = [one.get("failure"),both.get("failure"),review.get("stage"),
                  both.get("stage"),both.get("stopped"),(both.get("review_gate") or {}).get("reason")]
    timeout = any("timeout" in str(v).lower() for v in indicators) or any(
        c.get("deadline_reached") for c in (one,both)) or any(e.get("timeout") for e in review.get("host",[]))
    counts["timeouts"] += int(timeout)
    counts["review_failed"] += int(bool(review.get("host_invocations")) and not terminal and not timeout
                                  and (sent or not review.get("terminal_match")))
    reason = (both.get("review_gate") or {}).get("reason")
    counts["proof_failed"] += int(reason=="proof_failed")
    counts["unmeasured"] += int(reason=="review_vote_unmeasured")
    counts["program_refusals"] += int(bool(both.get("stopped") or (both.get("program_gate")
                                           and not both["program_gate"]["passed"])))
    tool_counts = both.get("counts",{})
    counts["source_reads"] += tool_counts.get("review_source_reads",0)
    counts["original_reads"] += tool_counts.get("review_sql_originals",0)
    deliveries = review.get("deliveries",[])
    counts["tools_delivered"] += len(deliveries)
    counts["repeated_arguments"] += len(deliveries)-len({(d["name"],d["arguments_sha256"]) for d in deliveries})
    counts["repeated_results"] += len(deliveries)-len({d["result_sha256"] for d in deliveries})
    counts["tools_attempted"] += review.get("attempted_tool_reads",0)
    counts["tools_forwarded"] += review.get("forwarded_tool_reads",0)
    require(not counts["review_passed"] and counts["tools_attempted"]>=counts["tools_forwarded"],
            "outside original policy")
    return counts


def controls():
    saved = transport.ARCHIVE.read_bytes()
    require(digest(saved)==timing.PIN,"wrong archive")
    cases = json.loads(saved)["cases"]
    older = pilots.PUBLIC.read_bytes()
    require(digest(older)==PILOTS,"different pilot")
    cases["direction"] = json.loads(older)["current"]["direction"]
    return cases


def opened_controls():
    cases = controls()
    subjects = observe.development()
    counts = Counter()
    for k,v in cases.items():
        counts.update(events(subjects[k],v))
    require(counts["packets"]==counts["positions"]==counts["single_complete"]==counts["pair_complete"]==3
            and counts["timeouts"]==2 and counts["tools_delivered"]==6 and not counts["review_passed"],
            "wrong public controls")
    return counts


def compare_arms(arms):
    require(set(arms)==set(fresh.ARMS),"missing financial comparator")
    baseline = arms["rules"]
    base = binary(baseline["answer"])
    counts = Counter(positions=1,identical=1,single_gains=0,two_gains=0,changed_results=0,
                     model_writes=0,cold_empty=0)
    for arm,record in arms.items():
        status = record["status"]
        require("measurement" in record and (record["measurement"] is None)==(arm=="rules")
                and (status=="withheld" or {"cold","stale_withdraw","withdraw"}<=set(record["checks"])),
                "missing readback")
        answer = binary(record["answer"])
        require(record["answer"]["status"]==status and status in ("supported","withheld")
                and record["normalized_sha256"]==digest(answer)
                and record["actor"]==("rule" if status=="supported" else None)
                and record["checks"].count(settlement.LAST)==1,"different application status")
        counts["cold_empty"] += 1
        counts[arm+"_rule_applications"] += int(status=="supported")
        counts[arm+"_withheld"] += int(status=="withheld")
        if arm!="rules":
            counts[arm+"_gains"] += int(status=="supported" and baseline["status"]=="withheld")
        if answer!=base:
            counts["identical"] = 0
    counts["changed_results"] = 1-counts["identical"]
    return counts


def public_tests():
    """Use only the three fixed development receipts and non-financial unit controls."""
    cases = controls()
    subjects = observe.development()
    passed = opened_controls()
    require(passed["first_gate"]==1 and passed["routed"]==passed["blind_sent"]==
            passed["investigation_sent"]==passed["out_of_budget"]==2
            and not any(passed[k] for k in ("terminal_receipt","terminal_readable","proof_failed",
                                             "review_passed","review_failed","unmeasured")),
            "development control changed")
    denied = 0

    def refuse(operation):
        nonlocal denied
        try:
            operation()
        except ValueError:
            denied += 1
        else:
            raise AssertionError("invalid control admitted")

    for kind,case in cases.items():
        for path,value in (
            (("sources",),{}),
            (("threshold",),.74),
            (("request_bytes",),case["request_bytes"]+1),
            (("request_json",),case["request_json"]+" "),
            (("two","first_gate","passed"),not case["two"]["first_gate"]["passed"]),
            (("two","request_sha256"),"a"*64),
            (("two","first",seal.ROLES[1],"response_sha256"),"b"*64),
            (("single","first",seal.ROLES[0],"response_json"),"{}"),
            (("two","review_gate"),{"passed":True}),
            (("single","posts",0,"sent_s"),-1),
        ):
            changed = deepcopy(case)
            dest = changed
            for key in path[:-1]:
                dest = dest[key]
            dest[path[-1]] = value
            refuse(lambda:events(subjects[kind],changed))
        if kind=="direction":
            continue
        for field,value in (("terminal_match",True),("host_invocations",0),("disclosed_after_blind",False),
                            ("forwarded_tool_reads",200),("blind_delivered",False)):
            changed = deepcopy(case)
            changed["two"]["review"][field] = value
            refuse(lambda:events(subjects[kind],changed))
        for alter in ("order","duplicate","no_budget","post_digest"):
            changed = deepcopy(case)
            review = changed["two"]["review"]
            if alter=="order":
                review["deliveries"].reverse()
            elif alter=="duplicate":
                review["deliveries"].append(review["deliveries"][0])
            elif alter=="no_budget":
                review["host"][0].pop("sdk_and_http_ms")
            else:
                review["deliveries"][0]["result_sha256"] = None
            refuse(lambda:events(subjects[kind],changed))

    # The next objects exercise only the summary reducer. They cannot enter snapshot().
    answer = {"status":"withheld"}
    base = dict(status="withheld",checks=[settlement.LAST],actor=None,
                answer=answer,normalized_sha256=digest(binary(answer)))
    unit = {arm:dict(**base,measurement=None if arm=="rules" else {"status":"unit"}) for arm in fresh.ARMS}
    require(compare_arms(unit)["cold_empty"]==3,"reducer dropped an arm")
    refuse(lambda:compare_arms({"rules":unit["rules"]}))
    for arm in fresh.ARMS:
        for field,value in (("checks",[]),("checks",[settlement.LAST]*2),("actor","model"),
                            ("status","supported"),("normalized_sha256","c"*64),
                            ("measurement",{} if arm=="rules" else None)):
            changed = deepcopy(unit)
            changed[arm][field] = value
            refuse(lambda:compare_arms(changed))
    require(denied==67,"missing refusal")
    return dict(controls=passed,rejected=denied)


def snapshot(name):
    require(not seal.OBSERVATIONS.exists(),"original publication present")
    home = fresh.folder(name)
    samples = fresh.verify(home)
    before = seal.prior_rules(home,samples)
    require(before["positions"]==24 and before["rules_sha256"]==RULES,"different rules arm")
    complete = seal.from_run(home)
    positions = complete["positions"]
    census = Counter(s.kind for s in samples.values())
    require(census==dict.fromkeys(fresh.POLICY,8) and set(samples)==set(positions)
            and complete["build"]==fresh.fingerprint() and compare.authorization()=="no_model_write_authority",
            "changed population or authority")
    leaves = sorted(digest(binary([PROFILE,key,value])) for key,value in positions.items())
    require(len(set(leaves))==24,"lost comparison")
    receipts = dict(schema=PROFILE,positions=24,domains=dict(census),stores=9,arms=list(fresh.ARMS),
                    original_plan=fresh.PIN,source=complete["revision"],rules=RULES,
                    build_sha256=digest(binary(complete["build"])),complete_sha256=digest(binary(complete)),
                    commitments=leaves,synthetic_only=True,production=False,activation=False,
                    reference_opened=False,eligible_for_original_disclosure=False)
    return receipts,complete,samples


def record(name):
    require(not RECEIPT.exists() and not REPORT.exists(),"already committed")
    receipt,complete,_ = snapshot(name)
    require(PRIVATE.resolve()==PRIVATE and not PRIVATE.is_symlink(),"invalid storage")
    if not PRIVATE.exists():
        fresh.save(PRIVATE,complete)
    require(binary(complete)==PRIVATE.read_bytes(),"changed observation")
    print("commitments",guard.record(RECEIPT,receipt))


def totals(name):
    revision = guard.public_head()
    published = guard.committed(RECEIPT,revision)
    receipt,complete,samples = snapshot(name)
    require(PRIVATE.resolve()==PRIVATE and binary(complete)==PRIVATE.read_bytes() and binary(receipt)==binary(published)
            and revision==guard.public_head(),"unverified archive")
    domains = {}
    for kind in fresh.POLICY:
        delivery,applications = Counter(),Counter()
        for key,sample in samples.items():
            if sample.kind==kind:
                item = complete["positions"][key]
                delivery.update(events(sample,item["model"]))
                applications.update(compare_arms(item["business"]))
        require(delivery["positions"]==applications["positions"]==8 and applications["cold_empty"]==24,
                "incomplete financial comparison")
        domains[kind] = dict(transport=delivery,application=applications)
    return dict(schema=PROFILE+"/counts",source=digest(binary(receipt)),domains=domains,
                verified_correct=None,incorrect_adoptions=None,model_authority=False,
                synthetic_only=True,production=False,activation=False,reference_opened=False)


if __name__=="__main__":
    os.umask(0o077)
    parser = ArgumentParser()
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--public",action="store_true")
    option.add_argument("--close")
    option.add_argument("--totals")
    option.add_argument("--verify")
    args = parser.parse_args()
    if args.public:
        checks = public_tests()
        print("public only",checks["rejected"],digest(binary(checks)))
    elif args.close:
        record(args.close)
    else:
        result = totals(args.totals or args.verify)
        if args.totals:
            guard.record(REPORT,result)
        require(binary(result)==REPORT.read_bytes(),"changed comparison")
        print("label-free",digest(binary(result)))
