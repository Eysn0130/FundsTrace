"""Reconcile read-only clock events with the application's own model and tool history.

No launches, retries, performance choices or policy decisions. Neither process
identities nor raw tool replies are part of the reporting interface.
"""
from collections import defaultdict
import json
from math import isfinite

from .. import seal
from ..engine import require
from ..fresh import binary,digest
from . import native_calls as calls, outcomes, semantic

ROLES=(*seal.ROLES,"qwen35-9b")
WORKER=("pid","parent","born_ticks","role","port")
CLI=("pid","parent","born_ticks")
HTTP={"send","headers","progress","response"}
VALID=HTTP|{"verified","prepare","readback_end","arm","arm_end","decision","lease_request","lease","lease_wait",
            "start","ready","stop","closing","closed","cli_start","cli_end","tool_start","tool_end","serialize",
            "serialize_end","shutdown","measured"}


def selected(events,kind):
    return [e for e in events if e["event"]==kind]


def one(events,kind):
    candidate,=selected(events,kind)
    return candidate


def load(path):
    require(path.is_file() and path.resolve()==path,"invalid observer")
    raw=path.read_bytes()
    require(raw.endswith(b"\n") and 0<len(raw)<64*1024*1024,"partial or excessive timeline")
    return [json.loads(s,object_pairs_hook=semantic.distinct,parse_constant=semantic.no_float)
            for s in raw.splitlines()]


def match(a,b,fields):
    require(binary([a[k] for k in fields])==binary([b[k] for k in fields]),"worker, ordering or receipt drift")


def roster(events,order,population):
    """Check case and role nesting. Track worker lifetimes across leases without assuming cold d1."""
    initial=one(events,"verified")
    require(events[0]==initial and events[-1]==one(events,"measured") and
            initial["split"] is True and initial["threads"]==initial["batch"]==4 and
            one(events,"closing")["t"]<=one(events,"closed")["t"],"incomplete startup or close")
    keys=[v["case"] for v in selected(events,"prepare")]
    arms=[(v["case"],v["arm"]) for v in selected(events,"arm")]
    expected=[(k,arm) for k in order for arm in population[k]["arms"]]
    require(keys==order and arms==expected,"unregistered or skipped measurement")
    previous=0
    scope=arm=None
    live={}
    ever=set()
    process=None
    requests={}
    groups=defaultdict(list)
    for e in events:
        kind=e["event"]
        at=e["t"]
        require(kind in VALID and type(at) in (int,float) and isfinite(at) and at>=previous,"clock moved")
        previous=at
        if kind=="prepare":
            require(scope is None and arm is None and e["case"] in population,"overlapping cases")
            scope=e["case"]
        if kind=="arm":
            require(scope is not None and arm is None and e["arm"] in population[scope]["arms"],"overlapping arms")
            arm=e["arm"]
        require((scope,arm)==(e["case"],e["arm"]),"wrong active scope")
        if arm is not None:
            groups[scope,arm].append(e)
        if kind=="ready":
            identity=(e["pid"],e["born_ticks"])
            if process is None:
                process=e["parent"]
            require(e["role"] in ROLES and e["parent"]==process and
                    all(type(e[k]) is int and e[k]>0 for k in ("pid","born_ticks","parent","port"))
                    and e["pid"] not in live and identity not in ever and e["build"]=="b12548-f8caa5ea3"
                    and e["settings"]["--gpu-layers"]=="0" and e["settings"]["--parallel"]=="1"
                    and e["settings"]["--threads"]=="4","unverified workers")
            live[e["pid"]]=e
            ever.add(identity)
        if kind=="stop":
            owner=live.pop(e["pid"],None)
            require(owner and owner["role"]==e["role"] and type(e["exit"]) is int,"teardown mismatch")
        if kind in HTTP:
            require(arm is not None and type(e["seq"]) is int,"unscoped HTTP")
            if kind=="send":
                require(e["seq"]==len(requests)+1 and e["pid"] in live,"unbound send")
                match(e,live[e["pid"]],WORKER)
                requests[e["seq"]]=[e]
            else:
                chain=requests[e["seq"]]
                match(chain[0],e,("case","arm"))
                require(chain[-1]["event"]!="response","activity after response")
                chain.append(e)
        if kind=="arm_end":
            require(arm is not None,"no live arm")
            arm=None
        if kind=="readback_end":
            require(arm is None and scope is not None,"incomplete arm")
            scope=None
    require(not live and scope is None and arm is None and set(groups)==set(expected),"missing process closure")
    return groups,requests


def inspect_http(chain,node,post,reference):
    """Meet the native budget on the original monotonic clock. Inspect partial and refused responses too."""
    begin=chain[0]
    match(node,begin,WORKER)
    route=begin["path"]
    require((post["path"],post["sha256"],post["bytes"])==(route,begin["sha256"],begin["size"])
            and abs(begin["t"]-reference-post["sent_s"])<1,"different request or send time")
    require(route in (calls.FIRST,calls.TOKEN,calls.CHAT) and
            (node["role"] in seal.ROLES if route==calls.FIRST else node["role"]==ROLES[-1]),
            "wrong endpoint or role")
    cap=180 if route==calls.FIRST else 1800
    require(0<begin["stage_left_s"]<=min(cap,begin["overall_left_s"])<=1800 and
            abs(begin["overall_left_s"]+begin["t"]-reference-1800)<1,"unbounded POST")
    if "host" in node:
        match(node["host"],begin["cli"],CLI)
    else:
        require("cli" not in begin and (route==calls.FIRST or
                route==calls.TOKEN and node["pre_host"] is True),"unexpected CLI")
    headers=selected(chain,"headers")
    replies=selected(chain,"response")
    require(len(headers)<=1 and len(replies)<=1,"duplicate response")
    body=replies[0] if replies else {}
    require(not replies or chain[-1]["event"]=="response","nonterminal response")
    if headers and replies:
        require(0<=headers[0]["after_s"]<=body["after_s"],"response time precedes headers")
    accepted=bool(headers and headers[0]["status"]==200)
    complete=bool(accepted and body and not body.get("error") and seal.hash_ok(body.get("sha256")))
    if complete:
        require(type(body["size"]) is int and body["size"]>0,"empty success")
        complete=not body.get("parse_error")
    if complete and route==calls.CHAT:
        complete=bool(body.get("done") is True and not body.get("unparsed_frame")
                      and body["chunk_bytes"]==body["size"] and body["chunk_digest"]==body["sha256"])
    duration=body.get("after_s")
    within=bool(type(duration) in (float,int) and 0<=duration<begin["stage_left_s"] and body.get("overall_left_s",0)>0)
    require(not body or type(duration) in (int,float) and isfinite(duration) and duration>=0 and
            abs(begin["overall_left_s"]-duration-body["overall_left_s"])<1,"unbound receipt clock")
    return dict(answered=bool(complete and within),http=accepted,complete=complete,within=within,
                elapsed=duration,stamp=body.get("sha256"),headers=len(headers),response=len(replies),
                tokens=body.get("usage",{}).get("input_tokens"))


def handoff(measurement,events,chats,contexts,http):
    review=measurement.get("review",{})
    starts,ends=(selected(events,k) for k in ("cli_start","cli_end"))
    require(len(starts)==len(ends)<=2 and (review or not starts or measurement.get("failure")),"CLI count")
    if review:
        require([s["payload"] for s in starts]==[s["payload"] for s in review["host"]],"different host material")
    owners={}
    for i,(post,window) in enumerate(zip(chats,contexts,strict=True)):
        require(post["stream"] is True and post["messages"]==window["messages"] and
                post["has_tools"] is bool(window["tools"]) and window["bytes"]==post["size"],
                "changed context")
        slot=min(1,i)
        require(starts[slot]["t"]<=post["t"]<=ends[slot]["t"],"generation outside official CLI")
        identity=tuple(post["cli"][k] for k in CLI)
        require(owners.setdefault(slot,identity)==identity,"host changed in flight")
        if not i:
            require(post["messages"]==1 and not post["has_tools"] and post["schema"] and
                    post["stage_left_s"]<=360,"nonblind first chat")
        elif i==1:
            require(ends[0]["t"]<=starts[1]["t"] and owners[0]!=owners[1] and post["messages"]==1 and
                    http[chats[0]["seq"]]["answered"] and review["host"][0]["exit"]==0,
                    "reused CLI or premature disclosure")
    if review:
        require(review["blind_delivered"] is bool(chats) and review["disclosed_after_blind"] is (len(chats)>1),
                "unmatched handoff")
        if review["terminal_match"]:
            terminal=review["terminal"]
            turns=chats[1:] if len(chats)>1 else chats
            require(turns and [p["sha256"] for p in turns]==terminal["model_request_sha256"] and
                    all(http[p["seq"]]["answered"] for p in turns) and
                    http[turns[-1]["seq"]]["stamp"]==terminal["final_model_response_sha256"],
                    "unobserved terminal model reply")


def observe(kind,packet,entry,events,requests,*,library):
    arm=entry["native"]["arm"]
    result=entry["native"]
    check=entry["evidence"]
    calls.validate_delivery(packet,entry,kind,arm,library=library)
    require(events[0]["event"]=="arm" and events[0]["request_sha256"]==packet["request_sha256"]
            and events[-1]["event"]=="arm_end" and
            one(events,"lease_request")["roles"]==list(seal.ROLES[:1 if arm=="single" else 2]) and
            sum(1 for e in selected(events,"lease_wait") if e["acquired"])==1,"wrong lease")
    origin=one(events,"decision")
    reference=origin["offset"]
    require(one(events,"lease")["t"]<=reference<=origin["t"]<=events[-1]["t"] and
            abs(origin["overall_left_s"]+origin["t"]-reference+check["wire_began_s"]-1800)<.25,
            "inverted or unbound decision")
    http={}
    sends=selected(events,"send")
    histories=[]
    for send,logged,post in zip(sends,check["sends"],result["posts"],strict=True):
        node=check["workers"][logged["worker"]]
        require(abs(send["overall_left_s"]-logged["remaining_s"])<.25 and
                abs(send["stage_left_s"]-logged["stage_s"])<.25,"different live deadline")
        receipt=inspect_http(requests[send["seq"]],node,post,reference)
        http[send["seq"]]=receipt
        if send["path"]==calls.FIRST and "first" in result:
            response=result["first"][node["role"]]
            require(receipt["answered"] and receipt["stamp"]==response["response_sha256"] and
                    receipt["tokens"]==response["input_tokens"],"first response not witnessed")
        histories.append(dict(role=node["role"],route=send["path"],request=post["sha256"],
                              size=post["bytes"],time_s=str(post["sent_s"]),milliseconds=(
                                  round(receipt["elapsed"]*1000) if receipt["elapsed"] is not None else None),
                              answered=receipt["answered"]))
    chats=[s for s in sends if s["path"]==calls.CHAT]
    handoff(result,events,chats,check["context"],http)
    evidence=calls.read_tools(kind,entry,events,http)
    review=result.get("review",{})
    full=all(receipt["answered"] for receipt in http.values()) and not result.get("failure")
    if outcomes.final_vote(kind,result) is not None:
        require(full and review["terminal_match"],"credit with incomplete transport")
    sizes=[m["size"] for m in chats]
    clock=dict(lease_ms=round(1000*result["lease_setup_s"]),decision_ms=round(1000*result["elapsed_s"]),
               wall_ms=round(1000*(events[-1]["t"]-events[0]["t"])))
    for label,begin,end in (("host","cli_start","cli_end"),("tool","tool_start","tool_end")):
        for pos,(started,finished) in enumerate(zip(selected(events,begin),selected(events,end),strict=True)):
            require(started["t"]<=finished["t"],"negative duration")
            field=(("blind" if pos==0 else "investigation")+"_host_ms" if label=="host" else "tool_ms")
            clock[field]=clock.get(field,0)+round((finished["t"]-started["t"])*1000)
    return dict(calls=len(http),completed=sum(int(x["answered"]) for x in http.values()),
                headers=sum(int(x["http"]) for x in http.values()),chats=len(chats),
                tokenizer=sum(m["path"]==calls.TOKEN for m in sends),
                pre_host=sum(m["path"]==calls.TOKEN and "cli" not in m for m in sends),
                first=len(result.get("first",{})),first_posts=sum(m["path"]==calls.FIRST for m in sends),
                blind=int(bool(review.get("blind_delivered"))),handoff=int(bool(review.get("disclosed_after_blind"))),
                maximum=max(sizes,default=0),last=sizes[-1] if sizes else 0,
                closed=int(bool(review.get("terminal_match"))),transport=digest(binary(histories)),
                timings=histories,tools=evidence,milliseconds=clock)


def read(root,cohort,rows):
    events=load(root/"result/timeline")
    groups,requests=roster(events,cohort["order"],rows)
    output={}
    for key,record in rows.items():
        item=record["item"]
        output[key]={name:observe(item["sources"]["kind"],item["packet"],arm,
                                  groups[key,name],requests,library="edition" in item)
                     for name,arm in record["arms"].items()}
    return output
