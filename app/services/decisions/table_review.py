"""The review of one money heading of an unread table: its evidence lines, its tools and its look.

`table_question` asks the two judges what a heading's words say and shows them no figure. The review is asked the same
question and has to investigate: it sees what the program worked out over the whole table, reads the rows with their
remarks, and hands in an answer that rests on named lines. It isn't shown the judges' answers, so it can't repeat
them, and what they said is compared with its own afterwards.

Where a balance closes, the arithmetic tells received from paid and a balance from a sum. It never tells money held
from money owed: a debt closes with every way turned. There the lines say so (`CLOSE` speaks for neither), and the
rows by which the figure rises and falls are lent instead: what raises a debt lowers an account.

Pure and read-only; nothing calls it in the product, and nothing may write from it without a passed sealed test.
"""
import re

from . import evidence_lines, investigate, procedures, shown_text, table_question, table_shape
from .evidence import Finding, Tool, render
from .evidence_lines import AGAINST, FOR, HEADING, ROWS, UNKNOWN, Line

OPEN = "OPEN"
_OPEN = "原表的证据分不出是哪一项，或表头另有别的意思"
PROCEDURE = "money-heading"
VERSION = "table-review-v1|" + table_question.VERSION + "|" + evidence_lines.VERSION
LIST_CHARS, SHORT_CHARS = 1500, 300
PAGE, SIDE, CELL_CHARS = 10, 8, 24
COMPARED = 3  # rows with a sum of its own that a comparison needs: the chain itself already stands on more
_LONG = re.compile(r"\d{7,}")


def options(order="forward"):
    """The question's meanings in one option order, with the way out last."""
    listed = list(table_question.MEANINGS.items())
    return {**dict(listed if order == "forward" else reversed(listed)), OPEN: _OPEN}


def _figure(rows, row, column):
    return table_shape.money(rows[row].get(column))


def _movements(shape, rows):
    """{row: (the balance before it, after it)}, as the closing reading runs, for the rows whose neighbour states one."""
    reading = shape.reading
    if not reading or shape.segment:
        return {}
    run = shape.postings if reading.order == "down" else shape.postings[::-1]
    stated = [_figure(rows, row, reading.balance) for row in run]
    pairs = zip(run, stated, stated[1:]) if reading.before else zip(run[1:], stated, stated[1:])
    return {row: (one, after) for row, one, after in pairs if one is not None and after is not None and one != after}


def _seen(shape, rows, column):
    """What the column's figures do beside the balance: rows compared, and those where its size is the movement, the
    balance before and the balance after; the ways of the movement on the rows it writes a sum in."""
    seen = {"rows": [], "moves": [], "before": [], "after": [], "rises": [], "falls": []}
    for row, (one, after) in _movements(shape, rows).items():
        figure = _figure(rows, row, column)
        if not figure:
            continue
        seen["rows"].append(row)
        scale = shape.reading.scale
        for name, same in (("moves", abs(figure) * scale / 100 == abs(after - one)), ("before", figure == one), ("after", figure == after)):
            if same:
                seen[name].append(row)
        seen["rises" if after > one else "falls"].append(row)
    return seen


def lines(shape, rows, column):
    """{meaning: the program's comparisons for and against it}. Every meaning gets the same codes."""
    seen, heading = _seen(shape, rows, column), shape.headings.get(column, "")
    n, most = len(seen["rows"]), lambda name: n >= COMPARED and len(seen[name]) >= len(seen["rows"]) * table_shape.FILLED
    reading, printed = shape.reading, table_question.DEBT.search(heading)
    above = any(table_question.DEBT.search(str(text)) for row, cells in rows.items() if shape.header is None or row <= shape.header
                for text in cells.values() if text) and not printed
    found = {}
    for meaning in table_question.MEANINGS:
        sum_ = meaning in ("IN", "OUT", "SUM")
        if n < COMPARED:
            close = (UNKNOWN, "没有能逐行合上的余额，或可比的行不到3行")
        elif column == reading.balance and not reading.before:
            close = ((UNKNOWN, f"这一列{n}行都随每笔金额逐行变动；账户里的钱和欠款都会这样，算术分不出") if meaning in ("HELD", "OWED")
                     else (AGAINST, "这一列是每笔以后的数，逐行随金额变动"))
        elif most("before") and not most("moves"):
            close = (FOR, f"{len(seen['before'])}行等于这笔以前的余额") if meaning == "BEFORE" else (AGAINST, "这一列等于每笔以前的余额")
        elif most("moves"):
            ways = {"IN": "rises", "OUT": "falls"}.get(meaning)
            close = ((AGAINST, f"这一列{n}行的数就是余额变动的数，不是余额，也不是别的数") if not sum_
                     else (FOR, f"这一列{n}行的数就是余额变动的数") if not ways
                     else (UNKNOWN, "余额那一列可能是欠款，涨跌说明不了收付") if shape.owed or above
                     else (FOR, f"写着数的{n}行，余额都{'增加' if meaning == 'IN' else '减少'}（按余额是账户里的钱算）") if most(ways)
                     else (AGAINST, f"写着数的行里，有的余额增加{len(seen['rises'])}行、减少{len(seen['falls'])}行"))
        elif not seen["moves"] and not seen["after"] and not reading.fee:
            close = ((AGAINST, f"可比的{n}行，没有一行的数等于余额变动或余额") if meaning != "OTHER"
                     else (FOR, f"可比的{n}行，没有一行的数等于余额变动或余额"))
        else:
            close = (UNKNOWN, f"可比的{n}行里，{len(seen['moves'])}行等于余额变动")
        rows_ = seen["falls" if meaning == "IN" else "rises"] if meaning in ("IN", "OUT") and close[0] == AGAINST else seen["rows"]
        said = [Line("CLOSE", *close, (column,), tuple(rows_[:ROWS]))]
        if meaning in ("HELD", "OWED", "OTHER"):
            sign = ((FOR if meaning == "OWED" else UNKNOWN, "这个表头自己写着欠款、应还或额度的字样") if printed
                    else (UNKNOWN, "这个表头没写，但表上方或别的表头有欠款、应还或额度的字样") if above
                    else (UNKNOWN, "整张表的表头和表上方都没有欠款、应还或额度的字样"))
            said.append(Line("SIGN", *sign, (column,)))
        found[meaning] = tuple(said)
    return found


def needs(said):
    """An answer rests on the heading, and on every comparison that speaks for it."""
    return (HEADING, *(line.code for line in said if line.stands == FOR and line.code == "CLOSE"))


def _cell(text):
    text = " ".join(str(text).split())
    return "〔长号码〕" if _LONG.search(text) and table_shape.money(text) is None and not table_shape.dated(text) \
        else shown_text.as_data(text, options=(*options(), *options().values()), limit=CELL_CHARS).text


def _row(shape, rows, row, columns):
    return f"第{row}行：" + "，".join(f"{column}列{_cell(rows[row][column])}" for column in columns if rows[row].get(column) not in (None, ""))


def _finding(said, limit, columns, **numbers):
    text, cut = render(said, limit)
    return Finding(text, numbers, tuple(("table", row, column) for row, column in columns), cut)


def tools(shape, rows, column):
    """({name: Tool}, {name: schema}) over this one sheet: its rows page by page, one column's figures beside the
    balance, and the rows by which the balance rises and falls with their remarks. The answer's column and the other
    party's long numbers are never the model's to choose or to see."""
    figures = table_question.figures(shape, rows)
    columns = sorted({one for row in shape.postings for one in rows[row]})
    # A clock, a serial and an account say nothing about what a posting is for.
    words = [one for one in columns if one not in figures and one not in shape.dates
             and any(re.search(r"[^\W\d_]{2}", str(rows[row].get(one, ""))) for row in shape.postings)]
    pages = max(1, -(-len(shape.postings) // PAGE))

    def page(_binding, target):
        shown = shape.postings[(target["page"] - 1) * PAGE:target["page"] * PAGE]
        return _finding(f"流水第{target['page']}页，共{pages}页{len(shape.postings)}行。\n" + "\n".join(_row(shape, rows, row, columns) for row in shown),
                        LIST_CHARS, [(row, column) for row in shown], rows=len(shown))

    def profile(_binding, target):
        one = target["column"]
        seen = _seen(shape, rows, one)
        written = [row for row in shape.postings if _figure(rows, row, one) is not None]
        return _finding(f"第{one}列{_cell(shape.headings.get(one, '（无表头）'))}：{len(shape.postings)}行里{len(written)}行有数，"
                        f"负数{sum(_figure(rows, row, one) < 0 for row in written)}行。能同余额比的{len(seen['rows'])}行里，等于余额变动{len(seen['moves'])}行，"
                        f"等于变动前{len(seen['before'])}行，等于变动后{len(seen['after'])}行；这些行上余额增加{len(seen['rises'])}行、减少{len(seen['falls'])}行。",
                        SHORT_CHARS, [(row, one) for row in written[:ROWS]], written=len(written), compared=len(seen["rows"]),
                        moves=len(seen["moves"]), rises=len(seen["rises"]), falls=len(seen["falls"]))

    def ways(_binding, _target):
        moved = _movements(shape, rows)
        if not moved:
            return _finding("没有能逐行合上的余额，分不出哪些行让它增加。请用 table_rows 读原行。", SHORT_CHARS, [], rises=0, falls=0)
        sides = {way: [row for row, (one, after) in moved.items() if (after > one) is way] for way in (True, False)}
        said = []
        for way, name in ((True, "增加"), (False, "减少")):
            kept, known = [], set()
            for row in sides[way]:  # one row for each different wording first
                wording = tuple(str(rows[row].get(one, "")) for one in words if not _LONG.search(str(rows[row].get(one, ""))))
                if wording not in known:
                    known.add(wording)
                    kept.append(row)
            kept = kept[:SIDE]
            said.append(f"让第{shape.reading.balance}列的数{name}的行（{len(sides[way])}行，列出{len(kept)}行）：\n"
                        + "\n".join(_row(shape, rows, row, [*words, *(one for one in figures if one != shape.reading.balance)]) for row in kept))
        return _finding("\n".join(said), LIST_CHARS, [(row, shape.reading.balance) for row in moved][:ROWS], rises=len(sides[True]), falls=len(sides[False]))

    none = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
    schemas = {"table_rows": {**none, "properties": {"page": {"type": "integer", "minimum": 1, "maximum": pages}}, "required": ["page"]},
               "money_column": {**none, "properties": {"column": {"type": "integer", "enum": figures}}, "required": ["column"]},
               "balance_ways": none}
    lent = {"table_rows": Tool(LIST_CHARS, page, "按页读这张表的流水原行，每页10行，各格前写列号。", schemas["table_rows"]),
            "money_column": Tool(SHORT_CHARS, profile, "数一列金额同余额变动、变动前后余额相等的行数。", schemas["money_column"]),
            "balance_ways": Tool(LIST_CHARS, ways, "分开列出让余额那一列增加的行和减少的行，连同摘要等文字，用来分辨它是账户里的钱还是欠款。", schemas["balance_ways"])}
    return lent, schemas


def packet(shape, rows, column, order="forward"):
    """(material, question, options) of the review: the judges' own material, the columns' numbers and the way out.
    None for a heading that is not asked about."""
    asked = next((ask for ask in table_question.asks(shape, rows, order) if ask.column == column), None)
    if asked is None:
        return None
    named = "，".join(f"{one}列{_cell(name)}" for one, name in sorted(shape.headings.items()))
    return f"{asked.material}\n列号：{named}。待判的是第{column}列。", asked.question, options(order)


def look(provider, shape, rows, column, decision, binding, active, *, order="forward", trace=None):
    """The review's own investigation of one heading in one option order: (`investigate.AgentResult`, why the program
    refuses its answer or None). None for a heading that is not asked about."""
    asked = packet(shape, rows, column, order)
    if asked is None:
        return None
    said = lines(shape, rows, column)
    lent, schemas = tools(shape, rows, column)
    try:
        procedure = procedures.block(PROCEDURE)
    except procedures.ProcedureMismatch:
        return investigate.AgentResult(None, "investigation_tool_failed", stage="procedure_mismatch"), None
    result = investigate.agent(provider, decision, *asked, lent, schemas, binding, active, abstain=(OPEN,), trace=trace,
                               supplement=evidence_lines.cards(said, table_question.MEANINGS) + procedure,
                               verdict=evidence_lines.spec(said, needs))
    if result.answer in (None, OPEN):
        return result, None
    return result, evidence_lines.refusal(said[result.answer], result.verdict.basis if result.verdict else (), needs(said[result.answer]))
