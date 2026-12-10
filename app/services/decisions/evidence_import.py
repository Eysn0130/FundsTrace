"""Read-only evidence on one table region for the review's import steps (2+1, column use).

The review model proposes; these tools only count. Each answers in one short
Chinese sentence with a few numbers, cut to its limit (and marked when cut),
and cites the original cells it counted from by member path, physical row and
column. The same region and target give the same bytes every time. The text
goes to the local review model only; receipts keep `numbers` and `cited`.

The tools read a `Region`: the heading row, every data row of the region as
original cell texts by physical row and column, and the rows outside the table
(above the heading row and after the region) where a statement header declares
the holder, account or currency. Values are shown whole, with their original
spaces and leading zeros (JSON quoted); a value longer than `_VALUE_CHARS` is
shown by its start and its length, never silently shortened.
"""
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
import re
from typing import Mapping, NamedTuple
import unicodedata

from .evidence import Finding, Tool, render


VERSION = "evidence-import-v1"
SHORT = 300
_TOP_VALUES = 5
_VALUE_CHARS = 32
_HEADING_CHARS = 20
_DIGITS = re.compile(r"[0-9]+")
# 标签：值, in one cell; the label holds a letter (not a clock like 10:00).
_PAIR = re.compile(r"([^\s:：]{1,20})\s*[:：]\s*(\S+)")
_LETTER = re.compile(r"[^\W\d_]")
_DECLARED = ("户名", "姓名", "名称", "账号", "帐号", "卡号", "账户", "帐户", "币种", "币别", "货币")
_MONEY_NOISE = re.compile(r"[,，\s¥￥]|元$")
_DECIMAL = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


class Region(NamedTuple):
    """One table region of one original.

    `headings` maps a physical column (from 1) to its original heading text.
    `rows` are the region's data rows in physical order, `(row, {column: text})`,
    text None where the row has no such cell. `outside` are the rows above the
    heading row and after the region, same shape. `decided` maps a column to the
    field the rules gave it ("amount", "balance", ...).
    """
    member_path: str
    header_row: int
    headings: Mapping[int, str]
    rows: tuple
    outside: tuple = ()
    decided: Mapping[int, str] = {}


def _blank(text):
    return text is None or not str(text).strip()


def _key(text):
    """The comparison form: width and case folded, every blank removed."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text))).upper()


def _show(text):
    text = str(text)
    if len(text) <= _VALUE_CHARS:
        return json.dumps(text, ensure_ascii=False)
    return json.dumps(text[:_VALUE_CHARS], ensure_ascii=False) + f"…共{len(text)}字"


def _name(region, column):
    heading = str(region.headings.get(column) or "").strip()
    if len(heading) > _HEADING_CHARS:
        heading = heading[:_HEADING_CHARS] + "…"
    return f"列{column}「{heading}」"


def _column(region, column):
    if type(column) is not int or column not in region.headings:
        raise ValueError("no such column in the region")
    return column


def _luhn(digits):
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _fit(parts, tail, limit):
    """Join `parts` and `tail` within `limit`, dropping parts from the end
    (counted in the tail) before cutting the text itself."""
    shown = list(parts)
    while True:
        dropped = len(parts) - len(shown)
        text = "".join(shown) + tail(dropped)
        if len(text) <= limit or not shown:
            cut_text, cut = render(text, limit)
            return cut_text, cut or dropped > 0, len(shown)
        shown.pop()


def column_profile(region, column):
    """How a column's whole content looks: written, digit-only, lengths, distinct, frequent values, check digits."""
    column = _column(region, column)
    seen, first, lengths = Counter(), {}, Counter()
    written = digit_only = card_like = card_valid = 0
    for row, cells in region.rows:
        text = cells.get(column)
        if _blank(text):
            continue
        written += 1
        seen[text] += 1
        first.setdefault(text, row)
        bare = unicodedata.normalize("NFKC", text).strip()
        if _DIGITS.fullmatch(bare):
            digit_only += 1
            lengths[len(bare)] += 1
            if 15 <= len(bare) <= 19:
                card_like += 1
                card_valid += _luhn(bare)
    total = len(region.rows)
    top = sorted(seen, key=lambda value: (-seen[value], first[value]))[:_TOP_VALUES]
    common = sorted(lengths, key=lambda length: (-lengths[length], length))[:3]
    other = digit_only - sum(lengths[length] for length in common)
    spread = "、".join(f"{length}位{lengths[length]}" for length in common) + (f"、其它{other}" if other else "")
    head = (f"{_name(region, column)}共{total}行：非空{written}，纯数字{digit_only}"
            + (f"（{spread}）" if digit_only else "") + f"，不同值{len(seen)}"
            + (f"，15至19位校验位合格{card_valid}/{card_like}" if card_like else ""))
    parts = [("；高频值 " if index == 0 else "、") + f"{_show(value)}×{seen[value]}" for index, value in enumerate(top)]
    text, cut, shown = _fit([head] + parts, lambda dropped: "。" + (f"（另{dropped}个高频值未列）" if dropped else ""),
                            SHORT)
    numbers = {"rows": total, "nonempty": written, "digits_only": digit_only, "distinct": len(seen),
               "card_length": card_like, "card_check_ok": card_valid}
    numbers.update({f"length_{length}": lengths[length] for length in sorted(lengths)})
    cited = ((region.member_path, region.header_row, column),) + tuple(
        (region.member_path, first[value], column) for value in top[:max(shown - 1, 0)])
    return Finding(text, numbers, cited, cut)


def compare_columns(region, left, right):
    """Row by row, how two columns of the region agree."""
    left, right = _column(region, left), _column(region, right)
    if left == right:
        raise ValueError("compare two different columns")
    same = loose = differ = only_left = only_right = empty = 0
    first_differ = None
    for row, cells in region.rows:
        a, b = cells.get(left), cells.get(right)
        if _blank(a) and _blank(b):
            empty += 1
        elif _blank(b):
            only_left += 1
        elif _blank(a):
            only_right += 1
        elif _key(a) == _key(b):
            same += 1
            loose += a.strip() != b.strip()
        else:
            differ += 1
            first_differ = row if first_differ is None else first_differ
    text = (f"{_name(region, left)}对{_name(region, right)}共{len(region.rows)}行：相同{same}"
            + (f"（其中仅空格或全半角不同{loose}）" if loose else "")
            + f"，不同{differ}，仅列{left}有值{only_left}，仅列{right}有值{only_right}，都空{empty}"
            + (f"；首个不同在第{first_differ}行" if first_differ is not None else "") + "。")
    text, cut = render(text, SHORT)
    cited = ((region.member_path, region.header_row, left), (region.member_path, region.header_row, right))
    if first_differ is not None:
        cited += ((region.member_path, first_differ, left), (region.member_path, first_differ, right))
    numbers = {"rows": len(region.rows), "same_rows": same, "format_only_rows": loose, "differ_rows": differ,
               "only_left_rows": only_left, "only_right_rows": only_right, "empty_rows": empty,
               "first_differ_row": first_differ if first_differ is not None else 0}
    return Finding(text, numbers, cited, cut)


def _statements(region):
    """(row, column, label, value, cell text) for each 标签：值 written outside the table, in order."""
    found = []
    for row, cells in sorted(region.outside, key=lambda item: item[0]):
        columns = sorted(column for column in cells if not _blank(cells[column]))
        for index, column in enumerate(columns):
            text = str(cells[column]).strip()
            pairs = [match for match in _PAIR.finditer(text) if _LETTER.search(match[1])]
            if pairs:
                found += [(row, column, match[1], match[2], match[0]) for match in pairs]
            elif text[-1] in ":：" and _LETTER.search(text) and index + 1 < len(columns):
                # A label cell with its value in the next written cell of the row.
                value = str(cells[columns[index + 1]]).strip()
                found.append((row, column, text[:-1].strip(), value, f"{text}{value}"))
    return found


def declarations(region):
    """What the rows outside the table declare, and which column repeats each declared value row by row."""
    found = _statements(region)
    # Holder, account and currency first; the rest after, each in sheet order.
    found.sort(key=lambda item: (not any(word in item[2] for word in _DECLARED), item[0], item[1]))
    total = len(region.rows)
    parts, numbers, cited = [], {"declared": len(found), "rows": total}, []
    for index, (row, column, label, value, text) in enumerate(found, 1):
        wanted = _key(value)
        equal = Counter(other for _row, cells in region.rows for other, cell in cells.items()
                        if not _blank(cell) and _key(cell) == wanted)
        best = sorted(equal, key=lambda other: (-equal[other], other))[:2]
        matched = "、".join(f"列{other}相等{equal[other]}/{total}" for other in best) or "无列相等"
        shown = text if len(text) <= 40 else text[:40] + f"…共{len(text)}字"
        parts.append(f"{'；' if index > 1 else ''}第{row}行「{shown}」（{matched}）")
        numbers[f"item{index}_best_equal"] = equal[best[0]] if best else 0
        cited.append((region.member_path, row, column))
    if not found:
        return Finding("表头以上与表尾没有“标签：值”形式的声明。", numbers, (), False)
    text, cut, shown = _fit([f"表外声明{len(found)}条："] + parts,
                            lambda dropped: "。" + (f"（另{dropped}条未列）" if dropped else ""), SHORT)
    return Finding(text, numbers, tuple(cited[:max(shown - 1, 0)]), cut)


def _money(text):
    if _blank(text):
        return None
    bare = _MONEY_NOISE.sub("", unicodedata.normalize("NFKC", str(text)).strip())
    if not _DECIMAL.fullmatch(bare):
        return None
    try:
        return Decimal(bare)
    except InvalidOperation:
        return None


def _only(region, field):
    columns = [column for column, decided in region.decided.items() if decided == field]
    return columns[0] if len(columns) == 1 else None


def direction_balance(region, column):
    """For each value of a candidate direction column, how many rows the balance shows going up, down or flat.

    A row's step is proven when its balance differs from its neighbour's by
    exactly its amount. The neighbour is the previous written row when more
    rows prove that way (oldest first), the next one when more prove the other
    way (newest first); a tie leaves every row unproven. Amount and balance are
    the single columns the rules decided; without them nothing is counted.
    """
    column = _column(region, column)
    amount, balance = _only(region, "amount"), _only(region, "balance")
    if amount is None or balance is None:
        return Finding("规则未唯一认定金额列与余额列，无法按余额计数。", {"rows": len(region.rows), "proven": 0},
                       ((region.member_path, region.header_row, column),), False)
    rows = [(row, cells) for row, cells in region.rows if any(not _blank(text) for text in cells.values())]
    facts = [(_money(cells.get(amount)), _money(cells.get(balance))) for _row, cells in rows]

    def step(index, other):
        if not 0 <= other < len(facts):
            return None
        (amount_here, balance_here), (_amount, balance_there) = facts[index], facts[other]
        if None in (amount_here, balance_here, balance_there) or abs(balance_here - balance_there) != abs(amount_here):
            return None
        change = balance_here - balance_there
        return "增" if change > 0 else "减" if change < 0 else "平"

    forward = [step(index, index - 1) for index in range(len(rows))]
    backward = [step(index, index + 1) for index in range(len(rows))]
    hits_forward, hits_backward = sum(s is not None for s in forward), sum(s is not None for s in backward)
    if hits_forward > hits_backward:
        order, steps = "正序", forward
    elif hits_backward > hits_forward:
        order, steps = "倒序", backward
    else:
        order, steps = "次序不明", [None] * len(rows)
    table, first = {}, {}
    for (row, cells), result in zip(rows, steps):
        value = "" if _blank(cells.get(column)) else cells[column].strip()
        table.setdefault(value, Counter())[result or "未证"] += 1
        first.setdefault(value, row)
    values = sorted(table, key=lambda value: (-sum(table[value].values()), first[value]))
    proven = sum(result is not None for result in steps)
    head = f"{_name(region, column)}按余额（{order}，已证{proven}/{len(rows)}行）："
    parts = []
    numbers = {"rows": len(rows), "proven": proven, "order": order, "values": len(values)}
    for index, value in enumerate(values, 1):
        counts = table[value]
        label = "空" if value == "" else _show(value)
        parts.append(f"{'；' if index > 1 else ''}{label} 增{counts['增']} 减{counts['减']} 平{counts['平']} "
                     f"未证{counts['未证']}")
        numbers.update({f"value{index}_{key}": counts[name]
                        for key, name in (("up", "增"), ("down", "减"), ("flat", "平"), ("unproven", "未证"))})
    text, cut, shown = _fit([head] + parts, lambda dropped: "。" + (f"（另{dropped}个取值未列）" if dropped else ""),
                            SHORT)
    cited = tuple((region.member_path, region.header_row, item) for item in (column, amount, balance)) + tuple(
        (region.member_path, first[value], column) for value in values[:max(shown - 1, 0)])
    return Finding(text, numbers, cited, cut)


class ArgumentError(ValueError):
    """A tool call whose target cannot be read; the message says what to send instead, in one line."""


_AMOUNTS = frozenset({"amount", "income", "expense", "debit", "credit"})


def split_region(member_path, header_row, read, decided):
    """A Region from the physical rows 1..last of one region read as `(row, {column: text})`, in order.

    Rows above the heading row, and rows after the last row with any amount
    column written (a footer: totals, printed by, declarations), are `outside`;
    the rows between are the region's data rows. Without a decided amount column
    every row after the heading row is a data row.
    """
    above, headings, body = [], {}, []
    for row, cells in read:
        if row < header_row:
            above.append((row, cells))
        elif row == header_row:
            headings = {column: "" if text is None else str(text) for column, text in cells.items()}
        else:
            body.append((row, cells))
    amounts = [column for column, field in decided.items() if field in _AMOUNTS]
    end = len(body)
    if amounts:
        written = [index for index, (_row, cells) in enumerate(body)
                   if any(not _blank(cells.get(column)) for column in amounts)]
        end = written[-1] + 1 if written else 0
    for _row, cells in body:
        for column in cells:
            headings.setdefault(column, "")
    return Region(member_path, header_row, dict(sorted(headings.items())), tuple(body[:end]),
                  tuple(above) + tuple(body[end:]), dict(decided))


_BOUND = ("case_id", "import_id", "preview_revision", "source_sha256", "member_path", "header_row",
          "region_last_row")


def _read(binding):
    """The region a binding names, read whole from the retained original of the bound preview.

    Reads through the import rules' whole-region reader
    (import_originals.iter_region_rows) and the preview's ready evidence; the
    preview revision is checked before and after the read. Unavailable when the
    preview moved on, the region is not the preview's or the original cannot
    be read back as registered.
    """
    from ... import import_originals
    from ..cases import ServiceError
    from .. import import_ready_evidence, imports
    from .evidence import Unavailable

    if not isinstance(binding, dict) or not set(_BOUND) <= binding.keys():
        raise ValueError("an import evidence binding names case, import, preview revision, source and region")
    if not hasattr(import_originals, "iter_region_rows"):
        raise Unavailable("region_reader_not_available")
    case_id, import_id, revision = binding["case_id"], binding["import_id"], binding["preview_revision"]
    member_path, header_row, last = binding["member_path"], binding["header_row"], binding["region_last_row"]
    try:
        session = imports._session(case_id, import_id)
        manifest = import_ready_evidence.require_revision(session, revision)
        profile = imports._table_profile(session)
    except ServiceError:
        raise Unavailable("stale") from None
    if session["sha256"] != binding["source_sha256"]:
        raise Unavailable("stale")
    listed = next((entry for entry in manifest.get("layout_members") or ()
                   if entry["scope"]["member_path"] == member_path
                   and header_row in (entry["document"].get("header_rows") or ())), None)
    if listed is None:
        raise Unavailable("region_not_in_preview")
    document = {**listed["document"], "source_rows": listed["scope"]["source_rows"]}
    if last != min((row - 1 for row in document["header_rows"] if row > header_row), default=document["source_rows"]):
        raise Unavailable("stale")
    member = {"member_path": member_path, "encoding": listed["encoding"]}
    labels = document.get("columns") or []
    decided = {}
    for field, label in json.loads(session["mapping_json"] or "{}").items():
        if label in labels:
            decided.setdefault(labels.index(label) + 1, field)
    first = max((row + 1 for row in document["header_rows"] if row < header_row), default=1)
    try:
        with imports._source(session, snapshot=True) as source:
            rows = [(row, {column: None if text is None else str(text) for column, (_kind, text) in cells.items()})
                    for row, cells in import_originals.iter_region_rows(
                        source, session["suffix"], member, document, profile, first, last)]
    except Exception:
        raise Unavailable("source_unreadable") from None
    try:
        import_ready_evidence.require_revision(imports._session(case_id, import_id), revision)
    except ServiceError:
        raise Unavailable("stale") from None
    return split_region(member_path, header_row, rows, decided)


# Each tool's target, in the fewest plain keys: what the review steps send and
# what the MCP tool takes. `columns` given to `schema` and `check` are the
# question's candidate columns; the region's own columns bound them again.
_TARGETS = {
    "column_profile": ("column",),
    "compare_columns": ("column", "other"),
    "declarations": (),
    "direction_balance": ("column",),
}
DESCRIPTIONS = {
    "column_profile": "看一列的整列情况：非空数、纯数字数、位数分布、不同值个数、最常见的值、卡号校验位合格数。",
    "compare_columns": "逐行对照两列：相同、只差空格或全半角、不同、只有一边有值的行数，以及第一处不同的行号。",
    "declarations": "看表头上方和表尾写的“户名：…”“账号：…”“币种：…”等声明，以及哪一列逐行等于声明的值。",
    "direction_balance": "看一列的每个取值下，余额是增、是减还是不变（按金额列和余额列逐行核对）。",
}


def schema(name, columns):
    """The tool's input JSON schema, each column key closed to the question's candidate `columns`."""
    columns = sorted(set(columns))
    return {"type": "object",
            "properties": {key: {"type": "integer", "enum": columns} for key in _TARGETS[name]},
            "required": list(_TARGETS[name]), "additionalProperties": False}


def check(name, target, columns):
    """The target as the tool takes it, or ArgumentError naming the fix."""
    if name not in _TARGETS:
        raise ArgumentError(f"没有工具 {name}；可用：{'、'.join(_TARGETS)}。")
    keys = _TARGETS[name]
    allowed = "、".join(str(column) for column in sorted(set(columns)))
    example = json.dumps({key: number for key, number in zip(keys, sorted(set(columns)) or [1, 2])})
    if not isinstance(target, dict) or set(target) != set(keys):
        wanted = "不带参数，传 {}" if not keys else f"参数只要 {'、'.join(keys)}，例：{example}"
        raise ArgumentError(f"{name} {wanted}。")
    for key in keys:
        if type(target[key]) is not int or target[key] not in columns:
            raise ArgumentError(f"{key} 须是本题可查的列号之一：{allowed}。例：{example}")
    if len(keys) == 2 and target[keys[0]] == target[keys[1]]:
        raise ArgumentError(f"column 与 other 须是两个不同的列号，可选：{allowed}。")
    return {key: target[key] for key in keys}


def _region_column(region, column):
    if column not in region.headings:
        raise ArgumentError(f"第{column}列不在本表区内，本表区的列：{'、'.join(map(str, sorted(region.headings)))}。")
    return column


def _run(name):
    def run(binding, target):
        region = _read(binding)
        target = check(name, target, region.headings)
        for value in target.values():
            _region_column(region, value)
        call = {"column_profile": lambda: column_profile(region, target["column"]),
                "compare_columns": lambda: compare_columns(region, target["column"], target["other"]),
                "declarations": lambda: declarations(region),
                "direction_balance": lambda: direction_balance(region, target["column"])}[name]
        return call()
    return run


TOOLS = {name: Tool(SHORT, _run(name)) for name in _TARGETS}
