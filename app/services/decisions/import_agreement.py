"""Column agreement gates, historical v1 receipts and the account/name veto.

The current column-oriented queue never issues a three-vote admission.
Its evidence and wording cannot inherit a historical qualification.

The maintainer's decision of 2026-12-10: where the two first models agree above
the gate and the review model, asked the same question without their answers,
names the same column, the column is adopted as "智能映射" (`model_agreed`),
can be withdrawn in one step before the import, and the import still waits
for the user (no automatic commit). Split answers and low confidence stay
suggestions the user confirms.

The exception is opened per field, only after an independent held-out
measurement of that field found no wrong answer (`AUTO_FIELDS`, with the
measurement beside each entry). Until then every answer is a suggestion. The
program also refuses the exception where the column itself does not look like
the field (`shape_refusal`) and where the user withdrew the same column under
the same heading row before (`import_column_rejections`).
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import unicodedata

from ... import db, table_import


AGREED = "model_agreed"
PROOF_KIND = "three_vote_agreement"
SUMMARY_KIND = "summary_column_agreement"
SUMMARY_VERSION = "summary-column-v3"
# Independent held-out results for the exact v3 question, proof and runtime.
# No measurement means suggestions only. Neither AUTO_FIELDS nor a review vote
# can open this path.
SUMMARY_MEASUREMENT: dict | None = None
# field -> the held-out measurement that opened it: {"set", "questions", "wrong",
# "material"}. "material" is the material version it was measured with: a
# change of material (and so of question) closes the field until measured
# again. Empty: no field has been measured on independent held-out material
# yet. Before the first field opens, an adopted column whose region still has
# rows the field leaves undecided after the parse must fall back to a
# suggestion (not built yet; required at least for direction).
AUTO_FIELDS: dict[str, dict] = {}


# One wrong column here makes the whole source wrong (every row's side, or its
# owner): these open only on a program proof, never on three votes
# (coordinator, 2026-12-10). Account and name answers are a prefill for the
# user only, never adopted by votes: on 408 real-original questions the review
# could not tell own from counterparty by the data (coordinator, 2026-12-11).
NEVER_BY_VOTES = frozenset({"direction", "self_account", "counter_account", "self_name", "counter_name"})


def summary_gate(runtime_revision):
    """Return the gate receipt only for the independently measured runtime."""
    from . import import_columns
    entry = SUMMARY_MEASUREMENT
    if (not isinstance(entry, dict) or not isinstance(entry.get("set"), str) or not entry["set"].strip()
            or type(entry.get("questions")) is not int or entry["questions"] <= 0
            or type(entry.get("wrong")) is not int or entry["wrong"] != 0
            or entry.get("material") != import_columns.COLUMN_VERSION
            or entry.get("proof_version") != SUMMARY_VERSION
            or entry.get("threshold") != str(import_columns.THRESHOLD)
            or not isinstance(runtime_revision, str) or not re.fullmatch(r"rt-[0-9a-f]{24}", runtime_revision)
            or entry.get("runtime_revision") != runtime_revision):
        return None
    return {"threshold": entry["threshold"], "threshold_basis": "summary_column_holdout",
            "material_version": entry["material"],
            "measurement_sha256": sha256(json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}


def summary_pair(staged):
    """A prior pair still needs a live measurement to act without the user."""
    from . import gates, import_columns
    gate = staged.get("gate")
    proof, first = staged.get("proof"), staged.get("first")
    return (isinstance(gate, dict) and gate.get("material_version") == import_columns.COLUMN_VERSION
            and gate.get("threshold_basis") == "summary_column_holdout"
            and gate.get("threshold") == str(import_columns.THRESHOLD)
            and isinstance(gate.get("measurement_sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", gate["measurement_sha256"]) and staged.get("field") == "summary"
            and staged.get("kind") == "column_use_decision" and type(staged.get("version")) is int
            and staged["version"] == 1 and staged.get("basis") == "model_header_choice"
            and staged.get("admission") == "auto" and staged.get("review", False) is None
            and isinstance(staged.get("agreement"), dict) and staged["agreement"].get("admitted") is True
            and staged["agreement"].get("reason") is None
            and isinstance(proof, dict) and proof.get("kind") == SUMMARY_KIND and proof.get("version") == SUMMARY_VERSION
            and isinstance(first, list) and len(first) == len(gates.FIRST)
            and all(isinstance(answer, dict) and answer.get("model") == model and answer.get("choice") == "summary"
                    and answer.get("confidence_bucket") in ("0_75_0_90", "0_90_0_95", "ge_0_95")
                    for model, answer in zip(gates.FIRST, first)))


def summary_admitted(staged):
    """Only the exact, currently qualified pair may stand without the user."""
    return summary_pair(staged) and staged["gate"] == summary_gate(staged.get("runtime_revision"))


def _opened(field):
    # Here, not at import: the write entry loads this module before the model stack.
    from . import import_columns
    entry = AUTO_FIELDS.get(field)
    return (entry is not None and field in table_import.MODEL_COLUMN_FIELDS and field not in NEVER_BY_VOTES
            and type(entry.get("wrong")) is int and entry["wrong"] == 0
            and type(entry.get("questions")) is int and entry["questions"] > 0
            and entry.get("material") == import_columns.MATERIAL_VERSION)
# Why a staged choice stays a suggestion (`agreement.reason` of the staged decision).
REASONS = frozenset({"field_not_measured", "review_disagree", "review_abstained", "review_invalid",
                     "combined_column", "column_shape", "withdrawn_before"})

_ACCOUNT_WORDS = re.compile(r"账号|帐号|卡号|账户号|帐户号")
_NAME_WORDS = re.compile(r"户名|名称|姓名")
_CJK = re.compile(r"[一-鿿]")
_LONG_DIGITS = re.compile(r"\d{6,}")
_ONLY_DIGITS = re.compile(r"^[\d\s*xX-]{8,}$")


def switch():
    """The opened fields, for the review binding: a change asks the settled items again."""
    return ",".join(sorted(field for field in AUTO_FIELDS if _opened(field))) or "none"


def shape_refusal(field, heading, values):
    """Why the column does not look like `field`, or None. Reads the heading and
    the sampled cells only; a refusal leaves the choice a suggestion."""
    heading = table_import._norm(heading or "")
    cells = [table_import._norm(value) for value in values if value is not None and str(value).strip()]
    if field in ("self_name", "counter_name", "self_account", "counter_account"):
        if _ACCOUNT_WORDS.search(heading) and _NAME_WORDS.search(heading):
            return "combined_column"
        if any(_LONG_DIGITS.search(cell) and _CJK.search(cell) for cell in cells):
            return "combined_column"
    if not cells:
        return "column_shape"
    half = len(cells) / 2
    if field in ("self_name", "counter_name") and sum(bool(_ONLY_DIGITS.match(cell)) for cell in cells) > half:
        return "column_shape"
    if field in ("self_account", "counter_account") and sum(bool(_CJK.search(cell)) for cell in cells) > half:
        return "column_shape"
    if field == "direction" and any(cell not in table_import._IN and cell not in table_import._OUT for cell in cells):
        return "column_shape"
    return None


# The shape veto (coordinator, 2026-12-11, from the measurement line's 408
# real-original questions with the answer heading hidden: the review alone
# cannot tell own from counterparty accounts or names by their data). Before an
# account or name answer is staged, the answer column's whole content must look
# like the field; otherwise the answer is not offered at all. Thresholds as the
# measurement line measured them; fewer than five written rows cannot be judged
# and are not offered either. Cells are compared after NFKC and trimming, so
# full-width and padded copies of one value count once. Direction keeps its own gate.
SHAPED = frozenset({"self_account", "counter_account", "self_name", "counter_name"})
SHAPE_ROWS = 5
_DIGIT = re.compile(r"[0-9]")
_DIGITS_ONLY = re.compile(r"[0-9]+")


def field_shape(field, texts):
    """Whether a column's written cells look like `field`: "fits", "misfits" or "too_few" (fewer than five)."""
    cells = [unicodedata.normalize("NFKC", str(text)).strip() for text in texts if text is not None]
    cells = [cell for cell in cells if cell]
    if len(cells) < SHAPE_ROWS:
        return "too_few"
    written, distinct = len(cells), len(set(cells))
    few = distinct <= max(3, written * 0.05)
    many = distinct >= written * 0.30
    if field in ("self_account", "counter_account"):
        digits = sum(bool(_DIGITS_ONLY.fullmatch(cell)) for cell in cells)
        fits = digits >= written * 0.95 and (few if field == "self_account" else many)
    elif field in ("self_name", "counter_name"):
        numbered = sum(bool(_DIGIT.search(cell)) for cell in cells)
        fits = numbered <= written * 0.05 and (few if field == "self_name" else many)
    elif field == "direction":
        fits = few
    else:
        raise ValueError("no shape for this field")
    return "fits" if fits else "misfits"


def withdrawn(header_sha256, field, column):
    """Whether the user withdrew this column use under this heading row on this machine."""
    if not header_sha256:
        return False
    return bool(db.q_raw("""select 1 from import_column_rejections
                            where header_sha256=? and field=? and column_number=?""", [header_sha256, field, column]))


def withdraw(header_sha256, field, column):
    """Remember a withdrawal (digests only), in the caller's transaction."""
    if header_sha256:
        db.x("""insert into import_column_rejections(header_sha256, field, column_number, rejected_at)
                values (?,?,?,?) on conflict (header_sha256, field, column_number) do update
                set rejected_at=excluded.rejected_at""",
             [header_sha256, field, column, datetime.now(timezone.utc).replace(tzinfo=None)])


def refusal(field, agreement, heading, values, header_sha256, column):
    """Why a staged choice is not adopted without the user, or None.
    `agreement` is the unanimity gate's (passed, reason)."""
    if not _opened(field):
        return "field_not_measured"
    passed, reason = agreement
    if not passed:
        return reason or "review_invalid"
    if (shape := shape_refusal(field, heading, values)) is not None:
        return shape
    if withdrawn(header_sha256, field, column):
        return "withdrawn_before"
    return None


def current(staged, *, ready=True):
    """The staged decision as it stands now: an agreed column the field's switch
    no longer opens, or that the user has since withdrawn under the same
    heading row, is a suggestion again. The original cannot change under one
    preview revision, so the shape check made at staging still holds."""
    if staged.get("field") == "summary" and staged.get("admission") == "auto":
        if not ready or not summary_admitted(staged):
            reason = "field_not_measured"
        elif withdrawn(staged.get("header_sha256"), "summary", staged["column"]):
            reason = "withdrawn_before"
        else:
            return staged
        from . import import_columns
        return {**staged, "proof": {"kind": "none"}, "admission": "confirm_required",
                "gate": {"threshold": str(import_columns.THRESHOLD), "threshold_basis": "suggestion_only_unmeasured",
                         "material_version": import_columns.COLUMN_VERSION},
                "agreement": {"admitted": False, "reason": reason}}
    if staged.get("proof", {}).get("kind") != PROOF_KIND or staged.get("admission") != "auto":
        return staged
    if _opened(staged["field"]) and not withdrawn(staged.get("header_sha256"), staged["field"], staged["column"]):
        return staged
    reason = "field_not_measured" if not _opened(staged["field"]) else "withdrawn_before"
    return {**staged, "proof": {"kind": "none"}, "admission": "confirm_required",
            "agreement": {"admitted": False, "reason": reason}}


def opened(field):
    """Whether three agreeing votes may adopt `field` now."""
    return _opened(field)
