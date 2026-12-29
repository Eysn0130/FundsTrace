"""Public evidence projections and fault checks. No new inference or held-out input."""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

from .. import fresh, transport
from ..engine import require
from ..fresh import binary, digest
from . import (data, guard, native_assess as assessment, native_author, native_box, native_calls as calls,
               native_facts as facts, native_lock as lock, native_practice as practice, native_wire as wire,
               outcomes, pinned_reverse, raw_assess, raw_summary, readiness, subject_tap)

OUTPUT = data.HERE/"native_checks.json"


def rejected(counts,tag,invoke):
    try:
        invoke()
    except ValueError:
        counts[tag] += 1
        return
    raise AssertionError("missed "+tag)


def changed(value,field,replacement):
    return dict(value,**{field:replacement})


def post_check(post,worker,counts,rejections):
    """Use original relative times. The projected remainder is not a fresh clock observation."""
    begin = dict(post,t=post["sent_s"],event="send",size=post["bytes"])
    ends = dict(post["response"],event="response",
                overall_left_s=post["overall_left_s"]-post["response"]["after_s"])
    headers = dict(post["headers"],event="headers")
    props = {key:worker[key] for key in wire.WORKER}
    mode = subject_tap.phase(post["path"],"cli" in post)
    if "cli" in post:
        props["host"] = post["cli"]
    elif mode=="pre_host":
        props["pre_host"] = True
    call = [begin,headers,ends]
    result = wire.inspect_http(call,props,post,0)
    counts["posts"] += 1
    counts[mode] += 1
    counts["complete_http"] += int(result["answered"])
    for key,value in (("sha256","0"*64),("path","unknown"),("role","unbound"),
                      ("size",post["bytes"]+1),("pid",worker["pid"]+1),("t",post["sent_s"]+2),
                      ("stage_left_s",0),("overall_left_s",1801)):
        rejected(rejections,"request",lambda:wire.inspect_http(
            [changed(begin,key,value),headers,ends],props,post,0))
    rejected(rejections,"duplicate_reply",lambda:wire.inspect_http(call+[ends],props,post,0))
    rejected(rejections,"late_header",lambda:wire.inspect_http(
        [begin,changed(headers,"after_s",ends["after_s"]+1),ends],props,post,0))
    rejected(rejections,"moved_deadline",lambda:wire.inspect_http(
        [begin,headers,changed(ends,"overall_left_s",ends["overall_left_s"]+2)],props,post,0))
    late = dict(ends,after_s=begin["stage_left_s"]+1,
                overall_left_s=begin["overall_left_s"]-begin["stage_left_s"]-1)
    for tag,claim in (("late",late),("lost_reply",None),("failed",dict(ends,error="error"))):
        response = wire.inspect_http([begin,headers]+([claim] if claim else []),props,post,0)
        require(not response["answered"],"invalid success")
        rejections[tag] += 1
    if mode=="official_chat":
        rejected(rejections,"wrong_host",lambda:wire.inspect_http(call,dict(props,host=dict(
            post["cli"],pid=post["cli"]["pid"]+1)),post,0))
        for name,value in (("done",False),("chunk_digest","1"*64),("unparsed_frame",True)):
            require(not wire.inspect_http([begin,headers,changed(ends,name,value)],props,post,0)["answered"],
                    "prefix counted as terminal bytes")
            rejections["invalid_stream"] += 1
    return result


def review_check(arm,posts,replies,counts,rejections):
    review = arm["review"]
    chats = [dict(p,t=p["sent_s"]) for p in posts if p["path"]==calls.CHAT]
    events = []
    for host in review["host"]:
        events.extend((dict(event="cli_start",t=host["start_s"],payload=host["payload"]),
                       dict(event="cli_end",t=host["end_s"])))
    context = [dict(bytes=p["bytes"],tools=p["has_tools"],messages=p["messages"]) for p in chats]
    # Host events use a process clock. Public POST offsets are rounded to milliseconds
    # relative to the arm. Every delivered tool supplies a clock link. Check containment
    # at both conservative extremes, never manufacture an exact absolute timestamp.
    offsets = [e["end_s"]+e["result_to_send_s"]-e["delivery_sent_s"] for e in review["tools"]]
    require(len(offsets)==len(chats)-2 and min(offsets)>0 and max(offsets)-min(offsets)<.002,
            "unaligned public clocks")
    for offset in (min(offsets)-.001,max(offsets)+.001):
        aligned = [dict(p,t=p["sent_s"]+offset,size=p["bytes"]) for p in chats]
        wire.handoff(arm,events,aligned,context,replies)
    counts["sessions"] += 1
    counts["terminal"] += int(review["terminal_match"])
    for name,value in (("has_tools",True),("messages",2),("schema",False),("stage_left_s",361)):
        mutated = deepcopy(aligned)
        mutated[0][name] = value
        rejected(rejections,"not_blind",lambda:wire.handoff(arm,events,mutated,context,replies))
    delivery = []
    for receipt,request in zip(review["tools"],chats[2:],strict=True):
        require(receipt["delivery_sent_s"]==request["sent_s"],"moved delivery")
        hand = dict(receipt,chars=receipt["result_chars"])
        delivery.append(calls.delivery_link(hand,receipt,request))
        for field,replacement in (("call_id_sha256","1"*64),("result_sha256","0"*64),
                                  ("turn",1),("chars",0),("name","other")):
            rejected(rejections,"wrong_delivery",lambda:calls.delivery_link(changed(
                hand,field,replacement),receipt,request))
    counts["delivered"] += len(delivery)
    return digest(binary(delivery))


def reproject(raw):
    require(binary(pinned_reverse.compare(*raw))==pinned_reverse.OUTPUT.read_bytes(),"different public controls")
    counts,rejections = Counter(),Counter()
    chains = []
    for body in raw:
        report = json.loads(body)
        for key,entry in report["cases"].items():
            for name in facts.ARMS:
                arm = entry[name]
                posts = arm["posts"]
                receipts = {}
                for post in posts:
                    worker, = [w for w in report["workers"] if all(w[p]==post[p] for p in wire.WORKER)]
                    receipt = post_check(post,worker,counts,rejections)
                    require(post["seq"] not in receipts,"duplicate send")
                    receipts[post["seq"]] = receipt
                    if post["path"]==calls.FIRST:
                        answer = arm["native"][post["role"]]
                        require(receipt["answered"] and receipt["stamp"]==answer["sha256"] and
                                receipt["tokens"]==answer["input_tokens"],"wrong first material")
                if name=="two":
                    chains.append(review_check(arm,posts,receipts,counts,rejections))
    require(counts==dict(posts=158,complete_http=157,sessions=8,first=24,terminal=3,delivered=51,
                         official_chat=67,pre_host=67),"unexplained public population")
    return dict(projected=dict(counts),checks=dict(rejections),chains=digest(binary(chains)),
                receipts=[digest(b) for b in raw])


def archived():
    controls = lock.original()
    known = readiness.samples(controls["questions"])
    attempts = json.loads(transport.ARCHIVE.read_bytes())["cases"]
    metrics = {}
    require(set(known)==set(attempts)==set(lock.AB),"wrong development controls")
    for key,sample in known.items():
        label = facts.archived(sample)
        supported,need = assessment.resolve(sample,attempts[key],label,historical=True)
        row,review = assessment.model_assessment(key,attempts[key],need,supported,Counter())
        events = outcomes.counts([row])["events"]
        require(supported and events["timeout"]==events["incomplete_review"]==1
                and not any(review[k] for k in ("review_terminal_correct","review_added_correct",
                            "review_policy_release","review_added_with_proof","missed_by_both_recovered"))
                and not events["model_writes"],"false gain on timeout")
        metrics[key] = dict(timeout=events["timeout"],delivered=events["evidence_reads_forwarded"],
                            terminal=events["terminal_valid"],stage=row["stage"])
    return metrics


def columns(denied):
    """Classify only coordinates from the public tail control, never authorize a selection."""
    pub = guard.committed(data.HERE/"physical_tools.json")
    require(pub["inference"] is False and pub["adoptions"]==0 and len(pub["positions"])==3,
            "different scope")
    count = 0
    for case in pub["positions"]:
        require(case["rows"]==16 and case["tail"]==17 and case["withdrawn"],"shortened control")
        for field,value in case["evidence"].items():
            cell = value["reads"]["column_cell"]
            col = int(field)
            require(cell["shows_requested"] and not cell["truncated"],"unmatched physical cell")
            meta = dict(cells=[[1,col],[case["tail"],col]],finding_match=True,truncated=cell["truncated"])
            require(calls.observed_column(meta)==col,"wrong target")
            for bad in (dict(truncated=True),dict(finding_match=False),dict(cells=[[1,col]]),
                        dict(cells=[[1,col],[17,11-col]]),dict(cells=[[1,col],[True,col]])):
                require(calls.observed_column(dict(meta,**bad)) is None,"credited uncertain column")
                denied["bad_column"] += 1
            count += 1
    return count


def lifecycle(label):
    root = native_box.scratch(label)
    exercise = practice.public()
    observations,stages = facts.collect(root,exercise)
    measured = wire.read(root,exercise,observations)
    require(measured==dict.fromkeys(exercise["order"],{}) and
            all(not value["model"] for value in observations.values()),"rehearsal counted as inference")
    controls,labels = raw_assess.public()
    report = guard.committed(raw_summary.OUTPUT)
    raw_summary.verify(report)
    verified = assessment.validate(controls,labels,json.loads(raw_assess.OPEN.read_bytes())["observations"])
    require(verified["complete"] and binary(verified["counts"])==binary(report["counts"]),
            "changed raw exercise")
    original = guard.committed(practice.OUTPUT)
    require(original["adoptions"]==0 and set(observations)==set(original["domains"])
            and set(stages)==set(lock.STAGES),"missing retirement control")
    for kind,result in observations.items():
        question = result["item"]
        require(question["admission"]==original["domains"][kind]["admission"]
                and question.get("packet",{}).get("request_sha256")==original["domains"][kind].get("request_sha256"),
                "different question")
    return dict(rehearsal=digest(binary(original)), application=digest(binary(report)),stages=len(stages),
                evidence_only=True,model_posts=0)


def adverse():
    counts = Counter()
    inputs,_ = native_author.generate(practice.SEED)
    lock.validate_inputs(inputs)
    for case in inputs:
        missing = deepcopy(inputs)
        del missing[case]
        rejected(counts,"missing_position",lambda:lock.validate_inputs(missing))
        for name,value in (("documents",[]),("kind","outside"),("manifest",["unknown"]),("extra",0)):
            altered = deepcopy(inputs)
            altered[case][name] = value
            rejected(counts,"wrong_source",lambda:lock.validate_inputs(altered))
    for route,active in (("/unknown",True),(calls.CHAT,False),(calls.FIRST,True)):
        rejected(counts,"role",lambda:subject_tap.phase(route,active))
    for route,active,role in ((calls.CHAT,True,"official_chat"),(calls.FIRST,False,"first"),
                              (calls.TOKEN,True,"official_tokenizer"),(calls.TOKEN,False,"pre_host")):
        require(subject_tap.phase(route,active)==role,"observer confuses roles")
    # Logical gate tests only. No generated answers, request bodies or model substitutes.
    for mask in range(7):
        condition = dict(program_gate=dict(passed=bool(mask&1)),review_gate=dict(passed=bool(mask&2)),
                         proof=dict(assessed=bool(mask&4)))
        require(not assessment.proof_passed(condition),"incomplete proof")
        counts["missing_proof"] += 1
    return dict(columns=columns(counts),denials=dict(counts))


def checks(label,archive):
    return dict(schema=lock.PROTOCOL+"/open",transport=reproject(archive),baseline=archived(),
                public=lifecycle(label),faults=adverse(),new_inference=False,synthetic_only=True,
                activation=False,production=False,model_write_credit=0)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--practice",required=True)
    cli.add_argument("archives",type=Path,nargs=4)
    cli.add_argument("--record",action="store_true")
    args = cli.parse_args()
    result = checks(args.practice,tuple(f.read_bytes() for f in args.archives))
    if args.record:
        guard.record(OUTPUT,result)
    if OUTPUT.exists():
        require(OUTPUT.read_bytes()==binary(result),"different public observations")
    print("verified",digest(binary(result)))
