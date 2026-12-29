"""Observer for new isolated native sessions only. No runtime, endpoint or prompt substitutions."""
import json
import os
from pathlib import Path
from time import monotonic

from app.services import model_runtime as models, official_review_wire as wire
from app.services.decisions import knowledge_review, procedures

from .. import fresh, linux_pins, linux_runtime, measure, review_audit, seal
from ..engine import require
from . import local_library

SKILLS = {"direction":"import-column", "issuer":"pair-correspondence", "window":None}


def proc(pid, exe):
    path = Path("/proc")/str(pid)
    fields = (path/"stat").read_text().rsplit(") ",1)[1].split()
    parent = int(fields[1])
    require(parent == os.getpid() and (path/"exe").resolve(strict=True) == exe, "not an owned worker")
    return dict(pid=pid, parent=parent, born_ticks=int(fields[19]))


def process(runtime, provider, port, route):
    (role,worker), = [(k,w) for k,w in runtime._processes.items() if w.port == port and w.alive()]
    pid = worker.popen.pid
    require(role in (models.FIRST if route == "/v1/systemone" else (models.RECHECK,)) and
            worker.build == "b12548-f8caa5ea3" and linux_runtime.owns_loopback(port,pid), "role/build/owner")
    args = worker.popen.args
    require(args[args.index("--gpu-layers")+1] == "0" and args[args.index("--device")+1] == "none"
            and args[args.index("--alias")+1] == role, "not the approved CPU worker")
    result = dict(**proc(pid,linux_pins.SERVER),role=role,port=port,build=worker.build)
    if role == models.RECHECK:
        node = provider.host.running
        require(node and node.poll() is None and "--permission" in node.args and
                node.args[node.args.index("--profile")+1] == "fundstrace-review", "official CLI missing")
        result.update(host=proc(node.pid,linux_pins.NODE))
    return result


class Evidence(linux_runtime.WireLog):
    """Collect identities live. Parse content only after delivery. Never copy sensitive headers."""

    def __init__(self, runtime, provider):
        self.runtime, self.provider = runtime, provider
        self.workers, self.sent = [], []
        require(provider.decision and provider.decision_deadline >= provider.deadline, "no native deadline")
        super().__init__()
        self.offset = round(self.started+wire.DECISION_SECONDS-provider.decision_deadline, 5)

    def observe(self, event, args):
        before = len(self.posts)
        super().observe(event,args)
        if len(self.posts) == before:
            return
        route,port,body,t = self.posts[-1]
        now = monotonic()
        left = self.provider.decision_deadline-now
        stage = self.provider.deadline-now
        try:
            identity = process(self.runtime,self.provider,port,route)
        except (OSError, IndexError, KeyError, AttributeError, TypeError, ValueError) as error:
            # Preserve the evidence gap. Never change a model call or retry it on observer failure.
            identity = dict(unverified=type(error).__name__)
        if identity not in self.workers:
            self.workers.append(identity)
        self.sent.append(dict(worker=self.workers.index(identity), send=t, path=route,
                              remaining_s=round(left,3), stage_s=round(stage,3), body_sha256=fresh.digest(body)))


def handoff(turns, result, kind):
    review = result.get("review",{})
    if len(turns) < 2:
        return dict(delivered=False, skill=None, knowledge_offered=False)
    offered = set(review.get("offered",()))
    initial = turns[1]["messages"][0]["content"]
    text = initial if type(initial) is str else initial[0]["text"]
    skill = SKILLS[kind]
    block = procedures.block(skill) if skill else ""
    delivered = {"name":skill, "sha256":procedures.digest(skill),
                 "block_sha256":fresh.digest(block.encode()), "bytes":len(block.encode())} if skill else None
    require((not block or text.count(block) == 1) and text.count(procedures.BEGIN) == int(bool(skill)) and
            text.count(procedures.END) == int(bool(skill)), "wrong Skill")
    return dict(delivered=True, skill=delivered, knowledge_offered=knowledge_review.NAMES <= offered,
                initial=fresh.digest(text.encode()))


def exposure(turns, result, kind, receipt):
    """Bind the exact current MCP reply to its call, including repeat, truncation and refusal."""
    review = result.get("review",{})
    records = review.get("deliveries",[])
    calls = receipt.get("tool_calls",()) if receipt else ()
    events = []
    note = local_library.TEXTS[kind][1]
    for n,delivery in enumerate(records):
        turn = turns[delivery["turn"]-1]
        reply = turn["messages"][-1]
        text = reply["content"]
        require(reply["role"] == "tool" and fresh.digest(text.encode()) == delivery["result_sha256"],
                "wrong tool output")
        summary = calls[n]["summary"] if n<len(calls) else {}
        if summary.get("finding_sha256"):
            require(summary["finding_sha256"] == delivery["result_sha256"], "altered tool evidence")
        numbers = summary.get("numbers",{})
        events.append(dict(**delivery, chars=len(text), bytes=len(text.encode()),
                           summary_matched=summary.get("finding_sha256") == delivery["result_sha256"],
                           cited=summary.get("cited_total",len(summary.get("cited",()))),
                           original_cells=summary.get("original_cells",0), original_rows=numbers.get("original_rows",0),
                           refused=bool(summary.get("refused") or numbers.get("refused")
                                        or summary.get("accepted") is False) if summary else None,
                           truncated=summary.get("truncated"),
                           knowledge_text=delivery["name"] in knowledge_review.NAMES and
                           note in text and knowledge_review._HINT in text,
                           same_request=[j+1 for j,prior in enumerate(events)
                                         if prior["name"] == delivery["name"] and
                                         prior["arguments_sha256"] == delivery["arguments_sha256"]],
                           same_result=[j+1 for j,prior in enumerate(events)
                                        if prior["result_sha256"] == delivery["result_sha256"]]))
    return events


def details(log, result, kind, provider):
    turns = [json.loads(raw) for path,_,raw,_ in log.posts if path=="/v1/chat/completions"]
    review = result.get("review")
    audit = dict(workers=log.workers, sends=log.sent, wire_began_s=log.offset, chats=len(turns),
                 context=[dict(bytes=len(raw),messages=len(turn["messages"]),tools=len(turn.get("tools",())))
                          for raw,turn in zip([b for path,_,b,_ in log.posts if path=="/v1/chat/completions"],
                                             turns,strict=True)])
    if review:
        audit.update(handoff=handoff(turns,result,kind),
                     delivery=exposure(turns,result,kind,provider.official_review_receipt))
    return audit


def observe(runtime, q, arm, kind):
    """The original two arm functions, gateway and clocks. Add read-only business delivery receipts."""
    require(isinstance(runtime,models.ModelRuntime) and isinstance(q,measure.Question)
            and arm in ("single","two") and q.active(), "unauthorized measurement")
    roles = models.FIRST[:1] if arm=="single" else models.FIRST
    measurement = dict(request_sha256=fresh.digest(q.body), request_bytes=len(q.body),arm=arm)
    start = monotonic()
    with runtime.lease(roles) as provider:
        provider.begin_decision()
        measurement["lease_setup_s"] = round(monotonic()-start,2)
        ports = [provider.endpoints[r][1] for r in roles]
        require(len(set(ports)) == len(roles), "worker overlap")
        with Evidence(runtime,provider) as log:
            try:
                method = measure._single if arm=="single" else measure._two
                measurement.update(method(provider,q,log,ports))
            except (measure.native.ProviderError,TimeoutError,InterruptedError) as failure:
                measurement.update(failure=type(failure).__name__,stage=provider.last_review_stage,
                                   completed_transports=sorted(provider.first_transport),
                                   deadline_reached=monotonic()>=provider.deadline,
                                   partial={k:dict(v) for k,v in provider.first_transport.items()})
            measurement.update(posts=log.summary(),elapsed_s=round(monotonic()-log.started,2))
        require(q.active(), "stale question")
        try:
            evidence = details(log, measurement, kind, provider)
        except (ValueError,TypeError,KeyError,IndexError,AttributeError,procedures.ProcedureMismatch) as error:
            evidence = dict(workers=log.workers,sends=log.sent,audit_error=type(error).__name__)
    return dict(native=measurement,evidence=evidence)


def confirm(doc, entry, kind, arm, *, library):
    result, audit = entry["native"], entry["evidence"]
    seal.question(doc)
    seal.native(doc,result,arm)
    review_audit.budgets(result)
    require("audit_error" not in audit, "insufficient evidence")
    posts, sent, workers = result["posts"], audit["sends"], audit["workers"]
    limit = wire.DECISION_SECONDS
    require(limit == 1800 and wire.FIRST_SECONDS == 180 and wire.REVIEW_SECONDS == 360
            and 0 <= audit["wire_began_s"] < limit, "unreviewed deadline")
    seen_roles = []
    chats = 0
    for post,bound in zip(posts,sent,strict=True):
        node = workers[bound["worker"]]
        require((post["path"],post["sha256"],post["sent_s"]) ==
                (bound["path"],bound["body_sha256"],bound["send"]) and not node.get("unverified")
                and node["pid"]>0 and node["parent"]>0 and node["born_ticks"]>0 and node["port"]>0 and
                node["build"] == "b12548-f8caa5ea3", "unidentified worker")
        duration = 180 if post["path"] == "/v1/systemone" else 360 if not chats else limit
        require(0 < bound["stage_s"] <= min(duration, bound["remaining_s"]) <= limit
                and abs(bound["remaining_s"]+bound["send"]+audit["wire_began_s"]-limit)<.25,
                "decision deadline changed")
        chats += int(post["path"] == "/v1/chat/completions")
        if post["path"] == "/v1/systemone":
            seen_roles.append(node["role"])
        else:
            require(node["role"] == models.RECHECK and node["host"]["parent"] == node["parent"] and
                    node["host"]["born_ticks"] > 0, "unreviewed host")
    require(seen_roles == list(models.FIRST[:len(seen_roles)]) and len(seen_roles) <= (1 if arm=="single" else 2),
            "judge alias")
    judges = [w for w in workers if w["role"] in models.FIRST]
    require(len(set(w["port"] for w in judges)) == len(set(w["pid"] for w in judges)) == len(seen_roles),
            "not independent")
    if "review" in result:
        review = result["review"]
        require(audit["chats"] == len(audit["context"]) == review["turns"], "missing model post")
        actual = audit["handoff"]
        require(actual["delivered"] == review["disclosed_after_blind"], "handoff mismatch")
        if actual["delivered"]:
            require(actual["knowledge_offered"] is library and
                    (actual["skill"] or {}).get("name") == SKILLS[kind] and
                    actual["initial"] == review["host"][1]["payload"], "missing capability")
        for delivery,item in zip(review.get("deliveries",[]),audit["delivery"],strict=True):
            require(all(item[k] == v for k,v in delivery.items()) and
                    (not item["knowledge_text"] or library and item["name"] in knowledge_review.NAMES)
                    and (not item["knowledge_text"] or item["cited"]==0), "misrepresented result")
    return True
