"""Label-free, non-authorizing diagnostics for the committed interrupted population."""
from argparse import ArgumentParser
from collections import Counter
import sys

from .. import compare, fresh, review_audit, seal
from ..engine import require
from ..fresh import binary, digest
from . import data, guard, native_archive as archive, native_assess as assessment
from . import native_facts as facts, native_lock as lock, native_observation as original
from . import native_prefix as prefix, native_wire as wire, outcomes, raw_integrity

OUTPUT = data.HERE/"native_incident_transport.json"


def validate(rows,units):
    """Require exact unmodified arm and delivery validators. No inferred results for missing data."""
    registered,cohort = units[0]
    records,verified,cut = prefix.probe(registered,cohort)
    bykey = {}
    for key,row in records.items():
        facts.same(rows[key],row,"different original arm")
        bykey[key] = {arm:verified[key,arm] for arm in row["arms"]}
    samples = lock.samples()
    for key,row in rows.items():
        if row["arms"] and set(row["arms"])==set(facts.ARMS):
            model = dict(row["item"]["packet"], **{name:record["native"] for name,record in row["arms"].items()})
            seal.check_model(model,samples[key])
        for name,entry in row["arms"].items():
            seal.native(row["item"]["packet"],entry["native"],name)
            review_audit.budgets(entry["native"])
    for root,one in units[1:]:
        key, = one["order"]
        require(key not in bykey, "extra measurement")
        bykey.update(wire.read(root,one,{key:rows[key]}))
    require(list(bykey)==cohort["order"] and all(set(bykey[k])==set(r["arms"]) for k,r in rows.items()),
            "incomplete transport")
    return bykey,cut


def conserved(values):
    """Unresolved and failed measurements are always in the denominator."""
    c = Counter(values)
    require(all(type(n) is int and n>=0 for n in c.values()), "invalid count")
    require(c["positions"] == c["open"]+c["rule_present"]+c["unavailable"]
            == c["business_actions"]+c["business_withheld"] == c["business_empty"]
            and c["complete"]+c["interrupted"] == c["positions"]
            and c["single_observed"] == c["open"] == c["two_observed"]+c["interrupted"],
            "missing admission, application or measured arm")
    for arm in facts.ARMS:
        require(c[arm+"_observed"] == c[arm+"_first_complete"]+c[arm+"_failure"]
                and c[arm+"_first_complete"] >= c[arm+"_abstained"]
                and c[arm+"_observed"] >= c[arm+"_timeout"], "invalid model denominator")
    require(c["two_first_complete"]>=c["unanimous"]>=c["agreed_above_gate"]
            and c["two_first_complete"]>=c["eligible"]>=c["blind_sent"]>=c["disclosed"]
            >=c["terminal_receipt"]>=c["valid_terminal"] and c["valid_terminal"]>=c["changed_consensus"]
            and c["blind_sent"]>=c["blind_vote"]>=c["disclosed"]
            and c["valid_terminal"]>=c["terminal_abstained"]
            and c["program_release"]==c["model_write_credit"]==0, "invalid evidence ladder")


def deadline(result):
    review = result.get("review",{})
    reason = (result.get("review_gate") or {}).get("reason")
    names = (result.get("failure"),result.get("stopped"),review.get("stage"),reason)
    return bool(result.get("deadline_reached") or any(h.get("timeout") for h in review.get("host",[]))
                or any("timeout" in str(code).lower() for code in names))


def model_counts(kind, item, arms):
    c = Counter()
    if item["admission"] != "open":
        require(not arms, "model beyond admission")
        return c
    packet = item["packet"]
    abstain = packet["abstain"]
    for name,entry in arms.items():
        result = entry["native"]
        c[name+"_observed"] += 1
        c[name+"_timeout"] += int(deadline(result))
        if result.get("failure"):
            c[name+"_failure"] += 1
            continue
        first = result["first"]
        c[name+"_first_complete"] += 1
        votes = [first[role]["choice"] for role in seal.ROLES if role in first]
        require(len(votes)==(1 if name=="single" else 2), "missing independent first")
        c[name+"_abstained"] += int(all(v==abstain for v in votes))
        if name=="single":
            continue
        for i,vote in enumerate(votes):
            c["first_"+seal.ROLES[i]+"_abstained"] += int(vote==abstain)
        c["unanimous"] += int(votes[0]==votes[1])
        c["agreed_above_gate"] += int(result["first_gate"]["passed"] is True)
        c["eligible"] += int(result["review_eligible"] is True)
        review = result["review"]
        c["blind_sent"] += int(review["blind_delivered"])
        c["blind_vote"] += int(review.get("blind") is not None)
        c["disclosed"] += int(review["disclosed_after_blind"])
        c["terminal_receipt"] += int(review["terminal_match"] and review["disclosed_after_blind"])
        final = outcomes.final_vote(kind,result)
        c["valid_terminal"] += int(final is not None)
        c["changed_consensus"] += int(final is not None and votes[0]==votes[1]!=final)
        c["terminal_abstained"] += int(final==abstain)
        c["review_incomplete"] += int(bool(review["host_invocations"]) and final is None)
        c["review_refused"] += int((result.get("review_gate") or {}).get("passed") is False)
        c["program_release"] += int(assessment.proof_passed(result))
    return c

def timing(records):
    """Pool role and wall measurements only. The failed pair has no saved arm timing."""
    tally = Counter()
    for item in records.values():
        for k,v in assessment.timing(item).items():
            if k.endswith("_maximum_bytes"):
                tally[k] = max(tally[k],v)
            else:
                tally[k] += v
    for role in facts.ARMS:
        require(tally[role+"_calls"] >= tally[role+"_completed"]
                and tally[role+"_first_posts"]+tally[role+"_tokenizer"]+tally[role+"_chats"]
                == tally[role+"_calls"], "unaccounted request")
        tools = Counter({k.removeprefix(role+"_tools_"):v for k,v in tally.items()
                         if k.startswith(role+"_tools_")})
        require(tools["attempted"]==tools["executed"]+tools["no_result"]
                and tools["executed"]==tools["forwarded"]+tools["outstanding"]
                and tools["forwarded"]>=tools["answered"]>=tools["knowledge_received"]
                and tools["answered"]>=tools["originals"] and tools["knowledge"]>=tools["knowledge_received"]
                and tools["direction_reads"]>=tools["unproven_column"], "inconsistent evidence delivery")
    return dict(tally)


def totals():
    marker,units,rows = archive.checked()
    compare.authorization()
    records,cut = validate(rows,units)
    require(cut["workers"]["missing_stop_receipts"]==1 and cut["interrupted_metadata"]["terminal_verified"] is None
            and cut["interrupted_metadata"]["tools_delivered"] is None, "wrong prefix")
    samples = lock.samples()
    history = original.application()
    raw_integrity.census(samples,history)
    summary = {}
    for kind in fresh.POLICY:
        counts = Counter(positions=0,complete=0,open=0,rule_present=0,unavailable=0,interrupted=0,
                         business_actions=0,business_withheld=0,business_empty=0,model_write_credit=0)
        for key,row in rows.items():
            if samples[key].kind != kind:
                continue
            application = history["positions"][key]
            facts.same(row["item"]["sources"],application["source"],"different business application")
            require(application["model"] is False and "empty" in application["checks"], "unverified application")
            counts["business_actions"] += int(application["adopted"])
            counts["business_withheld"] += int(not application["adopted"])
            counts["business_empty"] += 1
            counts["business_retired_sources"] += application["retired"]
            counts["business_rollback"] += int("rollback" in application["checks"])
            counts["business_stale"] += int("stale" in application["checks"])
            counts["business_stale_withdrawal"] += int("stale_withdrawal" in application["checks"])
            counts["positions"] += 1
            counts[row["item"]["admission"]] += 1
            counts["interrupted" if key==units[0][1]["order"][2] else "complete"] += 1
            counts.update(model_counts(kind,row["item"],row["arms"]))
        require(counts["positions"]==2 and counts["business_actions"]==counts["business_rollback"]
                ==counts["business_stale"], "incomplete lifecycle")
        conserved(counts)
        summary[kind] = dict(counts)
    all_counts = Counter()
    for part in summary.values():
        all_counts.update(part)
    conserved(all_counts)
    tallies = timing(records)
    require(all_counts["interrupted"]==1 and all_counts["positions"]==6
            and all_counts["single_first_complete"]==tallies.get("single_first",0)
            and all_counts["two_first_complete"]*2==tallies.get("two_first",0),
            "lost financial or runtime denominator")
    missing = {k:v for k,v in cut["interrupted_metadata"].items() if k!="decision_elapsed_ms"}
    compare.authorization()
    return dict(schema="ft25-native-label-free/1", bindings=digest(binary(marker)), claims=summary,
                totals=dict(all_counts), saved_arm_transport=tallies, original_workers=cut["workers"],
                interrupted_transport=missing, validation=digest(binary(records)), **prefix.LIMITS,
                key_access=False, supported_correct=None, verified_errors=None, abstention_correctness=None,
                dsh_added_correct=None, autonomous_increment=None, measured_model_adoptions=None, score=None)


if __name__ == "__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("--record",action="store_true")
    args = parser.parse_args()
    head = guard.public_head()
    view = totals()
    require(head==guard.public_head(),"publication moved")
    if args.record:
        guard.record(OUTPUT,view)
    else:
        facts.same(view,guard.committed(OUTPUT,head),"unpublished summary")
    print("RESULT",digest(binary(view)))
