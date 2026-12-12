"""Local decisions on a live review card. Models select a claim; only the
existing source verifiers may publish it. Never submit a user's judgment."""
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace

from fastapi import HTTPException

from ... import db, mirror_pairs
from .. import model_runtime, trace_review, trial_pair_decision
from ..cases import ServiceError
from . import evidence_pair, evidence_trace, gates, investigate, queue, registry, review

_THRESHOLD = 0.75
_ABSTAIN = "DEFER"


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _answer(provider, text, question, options, digest, tools, schemas, scope):
    first = {tag: provider.single_choice(tag, text, question, options) for tag in gates.FIRST}
    gate = gates.first_agreement(first, threshold=_THRESHOLD, abstain=(_ABSTAIN,))
    decision = queue.Decision(gate, first, {"options": len(options)}, digest)
    if not gates.reviewable(first, gate, threshold=_THRESHOLD, abstain=(_ABSTAIN,)):
        return decision
    if not review.ready(provider):
        return replace(decision, review_gate=gates.Gate(False, None, review.UNAVAILABLE))

    # Keep the first review blind. Its vote alone never resolves a split.
    # Require a bound tool read before the reviewer answers the competing claims.
    decision = review.with_review(provider, decision, text, question, options, threshold=_THRESHOLD,
                                  abstain=(_ABSTAIN,))
    if decision.review_gate.reason == review.UNAVAILABLE:
        return decision
    choices = [answer.choice for answer in first.values() if answer.choice in options]
    result = investigate.investigate(
        provider, prompt=text + "\n" + question + "\n首判候选：" + _json(choices),
        options=options, tools=tools, schemas=schemas, binding=scope,
        steps=(investigate.Step(tuple(tools)), investigate.Step(())),
        enough=lambda *_: None, narrow=[*choices, _ABSTAIN],
        deadline=getattr(provider, "deadline", None), max_chars=6000)
    checked = (gates.Gate(False, None, result.reason) if result.reason else
               gates.review_vote(first, result.answer, threshold=_THRESHOLD, abstain=(_ABSTAIN,)))
    return replace(decision, review=result.answer, review_gate=checked,
                   counts={**decision.counts, "review_steps": len(result.steps)})


def _schedule(app, domain, position, body, revision, source, policy, material, question, options,
              tools, schemas, scope, publish):
    case_id = scope["case_id"]
    text = _json(material)
    options = {**options, _ABSTAIN: "证据不足，保留待核"}
    digest = sha256(_json([text, question, options]).encode()).hexdigest()
    version = policy + ":card-v1"
    binding = {"source_revision": source, "analysis_revision": revision, "policy": policy,
               "packet_version": version, "question_version": version, "threshold": str(_THRESHOLD),
               "review": review.binding(model_runtime.current(app))}
    summary = {"domain": domain, "position": position}

    def evidence():
        with db._lock:
            try:
                card = trace_review._require(body.review_token, case_id, body.canvas_id, anchor_id=body.anchor_id)
            except HTTPException:
                return "stale"
            if card.revision != revision:
                return "stale"
        return queue.Evidence(binding, digest)

    def answer(provider, snapshot):
        if len(text) + len(_json(options)) > 6000:
            return queue.OVER_BUDGET
        return _answer(provider, text, question, options, snapshot.digest, tools, schemas, scope)

    def adopt(decision, _snapshot):
        choice = (decision.review_gate or decision.gate).choice
        if choice not in options or choice == _ABSTAIN:
            return "proof_failed"
        try:
            return None if publish(choice) else "proof_failed"
        except (HTTPException, ServiceError) as exc:
            if getattr(exc, "status_code", getattr(exc, "status", None)) in (404, 409):
                return "stale"
            raise

    item = queue.Pending(case_id, domain, position, evidence, answer, adopt)
    service = queue.for_app(app)
    if service.submit(item) or summary in service.state(case_id)["pending"]:
        return {**summary, "state": "pending"}
    status = registry.latest(case_id, domain, [position]).get(position)
    if status:
        state = {"adopted": "verified", "not_enabled": "unavailable"}.get(status[0], "unresolved")
        return {**summary, "state": state}


def pairing(app, case_id, canvas_id, anchor_id, card):
    if card["review"]["pair"].get("reason") != "reference_reused":
        return
    body = SimpleNamespace(anchor_id=anchor_id, canvas_id=canvas_id, review_token=card["review"]["token"])
    with db._lock:
        group, current = trial_pair_decision._current(case_id, body)
        if group is None or not group.witnesses:
            return
        digest = trial_pair_decision._fingerprint(group, current.revision, anchor_id)
        members = group.flow_ids
        key = mirror_pairs.group_key(members)
        records = {alias: [row["side"], row["trade_no"], str(row["trade_time"])]
                   for alias, row in group.rows.items()}
        # Preserve original numbers, scope, dates and text. Only labels for
        # selecting a record and its witness are synthesized.
        lines = {ref: group.notices[int(w["document"][1:])-1].lines[w["source_row"]-1]
                 for ref, w in group.witnesses.items()}
        targets = {code + ref: (code, ref) for code in group.choices for ref in lines}
        options = {code: f"方案 {plan}，依据 {ref}" for code, (plan, ref) in targets.items()}
        material = {"账簿原行": records, "范围": group.scope, "方案": group.choices,
                    "锚点": next(k for k, v in group.rows.items() if v["flow_id"] == anchor_id),
                    "清算说明": lines}
    scope = {"case_id": case_id, "analysis_revision": current.revision, "policy": mirror_pairs.POLICY,
             "member_ids": members, "group_key": key}

    def publish(code):
        plan, witness = targets[code]
        return trial_pair_decision.adopt(case_id, body, digest, plan, (witness,))

    return _schedule(app, "pair", registry.pair_position(key), body, current.revision, digest,
                     trial_pair_decision.POLICY, material,
                     "选择有独立清算说明证明的对应方案，并引用锚点对应的原句。不能按金额、顺序或共享参考号推断。",
                     options, evidence_pair.TOOLS,
                     {name: evidence_pair.schema(name, len(members)) for name in evidence_pair.TOOLS}, scope, publish)


def counterparty(app, case_id, canvas_id, anchor_id, flow_id, token, result):
    if anchor_id == flow_id or (result.get("verification") or {}).get("business_status") == "verified":
        return
    original = next((r for r in result.get("originals", ()) if r.get("citation_scope") and r["cells"]), None)
    if not original:
        return
    with db._lock:
        current = trace_review._require(token, case_id, canvas_id, anchor_id=anchor_id)
        rows = db.q_raw("""select candidate_ids from trace_pending
            where case_id=? and canvas_id=? and anchor_id=? and direction='target'""",
                        [case_id, canvas_id, anchor_id])
        if not rows or flow_id not in json.loads(rows[0]["candidate_ids"]):
            return
    cells = [[c["column"], c["header"], c["value"]] for c in original["cells"]]
    candidates = {kind + str(index): (kind, index) for index, _, value in cells if value
                  for kind in ("account", "card")}
    if not candidates:
        return
    scope = {"case_id": case_id, "analysis_revision": current.revision, "anchor_id": str(anchor_id)}
    citation = original["citation_scope"]
    body = SimpleNamespace(anchor_id=anchor_id, canvas_id=canvas_id, review_token=token)

    def publish(code):
        kind, column = candidates[code]
        # A field receipt is never a judgment about which outflow carried
        # principal. The pending trace step and its yellow dot remain intact.
        checked = trace_review.verify_counterparty_column(
            case_id, canvas_id, anchor_id, flow_id, token, current.revision, kind, {**citation, "column": column})
        return checked["evidence_status"] == "supported"

    position = registry.trace_position(canvas_id, anchor_id, "target") + f":row:{flow_id}"
    return _schedule(app, "trace", position, body, current.revision, citation["sha256"], trace_review.VERIFIER,
                     {"原行": citation["source_row"], "列号、表头、原值": cells},
                     "为此笔出账定位明确写出的对方账号或卡号列。不得用本方、户名或其他标识替代。",
                     {code: f"第 {i} 列对方{'账号' if kind == 'account' else '卡号'}"
                      for code, (kind, i) in candidates.items()}, evidence_trace.TOOLS,
                     {name: evidence_trace.schema(name) for name in evidence_trace.TOOLS}, scope, publish)
