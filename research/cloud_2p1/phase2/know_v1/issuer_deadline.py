"""Where two saved native payment reviews stopped. Aggregate evidence only."""
from argparse import ArgumentParser
from collections import Counter
import sys

from .. import fresh, seal
from ..engine import require
from ..fresh import binary,digest
from . import data,guard,native_archive as archive,native_limits,native_transport as audit
from . import native_wire as wire

OUTPUT = data.HERE/"issuer_deadline.json"


def subject(arm,metrics,events,requests):
    result = arm["native"]
    review = result["review"]
    facts = arm["evidence"]
    require(result["first_gate"]["reason"]=="confidence_below_gate"
            and result["review_eligible"] is True and review["stage"]=="native_http_timeout"
            and review["blind_delivered"] and review["disclosed_after_blind"]
            and len(review["host"])==2 and review["host"][0]["exit"]==0
            and review["host"][1].get("timeout") is True and "exit" not in review["host"][1]
            and not review["terminal_match"], "different failure")
    roles = {}
    first = []
    selected = []
    total = Counter(pairs=1,investigation_timeout_flags=1,investigation_exit_absent=1)
    anchor = wire.one(events,"decision")["offset"]
    for event,post,logged in zip(wire.selected(events,"send"),result["posts"],facts["sends"],strict=True):
        process = facts["workers"][logged["worker"]]
        checked = wire.inspect_http(requests[event["seq"]],process,post,anchor)
        role = process["role"]
        worker = (process["pid"],process["born_ticks"])
        roles.setdefault(role,set()).add(worker)
        if event["path"]==wire.calls.FIRST:
            first.append(event)
            require(checked["answered"],"unfinished first")
        elif event["path"]==wire.calls.CHAT:
            selected.append((event,checked))
        else:
            require(event["path"]==wire.calls.TOKEN and checked["answered"],"incomplete tokenizer")
    require({v["role"] for v in first}==set(seal.ROLES) and len(first)==2
            and len({v["sha256"] for v in first})==1 and set(roles)==set(wire.ROLES)
            and not roles[seal.ROLES[0]].intersection(roles[seal.ROLES[1]]), "unbound pair")
    total["process_identities"] = len(set.union(*roles.values()))
    require(len(selected)==4 and len(arm["tool_receipts"])==2 and len(facts["delivery"])==2
            and metrics["tools"]["counts"]["knowledge_offered"]==1, "different progress")
    for i,(send,checked) in enumerate(selected):
        label = ("blind","investigation_start","after_first_tool","after_second_tool")[i]
        require(send["has_tools"] is (i in (1,2)) and checked["http"] and
                checked["answered"] is (i<3) and checked["elapsed"] is not None,
                "different stream or tool scope")
        total[label+"_send_ms"] = round((send["t"]-anchor)*1000)
        total[label+"_remaining_ms"] = round(send["overall_left_s"]*1000)
        total[label+"_duration_ms"] = round(checked["elapsed"]*1000)
        total[label+"_answered"] = int(checked["answered"])
        total[label+"_messages"] = send["messages"]
        total[label+"_bytes"] = send["size"]
    require(selected[2][0]["overall_left_s"]>=420>selected[3][0]["overall_left_s"]>0,
            "different reserve boundary")
    for i,(execution,delivery) in enumerate(zip(arm["tool_receipts"],facts["delivery"],strict=True)):
        name = execution["name"]
        require(delivery["turn"]==i+3 and delivery["name"]==name and execution["result_matched"]
                and execution["finding_match"],"different result")
        wire.calls.delivery_link(delivery,execution,selected[i+2][0])
        category = {"case_db_schema":"schema","case_db_query":"query"}.get(name,"other")
        if category=="other":
            require(name=="case_db_summary","unverified secondary tool")
        total["tool_"+str(i+1)+"_"+category] += 1
        total["tool_results_forwarded"] += 1
        total["tool_followed_by_reply"] += int(selected[i+2][1]["answered"])
        total["with_original"] += int(bool(execution["original_cells"] or execution["numbers"].get("original_rows")))
        total["with_citation"] += int(execution["cited"]>0)
        total["with_knowledge"] += int(delivery["knowledge_text"])
        total["repeat_arguments"] += int(bool(delivery["same_request"]))
        total["repeat_outputs"] += int(bool(delivery["same_result"]))
    total["decision_ms"] = metrics["milliseconds"]["decision_ms"]
    total["lease_ms"] = metrics["milliseconds"]["lease_ms"]
    total["tool_ms"] = metrics["milliseconds"]["tool_ms"]
    total["timed_out"] = int(total["decision_ms"]>=1800000)
    total["complete_terminal"] = int(review["terminal_match"])
    return total


def rebuild():
    marker,units,rows = archive.checked()
    saved = guard.committed(audit.OUTPUT)
    strict = guard.committed(native_limits.OUTPUT)
    validation,cut = audit.validate(rows,units)
    require(saved["bindings"]==digest(binary(marker)) and saved["validation"]==digest(binary(validation))
            and strict["transport"]==digest(binary(saved)) and strict["written"]["decision"]==1800
            and marker["partial_validation"]==digest(binary(cut)),"unbound observation")
    all_stages = Counter()
    for i,(root,cohort) in enumerate(units):
        events = wire.load(root/"result/timeline")
        order = cohort["order"] if i else cohort["order"][:3]
        if i:
            groups,requests = wire.roster(events,order,rows)
        else:
            groups,requests,_ = archive.prefix.interrupted(events,order)
        for key in order:
            if rows[key]["item"]["sources"]["kind"]=="issuer":
                all_stages.update(subject(rows[key]["arms"]["two"],validation[key]["two"],
                                          groups[key,"two"],requests))
    require(all_stages["pairs"]==all_stages["timed_out"]==saved["claims"]["issuer"]["two_timeout"]==2
            and all_stages["complete_terminal"]==0, "missing timeout")
    return dict(schema="ft25-issuer-deadlines/1",timing_basis="sum_across_two_saved_investigations",
                measured=all_stages, limits=digest(binary(strict)), business_verified=None,
                model_write_credit=0,synthetic_only=True,activation=False,production=False)


if __name__=="__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("--record",action="store_true")
    args = parser.parse_args()
    head = guard.public_head()
    result = rebuild()
    require(head==guard.public_head(),"changed publication")
    if args.record:
        guard.record(OUTPUT,result)
    else:
        require(binary(guard.committed(OUTPUT,head))==binary(result),"moved aggregate")
    print("RESULT",digest(binary(result)))
