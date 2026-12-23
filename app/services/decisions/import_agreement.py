"""Column agreement gates, historical v1 receipts and the account/name veto.

The current column-oriented queue never issues a three-vote admission, and a
three-vote receipt no longer adopts anything: AGENTS.md requires every new
column decision to be proved against the whole column. A historical receipt
(`three_vote_agreement`) stays readable: staged beside a preview it is shown as
a suggestion the user confirms (`historical_receipt`); already read into an
import session it is replayed as `model_agreed` and the user can
still withdraw it before the import.

The only model agreement that may still enter without the user is a measured
first-pair agreement on the entire summary column (`SUMMARY_MEASUREMENT`).
The program refuses a column that does not look like its field
(`shape_refusal`, `field_shape`) and a column the user withdrew under the same
heading row before (`import_column_rejections`).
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
# Independent held-out results for the exact current question, proof and runtime.
# No measurement means suggestions only. Neither AUTO_FIELDS nor a review vote
# can open this path.
SUMMARY_MEASUREMENT: dict | None = None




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


# Why a staged choice stays a suggestion (`agreement.reason` of the staged decision).
REASONS = frozenset({"field_not_measured", "review_disagree", "review_abstained", "review_invalid",
                     "combined_column", "column_shape", "withdrawn_before", "historical_receipt",
                     "first_vote_unmeasured", "confidence_below_gate"})

_ACCOUNT_WORDS = re.compile(r"账号|帐号|卡号|账户号|帐户号")
_NAME_WORDS = re.compile(r"户名|名称|姓名")
_CJK = re.compile(r"[一-鿿]")
_LONG_DIGITS = re.compile(r"\d{6,}")
_ONLY_DIGITS = re.compile(r"^[\d\s*xX-]{8,}$")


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


def suggested(staged, reason):
    """The same choice without its authority to enter unaided: a suggestion for the user."""
    from . import import_columns
    gate = {"threshold": str(import_columns.THRESHOLD), "threshold_basis": "suggestion_only_unmeasured",
            "material_version": import_columns.COLUMN_VERSION}
    if binding := staged.get("gate", {}).get("investigation_binding"):
        gate["investigation_binding"] = binding
    return {**staged, "proof": {"kind": "none"}, "admission": "confirm_required", "gate": gate,
            "agreement": {"admitted": False, "reason": reason}}


def current(staged, *, ready=True):
    """The staged decision as it stands now: a summary agreement whose
    measurement no longer qualifies, or that the user has since withdrawn
    under the same heading row, and every historical three-vote receipt, is a
    suggestion. The original cannot change under one preview revision, so the
    shape check made at staging still holds."""
    if (staged.get("proof") or {}).get("kind") == "assessed_column" and staged.get("admission") == "auto":
        from . import import_assessed
        if withdrawn(staged.get("header_sha256"), staged["field"], staged["column"]):
            return suggested(staged, "withdrawn_before")
        return staged if import_assessed.unit_entry(staged) else suggested(staged, "first_vote_unmeasured")
    if staged.get("field") == "summary" and staged.get("admission") == "auto":
        if not ready or not summary_admitted(staged):
            reason = "field_not_measured"
        elif withdrawn(staged.get("header_sha256"), "summary", staged["column"]):
            reason = "withdrawn_before"
        else:
            return staged
        return suggested(staged, reason)
    if staged.get("proof", {}).get("kind") != PROOF_KIND or staged.get("admission") != "auto":
        return staged
    # A historical three-vote receipt is read, never adopted again.
    return {**staged, "proof": {"kind": "none"}, "admission": "confirm_required",
            "agreement": {"admitted": False, "reason": "historical_receipt"}}
