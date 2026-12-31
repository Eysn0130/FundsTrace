"""Persistent receipts of 2+1 attempts (`model_attempts`).

One terminal outcome per item and binding. A binding changes with the source
revision, the analysis or preview revision, the evidence packet, the rule
policy and the model runtime, so a changed question is asked again and an
unchanged one is not. The table holds codes, booleans, counts and digests:
never a cell value, header text or model reply.
"""
from datetime import datetime, timezone
import json
import re

from ... import db


DOMAINS = ("import", "pair", "trace")
OUTCOMES = ("adopted", "suggested", "undecided", "over_budget", "failed", "not_enabled", "stale")
# An outcome the queue does not send again for the same binding even when the
# user asks; a failed or disabled attempt is retried on the user's next trigger.
SETTLED = frozenset({"adopted", "suggested", "undecided", "over_budget"})
# Reasons the base records; a domain adds its own with register_reasons.
_REASONS = {
    "first_disagree", "first_abstained", "first_closing", "confidence_invalid", "confidence_below_gate",
    "model_not_enabled", "model_error", "model_timeout", "model_interrupted", "decision_error", "runtime_failed",
    "review_isolation_unavailable", "review_timeout", "review_interrupted",
    "stale", "evidence_changed", "case_changed", "input_over_budget", "proof_failed",
    "review_disagree", "review_abstained", "review_invalid", "review_vote_unmeasured", "first_vote_unmeasured",
    "run_budget_exhausted",
}
# A final pending item carries one of three classes (AGENTS.md, "Background
# model decisions in the three domains, and their acceptance"):
# improvable (a rule, tool or material is missing), undecidable (the original cannot
# settle it, or it has no unique answer) and unfinished (models unavailable, out of
# time or budget, or not yet investigated to the end). Every reason is unfinished
# unless its domain registers it otherwise. Disagreement or
# abstention alone never proves that no original can settle the question.
CLASSES = ("improvable", "undecidable", "unfinished")
_CLASS: dict[str, str] = dict.fromkeys(_REASONS, "unfinished")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_POSITION = re.compile(r"[a-z0-9][a-z0-9_.:/-]{0,199}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def register_reasons(codes, kind="unfinished"):
    """A domain's own pending reasons (for example its program proofs), in one class."""
    codes = set(codes)
    if not all(type(code) is str and _CODE.fullmatch(code) for code in codes):
        raise ValueError("reasons must be codes")
    if kind not in CLASSES:
        raise ValueError("a reason class must be one of " + ", ".join(CLASSES))
    # A class is global to every domain: a code keeps the one it was first given.
    clash = sorted(code for code in codes if _CLASS.get(code, kind) != kind)
    if clash:
        raise ValueError(f"reasons already registered in another class: {', '.join(clash)}")
    _REASONS.update(codes)
    _CLASS.update(dict.fromkeys(codes, kind))


def reasons():
    """Every registered reason code."""
    _loaded()
    return frozenset(_REASONS)


def reason_class(code):
    """The class of a registered reason."""
    if code not in _REASONS:
        raise ValueError("an unregistered reason has no class")
    return _CLASS[code]


def why(code):
    """What a card says about a question that ended open: its recorded reason, so a reopened card reads as the first."""
    return {"reason": code, "reason_class": _CLASS.get(code, "unfinished")} if code else {}


def _check(domain, position, binding_sha256, outcome, reason, gate_passed, counts, material_sha256,
           runtime_revision):
    if domain not in DOMAINS or type(position) is not str or not _POSITION.fullmatch(position):
        raise ValueError("model attempt needs a registered domain and a coded position")
    if type(binding_sha256) is not str or not _DIGEST.fullmatch(binding_sha256):
        raise ValueError("model attempt binding must be a digest")
    if (outcome not in OUTCOMES or (outcome in ("adopted", "suggested")) != (reason is None)
            or outcome == "suggested" and domain != "import"):
        raise ValueError("model attempt needs a reason unless adopted or staged for confirmation")
    if reason is not None and reason not in _REASONS:
        raise ValueError("model attempt reason must be a registered code")
    if gate_passed is not None and type(gate_passed) is not bool:
        raise ValueError("model attempt gate must be a boolean")
    if (type(counts) is not dict or not all(type(key) is str and _CODE.fullmatch(key) for key in counts)
            or not all(type(value) is int and value >= 0 for value in counts.values())):
        raise ValueError("model attempt counts must be named non-negative integers")
    if material_sha256 is not None and (type(material_sha256) is not str or not _DIGEST.fullmatch(material_sha256)):
        raise ValueError("model attempt material must be a digest")
    if runtime_revision is not None and (type(runtime_revision) is not str
                                         or not _REVISION.fullmatch(runtime_revision)):
        raise ValueError("model attempt runtime revision must be a code")


# How often a question is asked again whose review a tool left unfinished (`investigate.UNREAD`, stage
# locating_tool_unread, for any tool): it ended "cannot tell" or with an answer that was not adopted while a call
# could not be answered, or it was told so too often. After that it is left with the user like any undecided
# one: a library that stays unreadable, or a call that fails every time, must not have the same question asked
# for ever.
UNREAD_ASKS = 2
_UNREAD_STAGE, _UNREAD_ASKED = "review_stage_locating_tool_unread", "review_locating_unread_asked"


def _review_outcome(domain, outcome, reason, counts):
    # A tool that failed, or a procedure that was missing, says nothing about the question: in every domain the
    # attempt is unfinished and is asked again, never settled as if the originals could not tell. The gate has
    # by then tried a passing failure again and gone on without the call that could not be answered
    # (`official_review_gateway._run`); a model's own refusal has another reason and stays settled.
    if outcome == "undecided" and reason == "investigation_tool_failed":
        return outcome if counts.get(_UNREAD_STAGE) and counts.get(_UNREAD_ASKED, 0) > UNREAD_ASKS else "failed"
    return outcome


def record(case_id, domain, position, *, binding_sha256, outcome, reason=None, gate_passed=None, counts=None,
           material_sha256=None, runtime_revision=None):
    """Record the terminal outcome of one attempt; a later one for the same binding replaces it."""
    counts = {} if counts is None else counts
    _check(domain, position, binding_sha256, _review_outcome(domain, outcome, reason, counts), reason, gate_passed,
           counts, material_sha256, runtime_revision)
    with db.transaction() as con:
        # A deleted case keeps no receipts, even of an item that was running.
        if not con.execute("select 1 from cases where id=?", [int(case_id)]).fetchall():
            return
        if outcome in ("undecided", "failed"):
            # The same question ending with a locating tool unread again: counted, so that it is asked again
            # only so often. The count stays with the binding through any other unfinished end in between,
            # so it is carried in every undecided or failed receipt of the binding once it exists (also one
            # that is no review's): harmless there, and read only by `_review_outcome`.
            before = con.execute("""select counts_json from model_attempts
                where case_id=? and domain=? and position=? and binding_sha256=?""",
                [int(case_id), domain, position, binding_sha256]).fetchall()
            asked = json.loads(before[0][0]).get(_UNREAD_ASKED, 0) if before else 0
            unread = reason == "investigation_tool_failed" and bool(counts.get(_UNREAD_STAGE))
            if asked or unread:
                counts = {**counts, _UNREAD_ASKED: asked + unread}
        outcome = _review_outcome(domain, outcome, reason, counts)
        con.execute("""insert into model_attempts(case_id, domain, position, binding_sha256, outcome, reason, gate_passed,
                counts_json, material_sha256, runtime_revision, recorded_at)
            values (?,?,?,?,?,?,?,?,?,?,?)
            on conflict (case_id, domain, position, binding_sha256) do update set
                outcome=excluded.outcome, reason=excluded.reason, gate_passed=excluded.gate_passed,
                counts_json=excluded.counts_json, material_sha256=excluded.material_sha256,
                runtime_revision=excluded.runtime_revision, recorded_at=excluded.recorded_at""",
            [int(case_id), domain, position, binding_sha256, outcome, reason, gate_passed,
             json.dumps(counts, sort_keys=True, separators=(",", ":")), material_sha256, runtime_revision,
             datetime.now(timezone.utc).replace(tzinfo=None)])


def terminal(case_id, domain, position, binding_sha256):
    """The recorded outcome for this exact binding, or None."""
    rows = db.q_raw("""select outcome, reason, gate_passed, counts_json, material_sha256, runtime_revision
                       from model_attempts where case_id=? and domain=? and position=? and binding_sha256=?""",
                    [int(case_id), domain, position, binding_sha256])
    if not rows:
        return None
    [row] = rows
    # Older card attempts classified an unfinished review as a settled answer.
    # Interpret just those failures on lookup, without rewriting the old receipt.
    if row["outcome"] == "undecided" and row["reason"] in {"investigation_timeout", "investigation_unserved"}:
        row["outcome"] = "failed"
    row["counts"] = json.loads(row.pop("counts_json"))
    row["outcome"] = _review_outcome(domain, row["outcome"], row["reason"], row["counts"])
    return row


# Where a same-pair group or a trace step is asked (the same-pair and trace
# lines' locator v0): a group by its member key, a step by its canvas, anchor
# record and direction. A key changes with its members or canvas; a client
# matches the keys the graph gives now and ignores any other.
def pair_position(group_key):
    return f"group:{group_key}"


def trace_position(canvas_id, anchor_id, direction):
    if direction not in ("target", "source"):
        raise ValueError("a trace step goes to a target or comes from a source")
    return f"step:{int(canvas_id)}:{int(anchor_id)}:{direction}"


# The program's own pending codes of the same-pair and trace rules, by class. "Unfinished" is kept for
# work the background did not finish (queued, models unavailable, out of time or budget, interrupted):
# a rule that ran to its end without deciding is never unfinished (ruling of 2026-12-17). Until evidence
# shows a code's cases cannot be settled by the originals (undecidable), a rule's own pending code is
# improvable: a rule, a tool or material is missing. The final table is the advisor's.
_PAIR_TRACE = {
    "improvable": {"mixed_basis", "window_limit", "pair_original_unavailable",
                   "counts_unequal", "lone_nearby", "both_ledgers_broken", "counter_records", "order_open", "ledger_unclosed", "number_shared", "number_conflict",
                   "number_against_order", "number_out_of_time", "number_ahead", "number_reused", "number_outside_window",
                   "text_gate", "names_another", "text_points_elsewhere", "joint_payment", "reversal",
                   "several_exact_amounts", "no_exact_amount", "reverse_ambiguous", "order_unknown", "balance_share", "equal_sum_alone",
                   "destination_withdrawn", "judgment_record_gone",
                   # A unit the user overturned, or whose calibration was withdrawn, writes nothing.
                   "assessed_paused", "assessed_withdrawn"},
    "undecidable": {"event_conflict", "window_empty", "original_refuted"},
}


def _loaded():
    # The domains register their reasons when loaded.
    from . import import_queue, investigate, number_question  # noqa: F401


def classes():
    """Every reason the domains register, with its class."""
    _loaded()
    return dict(sorted(_CLASS.items()))


def ended(case_id, domains):
    """The latest ending without an adopted answer of each position of these domains,
    with its reason and class; positions since asked again are not ended."""
    _loaded()
    domains = list(domains)
    rows = db.q_raw(f"""select domain, position, outcome, reason from model_attempts
                        where case_id=? and domain in ({",".join("?" * len(domains))})
                        order by recorded_at, rowid""", [int(case_id), *domains])
    latest_rows = {(row["domain"], row["position"]): row for row in rows}
    # A stale question was not answered at all: it is asked again, not ended. A
    # stored reason this program no longer knows (renamed since) counts as unfinished.
    return [{"domain": domain, "position": position, "reason": row["reason"],
             "reason_class": _CLASS.get(row["reason"], "unfinished")}
            for (domain, position), row in sorted(latest_rows.items()) if row["outcome"] not in ("adopted", "suggested", "stale")]


def unfinished_column_review(domain, outcome, reason, pending):
    """Only an unfinished review after both judges named no field can reopen a settled column."""
    return (domain == "import" and outcome == "undecided" and pending == 1
            and reason in {"new_column_suggested", "first_abstained"})


def latest(case_id, domain, positions, *, live_plan=False):
    """The latest outcome at each position. On a live plan show a pending review
    as unfinished, retaining the judges' original reason in the attempt log."""
    positions = list(positions)
    if not positions:
        return {}
    rows = db.q_raw(f"""select position, outcome, reason,
                               try_cast(json_extract_string(try_cast(counts_json as json), '$.review_pending') as int) pending
                        from model_attempts
                        where case_id=? and domain=? and position in ({",".join("?" * len(positions))})
                        order by recorded_at, rowid""", [int(case_id), domain, *positions])
    found = {}
    for row in rows:
        outcome, reason = row["outcome"], row["reason"]
        # A first abstention already exposes the retry action and must keep
        # its original reason. Only a provisional closing choice hides it.
        if (live_plan and unfinished_column_review(domain, outcome, reason, row["pending"])
                and reason_class(reason) != "unfinished"):
            reason = "investigation_unserved"
        found[row["position"]] = outcome, reason
    return found


def outcomes(case_id, domain):
    """Count of the latest recorded outcomes per code for one case and domain."""
    rows = db.q_raw("""select outcome, count(*) as n from model_attempts where case_id=? and domain=?
                       group by outcome""", [int(case_id), domain])
    return {row["outcome"]: row["n"] for row in rows}


def delete_case(con, case_id):
    """Inside the case deletion transaction."""
    con.execute("delete from model_attempts where case_id=?", [int(case_id)])
    con.execute("delete from import_column_decisions where case_id=?", [int(case_id)])


for _kind, _codes in _PAIR_TRACE.items():
    register_reasons(_codes, kind=_kind)
