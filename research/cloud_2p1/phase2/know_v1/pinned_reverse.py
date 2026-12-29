"""Preserve the public failure and compare the reverse order, separately from reference aliases."""
from argparse import ArgumentParser
import json
from pathlib import Path

from .. import transport
from ..engine import require
from ..fresh import digest,binary
from . import pinned_cut as first, peer_reference, peer_registered, semantic_delivery as delivery, guard

PUBLIC="73564753654f16703639d837d27de3fbe39d462a"
PIN=("8aa617008cf4d8633655e07085ae5bc60f8c8844","6e3c4646d7a98332058e1f420ccb33c5cac39e5c0b4f7dbad70cdd7e840338f0")
OUTPUT=Path(__file__).with_name("pinned_reverse.json")


def compare(raw,reference,early,baseline):
    ab=first.reconcile(early,baseline)
    require(first.OUTPUT.read_bytes()==binary(ab),"different earlier attempt")
    peer_registered.digest_ok(raw,*PIN)
    peer_registered.digest_ok(reference,*peer_reference.PINS["ba"])
    control=json.loads(reference)
    case_keys=["issuer","window"]
    current=json.loads(raw)
    trace=delivery.trace(raw)
    prior=json.loads(transport.ARCHIVE.read_bytes())["cases"]
    adapter=current["adapter"]
    require(current["order"]==case_keys and current["mode"]==adapter["mode"]=="pinned" and
            current["name"]=="pinned_ba" and current["version"]=="ft25-replay-2" and
            current["checkout"]==peer_reference.PUBLIC and
            adapter["executable"]==ab["executable"]==current["code"]["ft25-runtime"] and
            all(current[k]==control[k] for k in ("pins","cloud2","order","server","code","procedure","transport",
                                                  "identity_encoding","overall_seconds")) and
            current["overall_seconds"]==1800 and current["pressure"]["oom_kill"]==
            current["meter"]["survivors"]==current["meter"]["exit"]==0,"unmatched runtime")
    require([(r["case"],r["arm"]) for r in adapter["arms"]]==
            [(k,a) for k in case_keys for a in ("single","two")] and adapter["bindings"]==4,
            "wrong roster")
    workers=current["workers"]
    require(len(workers)==len(set(w["pid"] for w in workers))==6,"worker collision")
    deployed=set()
    for row in adapter["arms"]:
        key,arm=row["case"],row["arm"]
        item=current["cases"][key][arm]
        require(row["responses"]==sum(p["path"]!="/tokenize" for p in item["posts"]) and
                row["calls"]==len(item.get("review",{}).get("tools",[])),"unmatched observer")
        for job in row["placements"]:
            worker,=[w for w in workers if w["pid"]==job["pid"]]
            require((worker["case"],worker["arm"],worker["role"])==(key,arm,job["role"])
                    and len(set(job["mask"]))==(4 if job["role"]=="qwen35-9b" else 5)
                    and worker["pid"] not in deployed,"wrong placement")
            deployed.add(worker["pid"])
    require(len(deployed)==6,"missing worker")
    cases=[]
    for key in case_keys:
        item=current["cases"][key]
        arm=item["two"]
        summary=peer_registered.inspect(current,key,prior[key])
        result=delivery.history(trace["cases"][key],prior[key],True)
        require(summary["matched_prefix"]==7 and summary["same_single_d1"] and
                result["verified"] is False and not result["adopted"] and result["score"] is None and
                not result["gate_passed"] and summary["complete"]==result["terminal_match"]==(key=="window"),
                "different gate")
        final=arm["posts"][-1]
        body=final["response"]
        require(body["done"] is True and body["sha256"]==body["chunk_digest"]
                and final["path"]==delivery.CHAT and final["overall_left_s"]>body["after_s"],
                "incomplete stream")
        if key=="issuer":
            require(result["stage"]=="native_stream_rejected" and result["reason"]=="investigation_reply_invalid"
                    and body["delta_events"]["tool"]>0,"not a stream refusal")
        else:
            require(result["stage"]=="terminal_matched" and result["reason"]=="proof_failed"
                    and body["finish"]=="stop","no program refusal")
        before=control["cases"][key]["two"]["review"]["tools"]
        tools=arm["review"]["tools"]
        pairs=list(zip(before,tools,strict=True))
        matching={k:sum(x[k]==y[k] for x,y in pairs) for k in delivery.EVIDENCE}
        cases.append(dict(kind=key,correlation_id="syn-ft25-"+digest(binary([PUBLIC,key,PIN[1]]))[:20],
                          request_sha256=item["request_sha256"],request_bytes=item["request_bytes"],
                          matches_at_same_turn=matching,archive_send_prefix=7,first_response_matches=3,
                          proof=False if result["reason"]=="proof_failed" else None,measured_financial_write=None,
                          **result))
    pinned=ab["cases"]+cases
    source=json.loads(peer_reference.OUTPUT.read_bytes())
    references=[x for trial in source["observations"].values() for x in trial["cases"]]
    require(len(references)==len(pinned)==4 and
            len(set(r["correlation_id"] for r in pinned+references))==8 and
            all(not r["gate_passed"] and not r["adopted"] for r in pinned+references),"miscredited attempt")
    counts=lambda rows:dict(positions=len(rows),matched=sum(r["terminal_match"] for r in rows),
                            forwarded=sum(r["forwarded"] for r in rows),verified=sum(r["verified"] for r in rows),
                            adoptions=sum(r["adopted"] for r in rows))
    return dict(peer=PUBLIC,archive=PIN[1],reference=digest(reference),first=digest(binary(ab)),
                cases=cases,pinned_both_orders=counts(pinned),reference_both_orders=counts(references),
                accepted=False,production=False,activation=False,synthetic_only=True,local_invocation=False)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("receipts",nargs=4,type=Path)
    cli.add_argument("--record",action="store_true")
    args=cli.parse_args()
    result=compare(*(p.read_bytes() for p in args.receipts))
    if args.record:
        guard.record(OUTPUT,result)
    if OUTPUT.exists():
        require(OUTPUT.read_bytes()==binary(result),"different pinned receipt")
    print("checked",digest(binary(result)))
