"""Local decisions on a live review card. Models select a claim; only the
domain's check of the originals (`claims.Verified`) may publish it. Never
submit a user's judgment."""
from dataclasses import replace
from hashlib import sha256
from itertools import combinations
import json
from types import SimpleNamespace
from typing import NamedTuple

from fastapi import HTTPException

from ... import db, mirror_pairs
from .. import case_database_review, model_runtime, official_review_wire, trace_review, trial_pair_decision
from ..cases import ServiceError
from ..desktop_model_trial import Choice, first_answers
from . import calibration, claims, evidence_dossier, evidence_pair, gates, investigate, procedures, queue, registry, review
from . import review_trace, shown_text
from .evidence import OriginalCells, Unavailable

# A routing threshold alone never grants permission to publish: only an entry of
# `calibration.ENTRIES` for the checked unit does, after its held-out run.
_THRESHOLD = 0.75
_ABSTAIN = "DEFER"
# The review named its answer, or a part of its basis, only after a hand-in was refused or given back.
NAMED_LATE = "review_named_late"
registry.register_reasons({NAMED_LATE}, kind="improvable")
MAX_CARD_CHARS = 6000


class Grant(NamedTuple):
    """What a decision is published on: the calibrated unit and the check that held under it."""
    entry: calibration.Entry
    check: claims.Verified


def _refusal(check):
    """The domain's own registered reason for refusing, so a pending position says what was missing."""
    return check.reason if check is not None and check.reason in registry.reasons() else "proof_failed"


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _offer(text, options):
    """The actual card options and the input check, including the abstention."""
    choices = {**options, _ABSTAIN: "证据不足，保留待核"}
    return choices, len(text) + len(_json(choices)) > MAX_CARD_CHARS


def _investigate(provider, decision, text, question, options, tools, schemas, scope, active, inquiry=None, rows=()):
    """Bind the host's matched transcript to cited reads made for this card, on this turn. `rows`: the
    dossier's own (`evidence_dossier.Row`), to say in which cells the records two first answers chose differ."""
    reads = []
    sql_counts = {case_database_review.QUERY_TOOL: "review_sql_queries",
                  case_database_review.SUMMARY_TOOL: "review_sql_summaries",
                  case_database_review.DRILL_TOOL: "review_sql_drills"}
    counts = {**dict.fromkeys(sql_counts.values(), 0),
              "review_schema_reads": 0, "review_sql_originals": 0, "review_sql_refused": 0,
              "review_sql_truncated": 0, "review_source_reads": 0}
    database = case_database_review.for_question(
        scope, active, options=(*options, *options.values())) if scope.get("analysis_revision") else {}
    tools = {**tools, **database}
    schemas = {**schemas, **{name: tool.target_schema for name, tool in database.items()}}

    def tracked(name, tool):
        def run(binding, target):
            finding = tool.run(binding, target)
            if name == case_database_review.SCHEMA_TOOL:
                counts["review_schema_reads"] += 1
            elif name in sql_counts:
                if finding.numbers.get("refused"):
                    counts["review_sql_refused"] += 1
                else:
                    counts[sql_counts[name]] += 1
                    if name == case_database_review.DRILL_TOOL:
                        counts["review_sql_originals"] += finding.numbers.get("original_rows", 0)
                    counts["review_sql_truncated"] += int(finding.truncated)
            # Ledger questions count delivered observation rows. A role
            # inquiry must return the physical candidate and its own cell.
            elif finding.cited and (inquiry is None or isinstance(finding, OriginalCells) and not finding.truncated):
                counts["review_source_reads"] += 1
            reads.append((name, sha256(finding.text.encode()).hexdigest(), finding.cited))
            return finding
        return tool._replace(run=run)

    result = investigate.agent(provider, decision, text, question, options,
                               {name: tracked(name, tool) for name, tool in tools.items()},
                               schemas, scope, active, require_confidence=True,
                               verdict=inquiry.spec if inquiry is not None else None,
                               supplement=evidence_dossier.divergence(
                                   rows, {tag: answer.choice for tag, answer in decision.first.items()},
                                   evidence=evidence_pair.evidence_uses(scope), options=options),
                               abstain=(_ABSTAIN,), trace=review_trace.sink("card", active))
    # A refusal, hand-in or earlier receipt is not a read. The protocol has
    # already checked the call sequence and executed/forwarded totals.
    cited = False
    if reads and result.terminal_matched:
        delivered = _delivered(provider.official_review_receipt["tool_calls"], reads)
        cited = (delivered is not None and result.partial == (len(delivered), len(delivered))
                 and any(places for _, _, places in delivered))
        if cited and inquiry is not None:
            cited = inquiry.cites_original(result.verdict, delivered)
    return result._replace(paths={**(result.paths or {}), **counts}), cited


def _delivered(calls, reads):
    """The tool runs of this card whose results the reviewer read, in order, or None when the host's transcript
    and the runs do not match. A call answered with the gate's own line brought no evidence: refused for its
    arguments, repeated, or one that could not be answered, of a tool that only locates or of any other (none of
    these ran to a result), or withheld from a full window (it ran, and its result was not delivered)."""
    runs, delivered = iter(reads), []
    for call in calls:
        summary = call["summary"]
        if call["tool"] == official_review_wire.SUBMIT or any(
                summary.get(mark) is True for mark in ("refused", "repeated", "unavailable")):
            continue
        run = next(runs, None)
        if run is None or run[0] != call["tool"]:
            return None
        if summary.get("withheld") is True:
            continue
        if call.get("result_sha256") != run[1]:
            return None
        delivered.append(run)
    return delivered if next(runs, None) is None else None


def _answer(provider, text, question, options, digest, tools, schemas, scope, active, verify, unit=None,
            *, inquiry=None, rows=(), precheck=False):
    """`precheck`: the domain's check does not depend on the model, so when it refuses every option no
    model is asked and the position keeps the check's own reason. `unit`: the domain, question version and model configuration whose calibration entries may open
    a write (`calibration.checked_unit`). Without one, or without an entry for the supported check's
    claim type and path, nothing is adopted."""
    last, held = {}, {}

    def supported(choice):
        """The domain's check of this conclusion. A bare status is the earlier form of a check."""
        last["check"] = held[choice] = result = claims.checked(verify(choice))
        return result.supported

    def entry(choice):
        # The calibrated unit of this option's own check, never another option's: None unless it was
        # checked and held here.
        check = held.get(choice)
        if unit is None or check is None or not check.supported:
            return None
        domain, version, model = unit
        return calibration.checked_unit(domain, check, version, model)

    def receipt(decision, grant=None):
        # Only a check that names its claim type has competition to count.
        result = last.get("check")
        if result is None or result.claim is None:
            return decision
        # Keep the exact entry that passed this option's threshold, and its check, until the final transaction.
        return replace(decision, payload=None if grant is None else Grant(grant, result), counts={**decision.counts, **claims.counts(result)})

    if precheck and not any([supported(code) for code in options if code != _ABSTAIN]):
        reasons = {_refusal(check) for check in held.values()}
        return reasons.pop() if len(reasons) == 1 else "proof_failed"
    first = first_answers(provider, text, question, options, active)
    if first is None:
        return "stale"
    # The routing threshold only chooses between the program check and a review. The unit's own
    # first threshold, read once the check names the unit, decides an adoption; never a lower one.
    gate = gates.first_agreement(first, threshold=_THRESHOLD, abstain=(_ABSTAIN,))
    decision = queue.Decision(gate, first, {"options": len(options)}, digest)
    tools, schemas = decision.wiki.register(tools, schemas)
    if gate.passed:
        # Strong agreement never starts another model, including when the
        # independent original check contradicts the shared answer.
        if gate.choice not in options or not supported(gate.choice):
            return receipt(replace(decision, gate=gates.Gate(False, None, _refusal(last.get("check")))))
        found = entry(gate.choice)
        if found is None:
            return receipt(replace(decision, gate=gates.Gate(False, None, "first_vote_unmeasured")))
        calibrated = gates.first_agreement(first, threshold=max(_THRESHOLD, found.first_threshold),
                                           abstain=(_ABSTAIN,))
        if calibrated.passed:
            return receipt(decision, found)
        # Below this unit's threshold the agreement is weak: it is reviewed like any other.
        decision = replace(decision, gate=calibrated)
    decision = review.with_review(provider, decision, text, question, options, threshold=_THRESHOLD,
                                  abstain=(_ABSTAIN,), active=active)
    if not active():
        return "stale"
    vote = decision.review_gate
    if vote is None or vote.reason in review.UNSERVED or vote.reason == "review_invalid":
        return decision
    result, cited = _investigate(provider, decision, text, question, options, tools, schemas, scope, active, inquiry, rows)
    if not active():
        return "stale"
    # After seeing the competing claims the reviewer may identify a
    # different original. A third option needs the same independent proof.
    # Keep the proposal in memory even when refuted. Only a passed gate carries a grant.
    answer = None if result.reason or result.answer not in options else Choice(result.answer, result.confidence)
    if result.reason:
        checked = gates.Gate(False, None, result.reason)
    elif result.answer == _ABSTAIN:
        checked = gates.Gate(False, None, "review_abstained")
    elif answer is None or not supported(result.answer):
        checked = gates.Gate(False, None, "proof_failed" if answer is None else _refusal(last.get("check")))
    elif inquiry is not None and not cited:
        checked = gates.Gate(False, None, "review_evidence_missing")
    elif any(result.counts.get(code) for code in ("review_handed_back_basis_unsupported", "review_basis_added")):
        # What the reviewer named only after a hand-in came back is not adopted, and the card stays open.
        checked = gates.Gate(False, None, NAMED_LATE)
    elif (found := entry(result.answer)) is None or found.review_threshold is None:
        checked = gates.Gate(False, None, "review_vote_unmeasured")
    else:
        checked = gates.investigation_gate(answer, threshold=max(_THRESHOLD, found.review_threshold), cited=cited)
    verdict_counts = investigate.verdict_counts(result.verdict, last.get("check"))
    if result.unread and not result.reason and not checked.passed:
        # Not adopted, and a call could not be answered while the answer was given: the review is unfinished and
        # asked again, never settled as if the originals had been read and could not tell.
        result, answer = investigate.left_unread(result), None
        checked = gates.Gate(False, None, result.reason)
    return receipt(replace(decision, investigation=answer, review_gate=checked,
                           counts={**decision.counts, **result.counts, **verdict_counts, "review_cited": int(cited)}),
                   found if checked.passed else None)


# A question whose domain check accepts nothing the rule could not prove itself: a model's answer could
# never be adopted, so it is not asked. The position keeps its yellow dot with this reason, never "working".
NO_MODEL_PATH = "no_model_path"
registry.register_reasons({NO_MODEL_PATH}, kind="improvable")
# The same-pair domain has no check of a model's own in 0.2.1 (ruling of 2026-12-17): its card questions
# end at once with NO_MODEL_PATH, as pair_group's do.
PAIR_MODEL_PATH = False


def question_version(policy, *parts, evidence=()):
    """The question's version: the policy, the card form, each named version the answer depends on (the
    material's format, the tool set, the answer's structure), the rule that decides which cell text a model is
    shown (`shown_text.VERSION`) and, for a question that declares text as its evidence, those uses
    (`evidence_dossier.text_uses`), joined in that order. It binds the question and keys its calibration
    (`calibration.Entry.question`): a change of any part is another question, and no calibration of the
    earlier one applies to it. A question shown a remark is never measured by one that is not."""
    if not all(type(part) is str and part and "|" not in part for part in parts):
        raise ValueError("question version parts are non-empty strings without '|'")
    declared = evidence_dossier.text_mark(evidence)
    return "|".join((policy + ":card-v5", *parts, shown_text.VERSION, *([declared] if declared else [])))


def _schedule(app, domain, position, body, revision, source, policy, material, question, options,
              tools, schemas, scope, verify, publish, *, check_only, review_owner, validate=None, versions=(),
              model_path=True, pending_reason=None, inquiry=None, rows=(), precheck=False):
    """`model_path` False: the domain has no check that could accept a model's answer here (its checks
    coincide with its rules); nothing is queued. The position ends at once: its reason is still the rule's
    own pending code (`pending_reason`, in that code's class), and the attempt counts `no_model_path` apart,
    so why the model was not asked never replaces why the rule could not decide. Without a registered
    pending code the reason is NO_MODEL_PATH itself."""
    case_id = scope["case_id"]
    # While the books of the case are not compared nothing is asked: the card says what it waits for, or that it broke off.
    held = queue.held_back(case_id, domain)
    held = held and {"reason": "ledgers_pending" if held == "pending" else "ledgers_uncompared", "reason_class": "unfinished"}
    if not model_path:
        summary = {"domain": domain, "position": position}
        if held:
            return {**summary, "state": "unresolved", **held}
        if not check_only:
            reason = pending_reason if pending_reason in registry.reasons() else NO_MODEL_PATH
            binding = sha256(_json([NO_MODEL_PATH, domain, position, policy, source, revision, reason]).encode()).hexdigest()
            # Opening the same card again writes nothing: one receipt per binding.
            if registry.terminal(case_id, domain, position, binding) is None:
                registry.record(case_id, domain, position, binding_sha256=binding, outcome="undecided",
                                reason=reason, counts={NO_MODEL_PATH: 1})
        return {**summary, "state": "unresolved", **(registry.why(pending_reason) if pending_reason in registry.reasons() else {})}
    text = inquiry.dossier.text if inquiry is not None else _json(material)
    options, over_budget = _offer(text, options)
    digest = sha256(_json([text, question, options]).encode()).hexdigest()
    # The text a question declares as its evidence is one thing in its dossier, its tools and its version:
    # the tools read it from the binding (`evidence_pair.EVIDENCE_KEY`), which must say what the dossier shows.
    declared = evidence_pair.evidence_uses(scope)
    if inquiry is not None and inquiry.dossier.text and evidence_dossier.declared(inquiry.dossier) != declared:
        raise ValueError("a question's dossier and its binding declare the same text uses")
    version = question_version(policy, *versions, evidence=declared)
    runtime = model_runtime.current(app)
    summary = {"domain": domain, "position": position}

    def rebind():
        nonlocal unit, binding
        now = model_runtime.current(app)
        unit = (domain, version, calibration.model_revision(now, review.REVIEW_VERSION))
        binding = {"source_revision": source, "analysis_revision": revision, "policy": policy,
                   "packet_version": version, "question_version": version, "threshold": calibration.binding(*unit),
                   "review": review.binding(now, measured=calibration.reviews_measured(*unit))}

    unit = binding = None
    rebind()

    def current():
        if validate is not None:
            return validate()
        with db._lock:
            try:
                card = trace_review._require(body.review_token, case_id, body.canvas_id, anchor_id=body.anchor_id)
            except HTTPException:
                return False
            return card.revision == revision

    def evidence():
        # Recheck after waiting for the card or case lock, including in the final transaction.
        if (not current() or calibration.model_revision(model_runtime.current(app), review.REVIEW_VERSION) != unit[2]
                or calibration.binding(*unit) != binding["threshold"]):
            return "stale"
        return queue.Evidence(binding, digest)

    def answer(provider, snapshot):
        if over_budget:
            return queue.OVER_BUDGET

        def active():
            # The queue can revoke this item while the card waits for the case lock.
            return not service._cancelled_now(item) and evidence() == snapshot and not service._cancelled_now(item)

        try:
            decision = _answer(provider, text, question, options, snapshot.digest, tools, schemas, scope,
                               active, verify, unit, inquiry=inquiry, rows=rows, precheck=precheck)
            # A revoked reread can look like missing proof. It cannot settle a reopened card.
            return decision if active() else "stale"
        except (ServiceError, HTTPException) as exc:
            if getattr(exc, "status_code", getattr(exc, "status", None)) in (404, 409):
                return "stale"
            raise

    def authorize(decision):
        choice = (decision.review_gate or decision.gate).choice
        if choice not in options or choice == _ABSTAIN:
            return "proof_failed"
        grant = decision.payload
        if (not isinstance(grant, Grant)
                or calibration.lookup(domain, grant.entry.claim, grant.entry.path, version, unit[2]) != grant.entry):
            return "evidence_changed"
        if claims.assessed(grant.check):
            if calibration.paused(grant.entry):
                return "assessed_paused"
            # The check that may be published is the one made now, on the same path and competition.
            if not claims.same_ground(grant.check, claims.checked(verify(choice))):
                return "evidence_changed"
        # A role proposal is not itself a destination and has no route publisher.
        return None if publish is not None and grant.entry.action == "write" else queue.SUGGESTION_ONLY

    def adopt(decision, _snapshot):
        choice = (decision.review_gate or decision.gate).choice
        try:
            return None if publish(choice, decision.payload) else "proof_failed"
        except (HTTPException, ServiceError) as exc:
            if getattr(exc, "status_code", getattr(exc, "status", None)) in (404, 409):
                return "stale"
            raise

    item = queue.Pending(case_id, domain, position, evidence, answer, adopt, review_owner=review_owner,
                         authorize=authorize, rebind=rebind)
    service = queue.for_app(app)
    bound = queue.binding_sha256(item, queue.Evidence(binding, digest), queue.runtime_revision(runtime))
    status = registry.terminal(case_id, domain, position, bound)
    if (not check_only and inquiry is not None and status and status["outcome"] == "failed"
            and status["counts"].get("review_stage_procedure_mismatch") == 1):
        # Reopening while the procedure is still missing must not spend
        # another pair of first answers or a blind review.
        try:
            procedures.block(inquiry.spec.procedure)
        except procedures.ProcedureMismatch:
            check_only = True
    # A readback never schedules work, even after a failed or expired attempt.
    if (not check_only and service.submit(item, front=True)) or summary in service.state(case_id)["pending"]:
        return {**summary, "state": "pending", **(held or {})}
    if held:
        return {**summary, "state": "unresolved", **held}
    if status:
        if status["outcome"] == "failed":
            timeout = status["reason"] in {"model_timeout", "review_timeout", "investigation_timeout"}
            return {**summary, "state": "unavailable", "retryable": True, **({"timed_out": True} if timeout else {})}
        state = {"adopted": "verified", "not_enabled": "unavailable"}.get(status["outcome"], "unresolved")
        return {**summary, "state": state, **(registry.why(status["reason"]) if state == "unresolved" else {})}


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
        try:
            ordered = evidence_pair.load(case_id, members, neighbours=False).records
        except Unavailable:
            return
        originals = evidence_pair.originals(case_id, ordered, allow_document_header=True)
        if not originals:
            return
        # The settlement plans are keyed by flow ID order. Show their rows in
        # the tools' order without changing the plan codes the verifier reads.
        numbers = {int(record.id): f"R{i}" for i, record in enumerate(ordered, 1)}
        aliases = {alias: numbers[row["flow_id"]] for alias, row in group.rows.items()}
        plans = {code: {"pairs": [[aliases[a], aliases[b]] for a, b in plan["pairs"]]}
                 for code, plan in group.choices.items()}
        records = {}
        codes = tuple(code + ref for code in group.choices for ref in group.witnesses)
        for row in group.rows.values():
            source, _, raw = originals[row["flow_id"]]
            # A ledger row's cells as `evidence_trace._listed` shows them: numbers and times as written, a
            # remark or a name as one marker, never one of this question's option codes. The settlement
            # statement's own sentences are the evidence.
            from . import evidence_trace
            records[numbers[row["flow_id"]]] = {
                "侧别": row["side"], "成员": shown_text.loose(source["member_path"], codes),
                "工作表": shown_text.loose(source["sheet"], codes),
                "表头行": int(source["header_scope"]), "原行": source["source_row"],
                "列号、表头、原值": evidence_trace._listed(raw, codes)}
        # Quoted as data: a sentence of the statement that talks about the review or spells an option is left out.
        lines = {ref: shown_text.kept(group.notices[int(w["document"][1:])-1].lines[w["source_row"]-1], codes)[0]
                 for ref, w in group.witnesses.items()}
        targets = {code + ref: (code, ref) for code in group.choices for ref in lines}
        options = {code: f"方案 {plan}，依据 {ref}" for code, (plan, ref) in targets.items()}
        material = {"账簿原行": records, "范围": group.scope, "方案": plans,
                    "锚点": numbers[anchor_id], "清算说明": lines}
    scope = {"case_id": case_id, "analysis_revision": current.revision, "policy": mirror_pairs.POLICY,
             "member_ids": members, "group_key": key}

    def verify(code):
        plan, witness = targets[code]
        checked = trial_pair_decision.verify(case_id, body, digest, plan, (witness,))
        # Two records settle by the independent statement the model cites, checked sentence by sentence.
        if checked:
            return claims.Verified("supported", claim="PAIR-SETTLEMENT", path="settlement_statement")
        return claims.Verified("insufficient", claim="PAIR-SETTLEMENT", reason="proof_failed")

    def publish(code, _grant):
        plan, witness = targets[code]
        if mirror_pairs.reopened(case_id, combinations(map(int, members), 2)):
            return False  # The user took an answer about these records back.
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
                     "选择有独立清算说明证明的对应方案，并引用锚点对应的原句。R 后数字与工具的记录号一致。"
                     "不能按金额、顺序或共享参考号推断。",
                     options, evidence_pair.TOOLS,
                     {name: evidence_pair.schema(name, len(members)) for name in evidence_pair.TOOLS}, scope, verify, publish,
                     check_only=check_only, review_owner=current, model_path=PAIR_MODEL_PATH,
                     pending_reason=card["review"]["pair"].get("reason"))
