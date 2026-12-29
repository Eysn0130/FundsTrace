"""Additive transport diagnostics. No application authority and no access to a key.

Call only with a validated measurement and the independently scored expected option.
These counts do not replace the enrolled business comparisons.
"""
from collections import Counter

from .. import review_audit, seal
from ..engine import require

ROLES = ("single", *seal.ROLES, "unanimous", "gate", "blind", "terminal")
CATEGORIES = ("unobserved","correct_supported","wrong_supported","abstained_supported",
              "asserted_unknown","abstained_unknown")
EVENTS = ("positions","supported","unknown","packet","routed","blind_sent","blind_accepted",
          "investigation_sent","terminal_receipt","gateway_close","terminal_valid","blind_only","incomplete_review",
          "shared_error","shared_error_corrected","shared_unsupported_claim","unsupported_claim_withdrawn",
          "both_missed","both_missed_recovered","unresolved_pair_to_correct","correct_pair_to_wrong",
          "blind_error_corrected","correct_blind_to_wrong","correct_above_gate","original_reads","source_reads",
          "witnessed_correct_column","cited_investigation","program_refusal","proof_failure",
          "unmeasured_vote","timeout","single_error","pair_error","review_error","tool_calls",
          "tools_delivered","evidence_reads_forwarded","repeated_arguments","repeated_results","tool_refusals","truncations",
          "model_writes")


def classify(choice, needed, abstain):
    if choice is None:
        return "unobserved"
    if needed == abstain:
        return "abstained_unknown" if choice == abstain else "asserted_unknown"
    if choice == abstain:
        return "abstained_supported"
    return "correct_supported" if choice == needed else "wrong_supported"


def final_vote(kind, two):
    review = two.get("review",{})
    host = review.get("host",[])
    bound = review.get("terminal",{})
    if not (review.get("terminal_match") and review["stage"] == "terminal_matched"
            and review["blind_delivered"] and review["disclosed_after_blind"]
            and len(host) == 2 and all(x.get("exit") == 0 for x in host)
            and seal.hash_ok(bound.get("final_model_response_sha256"))
            and (bound.get("gateway_close") is False or (
                bound.get("gateway_close") is True and seal.hash_ok(bound.get("verdict_sha256"))
                and review.get("calls") and review["calls"][-1]["name"]=="submit_verdict"
                and review["calls"][-1]["refused"] is False))
            and two.get("counts",{}).get("review_terminal_matched") == 1
            and two["elapsed_s"] <= 1800 and not two.get("failure")):
        return None
    return (two.get("review_result") if kind == "direction"
            else (two.get("investigation") or {}).get("choice"))


def row(kind, model, needed):
    """Measure votes at their actual stages. An error or failed review is never an abstention."""
    require(kind in ("direction","issuer","window") and needed in model["options"], "bad diagnostic target")
    for arm in ("single","two"):
        seal.native(model,model[arm],arm)
        review_audit.budgets(model[arm])
    single,two = model["single"],model["two"]
    pair = two.get("first",{})
    review = two.get("review",{})
    counters = two.get("counts",{})
    gate = two.get("first_gate",{})
    offered = two.get("review_gate") or {}
    abstain = model["abstain"]
    supported = needed != abstain
    votes = {r:pair.get(r,{}).get("choice") for r in seal.ROLES}
    a,b = votes.values()
    votes.update(single=single.get("first",{}).get(seal.ROLES[0],{}).get("choice"),
                 unanimous=a if a==b else None,
                 gate=gate.get("choice") if gate.get("passed") else None,
                 blind=review.get("blind"),terminal=final_vote(kind,two))
    require(all(v is None or v in model["options"] for v in votes.values()), "out-of-scope proposal")
    terminal,blind = votes["terminal"],votes["blind"]
    target = terminal == needed
    delivered = review.get("deliveries",[])
    first_wrong = a is not None and b is not None and needed not in (a,b)
    shared = first_wrong and a==b and a!=abstain
    attempted = bool(review.get("host_invocations"))
    sent = bool(review.get("disclosed_after_blind"))
    stages = [str(x or "") for x in (single.get("failure"), two.get("failure"),
              review.get("stage"),two.get("stopped"),offered.get("reason"))]
    timeout = (any("timeout" in stage.lower() for stage in stages)
               or any(z.get("deadline_reached") for z in (single,two))
               or any(h.get("timeout") for h in review.get("host",())))
    flags = dict(positions=1, supported=supported, unknown=not supported, packet=1,
                 routed=bool(two.get("review_eligible")), blind_sent=bool(review.get("blind_delivered")),
                 blind_accepted=blind is not None, investigation_sent=sent,
                 terminal_receipt=sent and bool(review.get("terminal_match")), terminal_valid=terminal is not None,
                 gateway_close=bool(review.get("terminal",{}).get("gateway_close")),
                 blind_only=blind is not None and not sent, incomplete_review=attempted and terminal is None
                    and (sent or not review.get("terminal_match")),
                 shared_error=supported and shared, shared_error_corrected=supported and shared and target,
                 shared_unsupported_claim=not supported and shared,
                 unsupported_claim_withdrawn=not supported and shared and target,
                 both_missed=supported and first_wrong,
                 both_missed_recovered=supported and first_wrong and target,
                 unresolved_pair_to_correct=supported and (a,b)!=(needed,needed) and target,
                 correct_pair_to_wrong=supported and a==b==needed and terminal is not None and not target,
                 blind_error_corrected=blind is not None and blind!=needed and target,
                 correct_blind_to_wrong=blind==needed and terminal is not None and not target,
                 correct_above_gate=supported and votes["gate"]==needed,
                 original_reads=counters.get("review_sql_originals",0),
                 source_reads=counters.get("review_source_reads",0),
                 witnessed_correct_column=kind=="direction" and supported and target and
                    counters.get("review_column_delivered")==model["targets"][needed],
                 cited_investigation=bool(counters.get("review_cited")),
                 program_refusal=bool(two.get("stopped") or (two.get("program_gate") and
                                      not two["program_gate"]["passed"])),
                 proof_failure=offered.get("reason")=="proof_failed",
                 unmeasured_vote=offered.get("reason")=="review_vote_unmeasured",
                 timeout=bool(timeout),single_error=bool(single.get("failure")),pair_error=bool(two.get("failure")),
                 review_error=attempted and terminal is None and not timeout and
                    (sent or not review.get("terminal_match")),
                 tool_calls=review.get("attempted_tool_reads",0), tools_delivered=len(delivered),
                 evidence_reads_forwarded=review.get("forwarded_tool_reads",0),
                 repeated_arguments=len(delivered)-len({(t["name"],t["arguments_sha256"]) for t in delivered}),
                 repeated_results=len(delivered)-len({t["result_sha256"] for t in delivered}),
                 tool_refusals=counters.get("review_tool_refused",0),truncations=counters.get("review_sql_truncated",0),
                 model_writes=0)
    require(set(flags)==set(EVENTS) and sum(r["name"]!="submit_verdict" for r in delivered)>=review.get("forwarded_tool_reads",0),
            "unaccounted transport")
    return dict(expected=needed, events={k:int(v) for k,v in flags.items()},
                votes={k:classify(v,needed,abstain) for k,v in votes.items()},
                first_gate=gate.get("reason"), review_gate=offered.get("reason"),
                stage=review.get("stage"), program=(two.get("program_gate") or {}).get("reason"))


def unavailable(supported, reason):
    return dict(events=dict.fromkeys(EVENTS,0) | dict(positions=1,supported=int(supported),unknown=int(not supported)),
                votes=dict.fromkeys(ROLES,"unobserved"), unavailable=reason)


def counts(rows):
    events = Counter(dict.fromkeys(EVENTS,0))
    votes = {r:Counter(dict.fromkeys(CATEGORIES,0)) for r in ROLES}
    stages = Counter()
    for r in rows:
        events.update(r["events"])
        for role, verdict in r["votes"].items():
            votes[role][verdict] += 1
        stages[r.get("stage") or r.get("unavailable") or "no_review"] += 1
    n = events["positions"]
    require(all(sum(v.values())==n for v in votes.values()) and sum(stages.values())==n and
            n==events["supported"]+events["unknown"] and not events["model_writes"], "missing denominator")
    return dict(events=events,votes=votes,stages=stages)
