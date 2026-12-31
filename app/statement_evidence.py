"""Bind explicit, scoped statement evidence to the exact reading used for a source."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
import unicodedata

VERSION = 2
POLICY = "statement-evidence-v2"
PREVIOUS = "statement-evidence-v1"
RECEIPT_KEY = "statement_evidence"
PLAN_FLAG = "_read_statement_evidence"
REPREVIEW = "statement_evidence_repreview"
REPREVIEW_MESSAGE = "原表的计量单位、余额或冲正标志与旧预览的读法不同。请重新预览同一原件后确认。"
LABEL = "原表单位、余额与冲正标志"
DENIAL = "冲正标志明确为否，其他字段却写有冲正，仍按表内收付计入，待核"
_ACTIVE = ContextVar("statement_evidence_enabled", default=True)
_USED = ContextVar("statement_evidence_receipt", default=None)


def saved(version):
    # True selects the current reader internally. Only strict numeric
    # versions from a stored request may enable any reader.
    if type(version) is not int:
        return False
    return 1 if version == 1 else version == VERSION


def policy(mark):
    if mark is True:
        return POLICY
    if type(mark) is int and mark == 1:
        return PREVIOUS
    raise ValueError("unknown statement evidence version")


def active():
    return _ACTIVE.get()


@contextmanager
def reading(enabled):
    if enabled is None:
        yield
        return
    token = _ACTIVE.set(True if enabled is True else saved(enabled))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


@contextmanager
def recording():
    used = [False]
    token = _USED.set(used)
    try:
        yield used
    finally:
        _USED.reset(token)


def observed():
    used = _USED.get()
    if used is not None:
        used[0] = active()


def denies(text):
    # The meaning of an unexplained digit is institution-specific.
    token = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()
    return token in {"否", "未冲正", "非冲正", "未沖正", "非沖正", "n", "no"}


_CAPTION = re.compile(r"(?P<label>交易金额|发生额|金额|计量)?单位(?:为|是)?[:=]?(?:人民币)?(?P<scale>万元|千元|元)")
_AMOUNT = ("amount", "income_amt", "expense_amt")


def _caption(line, source):
    """A whole declaration, never a substring of the summary of a payment."""
    parts = [(i + 1, source._text(v)) for i, v in enumerate(line or ()) if source._cell_present(v)]
    if not 1 <= len(parts) <= 2:
        return None
    normalized = [re.sub(r"\s+", "", unicodedata.normalize("NFKC", v)).translate(source._UNIT_VARIANTS)
                  for _, v in parts]
    if len(parts) == 2 and not source._AMOUNT_UNIT_LABEL.fullmatch(normalized[0]):
        return None
    text = "".join(normalized).rstrip("。.")
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1]
    m = _CAPTION.fullmatch(text)
    if m is None:
        return None
    return m["scale"], m["label"] in {"交易金额", "发生额", "金额"}, tuple(col for col, _ in parts)


_TITLE = re.compile(r"[^0-9]{0,32}(?:流水明细|交易明细|对账单|明细表|交易流水|账户流水|收支明细)(?:表)?")
_YUAN_CELL = re.compile(r"[0-9.]\s*[元圆圓]\s*$")


def _book(row, candidates, source):
    """An unambiguous full own-side number, including any subaccount."""
    from . import account_keys
    parts = []
    for name in ("self_account", "self_card", "subaccount", "sub_account"):
        values = {source._text(source._value(row, i)) for i in candidates.get(name, ())} - {""}
        if len(values) > 1:
            return None
        if values:
            [value] = values
            if not account_keys.whole_number(value) or account_keys.masked(value):
                return None
            parts.append((name, account_keys.full_number(value)))
    return tuple(parts) if any(k in ("self_account", "self_card") for k, _ in parts) else None


class Scales:
    """One header and its registered continuation, never another member."""

    def __init__(self):
        self.header = self.names = self.claim = None
        self.carried = self.conflict = self.checking = False
        self.owner = self.possible = None

    def enter(self, rows, number, included):
        from . import table_import as source
        names = tuple(source._text(item) for item in rows[number - 1])
        claims = []
        title = False
        # Keep the search inside the previous header and a short caption
        # block. Do not borrow a declaration from a posting or an omitted row.
        lower = max(self.header or 0, number - 33)
        for pos in range(number - 1, lower, -1):
            if included is not None and pos not in included:
                title = True
                break
            line = rows[pos - 1]
            if line is None:
                title = True
                break
            if not any(source._cell_present(v) for v in line):
                continue
            caption = _caption(line, source)
            if caption is not None:
                claims.append((*caption, pos))
                continue
            words = [source._text(v) for v in line if source._cell_present(v)]
            if len(words) == 1 and _TITLE.fullmatch(words[0]):
                title = True
                continue
            if len(words) <= 2 and not claims:
                title = True
            break
        else:
            if lower and lower != self.header:
                title = True
        if claims:
            self.claim = claims[0]
            self.conflict = any(c[:2] != self.claim[:2] for c in claims)
            self.carried = False
            self.owner = None
        elif names != self.names:
            self.claim = None
            self.conflict = False
            self.carried = False
            self.owner = None
        elif self.claim is not None:
            self.carried = True
            if title:
                self.owner = False
        self.header, self.names = number, names

    def finish(self, accepted):
        # Never let a refused or ambiguous record establish ownership. Once
        # continuity breaks, a later matching number cannot restore it.
        assert self.checking
        self.checking = False
        if not accepted or not self.possible or self.owner not in (None, self.possible):
            self.owner = False
        elif not self.carried:
            self.owner = self.possible
        self.possible = None

    def apply(self, row, candidates):
        from . import table_import as source
        unit, movement_only, columns, line = self.claim
        factor = source._UNIT[unit]
        location = f"第{line}行第{'、'.join(map(str, columns))}列声明{unit}"
        fields = _AMOUNT if movement_only else (*_AMOUNT, "balance", "balance_before")
        observed()
        self.checking = True
        self.possible = _book(row, candidates, source)
        if self.conflict:
            return candidates, "unknown_unit", location + "，同一表区的计量声明不同"
        if self.carried and factor != 1 and (not self.possible or self.owner != self.possible):
            return candidates, "unknown_unit", location + "，重复表头下的本方账卡未能与上一区核对"
        currency = source._written_currency(row, candidates)
        if currency and currency != "CNY":
            return candidates, "currency_unit_conflict", location + "，与本行币种不同"
        updated = dict(candidates)
        for field in fields:
            if not candidates.get(field):
                continue
            items = []
            for item in candidates[field]:
                if item.get("unit_currency") not in (None, "", "CNY"):
                    return candidates, "currency_unit_conflict", location + "，与原列币种不同"
                stated = item.get("unit") != "元/默认基础单位"
                if field in {"balance", "balance_before"}:
                    # The registration's balance can state its own, finer
                    # unit. It cannot silently inherit a payment multiplier.
                    literal = unicodedata.normalize("NFKC", source._text(source._value(row, item)))
                    if _YUAN_CELL.search(literal):
                        if stated and item.get("factor") != 1:
                            return candidates, "conflicting_unit", location + "，余额列与原格单位冲突"
                        items.append({**item, "unit": "元", "factor": source._UNIT["元"], "unit_currency": "CNY"})
                        continue
                    if stated:
                        items.append(item)
                        continue
                if stated and item.get("factor") != factor:
                    return candidates, "conflicting_unit", location + "，与原金额列的单位不同"
                # A factor of one cancels an earlier scale. A caption alone
                # cannot fill a missing row unit or assert that the amount
                # column names CNY against an account with a different currency.
                # Keep the actual cell/header checks and the earlier reader.
                if active() is True and factor == 1:
                    items.append(item)
                    continue
                items.append({**item, "unit": unit, "factor": factor, "unit_currency": "CNY"})
            updated[field] = items
        return updated, None, location
