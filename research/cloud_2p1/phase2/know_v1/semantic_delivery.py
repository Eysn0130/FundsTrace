"""Read-only crosswalk of two immutable public development failures and registered repeats.

The original readers and the Git blob pins authenticate inputs before any joins.
No labels, held-out records, model text, process details or financial claims.
"""
from argparse import ArgumentParser
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

from .. import transport
from ..engine import require
from ..fresh import binary, digest
from . import guard, peer_registered, semantic, timing


AB="c03aec8838c32b4bc706a906ea11d2dff41778a3"
BA="47d992bf436aeda19dbc4f5c5a070cbac521fce5"
REPORT=Path(__file__).with_name("semantic_delivery.json")
CHAT="/v1/chat/completions"
EVIDENCE=("name","arguments_sha256","result_sha256","call_id_sha256","turn")


def trace(raw):
    # Decimal is used only for non-financial telemetry already in the producer.
    return json.loads(raw,parse_constant=semantic.no_float,parse_float=Decimal,
                      object_pairs_hook=semantic.distinct)


def history(case,prior,peer):
    """These retrospective receipts have no raw POST body. Bind each producer's
    individual archived digest to its reported send without inferring cognition.
    """
    run=case["two"]
    review=run["review"]
    host=review["host"]
    close=review["terminal_match"]
    first=prior["two"]["first"]
    require(len(host)==2 and host[0]["exit"]==0 and review["blind_delivered"] is True
            and review["disclosed_after_blind"] is True and type(close) is bool,"missing blind step")
    posts=run["posts"]
    chats=[p for p in posts if p["path"]==CHAT]
    require(len(chats)==review["turns"] and len(chats)>1 and
            [m["sha256"] for m in posts[:2]]==[prior["request_sha256"]]*2 and
            [m["bytes"] for m in posts[:2]]==[prior["request_bytes"]]*2,"missing same-packet first")
    if peer:
        outcome=case["outcome"]
        count=outcome["product_review_counters"]
        require(outcome["score"] is None and case["adoptions"]==0 and outcome["gate_passed"] is False
                and review["eligible"] is True and review["gate_unchanged"] is True
                and outcome["complete_investigation"] is close,"gate or history changed")
        require(all(run["native"][r]["sha256"]==a["response_sha256"] for r,a in first.items()),
                "different judge reply")
        require(chats[0]["messages"]==1 and not chats[0]["has_tools"] and chats[0]["schema"]
                and review["blind_proposal_equal"] is True,"changed blind proposal")
        reason=review["review_reason"]
        tools=review["tools"]
        if close:
            terminal=review["terminal"]
            require(terminal["gateway_close"] is False and [m["sha256"] for m in chats[1:]]==
                    terminal["model_request_sha256"] and chats[-1]["response"]["sha256"]==
                    terminal["final_model_response_sha256"] and terminal["verdict_sha256"] is None,
                    "not the same terminal model response")
        else:
            require(not review.get("terminal"),"unmatched terminal")
    else:
        count=run["counts"]
        require(run["review_eligible"] and not run["review_gate"]["passed"] and
                not run["program_gate"]["passed"] and review["stage"]=="native_http_timeout"
                and run["elapsed_s"]>=1800 and not close and run["investigation"] is None,
                "not a development timeout")
        tools=review["deliveries"]
        reason=run["review_gate"]["reason"]
    if peer:
        host_finished=type(host[-1].get("exit")) is int and host[-1]["exit"]==(0 if close else 1)
    else:
        host_finished=host[-1].get("timeout") is True and "exit" not in host[-1] and not close
    require(host_finished and count["review_terminal_matched"]==int(close),
            "blind-only completion or failed host")
    require(len(tools)==count["review_tools_executed"]==review["attempted_tool_reads"] and
            len(tools)==count["review_tools_forwarded"]==review["forwarded_tool_reads"] and
            count["review_tool_refused"]==0 and count["review_sql_refused"]==0,"not all reads delivered")
    seen=set()
    chain=[]
    offsets=[]
    for i,tool in enumerate(tools):
        turn=tool["turn"]
        require(type(turn) is int and turn==3+i and turn<=len(chats)
                and tool["name"] in prior["two"]["review"]["offered"]
                and all(semantic.hashed(tool[k]) for k in EVIDENCE[1:4])
                and tool["call_id_sha256"] not in seen,"tool order, identity, or scope")
        seen.add(tool["call_id_sha256"])
        send=chats[turn-1]
        if peer:
            # end_s uses the whole run. delivery_sent_s starts at this decision.
            # result_to_send_s is the observer's same-clock measurement.
            at=tool["end_s"]+tool["result_to_send_s"]
            offsets.append(at-tool["delivery_sent_s"])
            require(host[1]["start_s"]<=tool["start_s"]<=tool["end_s"]<at<=host[1]["end_s"]
                    and tool["delivery_sent_s"]==send["sent_s"] and send["headers"]["status"]==200
                    and chats[turn-2]["has_tools"] and send["messages"]==3+2*i
                    and tool["sequence"]==i+1 and tool["result_chars"]>0,"execution vs POST")
        chain.append(dict(**{k:tool[k] for k in EVIDENCE},post=send["sha256"]))
    if peer:
        # readback_v1 checks each send against its clock offset to within 1 s.
        require(offsets and min(offsets)>=0 and max(offsets)-min(offsets)<2,"no common clock offset")
    require(len(chain)==len(chats)-2 and all(semantic.hashed(m["sha256"]) for m in chats),
            "missing investigation history")
    # Exact direct-response bytes are bound in the matched window runs.
    # No parsed choice appears in either public peer summary. It stays unknown.
    return dict(proposed=None if close else False,delivered=bool(chain),verified=False,adopted=False,
                blind_proposal=True,first_proposals=len(first),first_gate=prior["two"]["first_gate"]["reason"],
                stage=review["stage"],reason=reason,answer=dict(status="withheld"),score=None,
                offered=len(prior["two"]["review"]["offered"]) if not peer else None,
                executed=len(tools),refused=count["review_tool_refused"],forwarded=len(chain),
                http_confirmed=len(chain) if peer else None,originals=count["review_sql_originals"],
                source_reads=count["review_source_reads"],cited=count["review_cited"],
                terminal_match=close,tool_chain_sha256=digest(binary(chain)),
                gate_passed=False,elapsed_s=str(run["elapsed_s"]))


def mutations(item,prior,peer):
    denied=0
    paths=[
        (("two","review","host",0,"exit"),1),
        (("two","review","host",1,"exit"),0 if item["two"]["review"]["host"][1].get("exit") else 1),
        (("two","review","terminal_match"),True if not item["two"]["review"]["terminal_match"] else False),
        (("two","review","disclosed_after_blind"),False),
        (("two","review","forwarded_tool_reads"),0),
        (("two","posts",1,"sha256"),"0"*64),
    ]
    tools="tools" if peer else "deliveries"
    base=("two","review",tools)
    paths.extend([(base+(0,"turn"),2),(base+(0,"result_sha256"),None),
                  (base+(0,"arguments_sha256"),""),(base+(0,"name"),"unoffered"),
                  (base+(1,"call_id_sha256"),item["two"]["review"][tools][0]["call_id_sha256"])])
    if peer:
        paths.extend([(("adoptions",),1),(("outcome","score"),0),(("outcome","gate_passed"),True),
                      (("two","review","gate_unchanged"),False),(base+(0,"delivery_sent_s"),0),
                      (base+(0,"result_to_send_s"),-1),(base+(0,"end_s"),0)])
        if item["two"]["review"]["terminal_match"]:
            paths.extend([(("two","review","terminal","gateway_close"),True),
                          (("two","review","terminal","verdict_sha256"),"a"*64),
                          (("two","review","terminal","final_model_response_sha256"),"b"*64)])
    for path,value in paths:
        copy=deepcopy(item)
        node=copy
        for step in path[:-1]:
            node=node[step]
        node[path[-1]]=value
        try:
            history(copy,prior,peer)
        except ValueError:
            denied+=1
        else:
            raise ValueError("undetected history change "+str(path))
    return denied


def check(ab,ba):
    old=transport.ARCHIVE.read_bytes()
    require(digest(old)==timing.PIN,"changed development archive")
    originals=trace(old)["cases"]
    results=[]
    denied=0
    for name,ref,raw in [("development",timing.REVISION,old),("registered_ab",AB,ab),("registered_ba",BA,ba)]:
        peer=name!="development"
        if peer:
            peer_registered.check(name,raw)
        for kind,item in sorted(trace(raw)["cases"].items()):
            prior=originals[kind]
            observation=history(item,prior,peer)
            require(observation["reason"]==("investigation_timeout" if not peer else
                    "proof_failed" if kind=="window" else "investigation_reply_invalid"),
                    "different historical outcome")
            denied+=mutations(item,prior,peer)
            results.append(dict(name=name,revision=ref,archive=digest(raw),kind=kind,
                                request_sha256=prior["request_sha256"],
                                correlation_id="syn-ft25-"+digest(binary([name,ref,kind]))[:20],**observation))
    require(len({r["correlation_id"] for r in results})==6,"correlation collision")
    return dict(schema=semantic.SCHEMA,evidence_revision=semantic.EVIDENCE,
                observations=results,mutations_denied=denied,**semantic.FLAGS)


def main():
    cli=ArgumentParser()
    cli.add_argument("registered_ab",type=Path)
    cli.add_argument("registered_ba",type=Path)
    cli.add_argument("--record",action="store_true")
    args=cli.parse_args()
    report=check(args.registered_ab.read_bytes(),args.registered_ba.read_bytes())
    if args.record:
        guard.record(REPORT,report)
    if REPORT.exists():
        require(REPORT.read_bytes()==binary(report),"report drift")
    print("six public histories",report["mutations_denied"],digest(binary(report)))


if __name__=="__main__":
    main()
