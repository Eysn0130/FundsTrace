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
from typing import NamedTuple
import unicodedata

from . import evidence
from .evidence import OriginalCells, Unavailable
from .evidence_pair import LIST, ArgumentError, Record, _fit, _show, _span, originals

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
    result = []
    for record, code, part in zip(records, codes, parts, strict=True):
        entry, cells, raw = found[int(record.id)]
        uses = {cell["column"]: tuple(cell["fields"]) for cell in cells}
        result.append(Row(code, part, record, entry["member_path"], entry["sheet"], int(entry["header_scope"]),
                          int(entry["source_row"]),
                          tuple((column, heading, value, uses.get(column, ())) for column, heading, value in raw)))
    return tuple(result)


def _use(uses):
    return "、".join(dict.fromkeys(USES.get(use, use) for use in uses)) or UNDECIDED


def _text(version, head, found, rivals, *, registered_only):
    tables, shown = {}, {}
    for row in found:
        # A column every row of a region leaves unregistered may be left out; its number is always given.
        kept = [cell for cell in row.cells if cell[3] or not registered_only]
        columns = [[column, heading, _use(uses)] for column, heading, _value, uses in kept]
        omitted = [cell[0] for cell in row.cells if not cell[3]] if registered_only else []
        key = evidence._dump([row.record.source[0], row.member, row.header_row, columns, omitted])
        name, _table = tables.setdefault(key, (f"T{len(tables) + 1}", {
            "成员": row.member, "工作表": row.sheet, "表头行": row.header_row, "列号、原表头、用途": columns,
            **({"未列出的列号": omitted} if omitted else {})}))
        shown[row.code] = {"表": name, "原行": row.line, "侧别": row.part,
                           "收付": {"out": "支出", "in": "收入"}.get(row.record.way, "不明"),
                           "按列顺序的原值": [cell[2] for cell in kept]}
    return evidence._dump({"版本": version, "已定事实": _FACTS, **head, "表": dict(tables.values()), "记录": shown,
                           "竞争清单": [{"代码": code, "说明": sentence} for code, sentence in rivals.items()]})


def build(version, head, found, rivals, options):
    """The `evidence.Dossier` of one question. Too long with every column, it keeps the registered columns and
    names the others; still too long, the question is over budget. No record and no rival is ever cut."""
    refs = {row.code: tuple(row.record.source) for row in found}
    refs.update(_cell_codes(found))

    def done(text, over=None):
        return evidence.Dossier(version, None if over else text, refs, tuple(rivals),
                                sha256(text.encode("utf-8")).hexdigest(), over)

    text = _text(version, head, found, rivals, registered_only=False)
    if len(found) > evidence.DOSSIER_RECORDS:
        return done(text, "rows")
    room = evidence.DOSSIER_CHARS - len(evidence._dump(options))
    if len(text) > room:
        text = _text(version, head, found, rivals, registered_only=True)
    return done(text) if len(text) <= room else done(text, "chars")


def _cell_codes(found):
    """Codes ("R2C10") of the filled free-text cells, then of the undecided ones while the list stays short."""
    def codes(wanted):
        return {f"{row.code}C{column}": (*row.record.source, column) for row in found
                for column, _heading, value, uses in row.cells
                if value is not None and str(value).strip() and wanted(uses)}

    texts = codes(lambda uses: bool(_TEXT_USES.intersection(uses)))
    undecided = codes(lambda uses: not uses)
    if len(texts) > MAX_CELL_CODES:
        return {}
    return {**texts, **undecided} if len(texts) + len(undecided) <= MAX_CELL_CODES else texts


class Inquiry(NamedTuple):
    """What `card_queue` needs to ask with a structured final answer (`trace_counterparty.Prepared`'s shape)."""
    dossier: evidence.Dossier
    # An `investigate.VerdictSpec`.
    spec: object
    # The tools whose result shows the answer's records from their originals.
    witnesses: tuple[str, ...]

    def cites_original(self, verdict, reads):
        """Whether this review itself reread, through a witness tool, every record its answer stands on."""
        if verdict is None:
            return False
        needed = {self.dossier.refs[code][:2] for code in verdict.basis}
        seen = {tuple(place[:2]) for name, _digest, places in reads if name in self.witnesses for place in places}
        return bool(needed) and needed <= seen


# --- two rows side by side ------------------------------------------------------------------------------------

_ENDS = ("account", "card", "name", "bank", "bank_name")
_MONEY = frozenset({"amount", "income_amt", "expense_amt"})
_TIME = frozenset({"trade_time", "time_part"})
# What each ledger writes from its own side: two ledgers of one transfer differ here by nature.
_OWN = frozenset({"direction", "balance", "posting_order"})
_NUMBERS = frozenset({"payer_account", "payee_account", "self_account", "counter_account",
                      "payer_card", "payee_card", "self_card", "counter_card"})


def _frame(use, way, ends):
    """The use both rows are aligned by: the transfer's two ends across ledgers, own and other side within one."""
    if use in _MONEY:
        return "amount"
    if use in _TIME:
        return "trade_time"
    side, _, kind = use.partition("_")
    if kind not in _ENDS or way not in ("in", "out"):
        return use
    kind = "bank" if kind == "bank_name" else kind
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


def _same_money(left, right):
    try:
        return (left.amount is not None and right.amount is not None and bool(left.currency)
                and left.currency == right.currency and Decimal(left.amount) == Decimal(right.amount))
    except InvalidOperation:
        return False


def _judge(key, ours, theirs, left, right):
    """"same", "equal" (one value written two ways), "open" (cannot be compared) or "differ", and a short note."""
    from ... import account_keys

    exact = [value for *_place, value in ours] == [value for *_place, value in theirs]
    if key == "amount":
        # The same digits under another unit or currency are another amount: only the registered figures count.
        if not left.currency or not right.currency or left.amount is None or right.amount is None:
            return "open", "币种或金额未核定"
        return ("same" if exact else "equal", "") if _same_money(left, right) else ("differ", "")
    if key == "trade_time":
        if left.utc != right.utc:
            return "open", "时间基准不同"
        if left.day_only or right.day_only:
            if left.time.date() != right.time.date():
                return "differ", ""
            return "open", "同日，至少一方没有时刻"
        (low, high), (first, last) = _span(left), _span(right)
        if left.time == right.time:
            return ("same" if exact else "equal"), ""
        if low <= last and first <= high:
            return "open", "时间范围重叠，先后不定"
        return "differ", f"相差{abs((left.time - right.time).total_seconds()):.0f}秒"
    if exact:
        return "same", ""
    if key in _NUMBERS:
        values = [value for *_place, value in (*ours, *theirs)]
        keys = [{account_keys.spelling_key(value) for *_place, value in side} for side in (ours, theirs)]
        if keys[0] == keys[1] and None not in keys[0]:
            return "equal", ""
        if any(account_keys.partial_number(value) for value in values):
            return "open", "号码未写全"
        return "differ", ""
    return ("equal" if _plain(ours) == _plain(theirs) else "differ"), ""


_KINDS = {"differ": "不同", "open": "不能比", "equal": "同值异写", "one": "仅一方有", "own": "各账自记"}


def _label(key):
    return f"未定列{_show(key[1])}" if isinstance(key, tuple) else USES.get(key, key)


def _compared(left, right):
    """[(kind, aligned use, left cells, right cells, note), ...] in the order they matter."""
    # Rows of one ledger are read from that ledger's side, rows of two ledgers by the transfer's ends.
    ends = left.record.account != right.record.account
    ours, theirs = _aligned(left, ends), _aligned(right, ends)
    found = []
    for key in dict.fromkeys((*ours, *theirs)):
        mine, other = ours.get(key, []), theirs.get(key, [])
        if key in _OWN:
            kind, note = "own", ""
        elif not mine or not other:
            kind, note = "one", ""
        else:
            kind, note = _judge(key, mine, other, left.record, right.record)
        found.append((kind, key, mine, other, note))
    order = {kind: index for index, kind in enumerate(_KINDS)}
    # An undecided column only one row fills says least: it goes last.
    return sorted(found, key=lambda item: (item[0] == "one" and isinstance(item[1], tuple),
                                           order.get(item[0], -1)))


def _cells_text(name, cells):
    return "、".join(f"{name}列{column}{_show(heading) if heading is not None else '（无表头）'}={_show(value)}"
                    for column, heading, value in cells) or f"{name}无值"


def compare(left, right):
    """Two records' original cells side by side by registered use. States what agrees, never what it proves."""
    found = _compared(left, right)
    same = [item for item in found if item[0] == "same"]
    listed = [item for item in found if item[0] != "same"]
    counts = {kind: sum(item[0] == kind for item in found) for kind in ("same", *_KINDS)}
    head = (f"{left.code}与{right.code}原格按用途比对：原样相同{len(same)}项"
            + (f"（{'、'.join(_label(item[1]) for item in same)}）" if same else "")
            + "，" + "，".join(f"{label}{counts[kind]}项" for kind, label in _KINDS.items() if counts[kind])
            ).removesuffix("，")
    parts = [f"；{_KINDS[kind]}{_label(key)}：{_cells_text(left.code, mine)}／{_cells_text(right.code, other)}"
             + (f"（{note}）" if note else "") for kind, key, mine, other, note in listed]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}项未列）" if dropped else ""), LIST)
    # Only cells whose values the text carries are cited: an item agreed in the head names no value.
    cited = tuple(dict.fromkeys((*row.record.source, cell[0]) for _kind, _key, mine, other, _note in listed[:shown]
                                for row, cells in ((left, mine), (right, other)) for cell in cells))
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


def divergence(found: tuple, choices: Mapping[str, str]):
    """Where the records the first answers chose differ, for the investigation after the blind answer; "" when
    fewer than two records were chosen. `choices` maps each first model to its option code."""
    named = {row.code: row for row in found}
    chosen = [code for code in dict.fromkeys(choices.values()) if code in named]
    if len(chosen) < 2:
        return ""
    left, right = (named[code] for code in chosen[:2])
    differing = [item for item in _compared(left, right) if item[0] in ("differ", "open", "one", "own")]
    head = f"首判分歧点：{left.code}与{right.code}"
    if not differing:
        return head + "的登记原格没有不同，须另找能区分两者的依据。"
    parts = [f"；{_label(key)} {_cells_text(left.code, mine)}／{_cells_text(right.code, other)}"
             for _kind, key, mine, other, _note in differing]
    text, _cut, _shown = _fit(head + "不同之处", parts, lambda dropped: "。" + (f"（另{dropped}项未列）" if dropped else ""),
                              DIVERGENCE_CHARS)
    return text
