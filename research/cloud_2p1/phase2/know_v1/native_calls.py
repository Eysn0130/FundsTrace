"""Cross-check model deliveries against scoped application tool receipts.

A blind hand-in, a post, a successful HTTP header and an established terminal
response are separate observations. No model authority or product action.
"""
from collections import Counter

from .. import review_audit, seal
from ..engine import require
from ..fresh import binary,digest
from . import subject_tap

KEYS=("name","call_id_sha256","result_sha256")
FIRST="/v1/systemone"
CHAT=subject_tap.CHAT
TOKEN=subject_tap.TOKEN
KNOWLEDGE=("knowledge_search","wiki_page")


def validate_delivery(doc,entry,kind,arm,*,library):
    """Preserve the v1 checks. Separately cover the earlier pre-host prompt count."""
    from . import delivery as old
    from app.services import model_runtime as models, official_review_wire as wire
    from app.services.decisions import knowledge_review
    result,proof=entry["native"],entry["evidence"]
    require(set(entry)=={"native","evidence","tool_receipts"} and not proof.get("audit_error"),"missing delivery")
    nodes=proof["workers"]
    if not any(w.get("pre_host") for w in nodes):
        old.confirm(doc,entry,kind,arm,library=library)
    seal.question(doc)
    seal.native(doc,result,arm)
    review_audit.budgets(result)
    require((wire.DECISION_SECONDS,wire.FIRST_SECONDS,wire.REVIEW_SECONDS)==(1800,180,360)
            and tuple(models.FIRST)==seal.ROLES and models.RECHECK=="qwen35-9b" and
            0<=proof["wire_began_s"]<1800,"different deadline or roles")
    roles=[]
    chats=[]
    reached=set()
    for sent,post in zip(proof["sends"],result["posts"],strict=True):
        idx=sent["worker"]
        require(type(idx) is int and 0<=idx<len(nodes),"invalid worker")
        reached.add(idx)
        worker=nodes[idx]
        route=post["path"]
        require(not worker.get("unverified") and worker["build"]=="b12548-f8caa5ea3" and
                all(type(worker[k]) is int and worker[k]>0 for k in ("port","pid","parent","born_ticks")) and
                (sent["path"],sent["body_sha256"],sent["send"])==(route,post["sha256"],post["sent_s"]),
                "different owner or POST")
        cap=180 if route==FIRST else 360 if not chats else 1800
        require(0<sent["stage_s"]<=min(cap,sent["remaining_s"])<=1800 and
                abs(sent["remaining_s"]+sent["send"]+proof["wire_began_s"]-1800)<.25,"deadline drift")
        mode=subject_tap.phase(route,"host" in worker)
        require(worker.get("pre_host",False) is (mode=="pre_host"),"unaudited pre-host request")
        if route==FIRST:
            roles.append(worker["role"])
        else:
            require(worker["role"]==models.RECHECK and arm=="two","unregistered review")
            if mode!="pre_host":
                proc=worker["host"]
                require(proc["parent"]==worker["parent"] and proc["born_ticks"]>0 and proc["pid"]>0 and
                        proc["pid"]!=worker["pid"],"wrong host")
        if route==CHAT:
            chats.append(post)
    require(reached==set(range(len(nodes))) and roles==list(seal.ROLES[:len(roles)]) and
            len(roles)<=(1 if arm=="single" else 2),"inconsistent first judges")
    judges=[w for w in nodes if w["role"] in seal.ROLES]
    require(len(set(w["port"] for w in judges))==len(set(w["pid"] for w in judges))==len(roles),
            "shared judge")
    require(proof["chats"]==len(chats)==len(proof["context"]),"post count")
    for pos,(post,window) in enumerate(zip(chats,proof["context"],strict=True)):
        require(window["bytes"]==post["bytes"] and (pos or window["messages"]==1 and not window["tools"]),
                "blind disclosure or unbound context")
    review=result.get("review")
    if review is None:
        require(not chats or result.get("failure"),"unreported review")
        return
    require(len(chats)==review["turns"],"missing review turns")
    takeover=proof["handoff"]
    require(takeover["delivered"] is review["disclosed_after_blind"],"unbound handoff")
    if takeover["delivered"]:
        require(takeover["knowledge_offered"] is library and
                (takeover["skill"] or {}).get("name")==old.SKILLS[kind] and
                takeover["initial"]==review["host"][1]["payload"],"missing CLI capability")
        skill=old.SKILLS[kind]
        if skill:
            from app.services.decisions import procedures
            block=procedures.block(skill).encode()
            require(takeover["skill"]==dict(name=skill,sha256=procedures.digest(skill),
                    block_sha256=digest(block),bytes=len(block)),"wrong registered skill")
    for declared,received in zip(review.get("deliveries",[]),proof["delivery"],strict=True):
        require(all(received[k]==v for k,v in declared.items()) and
                (not received["knowledge_text"] or library and received["name"] in knowledge_review.NAMES
                 and received["cited"]==0),"different tool return")


def tool(event,row):
    require(not row.get("unverified") and row["result_matched"] is True and
            event["name"]==row["name"] and event["call_id_sha256"]==row["call_id_sha256"] and
            event["result_sha256"]==row["result_sha256"] and
            event["result_chars"]==row["result_chars"]>0 and
            all(seal.hash_ok(row[k]) for k in ("call_id_sha256","result_sha256","locators")),
            "missing or different tool evidence")


def delivery_link(handoff,execution,request):
    """Compare archived and newly observed links through one rule."""
    require(all(handoff[k]==execution[k] for k in KEYS)
            and type(handoff["chars"]) is int and handoff["chars"]==execution["result_chars"]>0
            and type(handoff["turn"]) is int and handoff["turn"]>=3
            and request["path"]==CHAT and request["messages"]==3+2*(handoff["turn"]-3)
            and seal.hash_ok(request["sha256"]) and seal.hash_ok(handoff["arguments_sha256"]),
            "tool delivery mismatch")
    return dict(**{k:handoff[k] for k in (*KEYS,"arguments_sha256","turn")},post=request["sha256"])


def transfer(handoff,execution,earlier):
    """An executed tool earns delivery only at the same call, result and following POST."""
    require((handoff["refused"] is None or handoff["refused"] is execution["refused"]) and
            (not handoff["summary_matched"] or execution["finding_match"]),"unmatched finding")
    for key,match in (("same_request",("name","arguments_sha256")),("same_result",("result_sha256",))):
        require(handoff[key]==[j for j,v in enumerate(earlier,1) if all(v[k]==handoff[k] for k in match)],
                "wrong repeat evidence")
    if handoff["knowledge_text"]:
        require(handoff["name"] in KNOWLEDGE and execution["cited"]==0 and not execution["original_cells"]
                and not execution["records"] and not execution["cells"],"uncited hint became case evidence")


def observed_column(record):
    """Retain only untruncated, matched, single-column coordinates. Never infer target or polarity."""
    cells=record["cells"]
    if (not record["finding_match"] or record["truncated"] is not False or not cells
            or not all(len(x)==2 and all(type(n) is int and n>0 for n in x) for x in cells)):
        return None
    columns={pos[1] for pos in cells}
    if len(columns)==1 and any(row>1 for row,col in cells):
        return next(iter(columns))
    return None


def read_tools(kind,entry,events,http):
    from app.services import official_review_wire as wire
    result=entry["native"]
    review=result.get("review",{})
    starts=[e for e in events if e["event"]=="tool_start"]
    ends=[e for e in events if e["event"]=="tool_end"]
    records=entry["tool_receipts"]
    actual=entry["evidence"].get("delivery",[])
    sent=[e for e in events if e["event"]=="send" and e["path"]==CHAT]
    findings=[e for e in ends if "result_sha256" in e]
    require(len(findings)==len(records) and len(actual)<=len(records),"missing execution record")
    for a,b in zip(starts,ends,strict=True):
        require(a["name"]==b["name"] and a["t"]<=b["t"],"broken execution")
    for receipt,record in zip(findings,records,strict=True):
        tool(receipt,record)
    require(len(set(r["call_id_sha256"] for r in records))==len(records),"call replay")
    counts=Counter(attempted=len(ends),no_result=len(ends)-len(records),executed=len(records),forwarded=len(actual),
                   outstanding=len(records)-len(actual),knowledge=0,knowledge_offered=0,knowledge_received=0,
                   originals=0,cited=0,truncated=0,refused=0,duplicate_queries=0,duplicate_answers=0,answered=0,
                   direction_reads=0,unproven_column=0)
    witnessed=[]
    counts["knowledge_offered"]=int(entry["evidence"].get("handoff",{}).get("knowledge_offered",False))
    chain=[]
    for i,record in enumerate(records):
        counts["truncated"]+=int(bool(record["truncated"]))
        counts["refused"]+=int(record["refused"])
        counts["knowledge"]+=int(record["name"] in KNOWLEDGE)
        if i>=len(actual):
            continue
        occurrence=actual[i]
        transfer(occurrence,record,actual[:i])
        number=occurrence["turn"]
        require(type(number) is int and 3<=number<=len(sent) and
                (i==0 or number>actual[i-1]["turn"]) and occurrence["name"] in review["offered"]
                and seal.hash_ok(occurrence["arguments_sha256"]),"different tool turn or grant")
        request=sent[number-1]
        require(findings[i]["t"]<=request["t"] and request["messages"]==3+2*i,
                "delivery before evidence")
        answered=http[request["seq"]]["answered"]
        counts["answered"]+=int(answered)
        counts["duplicate_queries"]+=int(bool(occurrence["same_request"]))
        counts["duplicate_answers"]+=int(bool(occurrence["same_result"]))
        if not record["refused"] and answered:
            counts["cited"]+=int(record["cited"]>0)
            counts["originals"]+=int(bool(record["original_cells"] or record["numbers"].get("original_rows")))
            counts["knowledge_received"]+=int(occurrence["knowledge_text"])
            if kind=="direction" and record["name"] in ("column_cell","direction_balance","column_profile"):
                counts["direction_reads"]+=1
                column=observed_column(record)
                if column is None:
                    counts["unproven_column"]+=1
                else:
                    witnessed.append(column)
        chain.append(delivery_link(occurrence,record,request))
    terminal=review.get("terminal") or {}
    if review.get("terminal_match"):
        closed=int(terminal["gateway_close"])
        require(len(actual)+closed==len(records)==len(ends),"lost completed review result")
        if closed:
            require(records[-1]["name"]==wire.SUBMIT and records[-1]["accepted"] is True,
                    "gateway close without submit")
    return dict(counts=dict(counts),chain=digest(binary(chain)) if chain else None,columns=witnessed)
