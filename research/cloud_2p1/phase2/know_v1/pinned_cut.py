"""Independent public readback of the bounded pinned AB failure. No runtime ops."""
from argparse import ArgumentParser
import json
from pathlib import Path

from .. import transport
from ..engine import require
from ..fresh import digest,binary
from . import guard, peer_reference, peer_registered, semantic, semantic_delivery as delivery, timing

PUBLIC="bf671882bfe05ed536364ad8b1a8793dc293a8b9"
CHECKOUT="7df574cd21ac7af0c09dc2c1f55e9cd3bd833d09"
PIN=("da80e63b157e29e5324c026362f08303bf333555","355ffd673fd9a07fe84989e8c91e6e54bbef83d24450d5ee9c662dc849cc5b1a")
OUTPUT=Path(__file__).with_name("pinned_cut.json")


def rejected(key,record,prior,control,trace):
    case=record["cases"][key]
    earlier=control["cases"][key]
    observed=peer_registered.inspect(record,key,prior)
    semantic_row=delivery.history(trace["cases"][key],prior,True)
    require(not observed["complete"] and not semantic_row["terminal_match"]
            and not semantic_row["adopted"] and semantic_row["score"] is None
            and not semantic_row["gate_passed"] and observed["matched_prefix"]==7 and
            observed["same_single_d1"] and case["two"]["elapsed_s"]<1800,"not the published failure")
    run=case["two"]
    review=run["review"]
    posts=[p for p in run["posts"] if p["path"]==delivery.CHAT]
    final=posts[-1]
    reply=final["response"]
    content=reply["delta_events"]
    left=round(final["overall_left_s"]-reply["after_s"],3)
    require(left>0 and review["host"][-1]["exit"]==1 and "terminal" not in review and review["terminal_match"] is False and
            final["headers"]["status"]==200 and final["headers"]["chunked"] and
            reply["chunk_bytes"]==reply["size"] and semantic.hashed(reply["chunk_digest"]),
            "different transport ending")
    if key=="window":
        stop=case["cutoff"]
        require(review["stage"]=="native_response_over_budget" and review["review_reason"]=="input_over_budget"
                and not stop["complete_body"] and not reply.get("done") and "sha256" not in reply
                and stop["limit_bytes"]==128*1024 and stop["observed_bytes"]==stop["limit_bytes"]+1==reply["size"]
                and reply["prefix_sha256"]==stop["prefix_sha256"]==reply["chunk_digest"]
                and abs(left-stop["remaining_s"])<.002 and not content["tool"] and
                stop["complete_chats_before_cut"]["calls"]==len(posts)-1 and
                not any(k in reply for k in ("usage","timings")),"unbounded or complete body")
    else:
        require(key=="issuer" and "cutoff" not in case and reply["done"] is True
                and reply["sha256"]==reply["chunk_digest"] and content["tool"]>0
                and review["stage"]=="native_stream_rejected"
                and review["review_reason"]=="investigation_reply_invalid","different stream")
    tools=review["tools"]
    previous=earlier["two"]["review"]["tools"]
    reference=list(zip(tools,previous))
    require(len(posts)-2==len(tools)==semantic_row["http_confirmed"] and
            tools[-1]["turn"]==len(posts) and tools[-1]["delivery_sent_s"]==final["sent_s"],
            "absent last result")
    return dict(kind=key,correlation_id="syn-ft25-"+digest(binary([PUBLIC,key,PIN[1]]))[:20],
                input_bytes=prior["request_bytes"],request_sha256=prior["request_sha256"],
                first_response_matches=3,archive_send_prefix=7,chats=len(posts),
                same_name_argument_result=sum(all(a[k]==b[k] for k in delivery.EVIDENCE[:3]) for a,b in reference),
                reference_deliveries=len(previous),response_bytes_observed=reply["size"],
                last_complete=bool(reply.get("done")),remaining_s=str(left),
                last_text_events=content["text"],last_tool_events=content["tool"],
                proof=None,measured_financial_write=None,**semantic_row)


def reconcile(raw,reference):
    peer_registered.digest_ok(raw,*PIN)
    peer_registered.digest_ok(reference,*peer_reference.PINS["ab"])
    current=json.loads(raw)
    trace=delivery.trace(raw)
    control=json.loads(reference)
    adapter=current["adapter"]
    original=transport.ARCHIVE.read_bytes()
    require(current["checkout"]==CHECKOUT and current["version"]=="ft25-rejected-stream-1"
            and current["name"]=="pinned_ab" and current["mode"]==adapter["mode"]=="pinned"
            and current["order"]==["window","issuer"] and current["eligible_for_speedup"] is False
            and current["frozen_observer"]=="incomplete_stream" and current["overall_seconds"]==1800
            and current["transport"]==timing.PIN==digest(original)
            and current["code"]["ft25-runtime"]==adapter["executable"]==peer_reference.peer_package.ADVERTISED
            and all(current[k]==control[k] for k in ("order","cloud2","code","procedure","server","pins",
                                                       "transport","identity_encoding"))
            and current["meter"]["exit"]==current["meter"]["survivors"]==current["pressure"]["oom_kill"]==0,
            "different pinned invocation")
    workers=current["workers"]
    require(len(workers)==len({w["pid"] for w in workers})==6 and adapter["bindings"]==4 and
            [(m["case"],m["arm"]) for m in adapter["arms"]]==
            [(k,a) for k in current["order"] for a in ("single","two")],"incomplete cohort")
    for row in adapter["arms"]:
        arm,key=row["arm"],row["case"]
        item=current["cases"][key][arm]
        require(row["responses"]==sum(p["path"]!="/tokenize" for p in item["posts"])
                and row["calls"]==len(item.get("review",{}).get("tools",[])) and
                [w["role"] for w in row["placements"]]==(["d1-2b"] if arm=="single" else ["d3-nano","qwen35-9b"]),
                "wrong work")
        for assigned in row["placements"]:
            match,=[w for w in workers if w["pid"]==assigned["pid"]]
            require((match["case"],match["arm"],match["role"])==(key,arm,assigned["role"])
                    and len(set(assigned["mask"]))==(4 if assigned["role"]=="qwen35-9b" else 5),
                    "unidentified treatment")
    cases=json.loads(original)["cases"]
    result=[rejected(k,current,cases[k],control,trace) for k in current["order"]]
    return dict(peer=PUBLIC,launcher=CHECKOUT,archive=PIN[1],reference=digest(reference),
                executable=adapter["executable"],cases=result,adoptions=0,accepted=False,
                synthetic_only=True,activation=False,production=False,local_invocation=False)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("receipts",nargs=2,type=Path)
    cli.add_argument("--record",action="store_true")
    args=cli.parse_args()
    result=reconcile(*(p.read_bytes() for p in args.receipts))
    if args.record:
        guard.record(OUTPUT,result)
    if OUTPUT.exists():
        require(OUTPUT.read_bytes()==binary(result),"different pinned receipt")
    print("checked",digest(binary(result)))
