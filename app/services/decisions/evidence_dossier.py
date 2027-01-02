"""The material and the final answer's scope of a question about whole ledger rows (same pair, trace).

The first answers and the review read one text: each table region once with its original headings and the use
each column was registered with at import, then every record of the question with its original values, then the
program's complete competition. A registered use is a settled fact of the question (which column writes the own
account, which the other end's): the models judge only the step that is left. A column without a registered use
is shown as undecided, never guessed.

`compare` puts two of those rows side by side by use, and `divergence` says, after the blind answer only, in
which cells the records two first answers chose differ.
"""
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from os.path import commonprefix
import re
from typing import NamedTuple
import unicodedata

from . import evidence, shown_text
from . import evidence as _limits
from .evidence import OriginalCells, Unavailable
from .evidence_pair import _VALUE_CHARS, LIST, ArgumentError, Record, _fit, _heading, _show, _span, originals

UNDECIDED = "未定"
# The registered uses, as the models read them. A use without a name here is shown by its registered code.
USES = {
    "self_account": "本方账号", "self_card": "本方卡号", "self_name": "本方户名", "self_bank": "本方开户行",
    "counter_account": "对方账号", "counter_card": "对方卡号", "counter_name": "对方户名",
    "counter_bank": "对方开户行", "counter_bank_name": "对方开户行",
    "payer_account": "付款账号", "payer_card": "付款卡号", "payer_name": "付款户名", "payer_bank": "付款开户行",
    "payee_account": "收款账号", "payee_card": "收款卡号", "payee_name": "收款户名", "payee_bank": "收款开户行",
    "trade_time": "交易时间", "time_part": "交易时分秒", "direction": "收付方向", "amount": "金额",
    "income_amt": "收入金额", "expense_amt": "支出金额", "currency": "币种", "balance": "余额",
    "trade_no": "流水号", "voucher_reference": "凭证号", "voucher_type": "凭证种类", "posting_order": "记账序号",
    "summary": "摘要", "remark": "备注", "channel": "渠道", "status": "状态", "transaction_type": "交易类型",
}
_FACTS = "每列的用途在导入时已登记，是已定事实，不必再判。写“未定”的列没有登记用途。"
# What the dossier says of the text it does and does not show (`shown_text`).
_HIDDEN = f"与本题无关的文字格（摘要、备注、户名、文件名等）不展示，记作{shown_text.MARK}。"
_QUOTED = "本题展示这些用途的原文：{uses}。" + shown_text.PREFACE + f"其余文字格不展示，记作{shown_text.MARK}。"
# The name cells of two rows compared by the program: the words a dossier gives, never the names themselves.
_NAME_WORDS = {"same": "相同", "equal": "相同", "differ": "不同", "open": "不能比"}
NOT_WRITTEN, NO_HOLDER = "未写", "不能比"
# The free texts an answer may cite by cell. Every other cell follows from a reason code and a record.
_TEXT_USES = frozenset({"summary", "remark"})
MAX_CELL_CODES = 24


class Row(NamedTuple):
    """One record of a question: its code, what the program registered of it, and its original cells."""
    code: str
    # "付方账本"/"收方账本", or the record's part in the question ("到账", "候选出账").
    part: str
    record: Record
    member: str
    sheet: str | None
    header_row: int
    line: int
    # (column, heading as written, value as written: None a missing cell, "" an empty one, uses) per column.
    cells: tuple


def rows(case_id, records, codes, parts):
    """The question's records reread from their originals, in the given order. Unavailable when one cannot be."""
    found = originals(case_id, records, allow_document_header=True)
    if not found:
        raise Unavailable("source_unavailable")
    regions = _registered(case_id, found.values())
    result = []
    for record, code, part in zip(records, codes, parts, strict=True):
        entry, _cells, raw = found[int(record.id)]
        uses = regions[_region(entry)]
        result.append(Row(code, part, record, entry["member_path"], entry["sheet"], int(entry["header_scope"]),
                          int(entry["source_row"]),
                          tuple((column, heading, value, uses.get(column, ())) for column, heading, value in raw)))
    return tuple(result)


def _region(entry):
    return entry["source_id"], entry["member_path"], str(entry["header_scope"])


def _registered(case_id, found):
    """{table region: {column: uses}}. A row may stop before the last columns: a missing cell is a missing value,
    its column keeps the use it was registered with."""
    from .. import trace_review

    regions, layouts = {}, {}
    for entry, cells, _raw in found:
        uses = regions.setdefault(_region(entry), {})
        for cell in cells:
            if cell["fields"]:
                uses[cell["column"]] = tuple(cell["fields"])
        layouts.setdefault(_region(entry), entry)
    for region, entry in layouts.items():
        # Exactly the roles the original cells were read with (`trace_review._original_cells`).
        named = {}
        for item in trace_review._original_layout(case_id, entry)[1]:
            manual = item.get("field") in trace_review.ACCOUNT_CARD_FIELDS and item.get("basis") == "manual_override"
            if item.get("column_index") and str(item.get("header_row")) == region[2] and not manual:
                named.setdefault(int(item["column_index"]), []).append(item["field"])
        for column, fields in named.items():
            regions[region].setdefault(column, tuple(dict.fromkeys(fields)))
    return regions


def _use(uses):
    return "、".join(dict.fromkeys(USES.get(use, use) for use in uses)) or UNDECIDED


# The uses whose text a question may declare itself to be about: a remark and a name. A number, an amount or
# a time is never "text" (`shown_text.by_use` reads those by their shape).
TEXT_USES = frozenset({"summary", "remark", "self_name", "counter_name", "payer_name", "payee_name"})
# Where a dossier lists the declared uses by their codes, so that a question's tools can be held to them.
_DECLARED = "展示原文的用途代码"
# Each declared use in two letters, for a question's version (`card_queue.question_version`), which a
# calibration names and which has a fixed room.
_USE_MARKS = {"summary": "su", "remark": "re", "self_name": "on", "counter_name": "cn", "payer_name": "pn",
              "payee_name": "en"}


def text_mark(uses):
    """The declared uses as one short part of a question's version: "" when none is declared."""
    found = text_uses(uses)
    return "text=" + ".".join(sorted(_USE_MARKS[use] for use in found)) if found else ""


def text_uses(uses):
    """The declared uses, checked: registered text uses only."""
    found = tuple(sorted(set(uses))) if isinstance(uses, (list, tuple, set, frozenset)) else None
    if found is None or any(type(use) is not str or use not in TEXT_USES for use in found):
        raise ValueError("a question declares the text of registered text uses only")
    return found


def declared(dossier):
    """The uses a built dossier declares; () for one that is over budget and has no text."""
    return tuple(json.loads(dossier.text).get(_DECLARED, ())) if dossier.text else ()


def _spelled(options):
    """A question's options as no shown cell may spell them: their codes and their wording."""
    return (*options, *options.values()) if isinstance(options, Mapping) else tuple(options)


def _named(text, options=()):
    """A file's or sheet's name as the dossier lists it: only where it cannot carry words."""
    return None if text is None else shown_text.loose(text, options)


def _text(version, head, found, rivals, *, registered_only, evidence_uses=(), names=(), options=()):
    tables, shown = {}, {}
    for row in found:
        # A column every row of a region leaves unregistered may be left out; its number is always given.
        kept = [cell for cell in row.cells if cell[3] or not registered_only]
        columns = [[column, heading, _use(uses)] for column, heading, _value, uses in kept]
        omitted = [cell[0] for cell in row.cells if not cell[3]] if registered_only else []
        # Two regions are one table by what their originals write, whatever of it is shown.
        key = evidence._dump([row.record.source[0], row.member, row.header_row, columns, omitted])
        listed = [[column, None if heading is None else shown_text.kept(heading, options)[0], use]
                  for column, heading, use in columns]
        name, _table = tables.setdefault(key, (f"T{len(tables) + 1}", {
            "成员": _named(row.member, options), "工作表": _named(row.sheet, options), "表头行": row.header_row,
            "列号、原表头、用途": listed, **({"未列出的列号": omitted} if omitted else {})}))
        shown[row.code] = {"表": name, "原行": row.line, "侧别": row.part,
                           "收付": {"out": "支出", "in": "收入"}.get(row.record.way, "不明"),
                           "按列顺序的原值": [shown_text.by_use(cell[2], cell[3], evidence=evidence_uses,
                                                            options=options)[0] for cell in kept]}
    said = (_QUOTED.format(uses="、".join(dict.fromkeys(USES[use] for use in sorted(evidence_uses))))
            if evidence_uses else _HIDDEN)
    by_code = {row.code: row for row in found}
    compared = [{"记录": [left, right], **names_compared(by_code[left], by_code[right])} for left, right in names]
    return evidence._dump({"版本": version, "已定事实": _FACTS, "原文展示": said,
                           **({_DECLARED: sorted(evidence_uses)} if evidence_uses else {}), **head,
                           "表": dict(tables.values()), "记录": shown,
                           **({"户名对照（程序比对，只作事实，不能单凭它认定同笔）": compared} if compared else {}),
                           "竞争清单": [{"代码": code, "说明": sentence} for code, sentence in rivals.items()]})


def _name_set(cells):
    """(the different names the cells write, folded by NFKC and trimmed; whether one of them is a placeholder
    or not written in full)."""
    from ... import counterparty

    values = [value for _column, _heading, value in cells]
    doubtful = any(counterparty.is_placeholder(value, name=True) or "*" in value or "＊" in value for value in values)
    return {unicodedata.normalize("NFKC", value).strip() for value in values}, doubtful


def names_compared(left, right):
    """What the program finds comparing the two rows' name cells, per end of the transfer: {"付款户名": word,
    "收款户名": word}. Each end's name is written by one row as its other party and by the other row as its own
    holder: "相同" when the two write the same name after NFKC folding and trimming (nothing nearer counts),
    "不同" when each writes one name and they differ, "未写" when the row that names its other party writes
    none, "不能比" when a name is a placeholder or not written in full, a row writes several different names
    for one end, the holder's own name is missing, or a direction is unknown. Two rows of one ledger are
    compared from that ledger's side (本方户名, 对方户名). Never the names themselves."""
    ends = not _one_ledger(left.record, right.record)
    labels = ("付款户名", "收款户名") if ends else ("本方户名", "对方户名")
    if ends and not {left.record.way, right.record.way} <= {"in", "out"}:
        # Which end a row writes cannot be told: nothing is compared, and nothing is called unwritten.
        return dict.fromkeys(labels, NO_HOLDER)
    ours, theirs = _aligned(left, ends), _aligned(right, ends)
    words = {}
    for end, key, label in zip(("payer", "payee"), ("payer_name", "payee_name") if ends else ("self_name", "counter_name"),
                               labels):
        mine, other = ours.get(key, []), theirs.get(key, [])
        if ends:
            # The row on this end holds the name as its own; the row on the other end writes it as its party.
            holder, writer = (mine, other) if _on_end(left.record, end) else (other, mine)
            if not writer:
                words[label] = NOT_WRITTEN
                continue
            if not holder:
                words[label] = NO_HOLDER
                continue
        elif not mine or not other:
            # A name written under a transfer's end (付款户名) by a row whose direction is not known cannot be
            # placed on this ledger's side: nothing is called unwritten on its account.
            unplaced = any(key in found for found in (ours, theirs) for key in ("payer_name", "payee_name"))
            words[label] = NO_HOLDER if unplaced else NOT_WRITTEN
            continue
        (first, doubt), (second, other_doubt) = _name_set(mine), _name_set(other)
        if doubt or other_doubt:
            words[label] = NO_HOLDER
        elif first == second:
            words[label] = "相同"
        else:
            words[label] = "不同" if len(first) == len(second) == 1 else NO_HOLDER
    return words


def _on_end(record, end):
    """Whether the record's own ledger stands on this end of the transfer."""
    return {"out": "payer", "in": "payee"}.get(record.way) == end


def build(version, head, found, rivals, options, *, evidence=(), names=()):
    """The `evidence.Dossier` of one question. Too long with every column, it keeps the registered columns and
    names the others; still too long, the question is over budget. No record and no rival is ever cut.

    `evidence` names the registered uses whose text this question is about (`TEXT_USES`): none by default,
    so a caller that says nothing shows no remark and no name. It is part of the text, so one form's digest
    is never another's, and it is listed by code (`declared`) so the question's tools can be held to it.
    `names` are pairs of record codes whose name cells the program compares (`names_compared`). A cell may be
    cited only where its own text is shown."""
    uses = frozenset(text_uses(evidence))
    if any(left not in {row.code for row in found} or right not in {row.code for row in found}
           for left, right in names):
        raise ValueError("a dossier compares the names of records it holds")
    records = {row.code: tuple(row.record.source) for row in found}
    spelled = _spelled(options)

    def done(text, over=None, registered_only=False):
        refs = {**records, **_cell_codes(found, registered_only, uses, spelled)}
        return _limits.Dossier(version, None if over else text, refs, tuple(rivals),
                               sha256(text.encode("utf-8")).hexdigest(), over)

    shown = dict(evidence_uses=uses, names=tuple(names), options=spelled)
    text = _text(version, head, found, rivals, registered_only=False, **shown)
    if len(found) > _limits.DOSSIER_RECORDS:
        return done(text, "rows")
    room = _limits.DOSSIER_CHARS - len(_limits._dump(options))
    if len(text) > room:
        text = _text(version, head, found, rivals, registered_only=True, **shown)
        return done(text, None if len(text) <= room else "chars", registered_only=True)
    return done(text)


def omitted(found, evidence, options=()):
    """The cells ("R2C7") of a question's rows whose text the question is about and that were left out for a
    sentence about the review or for spelling one of the question's `options` (`shown_text.kept`), as `build`
    left them out. The domain's own check must refuse to settle anything from such a cell, whatever a model
    answers: what was not shown is no evidence."""
    uses, spelled = frozenset(text_uses(evidence)), _spelled(options)
    return tuple(f"{row.code}C{column}" for row in found for column, _heading, value, cell_uses in row.cells
                 if value is not None and shown_text.by_use(value, cell_uses, evidence=uses, options=spelled)[1])


def _cell_codes(found, registered_only, evidence_uses=frozenset(), options=()):
    """Codes ("R2C10") of the shown, filled free-text cells, then of the undecided ones while the list is short.
    A cell whose own text the dossier does not show (a marker stands for it) has no code: an answer cannot
    stand on text its model never read."""
    def codes(wanted):
        return {f"{row.code}C{column}": (*row.record.source, column) for row in found
                for column, _heading, value, uses in row.cells
                if value is not None and str(value).strip() and wanted(uses)
                and shown_text.by_use(value, uses, evidence=evidence_uses, options=options)[0] == value}

    texts = codes(lambda uses: bool(_TEXT_USES.intersection(uses)))
    undecided = {} if registered_only else codes(lambda uses: not uses)
    if len(texts) > MAX_CELL_CODES:
        return {}
    return {**texts, **undecided} if len(texts) + len(undecided) <= MAX_CELL_CODES else texts


# A witness that rereads whole rows cites them as records; every other one cites the cells it showed.
_WHOLE_ROWS = frozenset({"route_bounds"})


class Inquiry(NamedTuple):
    """What `card_queue` needs to ask with a structured final answer (`trace_counterparty.Prepared`'s shape)."""
    dossier: evidence.Dossier
    # An `investigate.VerdictSpec`.
    spec: object
    # The tools whose result shows the answer's records from their originals.
    witnesses: tuple[str, ...]

    def cites_original(self, verdict, reads):
        """Whether this review itself reread, through a witness tool, every record its answer stands on or cites
        to exclude a rival. A comparison counts only for the rows whose cell values it showed."""
        if verdict is None:
            return False
        cited = {*verdict.basis, *(code for _rival, _why, refs in verdict.excluded for code in refs)}
        needed = {self.dossier.refs[code][:2] for code in cited}
        seen = {tuple(place[:2]) for name, _digest, places in reads if name in self.witnesses for place in places
                if len(place) == 3 or name in _WHOLE_ROWS}
        return bool(needed) and needed <= seen


# --- two rows side by side ------------------------------------------------------------------------------------

# An account and a card column of one end write the same party's number in two ways: they are read together.
_ENDS = {"account": "number", "card": "number", "name": "name", "bank": "bank", "bank_name": "bank"}
_SIDES = {"self": "本方", "counter": "对方", "payer": "付款", "payee": "收款"}
_KIND_NAMES = {"number": "账号或卡号", "name": "户名", "bank": "开户行"}
_MONEY = frozenset({"amount", "income_amt", "expense_amt"})
_TIME = frozenset({"trade_time", "time_part"})
# What each ledger writes from its own side: two ledgers of one transfer differ here by nature, two rows of
# one ledger do not.
_OWN = frozenset({"direction", "balance", "posting_order"})


def _frame(use, way, ends):
    """The use both rows are aligned by: the transfer's two ends across ledgers, own and other side within one."""
    if use in _MONEY:
        return "amount"
    if use in _TIME:
        return "trade_time"
    side, _, kind = use.partition("_")
    if kind not in _ENDS or side not in _SIDES:
        return use
    kind = _ENDS[kind]
    if way not in ("in", "out"):
        return f"{side}_{kind}"
    own, other = ("payer", "payee") if way == "out" else ("payee", "payer")
    turned = {"self": own, "counter": other} if ends else {own: "self", other: "counter"}
    return f"{turned.get(side, side)}_{kind}"


def _aligned(row, ends):
    """{aligned use: [(column, heading, value), ...]} of the filled cells, undecided columns by their heading."""
    found = {}
    for column, heading, value, uses in row.cells:
        if value is None or not str(value).strip():
            continue
        keys = {_frame(use, row.record.way, ends) for use in uses} or {("列", str(heading or "").strip())}
        for key in keys:
            found.setdefault(key, []).append((column, heading, str(value)))
    return found


def _plain(cells):
    return [unicodedata.normalize("NFKC", value).strip() for _column, _heading, value in cells]


def _same_figure(left, right):
    try:
        return Decimal(left) == Decimal(right)
    except InvalidOperation:
        return False


def _party(record, side):
    """The account the program registered for one end of a record, "" when it registered none."""
    if side in ("self", "counter"):
        return (record.account if side == "self" else record.counterpart) or ""
    if record.way not in ("in", "out"):
        return ""
    return (record.account if (side == "payer") == (record.way == "out") else record.counterpart) or ""


_TWO_ACCOUNTS = "登记为两个账户"
_CROSSED = re.compile(r"[0-9][Xx]{2,}[0-9]")


def _unfinished(value):
    """A number its book did not write in full: masked with stars or X, or in scientific notation."""
    from ... import account_keys

    text = unicodedata.normalize("NFKC", value)
    return bool("*" in text or _CROSSED.search(text) or account_keys.partial_number(value))


def _numbers(side, exact, ours, theirs, left, right):
    """One end's account and card numbers. One number found in both rows agrees, in whichever column it is
    written. Two numbers differ only when both rows write that end in the same kind of column: an account beside a
    card says nothing. A number not written in full, or a placeholder, neither agrees nor differs."""
    from ... import account_keys, counterparty

    def usable(row, cells):
        """{"account"/"card": the full numbers written in columns of that use}. A column headed as a card number
        alone may be registered as the account the table names its party by: it still writes cards."""
        kinds, uses = {}, {column: fields for column, _heading, _value, fields in row.cells}
        for column, heading, value in cells:
            text = unicodedata.normalize("NFKC", value).strip()
            if _unfinished(value) or account_keys.unusable_identifier(value) or counterparty.is_placeholder(text):
                continue
            # Under a grouped heading the last level names the column.
            named = "".join(str(heading or "").rpartition("·")[2].split())
            card = "卡号" in named and not re.search("[账帐]", named)
            for use in uses[column]:
                if use.partition("_")[2] in ("account", "card"):
                    kinds.setdefault("card" if card else use.partition("_")[2], {})[
                        account_keys.spelling_key(value) or text] = value
        return kinds

    first, second = usable(left, ours), usable(right, theirs)
    registered = _party(left.record, side), _party(right.record, side)
    # A number not written in full may name a node of its own, spelled "number·name·source": no known account.
    if any(not number or _unfinished(number.partition("·")[0]) for number in registered):
        registered = None
    one_account = registered is not None and registered[0] == registered[1]
    if {key for keys in first.values() for key in keys} & {key for keys in second.values() for key in keys}:
        return ("same" if exact else "equal"), "" if registered is None or one_account else _TWO_ACCOUNTS
    if one_account:
        return "open", "写的号码不同或未写全，已登记为同一账户"
    if any(_unfinished(value) for *_place, value in (*ours, *theirs)):
        return "open", "号码未写全"
    if not first or not second:
        return "open", "没有可核对的号码"
    shared = first.keys() & second.keys()
    if not shared:
        return "open", "一方写账号、一方写卡号，未登记对应关系"
    if "account" in shared:
        shapes = [{account_keys.identifier_shape(value) == "card" for value in kinds["account"].values()}
                  for kinds in (first, second)]
        if shapes[0] != shapes[1]:
            return "open", "账号列里一方写的可能是卡号"
        if False in shapes[0]:
            return "differ", ""
    return "differ", "只有卡号或形似卡号的号码不同，同一账户可有多张卡"


def _moment(exact, left, right):
    if left.utc != right.utc:
        return "open", "时间基准不同"
    if left.day_only or right.day_only:
        if left.time.date() != right.time.date():
            return "differ", ""
        return "open", "同日，至少一方没有时刻"
    if left.time == right.time and left.minute_only == right.minute_only:
        return ("same" if exact else "equal"), "都只到分钟" if left.minute_only else ""
    (low, high), (first, last) = _span(left), _span(right)
    if low <= last and first <= high:
        return "open", "时间范围重叠，先后不定"
    return "differ", f"相差{abs((left.time - right.time).total_seconds()):.0f}秒"


def _judge(key, ours, theirs, left_row, right_row):
    """"same", "equal" (one value written two ways), "open" (cannot be compared) or "differ", and a short note."""
    from ... import counterparty

    exact = [value for *_place, value in ours] == [value for *_place, value in theirs]
    agreed = "same" if exact else "equal"
    left, right = left_row.record, right_row.record
    if key == "currency":
        if not left.currency or not right.currency:
            return "open", "币种未核定"
        return (agreed if left.currency == right.currency else "differ"), ""
    if key == "amount":
        # The same digits under another unit or currency are another amount: only the registered figures count.
        if not left.currency or not right.currency or left.amount is None or right.amount is None:
            return "open", "币种或金额未核定"
        return (agreed if left.currency == right.currency and _same_figure(left.amount, right.amount)
                else "differ"), ""
    if key == "trade_time":
        return _moment(exact, left, right)
    # The three below are read here only for two rows of one ledger (`_compared`).
    if key == "direction":
        if not {left.way, right.way} <= {"in", "out"}:
            return "open", "方向不明"
        return (agreed if left.way == right.way else "differ"), ""
    if key == "balance":
        if left.balance is None or right.balance is None:
            return "open", "余额未核定"
        return (agreed if left.currency == right.currency and _same_figure(left.balance, right.balance)
                else "differ"), ""
    side, _, kind = key.partition("_") if isinstance(key, str) else ("", "", "")
    if side in _SIDES and kind == "number":
        return _numbers(side, exact, ours, theirs, left_row, right_row)
    if kind == "name" and any(counterparty.is_placeholder(value, name=True) for *_place, value in (*ours, *theirs)):
        return "open", "户名未填写"
    if kind == "name" and any("*" in value or "＊" in value for *_place, value in (*ours, *theirs)):
        return "open", "户名未写全"
    if exact:
        return "same", ""
    return ("equal" if _plain(ours) == _plain(theirs) else "differ"), ""


_KINDS = {"differ": "不同", "open": "不能比", "equal": "同值异写", "one": "仅一方有", "own": "各账自记"}


# Two texts alike for this long are shown from `_BEFORE` characters before their first difference.
_ALIKE, _BEFORE = 24, 6
# The agreeing items a comparison lists with their values when nothing that differs can be shown.
_AGREEING = 4


_NAME_USES = tuple(use for use in USES if use.endswith("_name") and "bank" not in use)
_BANK_USES = tuple(use for use in USES if "bank" in use)


def _uses_of(key):
    """The registered uses an aligned key stands for (`shown_text.by_use`): any of an end's two numbers, any
    party's name, any bank; an undecided column has none."""
    if isinstance(key, tuple):
        return ()
    side, _, kind = key.partition("_")
    if side in _SIDES and kind in _KIND_NAMES:
        return {"number": ("payer_account",), "name": _NAME_USES, "bank": _BANK_USES}[kind]
    return (key,)


def _seen(key, value, evidence_uses, options=()):
    """One compared cell as the question may see it, and whether that is its own text."""
    shown = shown_text.by_use(value, _uses_of(key), evidence=evidence_uses, options=options)[0]
    return shown, shown == value


def _label(key):
    if isinstance(key, tuple):
        return f"未定列{_heading(key[1])}"
    side, _, kind = key.partition("_")
    return _SIDES[side] + _KIND_NAMES[kind] if side in _SIDES and kind in _KIND_NAMES else USES.get(key, key)


def _unplaced(key, left, right, ends, both):
    """An end's cell of rows whose direction is unknown: which end of the transfer it writes cannot be told."""
    side, _, kind = key.partition("_") if isinstance(key, str) else ("", "", "")
    if side not in _SIDES or kind not in _KIND_NAMES or {left.way, right.way} <= {"in", "out"}:
        return False
    return not both or ends and side in ("self", "counter")


def _one_ledger(left, right):
    return bool(left.account) and left.account == right.account


def _ways(left, right):
    """The two rows' registered directions, always stated: split income and expense columns show none."""
    names = {"out": "支出", "in": "收入"}
    first, second = names.get(left.record.way), names.get(right.record.way)
    text = f"{left.code}登记为{first or '方向不明'}，{right.code}登记为{second or '方向不明'}"
    if first and second:
        if _one_ledger(left.record, right.record):
            return text + ("（同一账本内一收一支）" if first != second else "（同一账本内同向）")
        return text + ("（两本账同向，不是一付一收）" if first == second else "（两本账一付一收）")
    return text


def _compared(left, right):
    """[(kind, aligned use, left cells, right cells, note), ...] in the order they matter."""
    # Rows of one ledger are read from that ledger's side, rows of two ledgers by the transfer's ends.
    ends = not _one_ledger(left.record, right.record)
    ours, theirs = _aligned(left, ends), _aligned(right, ends)
    found = []
    for key in dict.fromkeys((*ours, *theirs)):
        mine, other = ours.get(key, []), theirs.get(key, [])
        if _unplaced(key, left.record, right.record, ends, bool(mine and other)):
            kind, note = "open", "收付方向不明，对不齐两端"
        elif key in _OWN and (ends or key == "posting_order"):
            kind, note = "own", ""
        elif not mine or not other:
            kind, note = "one", ""
        else:
            kind, note = _judge(key, mine, other, left, right)
        found.append((kind, key, mine, other, note))
    order = {kind: index for index, kind in enumerate(_KINDS)}
    # An undecided column only one row fills says least: it goes last.
    return sorted(found, key=lambda item: (item[0] == "one" and isinstance(item[1], tuple),
                                           order.get(item[0], -1)))


def _later(value, skip):
    end = skip + _VALUE_CHARS
    return f"第{skip + 1}字起" + _show(value[skip:end]) + (f"…原文共{len(value)}字" if len(value) > end else "")


def _cells_text(name, cells, skip=0, key=None, evidence_uses=(), options=(), words=False):
    def one(value):
        shown, own = _seen(key, value, evidence_uses, options)
        if own:
            return _later(value, skip) if skip else _show(value)
        # A text the question is not about is named by its marker, never quoted or cut into. One whole business
        # word is written as that word and still counts as no original read (`compare`).
        word = shown_text.business(value, shown, options) if words else shown
        return shown if word == shown else _show(word)

    return "、".join(f"{name}列{column}{_heading(heading) if heading is not None else '（无表头）'}={one(value)}"
                    for column, heading, value in cells) or f"{name}无值"


def _pair_text(left, mine, right, other, key=None, evidence_uses=(), options=(), words=False):
    """Both sides' cells; two long texts that begin alike are shown from shortly before they part. `words`: a tool's
    result, which writes a whole business word (`shown_text.business`)."""
    skip = 0
    if (len(mine) == len(other) == 1 and mine[0][2] != other[0][2] and max(len(mine[0][2]), len(other[0][2])) > _ALIKE
            and all(_seen(key, cells[0][2], evidence_uses, options)[1] for cells in (mine, other))):
        alike = len(commonprefix((mine[0][2], other[0][2])))
        skip = alike - _BEFORE if alike > _ALIKE else 0
    return (f"{_cells_text(left.code, mine, skip, key, evidence_uses, options, words)}／"
            f"{_cells_text(right.code, other, skip, key, evidence_uses, options, words)}")


def compare(left, right, evidence=None, options=None):
    """Two records' original cells side by side by registered use. States what agrees, never what it proves.
    The program compares every cell as written; a text the question is not about (`evidence`, by default the
    uses of the question being answered, `shown_text.about`) is named by its marker, with the comparison's
    result, and is no original cell read. Where nothing that differs can be shown (two rows alike in every
    number, apart only in text the question is not about), the cells that agree are listed instead, so the
    comparison still shows the two rows' originals."""
    uses = shown_text.evidence() if evidence is None else frozenset(evidence)
    options = shown_text.options() if options is None else tuple(options)
    found = _compared(left, right)
    same = [item for item in found if item[0] == "same"]
    listed = [item for item in found if item[0] != "same"]
    counts = {kind: sum(item[0] == kind for item in found) for kind in ("same", *_KINDS)}
    agreed = "、".join(_label(key) + (f"：{note}" if note else "") for _kind, key, _mine, _other, note in same)
    head = (f"{left.code}与{right.code}原格按用途比对。{_ways(left, right)}。原样相同{len(same)}项"
            + (f"（{agreed}）" if same else "")
            + "".join(f"，{label}{counts[kind]}项" for kind, label in _KINDS.items() if counts[kind]))

    def told(items):
        return [(*row.record.source, cell[0]) for _kind, key, mine, other, _note in items
                for row, cells in ((left, mine), (right, other)) for cell in cells
                if _seen(key, cell[2], uses, options)[1]]

    if not told(listed):
        # Nothing that differs is shown: a few agreeing cells come first, with their values, so that the rows'
        # originals are shown and what differs is still listed after them.
        listed = [("same", *item[1:]) for item in same][:_AGREEING] + listed
    parts = [f"；{'原样相同' if kind == 'same' else _KINDS[kind]}{_label(key)}：{_pair_text(left, mine, right, other, key, uses, options, words=True)}"
             + (f"（{note}）" if note else "") for kind, key, mine, other, note in listed]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}项未列）" if dropped else ""), LIST)
    # Only cells whose values the text carries are cited: an item agreed in the head names no value, and
    # neither does a text shown as its marker.
    cited = tuple(dict.fromkeys(told(listed[:shown])))
    numbers = {**counts, "listed": shown, "present_cells": len(cited)}
    return OriginalCells(text, numbers, cited, cut)


def compare_records(case_id, records, numbers, names):
    """`compare` of two records of a question, reread now; `numbers` index `records`."""
    first, second = numbers
    if first == second:
        raise ArgumentError("record 与 other 须是两条不同的记录。")
    pair = [records[first], records[second]]
    return compare(*rows(case_id, pair, [names(first), names(second)], ["", ""]))


DIVERGENCE_CHARS = 300


def divergence(found: tuple, choices: Mapping[str, str], evidence=(), options=()):
    """Where the records the first answers chose differ, for the investigation after the blind answer; "" when
    fewer than two records were chosen. `choices` maps each first model to its option code; `evidence` names
    the uses whose text the question is about and `options` are its options, as its dossier was built
    (`build`)."""
    named = {row.code: row for row in found}
    chosen = [code for code in dict.fromkeys(choices.values()) if code in named]
    if len(chosen) < 2:
        return ""
    left, right = (named[code] for code in chosen[:2])
    differing = [item for item in _compared(left, right) if item[0] in ("differ", "open", "one", "own")
                 or item[4] == _TWO_ACCOUNTS]
    head = f"首判分歧点：{left.code}与{right.code}"
    if not differing:
        return head + "的登记原格没有不同，须另找能区分两者的依据。"
    parts = [f"；{_label(key)} {_pair_text(left, mine, right, other, key, frozenset(text_uses(evidence)), _spelled(options))}"
             for _kind, key, mine, other, _note in differing]
    text, _cut, _shown = _fit(head + "不同之处", parts, lambda dropped: "。" + (f"（另{dropped}项未列）" if dropped else ""),
                              DIVERGENCE_CHARS)
    return text
