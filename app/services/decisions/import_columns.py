"""Single-choice questions on original table columns.

The product asks about one unresolved physical column at a time. The old
field-to-column material() is the frozen reference for the v1 measurement.
Its threshold has no automatic admission authority for the new question.
"""
from hashlib import sha256
import json
import re
from typing import NamedTuple

from ..desktop_model_trial import first_answers
from . import shown_text
from . import gates
from .queue import OVER_BUDGET, Decision


# Historical field questions. Keep their material digests reproducible.
MATERIAL_VERSION = "import-columns-v1"
FIVE_FIELD_VERSION = "import-column-use-v2"
PREVIOUS_COLUMN_VERSION = "import-column-use-v3"
EXPANDED_COLUMN_VERSION = "import-column-use-v4"
PROGRESS_COLUMN_VERSION = "import-column-use-v5"
IDENTITY_COLUMN_VERSION = "import-column-use-v6"
QUALIFIED_COLUMN_VERSION = "import-column-use-v7"
COLUMN_VERSION = "import-column-use-v16"
TIED = "reserved_tie"
# Same column packet, different question when some regional choices are ruled out.
SCOPED_QUESTION_VERSION = "import-column-roles-v14"
# Historical question digests remain checkable without granting a current measurement.
_OLD_ROLES = {PREVIOUS_COLUMN_VERSION: "import-column-roles-v1",
              EXPANDED_COLUMN_VERSION: "import-column-roles-v2",
              PROGRESS_COLUMN_VERSION: "import-column-roles-v3",
              IDENTITY_COLUMN_VERSION: "import-column-roles-v4",
              QUALIFIED_COLUMN_VERSION: "import-column-roles-v5",
              "import-column-use-v8": "import-column-roles-v6",
              "import-column-use-v9": "import-column-roles-v7",
              "import-column-use-v10": "import-column-roles-v8",
              "import-column-use-v11": "import-column-roles-v9",
              "import-column-use-v12": "import-column-roles-v10",
              "import-column-use-v13": "import-column-roles-v11",
              "import-column-use-v14": "import-column-roles-v12",
              "import-column-use-v15": "import-column-roles-v13"}
# Questions that carry the wording of the amount as it is asked now.
_ENTRY_AMOUNT = frozenset({"import-column-use-v13", "import-column-use-v14", "import-column-use-v15"})
# Questions that show every cell as it was asked; from v15 on a cell is shown by `shown_text`.
_UNGUARDED = frozenset({FIVE_FIELD_VERSION, *_OLD_ROLES}) - {"import-column-use-v15"}
# What a flag is read by: shown at every row of a direction question, the other columns at the first rows only.
_BESIDE_FLAG = frozenset({"trade_time", "amount", "income_amt", "expense_amt", "balance"})
# Uses whose cells the rules read themselves, with the longest word such a cell may be (a way, a currency;
# an amount or a time is never a word). A cell of a column the rules gave one of them is shown where it
# reads as that use (`shown_text.shown`).
_READ_AS = {"trade_time": 0, "time_part": 0, "amount": 0, "income_amt": 0, "expense_amt": 0, "balance": 0,
            "direction": 12, "currency": 12}
# The fixed words of a way or a currency say nothing else, in whichever column they stand.
_FIXED_WORDS = shown_text.WAY_WORDS | shown_text.CURRENCY_WORDS
PRIOR_COLUMN_VERSIONS = frozenset(_OLD_ROLES)
NEW_COLUMN = "NEW"
# Set on one half of the bank bill templates and scored once on the other half
# (this material, both first answers agreeing): for the five fields asked here
# 43 of 200 questions passed, none against the reference mapping (31 on cells
# the rules had left open, 12 on cells the rules had mapped), a 95% upper
# bound near 6.7%. The halves were split by template, not by bank family; do
# not lower it before a family holdout.
THRESHOLD = 0.75
ABSTAIN = "NONE"
MAX_COLUMNS = 128
# Text, question and options together. The largest material both first judges
# answered in the measurement was 6,742 characters (5,675 and 4,250 input
# tokens of an 8,192 context); nothing larger has been shown to fit.
MAX_MATERIAL_CHARS = 6700
REASONS = frozenset({"too_many_columns", "no_open_columns", "heading_not_single_line", "column_already_decided"})
_HEADING_CHARS = _VALUE_CHARS = 40
_SAMPLE_ROWS = 3
# A direction question: how many different values it shows, on how many rows in all, and how long a value may be.
FLAG_VALUES, FLAG_ROWS, FLAG_CHARS = 4, 15, 12
_TARGETS = {
    "direction": "每笔流水的收支或借贷方向标志",
    "self_account": "流水所属的本方账号或卡号",
    "counter_account": "每笔流水的对方账号或卡号",
    "self_name": "流水所属的本方户名",
    "counter_name": "每笔流水的对方户名",
}
FIELDS = tuple(_TARGETS)
# The wider vocabulary belongs only to the physical-column question.
# Neither the frozen field questions nor their proof and memory channels grow.
COLUMN_TARGETS = {
    **_TARGETS,
    "trade_time": "本笔交易的日期或完整交易时间",
    "time_part": "与交易日期分列的本笔交易时分秒",
    "amount": "本笔交易记入本方账户的发生金额，另列交易金额时以入账金额为准，不含余额和费用",
    "income_amt": "分列记账的本方收入金额",
    "expense_amt": "分列记账的本方支出金额",
    "currency": "本笔交易金额的币种",
    "balance": "本笔交易后的本方账面余额，不含可用余额",
    "trade_no": "本笔交易的流水号，不含账号、卡号和独立凭证号",
    "summary": "本笔交易的摘要、用途或附言",
    "channel": "本笔交易的渠道或办理方式",
}

# Earlier questions keep the wording they asked, so their digests still rebuild.
_EARLIER_AMOUNT = "原币交易发生金额，不含余额、费用和折算额"


class Column(NamedTuple):
    """One physical column of the region.

    `column` is its 1-based position. `heading` is the text of the original
    heading cell, not a display name made unique or filled in for a blank
    heading. `values` are the original cell texts of the same rows for every
    column: the first three physical rows under the heading row that are not
    wholly blank, in order, with None where a short row has no cell. Texts are
    str. `decided` is the field the rules already gave the column, if any.
    """
    column: int
    heading: str | None
    values: tuple
    decided: str | None


class Material(NamedTuple):
    field: str
    text: str
    question: str
    options: dict
    counts: dict
    sha256: str
    open_columns: frozenset


class ColumnMaterial(NamedTuple):
    """Shown columns include rule context. Review can inspect all granted
    undecided columns, even those omitted for space. Only the target can win.
    """
    text: str
    question: str
    options: dict
    counts: dict
    sha256: str
    column: int
    open_columns: frozenset
    shown_columns: frozenset
    review_columns: frozenset


def shown_value(value, decided, asked):
    """One cell as a question shows it (`shown_text`): the asked column's as quoted data, without a sentence
    that talks about the review; another column's only where it cannot carry words, or reads as the use the
    rules gave its column."""
    if asked:
        return shown_text.as_data(value).text
    if decided in _READ_AS:
        from . import import_options

        return shown_text.cell(value, words=_FIXED_WORDS, reads=lambda text: import_options.reads(decided, text),
                               word_chars=_READ_AS[decided])
    return shown_text.cell(value, words=_FIXED_WORDS)


def withheld(item, asked):
    """How many of a column's cells (its sample cells and its heading) a question about column `asked` does
    not show as written: a cell named by a marker, and in the asked column a cell left out for a sentence
    about the review. None of them is original content read."""
    held = shown_text.kept(item.heading)[1] > 0 if item.heading is not None else False
    if item.column == asked:
        return held + sum(value is not None and shown_text.kept(value)[1] > 0 for value in item.values)
    return held + sum(shown_value(value, item.decided, False) in (shown_text.MARK, shown_text.UNREAD)
                      for value in item.values)


def _long_number(value):
    """A long number may be somebody's account."""
    return re.search(r"\d(?:[\s-]?\d){7,}", value) is not None


def column_line(item, role, header_row, sample_rows, *, asked=None, first=None):
    """Render the same physical cells in the first packet and a budget follow-up. `asked` is the column the
    question is about: its cells and every heading are quoted as data, another column's cells are shown by
    `shown_value`. After the `first` rows the asked column shows short values only. Without it (a question of an earlier version) every cell is quoted as written."""
    number = item.column
    if asked is None:
        heading = json.dumps(item.heading, ensure_ascii=False)
        cells = [json.dumps(value, ensure_ascii=False) for value in item.values]
    else:
        heading = shown_text.as_data(item.heading).text
        cells = [shown_text.MARK if first is not None and number == asked and at >= first and value is not None
                 and (len(value.strip()) > FLAG_CHARS or _long_number(value))
                 else shown_value(value, item.decided, number == asked) for at, value in enumerate(item.values)]
    values = " ".join(f"R{row}C{number}={value}" for row, value in zip(sample_rows, cells))
    return f"{role} R{header_row}C{number}表头={heading} 样值 {values}"


def unread_line(column, field, unread, *, quoted=False):
    """Where the whole target column cannot be read as an offered use, with the first such cells as written
    (`quoted`: as data, without a sentence that talks about the review)."""
    line = f"整列核对：第{column}列有值{unread.written}格，其中{unread.cells}格读不成{field}"
    # The place of a long number is stated, not its digits.
    return line + "，如 " + " ".join(
        f"R{row}C{column}" + ("" if len(value) > _VALUE_CHARS or _long_number(value)
                              else "=" + (shown_text.as_data(value).text if quoted
                                          else json.dumps(value, ensure_ascii=False)))
        for row, value in unread.examples)


def flag_rows(first, places):
    """The rows a question about a flag shows: the first rows, the first row of each of its values, and as far as
    `FLAG_ROWS` goes the postings before and after it and a second such place (`import_options.Column.places`), so
    that the balances beside it say which way the money went."""
    rows = set(first).union(found[0][0] for found in places)
    for turn in range(2):
        for found in places:
            if turn < len(found) and len(near := rows.union(found[turn])) <= FLAG_ROWS:
                rows = near
    return sorted(rows)


# The present question when it states what the case's second books say of the target column (`second_book_line`):
# a form of its own, measured apart, so that nothing earned without the line admits a question that carries it.
SECOND_BOOK_QUESTION = COLUMN_VERSION + "+second-book-v1"


def second_book_line(column, counted):
    """What the case's other books say of the target column, as the import check counted it: the rows whose
    payment also stands in a second book and whose cell is that book's own number, how many different parties
    they are, and (`silent`) how many such rows have a cell that tells nothing. Counts only. They support the
    other party's account and prove nothing by themselves: a guarantor's or a fee account can agree by chance on
    a few rows, so the heading is still to be read. A column with no such row has no line."""
    rows, parties, silent = counted["rows"], counted["parties"], counted.get("silent", 0)
    if (set(counted) - {"rows", "parties", "silent"} or any(type(count) is not int for count in (rows, parties, silent))
            or rows < 1 or not 1 <= parties <= rows or silent < 0):
        raise ValueError("invalid second-book counts")
    return (f"本案其他账本核对：第{column}列有{rows}行的值正是该笔收付在对方账本里的本方账号，涉及{parties}个不同的对方；"
            f"另有{silent}行的值看不出是不是。这只支持“对方账号”，不能单独认定；表头另指担保、手续费、子账户等其他主体时不选。")


def column_material(column, columns, fields, *, header_row, sample_rows, version=COLUMN_VERSION, region_fields=None,
                    unread=None, first=_SAMPLE_ROWS, second_book=None):
    """Ask what one physical column means. Keep each original string intact.

    A wide table can omit other columns for context budget, never the target.
    The row numbers are physical positions supplied by the original reader.
    Rows beyond the `first` ones (`flag_rows`) are shown of the target and of the
    columns a flag is read by: the time, the amount and the balance. There the
    target shows a short value only, never a long text or an account number.
    `unread` {field: import_options.Unread} states the cells of the whole
    target column that cannot be read as an offered use.
    `second_book` {"rows": n, "parties": n, "silent": n} states what the case's other books say of the target column
    (`second_book_line`); it is part of the text and so of the digest.
    """
    targets = _TARGETS if version == FIVE_FIELD_VERSION else COLUMN_TARGETS
    if version in _OLD_ROLES and version not in _ENTRY_AMOUNT:
        targets = {**targets, "amount": _EARLIER_AMOUNT}
    guarded = version not in _UNGUARDED
    # What a flag is read by goes first into the budget, and alone shows the rows beyond the first ones.
    flag = version == COLUMN_VERSION and "direction" in fields
    spread = flag and len(sample_rows) > first
    by_column = {item.column: item for item in columns}
    if (len(by_column) != len(columns) or column not in by_column or type(column) is not int
            or any(type(n) is not int or n <= 0 for n in by_column)
            or type(header_row) is not int or header_row <= 0
            or any(type(n) is not int or n <= header_row for n in sample_rows)
            or list(sample_rows) != sorted(set(sample_rows))
            or any(len(item.values) != len(sample_rows) for item in columns)
            or version not in (FIVE_FIELD_VERSION, *_OLD_ROLES, COLUMN_VERSION)
            or not set(fields) <= targets.keys()):
        raise ValueError("invalid physical column question")
    if by_column[column].decided is not None:
        return "column_already_decided"
    if not fields:
        return "no_open_columns"
    options = {field: label for field, label in targets.items() if field in fields}
    options[NEW_COLUMN] = "新增原列，明确不属于以上待选字段，仅保留原值"
    options[ABSTAIN] = "原件依据不足，待人工核对"
    question = f"第{column}列对应哪个待选字段？只选一项。明确无对应字段选NEW，无法判断选NONE。"
    intro = "只依据原表判断列用途。引号内是原文，null表示原行缺少该格。已定列仅供对照。"
    progress = version not in (FIVE_FIELD_VERSION, PREVIOUS_COLUMN_VERSION, EXPANDED_COLUMN_VERSION)
    if progress:
        intro += ("规则已按原表头定位标为已定的列。并列候选仍待核，不能改派。"
                  "待判原列尚无唯一用途，只核它与剩余选项的对应。样值不能证明整列。")
    if guarded:
        intro += shown_text.PREFACE + f"其他列与本题无关的文字格不展示，记作{shown_text.MARK}。"
    if spread:
        intro += "待判列与已定的时间、金额、余额列另列出各取值所在行及其前后行，其余列只列前几行。增加的行里，待判列的长文字和长号码也记作该标记。"
    notes = [unread_line(column, field, unread[field], quoted=guarded)
             for field in options if field in (unread or {})]
    if second_book is not None:
        if version != COLUMN_VERSION:
            raise ValueError("second-book counts belong to the present question only")
        notes.append(second_book_line(column, second_book))
    remaining = (MAX_MATERIAL_CHARS - len(intro) - len(question) - sum(len(k) + len(v) for k, v in options.items())
                 - sum(len(note) + 1 for note in notes))
    lines = {}
    nearest = sorted(by_column, key=lambda n: (n != column, flag and by_column[n].decided not in _BESIDE_FLAG,
                                               abs(n - column), n))
    for number in nearest:
        item = by_column[number]
        if spread and number != column and item.decided not in _BESIDE_FLAG:
            item = item._replace(values=item.values[:first])
        role = "待判" if number == column else "已定" if item.decided is not None else "参照"
        if progress and item.decided == TIED:
            role = "并列候选"
        elif progress and item.decided == "remembered":
            role = "记忆待确认"
        line = column_line(item, role, header_row, sample_rows, asked=column if guarded else None,
                           first=first if spread else None)
        if progress and item.decided in COLUMN_TARGETS:
            line += " 规则定位=" + targets[item.decided]
        if len(line) + 1 > remaining:
            if number == column:
                return OVER_BUDGET
            continue
        lines[number] = line
        remaining -= len(line) + 1
    text = "\n".join([intro, *(lines[n] for n in sorted(lines)), *notes])
    shown = frozenset(lines)
    review = frozenset(n for n, item in by_column.items() if item.decided is None)
    opened = shown & review
    packet = [version, text, question, options]
    if version == EXPANDED_COLUMN_VERSION or progress:
        # Two byte-identical first packets can grant different follow-up reads.
        packet.append(sorted(review))
    else:
        review = opened
    if second_book is not None:
        packet.append(SECOND_BOOK_QUESTION)
    if region_fields is not None:
        # Even identical visible options cannot turn a narrowed question into
        # a measured single-role question when the proof rebuilds the packet.
        if version == FIVE_FIELD_VERSION or not set(fields) < set(region_fields) <= targets.keys():
            raise ValueError("invalid regional column choices")
        scoped = _OLD_ROLES.get(version, SCOPED_QUESTION_VERSION)
        packet.extend((scoped, region_fields))
    digest = sha256(json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    counts = {"columns_total": len(columns), "columns_sent": len(lines), "sample_rows": len(sample_rows),
              "columns_omitted": len(columns) - len(lines), "values_truncated": 0, "headings_truncated": 0}
    if version == EXPANDED_COLUMN_VERSION or progress:
        counts.update(review_columns=len(review), review_columns_omitted=len(review - shown))
    return ColumnMaterial(text, question, options, counts, digest, column, opened, shown, review)


def material(field, columns):
    """The first-answer material for one field, or the reason it is not asked."""
    if field not in _TARGETS:
        raise ValueError("no column question for this field")
    shown = [column for column in columns if column.heading and column.heading.strip()]
    if len(shown) > MAX_COLUMNS:
        return "too_many_columns"
    # One line per column is the layout that was measured; a heading that
    # breaks the line could also pass for another column's line.
    if any("\n" in column.heading.strip() or "\r" in column.heading.strip() or "\t" in column.heading.strip()
           for column in shown):
        return "heading_not_single_line"
    open_columns = frozenset(column.column for column in shown if column.decided is None)
    if not open_columns:
        return "no_open_columns"
    lines = ["只依据当前原表的表头和样值判断各列用途。依据不足时选NONE。"]
    options, cut_values, cut_headings, rows = {}, 0, 0, 0
    for column in shown:
        heading = column.heading.strip()
        cut_headings += len(heading) > _HEADING_CHARS
        values = [(value or "").strip() for value in column.values[:_SAMPLE_ROWS]]
        cut_values += sum(len(value) > _VALUE_CHARS for value in values)
        rows = max(rows, len(values))
        code = f"C{column.column}"
        lines.append(f"[{code}] 列{column.column} 表头 {heading[:_HEADING_CHARS]} 样值 "
                     + json.dumps([value[:_VALUE_CHARS] for value in values], ensure_ascii=False))
        options[code] = f"[{code}] {heading[:_HEADING_CHARS]}"
    options[ABSTAIN] = "没有足够依据确定是哪一列"
    text = "\n".join(lines)
    question = f"哪一列是{_TARGETS[field]}？"
    if len(text) + len(question) + sum(len(code) + len(label) for code, label in options.items()) > MAX_MATERIAL_CHARS:
        return OVER_BUDGET
    # Which columns are still open is not shown to the models but decides
    # whether their answer can stand, so it belongs to what was asked.
    digest = sha256(json.dumps([MATERIAL_VERSION, text, question, options, sorted(open_columns)], ensure_ascii=False,
                               separators=(",", ":")).encode()).hexdigest()
    counts = {"columns_total": len(columns), "columns_sent": len(shown), "sample_rows": rows,
              "values_truncated": cut_values, "headings_truncated": cut_headings}
    return Material(field, text, question, options, counts, digest, open_columns)


def answer(provider, asked, *, active=None):
    """Both first answers through the shared gate. The payload names the column when the gate passed."""
    first = first_answers(provider, asked.text, asked.question, asked.options, active)
    if first is None:
        return "stale"
    gate = gates.first_agreement(first, threshold=THRESHOLD, abstain=(ABSTAIN,))
    payload = None
    if gate.passed:
        if isinstance(asked, ColumnMaterial):
            if gate.choice not in asked.options:
                raise ValueError("answer outside the offered column uses")
            payload = {"field": gate.choice, "column": asked.column}
        else:
            payload = {"field": asked.field, "column": int(gate.choice[1:])}
    return Decision(gate, first, asked.counts, asked.sha256, payload)


def refusal(asked, decision):
    """Why a gated answer cannot stand before any proof is read, or None.

    The whole row is shown so the models can tell roles apart; a column the
    rules already use for another field is still never this field's answer.
    The adoption step refuses it, so the receipt keeps the gate and counts of
    two confident first answers that agreed on a wrong column.
    """
    if decision.payload is not None:
        column = decision.payload["column"]
        if column not in asked.open_columns or isinstance(asked, ColumnMaterial) and column != asked.column:
            return "column_already_decided"
    return None
