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

# A routing threshold alone never grants permission to publish. Entries are
# per question policy, after held-out calibration of each answer path.
_THRESHOLD = 0.75
_CALIBRATION: dict[str, tuple[float, float | None]] = {}
_ABSTAIN = "DEFER"


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _answer(provider, text, question, options, digest, tools, schemas, scope, active, verify, calibration=None):
    first = {}
    for tag in gates.FIRST:
        if not active():
            return "stale"
        first[tag] = provider.single_choice(tag, text, question, options)
    if not active():
        return "stale"
    threshold, reviewed = calibration or (_THRESHOLD, None)
    gate = gates.first_agreement(first, threshold=threshold, abstain=(_ABSTAIN,))
    decision = queue.Decision(gate, first, {"options": len(options)}, digest)
    if gate.passed:
        # Strong agreement never starts another model, including when the
        # independent original check contradicts the shared answer.
        if gate.choice not in options or verify(gate.choice) != "supported":
            return replace(decision, gate=gates.Gate(False, None, "proof_failed"))
        if calibration is None:
            return replace(decision, gate=gates.Gate(False, None, "first_vote_unmeasured"))
        return decision
    decision = review.with_review(provider, decision, text, question, options, threshold=threshold,
                                  abstain=(_ABSTAIN,), measured=reviewed is not None, active=active)
    if not active():
        return "stale"
    vote = decision.review_gate
    if vote is None or vote.reason in review.UNSERVED or vote.reason == "review_invalid":
        return decision
    if (vote.passed and vote.choice in options
            and gates.review_vote(first, vote.choice, threshold=reviewed, abstain=(_ABSTAIN,)).passed
            and verify(vote.choice) == "supported"):
        return decision
    if vote.reason == "review_vote_unmeasured" and verify(decision.review) == "supported":
        return decision
    result = investigate.agent(provider, decision, text, question, options, tools, schemas, scope, active,
                               require_confidence=True)
    if not active():
        return "stale"
    # After seeing the competing claims the reviewer may identify a
    # different original. A third option needs the same independent proof.
    if result.reason:
        checked = gates.Gate(False, None, result.reason)
    elif result.answer == _ABSTAIN:
        checked = gates.Gate(False, None, "review_abstained")
    elif result.answer not in options or verify(result.answer) != "supported":
        checked = gates.Gate(False, None, "proof_failed")
    elif reviewed is None:
        checked = gates.Gate(False, None, "review_vote_unmeasured")
    elif result.confidence is None or result.confidence < reviewed:
        checked = gates.Gate(False, None, "confidence_below_gate")
    else:
        checked = gates.Gate(True, result.answer, None)
    return replace(decision, review=result.answer, review_gate=checked,
                   counts={**decision.counts, "review_tool_calls": result.calls})


def _schedule(app, domain, position, body, revision, source, policy, material, question, options,
              tools, schemas, scope, verify, publish, *, check_only, review_owner, validate=None):
    case_id = scope["case_id"]
    text = _json(material)
    options = {**options, _ABSTAIN: "证据不足，保留待核"}
    digest = sha256(_json([text, question, options]).encode()).hexdigest()
    version = policy + ":card-v4"
    calibration = _CALIBRATION.get(policy)
    binding = {"source_revision": source, "analysis_revision": revision, "policy": policy,
               "packet_version": version, "question_version": version, "threshold": str(calibration or (_THRESHOLD, "unmeasured")),
               "review": review.binding(model_runtime.current(app), measured=bool(calibration and calibration[1]))}
    summary = {"domain": domain, "position": position}

    def evidence():
        if validate is not None:
            return queue.Evidence(binding, digest) if validate() else "stale"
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
        try:
            return _answer(provider, text, question, options, snapshot.digest, tools, schemas, scope,
                           lambda: not service._cancelled_now(item) and evidence() == snapshot,
                           verify, calibration)
        except (ServiceError, HTTPException) as exc:
            if getattr(exc, "status_code", getattr(exc, "status", None)) in (404, 409):
                return "stale"
            raise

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

    item = queue.Pending(case_id, domain, position, evidence, answer, adopt, review_owner=review_owner)
    service = queue.for_app(app)
    # Only opening the card or original is a user trigger. A readback never
    # schedules work, even when the previous attempt failed or aged out.
    if (not check_only and service.submit(item, front=True)) or summary in service.state(case_id)["pending"]:
        return {**summary, "state": "pending"}
    bound = queue.binding_sha256(item, queue.Evidence(binding, digest), queue.runtime_revision(model_runtime.current(app)))
    status = registry.terminal(case_id, domain, position, bound)
    if status:
        if status["outcome"] == "failed":
            timeout = status["reason"] in {"model_timeout", "review_timeout", "investigation_timeout"}
            return {**summary, "state": "unavailable", "retryable": True, **({"timed_out": True} if timeout else {})}
        state = {"adopted": "verified", "not_enabled": "unavailable"}.get(status["outcome"], "unresolved")
        return {**summary, "state": state}


def apply_pair_rule(case_id, canvas_id, anchor_id, card):
    """Use a unique explicit settlement first, even on a desktop without weights."""
    if card["review"]["pair"].get("reason") != "reference_reused":
        return False
    body = SimpleNamespace(anchor_id=anchor_id, canvas_id=canvas_id, review_token=card["review"]["token"])
    group, current = trial_pair_decision._current(case_id, body)
    if group is None or not group.witnesses:
        return False
    digest = trial_pair_decision._fingerprint(group, current.revision, anchor_id)
    claim = trial_pair_decision.explicit_claim(case_id, body, digest)
    if not claim:
        return False
    plan, witness = claim
    return bool(trial_pair_decision.adopt(case_id, body, digest, plan, (witness,)))


def pairing(app, case_id, canvas_id, anchor_id, card, *, check_only=False):
    from . import pair_group
    if card["review"]["pair"].get("reason") != "reference_reused":
        return pair_group.schedule(app, case_id, canvas_id, anchor_id, card, check_only=check_only)
    body = SimpleNamespace(anchor_id=anchor_id, canvas_id=canvas_id, review_token=card["review"]["token"])
    with db._lock:
        group, current = trial_pair_decision._current(case_id, body)
        if group is None or not group.witnesses:
            return pair_group.schedule(app, case_id, canvas_id, anchor_id, card, check_only=check_only)
        digest = trial_pair_decision._fingerprint(group, current.revision, anchor_id)
        members = group.flow_ids
        key = mirror_pairs.group_key(members)
        records = {}
        for alias, row in group.rows.items():
            read = trace_review.original(case_id, canvas_id, anchor_id, int(row["flow_id"]),
                                         body.review_token, product=True)
            source = next((item for item in read["originals"] if item["cells"]), None)
            if not source:
                return
            records[alias] = {"侧别": row["side"], "成员": source.get("member_path"),
                              "原行": source["source_row"], "列号、表头、原值": [
                                  [cell["column"], cell["header"], cell["value"]] for cell in source["cells"]]}
        lines = {ref: group.notices[int(w["document"][1:])-1].lines[w["source_row"]-1]
                 for ref, w in group.witnesses.items()}
        targets = {code + ref: (code, ref) for code in group.choices for ref in lines}
        options = {code: f"方案 {plan}，依据 {ref}" for code, (plan, ref) in targets.items()}
        material = {"账簿原行": records, "范围": group.scope, "方案": group.choices,
                    "锚点": next(k for k, v in group.rows.items() if v["flow_id"] == anchor_id),
                    "清算说明": lines}
    scope = {"case_id": case_id, "analysis_revision": current.revision, "policy": mirror_pairs.POLICY,
             "member_ids": members, "group_key": key}

    def verify(code):
        plan, witness = targets[code]
        checked = trial_pair_decision.verify(case_id, body, digest, plan, (witness,))
        return "supported" if checked else "insufficient"

    def publish(code):
        plan, witness = targets[code]
        outcome = trial_pair_decision.adopt(case_id, body, digest, plan, (witness,))
        if not outcome:
            return False
        event = outcome["receipt"]["event_id"]
        from ... import event_resolution
        confirmed = event_resolution.members(case_id, members)
        current.pair_receipt.update(position=registry.pair_position(key), anchor_id=str(anchor_id),
                                    prior_revision=current.revision, analysis_revision=outcome["analysis_revision"],
                                    event_id=str(event), member_ids=[str(row["flow_id"]) for row in confirmed
                                                                   if row["event_id"] == event])
        return True

    return _schedule(app, "pair", registry.pair_position(key), body, current.revision, digest,
                     trial_pair_decision.POLICY, material,
                     "选择有独立清算说明证明的对应方案，并引用锚点对应的原句。不能按金额、顺序或共享参考号推断。",
                     options, evidence_pair.TOOLS,
                     {name: evidence_pair.schema(name, len(members)) for name in evidence_pair.TOOLS}, scope, verify, publish,
                     check_only=check_only, review_owner=current)


def counterparty(app, case_id, canvas_id, anchor_id, flow_id, token, result, *, check_only=False):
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

    def verify(code, *, persist=False):
        kind, column = candidates[code]
        # A field receipt is never a judgment about which outflow carried
        # principal. The pending trace step and its yellow dot remain intact.
        checked = trace_review.verify_counterparty_column(
            case_id, canvas_id, anchor_id, flow_id, token, current.revision, kind, {**citation, "column": column},
            persist=persist)
        return checked["evidence_status"]

    def publish(code):
        return verify(code, persist=True) == "supported"

    position = registry.trace_position(canvas_id, anchor_id, "target") + f":row:{flow_id}"
    return _schedule(app, "trace", position, body, current.revision, citation["sha256"], trace_review.VERIFIER,
                     {"原行": citation["source_row"], "列号、表头、原值": cells},
                     "为此笔出账定位明确写出的对方账号或卡号列。不得用本方、户名或其他标识替代。",
                     {code: f"第 {i} 列对方{'账号' if kind == 'account' else '卡号'}"
                      for code, (kind, i) in candidates.items()}, evidence_trace.TOOLS,
                     {name: evidence_trace.schema(name) for name in evidence_trace.TOOLS}, scope, verify, publish,
                     check_only=check_only, review_owner=current)
