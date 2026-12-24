"""Check one proposed column against its entire original region.

A balance chain cannot establish its first movement. For a direction flag
we additionally require an explicit pre-book balance on *every* posting.
Even a proved column stays a suggestion until independently measured.
"""
import json
import re
from decimal import localcontext
from typing import NamedTuple

from ... import (balance_chain, table_contracts, table_import)
from ..cases import ServiceError
from . import evidence_import, import_columns


# Recorded with each proof; a change of what counts as proof changes it.
PROOF_VERSION = "import-proofs-v3"
DIRECTION_CONFLICT = "direction_balance_conflict"
AUTO, CONFIRM = "auto", "confirm_required"
NONE = "none"
KINDS = frozenset({"balance_sign_agreement", "balance_group_chain", NONE})
# Whole-column proofs that admit a model column use without the user
# (`model_verified`). An allow-list: a proof kind not named here, including the
# direction kinds above, leaves the choice a suggestion. Empty until a field's
# whole-column proof and its held-out measurement are in.
WHOLE_COLUMN_KINDS: frozenset = frozenset()
REASONS = frozenset({"not_provable_field", "proof_not_available", DIRECTION_CONFLICT})
_PROVABLE = frozenset({"direction", "self_account"})
_BINDING = frozenset({"import_id", "revision", "member_path", "header_row", "readings"})


class Stale(Exception):
    """The binding no longer names the current preview of its import."""


class Unreadable(Exception):
    """The original the binding names cannot be read."""


class Proof(NamedTuple):
    """`kind` is one of KINDS; `admission` is AUTO only with a kind other than `none`.

    `reason` is a code of REASONS for `none`, else None. `counts` holds named
    non-negative row and group counts, never a cell's content.
    """
    kind: str
    admission: str
    reason: str | None
    counts: dict
    version: str


# Exclude other-party and generic transaction flags, numeric codes, signed
# or split amounts, credit-card layouts, extra units and competing columns.
_OWN_FLAG = re.compile(r"(?:本账|本方|本账户)(借贷|收支|收付)(?:方向|标记|标志|标识)")
_WORDS = {"借贷": {"借", "贷", "借方", "贷方", "借记", "贷记"},
          "收支": {"收", "支", "收入", "支出", "入账", "出账"},
          "收付": {"收", "付", "收款", "付款"}}
_REQUIRED = {"trade_time", "self_account", "currency", "amount", "balance_before", "balance"}


def direction_heading(heading):
    return _OWN_FLAG.fullmatch(heading.strip()) is not None


_NUMBERED_ROLE = re.compile(
    r"(?:交易|办理|受理|操作|登记|发起|记账|经办|营业|所属|开户|支付|业务|分支)*"
    r"(?:机构|柜员|网点|行员|终端|交易|业务)(?:编号|号码|号|编码|代码|代号|码|标识)")
def _movement(region, roles, column, flag, index):
    money = []
    for role in ("amount", "balance_before", "balance"):
        text = region.cells[roles[role]][index]
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", text or ""):
            return None
        value, error = table_import._money(text, {"factor": 1})
        if error or value is None:
            return None
        money.append(value)
    amount, before, after = money
    marker = table_import._enum(region.cells[column][index])
    if not amount or marker not in _WORDS[flag[1]]:
        return None
    step = "up" if marker in table_import._IN else "down" if marker in table_import._OUT else None
    if not step:
        return None
    with localcontext() as context:
        context.prec = 50
        movement = after - before
    if movement == (amount.copy_negate() if step == "up" else amount):
        return DIRECTION_CONFLICT
    if movement != (amount if step == "up" else amount.copy_negate()):
        return None
    return before, after, step


def _direction(region, column, last):
    flag = _OWN_FLAG.fullmatch(region.headings.get(column, "").strip())
    roles = {field: index for index, field in region.decided.items()}
    if (not flag or column in region.decided or region.outside
            or set(region.headings) != {*region.decided, column} or len(roles) != len(region.decided)
            or not _REQUIRED <= roles.keys() <= _REQUIRED | {"counter_account"}
            or region.headings[roles["balance_before"]] not in table_contracts.BEFORE_HEADERS
            or not balance_chain.eligible_heading(region.headings[roles["balance"]])
            or not region.headings[roles["balance"]].isalpha()
            or region.headings[roles["amount"]] not in {"金额", "交易金额"}
            or region.headings[roles["trade_time"]] != "交易时间"
            or region.headings[roles["self_account"]] not in {"本方账号", "交易账号", "账号"}):
        return None
    rows = region.rows
    # A single signed contradiction is decisive even on a one-way
    # statement or when a different row makes a positive proof impossible.
    movements = [_movement(region, roles, column, flag, i) for i in range(len(rows))]
    if DIRECTION_CONFLICT in movements:
        return DIRECTION_CONFLICT
    if (None in movements or len(rows) < 3 or len(rows) != last - region.header_row
            or any(row != i for i, row in enumerate(rows, region.header_row + 1))
            or region.chain or region.segments != 1 or region.doubted or region.timed != len(rows) - 1
            or not region.steps or set(region.steps.values()) != {"up", "down"}):
        return None
    owner = set(region.cells[roles["self_account"]])
    currency = set(region.cells[roles["currency"]])
    if (len(owner) != 1 or not (account := next(iter(owner))) or not account.isascii()
            or not account.isdecimal() or not account.strip("0") or len(currency) != 1
            or not currency <= table_import._ISO_CURRENCIES):
        return None
    # Use exact whole-second wall clocks only. Midnight may be a date
    # without a time. Ties and mixed clock bases give no order evidence.
    clocks = region.cells[roles["trade_time"]]
    if any(not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", stamp or "")
           or stamp.endswith("00:00:00") or table_import._time(stamp) is None for stamp in clocks):
        return None
    order = range(len(rows)) if clocks[0] < clocks[-1] else reversed(range(len(rows)))
    previous = prior_time = None
    credits = 0
    for i in order:
        if prior_time is not None and clocks[i] <= prior_time:
            return None
        before, after, step = movements[i]
        if (previous is not None and (before != previous or region.steps.get(rows[i]) != step)
                or previous is None and rows[i] in region.steps):
            return None
        credits += step == "up"
        previous, prior_time = after, clocks[i]
    return {"rows": len(rows), "segments": 1, "linked_rows": len(rows) - 1,
            "credits": credits, "debits": len(rows) - credits}


def prove(case_id, binding, field, column):
    """Check the active preview, original bytes, parser readings and physical region."""
    from .. import import_column_decision, import_ready_evidence, imports

    if field not in import_columns.FIELDS:
        raise ValueError("no column proof for this field")
    if type(case_id) is not int or type(column) is not int or column < 1 or not isinstance(binding, dict) \
            or not _BINDING <= binding.keys():
        raise ValueError("a column proof needs a case, a bound table region and a physical column")
    reason = "proof_not_available" if field in _PROVABLE else "not_provable_field"
    pending = Proof(NONE, CONFIRM, reason, {}, PROOF_VERSION)
    if (field != "direction" or type(binding.get("region_last_row")) is not int
            or type(binding["header_row"]) is not int or not binding.get("source_sha256")):
        return pending
    try:
        session = imports._session(case_id, binding["import_id"])
        manifest = import_ready_evidence.require_revision(session, binding["revision"])
        request = json.loads(session["request_json"])
        if (session["sha256"] != binding["source_sha256"]
                or binding["readings"] != (request.get(imports.READINGS_KEY) or {})):
            raise Stale()
        members = manifest.get("layout_members", ())
        if (session["mode"] != "B" or session["suffix"] not in {".csv", ".tsv", ".txt"}
                or request.get("_table_overrides") or request.get(import_column_decision.KEY)
                or len(members) != 1 or members[0]["scope"]["header_rows"] != [binding["header_row"]]
                or members[0]["scope"]["member_path"] != binding["member_path"]
                or members[0]["scope"]["source_rows"] != binding["region_last_row"]):
            return pending
        region = evidence_import._read({**binding, "case_id": case_id, "preview_revision": binding["revision"]})
        counts = _direction(region, column, binding["region_last_row"])
        if counts is None:
            return pending
        # Cached evidence is keyed by the registered digest. Check that the
        # original still has those bytes even when the read hit the cache.
        imports._source(session)
        import_ready_evidence.require_revision(imports._session(case_id, binding["import_id"]), binding["revision"])
    except ServiceError:
        raise Stale() from None
    except evidence_import.Unavailable as exc:
        if exc.args == ("stale",):
            raise Stale() from None
        raise Unreadable() from None
    if counts == DIRECTION_CONFLICT:
        return pending._replace(reason=DIRECTION_CONFLICT)
    return Proof("balance_sign_agreement", CONFIRM, None, counts, PROOF_VERSION)
