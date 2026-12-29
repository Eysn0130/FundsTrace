"""Measure the live product transports without any write authority.

One lease and a completely empty ticket per arm. A native single grant also
captures and re-parses the raw JSON rather than trusting a displayed choice.
No caller can substitute an endpoint or provide a response to this driver.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from time import monotonic

from app.services import desktop_model_trial as native, model_runtime as models
from app.services import official_review_wire as protocol
from app.services.decisions import gates

from . import matrix

from .engine import require
from .linux_runtime import WireLog, exchange


@dataclass(frozen=True)
class Question:
    text: str
    question: str
    options: dict
    active: object
    answer: object
    threshold: float
    abstain: str
    targets: dict
    coverage: dict
    reference: str | None = None

    def presentation(self):
        raw = native._first_packet(self.reference or self.text, self.question, self.options)
        return dict(format=matrix.LAYOUT if self.reference else "native_preview",
                    full_request_sha256=digest(raw), full_request_bytes=len(raw), coverage=self.coverage)

    @property
    def body(self):
        return native._first_packet(self.text, self.question, self.options)


def digest(value):
    return sha256(value).hexdigest()


def schema(q):
    return {"type": "object", "properties": {"choice": {"type": "string", "enum": list(q.options)}},
            "required": ["choice"], "additionalProperties": False}


def _blind_prompt(q):
    return (q.text + "\n\n" + q.question + "\n选项：\n"
            + "\n".join(f"{k}：{v}" for k, v in q.options.items())
            + '\n只回答一个 JSON 对象，choice 的值为选项代号。')


def _flatten(item):
    if type(item) is str:
        yield item
    elif type(item) is dict:
        for value in item.values():
            yield from _flatten(value)
    elif type(item) is list:
        for value in item:
            yield from _flatten(value)


def _observe(provider, log, q, first, events):
    """Verify actual model deliveries and the final official host/gateway agreement."""
    chats = [body for path, _, body, _ in log.posts if path == "/v1/chat/completions"]
    turns = [json.loads(raw, object_pairs_hook=native._distinct_keys) for raw in chats]
    event_count = len(events)
    checked = dict(host_invocations=event_count, stage=provider.last_review_stage, turns=len(turns),
                   blind_delivered=False, disclosed_after_blind=False, terminal_match=False)
    executed, forwarded = provider.last_review_tool_progress
    require(0 <= forwarded <= executed and 0 <= event_count <= 2, "invalid host progress")
    checked.update(attempted_tool_reads=executed, forwarded_tool_reads=forwarded,
                   host=[{k:v for k,v in e.items() if k in
                          {"payload","bytes","exit","stdout","timeout","sdk_and_http_ms"}} for e in events])
    if events:
        prompt = _blind_prompt(q)
        require(events[0]["payload"] == digest(prompt.encode()) and events[0]["bytes"] == len(prompt.encode()),
                "different blind question")
    if not turns:
        return checked
    blind = turns[0]
    prompt = _blind_prompt(q)
    exact = [{"role":"user","content":prompt}]
    typed = [{"role":"user","content":[{"type":"text","text":prompt}]}]
    require(event_count and blind["model"] == models.RECHECK and blind.get("json_schema") == schema(q)
            and not blind.get("tools") and blind["messages"] in (exact, typed), "blind delivery differs")
    hidden = "\n".join(_flatten(blind))
    for role, raw in first.responses.items():
        require(role not in hidden and raw not in hidden, "first response exposed before blind choice")
    checked["blind_delivered"] = True
    if len(events) > 1:
        require(events[0].get("exit") == 0 and events[0].get("reported_choice") in q.options,
                "investigation without blind hand-in")
    if len(turns) > 1:
        content = turns[1]["messages"][0]["content"]
        visible = content if type(content) is str else content[0]["text"]
        original = native._json(json.loads(q.body)["questions"])
        require(len(events) == 2 and digest(visible.encode()) == events[1]["payload"]
                and visible.startswith("首判请求 state 原文\n"+q.text+"\n首判请求 questions JSON\n"+original)
                and all(f"{tag} 原生响应 JSON\n{raw}" in visible for tag, raw in first.responses.items())
                and "独立盲判："+native._json(events[0]["reported_choice"]) in visible,
                "investigation missing native first answers")
        checked["disclosed_after_blind"] = True
        offered = [t["function"]["name"] for t in turns[1].get("tools", [])]
        require(all(v.startswith("mcp__"+protocol.MCP_SERVER+"__") for v in offered)
                and len(set(offered)) == len(offered), "unregistered investigation tool")
        checked["offered"] = sorted(v.split("__")[-1] for v in offered)
    for turn in turns:
        require(turn["model"] == models.RECHECK and turn["temperature"] == 0 and turn["seed"] == protocol.FIXED_FIELDS["seed"],
                "different reviewer or sampling")
    receipt = provider.official_review_receipt
    if len(events) > 1:
        checked["blind"] = events[0]["reported_choice"]
    if receipt is None:
        return checked
    require(provider.last_review_stage == "terminal_matched" and receipt["native_http"] == 200
            and receipt["source_prompt_sha256"] == events[-1]["payload"]
            and receipt["native_and_host_proposal_identical"] and receipt["firsts"] == provider.first_transport,
            "unmatched proposal")
    if "reported_choice" in events[0]:
        require(events[0]["reported_choice"] in q.options, "invalid blind choice")
        checked["blind"] = events[0]["reported_choice"]
    hashes = [digest(raw) for raw in chats]
    acknowledged = receipt["native_turns"]
    require(acknowledged and all(v["forwarded_sha256"] in hashes for v in acknowledged)
            and hashes[-1] == acknowledged[-1]["forwarded_sha256"], "unmatched forwarded turn")
    calls = receipt.get("tool_calls", [])
    lent = receipt.get("tools_lent", [])
    require(all(c["tool"] in lent for c in calls) and sorted(lent) == checked.get("offered", []),
            "unlent tool")
    served = [dict(name=c["tool"], refused=bool(c["summary"].get("refused")
                                          or c["summary"].get("accepted") is False),
                   result_sha256=c.get("result_sha256")) for c in calls]
    require(receipt.get("tools_executed", 0) == receipt.get("tools_forwarded", 0),
            "tool response never forwarded")
    checked.update(terminal_match=True, native_response_sha256=receipt["native_response_sha256"],
                   lent=lent, calls=served, tools_forwarded=receipt.get("tools_forwarded", 0))
    return checked


def _single(provider, q, log, ports):
    role, = models.FIRST[:1]
    event = native._FirstGrant(provider, q.active, q.body, role, frozenset(q.options))
    token = native._first_grant.set(event)
    try:
        proposal = provider.single_choice(role, q.text, q.question, q.options)
    finally:
        native._first_grant.reset(token)
    log.check_first(q, ports)
    parsed = json.loads(event.response, object_pairs_hook=native._distinct_keys)
    require(proposal == event.choice == native._checked_response(role, parsed, frozenset(q.options)),
            "wrong single response")
    item = provider.first_transport[role]
    require(set(provider.first_transport) == {role} and item["output_tokens"] == 0
            and item["request_sha256"] == digest(q.body) and item["request_bytes"] == len(q.body),
            "single transport")
    return dict(first={role: dict(**item, **proposal._asdict(), response_json=event.response,
                                  response_sha256=digest(event.response.encode()))})


def _two(provider, q, log, ports):
    empty = {}
    previous = len(provider.host.events)
    with native.keeping_first_answers(empty, digest(q.body)):
        decision = q.answer(provider)
    require(len(empty) == 1 and provider.first_transport, "no first pair")
    pair, = empty.values()
    log.check_first(q, ports)
    first = exchange(provider, q, pair=pair)
    for role, response in pair.responses.items():
        # Retain only the actual system-one JSON accepted by the native response contract.
        first[role]["response_json"] = response
    gate = gates.first_agreement(pair.answers, threshold=q.threshold, abstain=(q.abstain,))
    eligible = gates.reviewable(pair.answers, gate, threshold=q.threshold, abstain=(q.abstain,))
    events = provider.host.events[previous:]
    require(not events or eligible, "review against routing gate")
    seen = _observe(provider, log, q, pair, events)
    if isinstance(decision, str):
        return dict(first=first, stopped=decision, first_gate=gate._asdict(),
                    review_eligible=eligible, review=seen)
    require(decision.first == pair.answers, "decision used another first pair")
    if seen["blind_delivered"] and seen.get("blind") and not seen["disclosed_after_blind"]:
        require(decision.review == seen["blind"] or decision.review_gate is not None,
                "different blind answer")
    require(not (decision.review_gate and decision.review_gate.passed) and
            not (decision.payload or {}).get("assessed_proof"), "unexpected autonomous model path")
    detail = decision.payload or {}
    evidence = detail.get("proof", {})
    proof = dict(assessed=bool(detail.get("assessed_proof")), assessed_reason=detail.get("assessed_reason"),
                 kind=evidence.get("kind"), version=evidence.get("version"))
    return dict(first=first, first_gate=gate._asdict(), program_gate=decision.gate._asdict(), proof=proof,
                review_eligible=eligible, review=seen, review_gate=decision.review_gate._asdict()
                if decision.review_gate else None, review_result=decision.review,
                investigation=decision.investigation._asdict() if decision.investigation else None,
                counts={k: v for k, v in decision.counts.items() if type(v) is int})


def observe(runtime, q, arm):
    require(isinstance(runtime, models.ModelRuntime) and isinstance(q, Question)
            and arm in ("single", "two") and q.active(), "unauthorized measurement")
    roles = models.FIRST[:1] if arm == "single" else models.FIRST
    result = {"request_sha256": digest(q.body), "request_bytes": len(q.body), "arm": arm}
    start = monotonic()
    with runtime.lease(roles) as provider:
        provider.begin_decision()
        result["lease_setup_s"] = round(monotonic()-start, 2)
        ports = [provider.endpoints[r][1] for r in roles]
        require(len(set(ports)) == len(roles), "not independent ports")
        with WireLog() as log:
            try:
                result.update((_single if arm == "single" else _two)(provider, q, log, ports))
            except (native.ProviderError, TimeoutError, InterruptedError) as error:
                result.update(failure=type(error).__name__, stage=provider.last_review_stage,
                              completed_transports=sorted(provider.first_transport),
                              deadline_reached=monotonic() >= provider.deadline,
                              partial={k:dict(v) for k,v in provider.first_transport.items()})
            result.update(posts=log.summary(), elapsed_s=round(monotonic()-log.started, 2))
        require(q.active(), "source changed during review")
    return result
