"""The review of one money heading of an unread table: its evidence lines, its tools and its look.

`table_question` asks the two judges what a heading's words say and shows them no figure. The review is asked the same
question and has to investigate: it sees what the program worked out over the whole table, reads the rows with their
remarks, and hands in an answer that rests on named lines. It isn't shown the judges' answers, so it can't repeat
them, and what they said is compared with its own afterwards.

Where a balance closes, the arithmetic tells received from paid and a balance from a sum. It never tells money held
from money owed: a debt closes with every way turned. So do units, points and running sums. There `CLOSE` speaks for
none, and the program looks for signs it can test itself (`signs`): what the title, the lines above and the headings
print, and what raises and lowers the figure, for spending raises a debt and lowers an account. `SIGN` says what it
found, with the rows, and no answer about a closing balance stands without a sign of its own and against one of
another kind. On win92 the review model read every closing balance as money held, two debts among them.

Pure and read-only; nothing calls it in the product, and nothing may write from it without a passed sealed test.
"""
import re
from typing import Mapping, NamedTuple

from . import evidence_lines, investigate, procedures, shown_text, table_question, table_shape
from .evidence import Finding, OriginalCells, Tool, render
from .evidence_lines import AGAINST, FOR, HEADING, ROWS, UNKNOWN, Line

OPEN = "OPEN"
_OPEN = "原表的证据分不出是哪一项，或表头另有别的意思"
PROCEDURE = "money-heading"
VERSION = "table-review-v7|" + table_question.VERSION + "|" + evidence_lines.VERSION
LIST_CHARS, SHORT_CHARS = 2400, 400
PAGE, SIDE, CELL_CHARS, WORDS_CHARS = 20, 8, 24, 120
BREAKS = 8  # rows a proposed layout names where it does not close
PROVED = 6  # cells of the asked column a listing names as read: more would not fit the host's receipt of a call
COMPARED = 3  # rows with a sum of its own that a comparison needs: the chain itself already stands on more
# What a title, a line above or a heading prints of a debt. 借贷标志 and 贷方 name a side of a ledger.
_DEBT = re.compile(r"(?<!借)贷(?!方|记(?!卡))|信用卡|欠|应还|應還|透支|授信|已用额度|信用额度|信用額度|剩余本金|本金余额|"
                   r"credit card|card activity|credit limit|\bloan|mortgage|amount due|amount owed|outstanding|overdraft", re.I)
# Of something that is no money at one's disposal: another party's debts, units, points, sums held back, a running sum.
_OTHER = re.compile(r"应收|應收|应付|應付|预收|预付|积分|積分|份额|基金|净值|冻结|凍結|累计|累計|库存|数量|可用|receivable|payable|points|units|cumulative|available", re.I)
# Of another book altogether, wherever it stands: goods in a store, dealings with a customer or supplier.
_BOOK = re.compile(r"品名|规格|库存(?!现金)|入库|出库|仓库|收发|材料明细|单价|往来(?:对账|明细|账(?!号|户)|户(?!名))|供应商|理财|持仓|申购|赎回|stock|supplier|inventory", re.I)
# Who holds the book, and a figure told beside it with its label (可用余额：1000.00), say nothing of the column asked about.
_WHO = re.compile(r"(?:户名|戶名|账户名称|单位名称|客户名称|account (?:name|holder))\s*[:：]?\s*\S+|[^\s:：\-—_/|·,，;；()（）]*?(?:公司|集团|基金会|合作社|事务所|经营部)", re.I)
_TOLD_FIGURE = re.compile(r"(?:[\u4e00-\u9fff]+|(?:[A-Za-z]+ ){0,2}[A-Za-z]+)\s*[:：]?\s*[¥￥$]?\s*-?\d[\d,]*\.\d+", re.I)
# Of money on an account. A printed number or 账户 alone does not say so: a supplier's ledger prints the supplier's.
_HELD = re.compile(r"活期|储蓄|儲蓄|存款|存折|借记卡|(?<!贷记卡)(?<!信用卡)(?<!贷款)(?:账户|帐户|賬戶|戶口)(?:交易|历史|收支|资金)?(?:明细|明細|流水|对账单|月结单)|savings|checking|current account", re.I)
# The company's own ledger of its money: a balance on the debit side is money held there and a debt in a bank's book.
_JOURNAL = re.compile(r"日记账|日記賬|(?:现金|银行存款|存款)(?:收支)?(?:明细|分类)?[账帐](?!户|号)|科目.{0,12}(?:现金|存款)|cash ?book|bank ledger", re.I)
_DEBIT, _CREDIT = frozenset(("借", "借方", "D", "DR", "OD", "欠", "透支")), frozenset(("贷", "貸", "贷方", "C", "CR"))
# What a posting's own words say it is. Spending and fees take from an account and add to a debt; wages and money put
# in do the reverse. A repayment, a loan paid out and plain interest fall on either side, so they are told, not counted.
_IN, _OUT = re.compile(r"收入|收到|转入|轉入|存入|汇入|匯入|进账|入账|paid in|money in|deposit", re.I), re.compile(r"支出|付出|转出|轉出|汇出|匯出|出账|支取|paid out|money out|withdraw", re.I)
_BACK = re.compile(r"退|撤|冲|沖|返|积分|refund|revers|cash ?back", re.I)
_SPENT = re.compile(r"消费|消費|取现|取現|取款|手续费|手續費|年费|年費|短信费|管理费|工本费|罚息|罰息|滞纳金|purchase|cash advance|withdrawal|\bfees?\b|late charge", re.I)
_WAGE = re.compile(r"(?<!计提)(?:工资|工資|奖金|獎金)|salary|payroll", re.I)
# Wages a company books as owed to somebody are no money anybody received.
_ACCRUED = re.compile(r"计提|预提|分配工资|工资结算|应发|应付|accru", re.I)
_CAME = re.compile(r"存入|存款|转入|轉入|汇入|匯入|收入|deposit|transfer in\b", re.I)
_TOLD = {"还款": re.compile(r"还款|還款|归还|歸還|偿还|償還|repay|payment received|autopay", re.I), "利息": re.compile(r"利息|结息|interest", re.I),
         "放款": re.compile(r"放款|贷款发放|借款发放|loan advance|disburs", re.I)}
SIGNS = 2  # rows whose own words have to agree
_LONG = re.compile(r"\d{7,}")


def options(order="forward"):
    """The question's meanings in one option order, with the way out last."""
    listed = list(table_question.MEANINGS.items())
    return {**dict(listed if order == "forward" else reversed(listed)), OPEN: _OPEN}


def _figure(rows, row, column):
    return table_shape.money(rows[row].get(column))


def _chains(shape, rows):
    """The postings of each chain (one account, one currency), in the order the closing reading runs, or as written."""
    kept = {}
    for row in shape.postings:
        kept.setdefault(tuple(str(rows[row].get(column) or "") for column in shape.segment), []).append(row)
    return [run[::-1] if shape.reading and shape.reading.order == "up" else run for run in kept.values()]


def _neighbours(shape, rows, column, before=False):
    """{row: (the column's figure before the row, after it)} for the rows whose neighbour states one."""
    found = {}
    for run in _chains(shape, rows):
        stated = [_figure(rows, row, column) for row in run]
        pairs = zip(run, stated, stated[1:]) if before else zip(run[1:], stated, stated[1:])
        found |= {row: (one, after) for row, one, after in pairs if one is not None and after is not None}
    return found


def _movements(shape, rows):
    """`_neighbours` of the balance that closes, where it moves; {} without one."""
    if not shape.reading:
        return {}
    return {row: pair for row, pair in _neighbours(shape, rows, shape.reading.balance, shape.reading.before).items() if pair[0] != pair[1]}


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


class Signs(NamedTuple):
    """What the program found of whose or what money a closing figure is, for the review to weigh and for `SIGN`."""
    printed: Mapping[str, tuple]  # HELD, OWED, OTHER -> ((row, column, the word), ...) of the title, lines above and headings
    held: tuple  # the postings whose words and movement fit money held only
    owed: tuple  # and money owed only
    wages: tuple  # those of `held` that are wages which raise the figure
    spent: tuple  # and spending that lowers it
    repaid: tuple  # repayments that lower it
    limits: tuple  # words of a debt that only name a figure told above the table (信用额度：50000.00)
    accrued: bool  # a row books wages or costs as owed
    side: str | None  # the side a column prints beside the figure whichever way it moves: DEBIT, CREDIT or None
    journal: bool  # a company's own ledger of its money
    told: tuple  # sentences on what else raises or lowers the figure


def signs(shape, rows, column):
    """`Signs` of a column on the rows whose neighbour states it as well."""
    printed, limits, repaid = {"HELD": [], "OWED": [], "OTHER": []}, [], []
    for row in sorted(rows):
        if shape.header is not None and row <= shape.header:
            for one, text in sorted(rows[row].items()):
                whole = _WHO.sub(" ", str(text or "")) if row < shape.header else str(text or "")
                plain = _TOLD_FIGURE.sub(" ", whole) if row < shape.header else whole
                for meaning, words in (("OWED", _DEBT), ("OTHER", _OTHER), ("OTHER", _BOOK), ("HELD", _HELD)):
                    # Only the asked heading speaks of units or running sums: another column may hold them beside it.
                    if words is _OTHER and row == shape.header and one != column:
                        continue
                    if found := words.search(plain):
                        printed[meaning].append((row, one, found.group()))
                    elif meaning == "OWED" and (found := words.search(whole)):
                        limits.append((row, one, found.group()))  # a limit or a debt told as a figure beside the book
    figures = set(table_question.figures(shape, rows))
    held, owed, wages, out, accrued, ways = [], [], [], [], False, {name: {True: [], False: []} for name in _TOLD}
    for row, (one, after) in _neighbours(shape, rows, column, _before(shape, column)).items():
        text = " ".join(str(cell) for at, cell in rows[row].items() if cell and at not in figures and at not in shape.dates)
        if one == after or _BACK.search(text):
            continue
        accrued |= bool(_ACCRUED.search(text))
        spent, wage = bool(_SPENT.search(text)), bool(_WAGE.search(text))
        came = wage or bool(_CAME.search(text))
        if spent != came:
            (held if came == (after > one) else owed).append(row)
            if wage and after > one:
                wages.append(row)
            if spent and after < one:
                out.append(row)
        for name, words in _TOLD.items():
            if words.search(text):
                ways[name][after > one].append(row)
                if name == "还款" and after < one:
                    repaid.append(row)
    side = _side(shape, rows, column, figures)
    journal = any(text and _JOURNAL.search(str(text)) for row, cells in rows.items() if shape.header is not None and row < shape.header
                  for text in cells.values())
    told = [f"写着{name}的行里，让这个数增加的{len(ways[name][True])}行、减少的{len(ways[name][False])}行" for name in _TOLD if any(ways[name].values())]
    return Signs({meaning: tuple(found) for meaning, found in printed.items()}, tuple(held), tuple(owed), tuple(wages), tuple(out), tuple(repaid), tuple(limits), accrued, side, journal, tuple(told))


def _before(shape, column):
    """Whether the column states what stood before each posting, so that its words belong to the step after it."""
    return bool(shape.reading and shape.reading.before and column == shape.reading.balance)


def _shown_debt(found):
    """Rows that show a debt both ways: spending raises the figure and a repayment lowers it. Either alone is a shop's
    takings or a transfer."""
    return bool(found.owed and found.repaid and not found.held)


def _side(shape, rows, column, figures):
    """The side of the balance a column prints. The same mark on rows that raise the figure and on rows that lower it is
    no way of the posting, so it speaks of the balance."""
    moves = {row: after > one for row, (one, after) in _neighbours(shape, rows, column, _before(shape, column)).items() if one != after}
    for at in shape.headings:
        if at in figures or at in shape.dates or at == column:
            continue
        marks = {row: str(rows[row].get(at) or "").strip().upper() for row in moves}
        for name, side in (("DEBIT", _DEBIT), ("CREDIT", _CREDIT)):
            if marks and set(marks.values()) <= side and len(set(moves.values())) == 2:
                return name
    return None


def _sign(meaning, found, shape, rows, column):
    """(how it stands, the sentence, its rows) of `SIGN` for one meaning of a closing figure."""
    heading, reading = shape.headings.get(column, ""), shape.reading
    debt, other = found.printed["OWED"], found.printed["OTHER"]
    # Columns that name their way by themselves (收入, 支出) say what raises the figure as a posting's words do.
    named = bool(reading and reading.kind == "split" and _IN.search(shape.headings.get(reading.received, ""))
                 and _OUT.search(shape.headings.get(reading.paid, "")))
    rows_held, rows_owed = len(found.held) >= SIGNS and not found.owed, _shown_debt(found)
    say = lambda places: "、".join(f"第{row}行{one}列“{word}”" for row, one, word in places[:ROWS])
    marked = found.side and ("HELD" if (found.side == "DEBIT") == found.journal else "OWED")
    proven = bool(reading) and table_question.money_held(shape, rows, shape.moved)
    parts = ["表内有只有本人账户才有的迹象" if proven else "表内没有只有本人账户才有的迹象",
             f"表头和表上方写着欠款一类的字：{say(debt)}" if debt else "表头和表上方没有欠款一类的字",
             f"写着不是账户里的钱的字：{say(other)}" if other else "",
             f"写着账户一类的字：{say(found.printed['HELD'])}" if found.printed["HELD"] else "表头和表上方没有账户一类的字",
             f"消费、取现、费用让它增加，或工资、存入让它减少的{len(found.owed)}行；反过来的{len(found.held)}行",
             "收、付两列的表头写明了方向，收的让它增加" if named else "",
             f"余额旁边每行都写着{'借' if found.side == 'DEBIT' else '贷'}方，不随增减变化，"
             f"{'这是单位自己记的账' if found.journal else '这不是单位自己记的账'}" if found.side else "", *found.told]
    said = "；".join(part for part in parts if part)
    # Signs of two kinds settle nothing: whichever is right, the table doesn't say it by itself.
    account = bool(found.printed["HELD"]) or proven or found.journal
    if meaning == "OTHER":
        if _OTHER.search(heading) and not _DEBT.search(heading):
            # The asked heading itself says so; 可用余额 in an account's own statement may be its only balance.
            return UNKNOWN if account and reading and column == reading.balance and re.search(r"可用|累[计計]余额|available", heading, re.I) else FOR, said, ()
        return FOR if other and not (account or debt or found.held or found.owed or named or marked) else UNKNOWN, said, ()
    if meaning == "OWED":
        against = rows_held or named or marked == "HELD"
        stands = AGAINST if against else FOR if (rows_owed or debt or marked) and not (other or found.held or account) else UNKNOWN
        return stands, said, found.held
    if found.owed or other or marked == "OWED" or found.accrued:
        return AGAINST, said, found.owed
    # A savings book may name a card or a loan as well. Wages that raise it and spending that lowers it settle that.
    if debt or found.limits:
        return FOR if found.wages and found.spent and not _DEBT.search(heading) else AGAINST, said, ()
    # The import lays a table out only on such a proof (`table_question.money_held`); the review asks for no less.
    # Wages alone may be what a company owes its staff: an account shows spending too, or says what it is.
    if found.wages and not (found.spent or found.printed["HELD"] or named):
        return UNKNOWN, said, ()
    return FOR if proven and table_question.doubt(shape, rows) != "side_against_the_balance" else UNKNOWN, said, ()


def lines(shape, rows, column):
    """{meaning: the program's comparisons for and against it}. Every meaning gets the same codes."""
    seen, heading = _seen(shape, rows, column), shape.headings.get(column, "")
    n, most = len(seen["rows"]), lambda name: n >= COMPARED and len(seen[name]) >= len(seen["rows"]) * table_shape.FILLED
    reading = shape.reading
    # A second column that repeats the balance on every row is one like it; any other shows no sign of what it holds.
    closing = not reading or not reading.before and (column == reading.balance or n >= COMPARED and len(seen["after"]) == n)
    found_signs = signs(shape, rows, column)
    signed = {one: _sign(one, found_signs, shape, rows, column) for one in ("HELD", "OWED", "OTHER")}
    # Which way money came is told only where the table shows whose the balance is. Where it is a debt, spending raises
    # it and a repayment lowers it, so what raises it was paid and what lowers it was received.
    up = down = None
    if reading:
        balance = signs(shape, rows, reading.balance)
        if _sign("HELD", balance, shape, rows, reading.balance)[0] == FOR:
            up, down = "rises", "falls"
        elif _shown_debt(balance) and _sign("OWED", balance, shape, rows, reading.balance)[0] == FOR:
            up, down = "falls", "rises"
    found = {}
    for meaning in table_question.MEANINGS:
        sum_ = meaning in ("IN", "OUT", "SUM")
        if n < COMPARED:
            close = (UNKNOWN, "没有能逐行合上的余额，或可比的行不到3行")
        elif column == reading.balance and not reading.before or most("after") and not most("moves"):
            close = ((UNKNOWN, f"这一列{n}行都随每笔金额逐行变动；账户里的钱、欠款、份额、积分和累计的合计都会这样，算术分不出") if meaning in ("HELD", "OWED", "OTHER")
                     else (AGAINST, "这一列是每笔以后的数，逐行随金额变动"))
        elif most("before") and not most("moves"):
            close = (FOR, f"{len(seen['before'])}行等于这笔以前的余额") if meaning == "BEFORE" else (AGAINST, "这一列等于每笔以前的余额")
        elif most("moves"):
            ways = up if meaning == "IN" else down
            if not sum_:
                close = AGAINST, f"这一列{n}行的数就是余额变动的数，不是余额，也不是别的数"
            elif meaning == "SUM":
                close = FOR, f"这一列{n}行的数就是余额变动的数"
            elif not (most("rises") or most("falls")) or ways and not most(ways):
                close = AGAINST, f"写着数的行里，余额增加{len(seen['rises'])}行、减少{len(seen['falls'])}行"
            elif not ways:
                close = UNKNOWN, "表里没有说明余额是账户里的钱还是欠款，涨跌说明不了收付"
            else:
                close = FOR, f"写着数的{n}行，余额都{'增加' if ways == 'rises' else '减少'}（余额是{'账户里的钱' if up == 'rises' else '欠款'}）"
        elif not seen["moves"] and not seen["after"] and not reading.fee:
            close = ((AGAINST, f"可比的{n}行，没有一行的数等于余额变动或余额") if meaning != "OTHER"
                     else (FOR, f"可比的{n}行，没有一行的数等于余额变动或余额"))
        else:
            close = (UNKNOWN, f"可比的{n}行里，{len(seen['moves'])}行等于余额变动")
        rows_ = seen[down if meaning == "IN" else up] if up and meaning in ("IN", "OUT") and close[0] == AGAINST else seen["rows"]
        said = [Line("CLOSE", *close, (column,), tuple(rows_[:ROWS]))]
        if meaning in signed and (closing or meaning != "OTHER" or seen["after"]):
            stands, told, at = signed[meaning] if closing or meaning == "OTHER" and _OTHER.search(heading) else (
                UNKNOWN, "这一列不是程序逐行合上的那个余额，没有能说明它是账户里的钱还是欠款的迹象", ())
            said.append(Line("SIGN", stands, told, (column,), tuple(at[:ROWS])))
        found[meaning] = tuple(said)
    return found


def needs(said):
    """An answer rests on the heading, on a comparison that speaks for it, and for what a balance is on a sign the
    program found: without one no such answer stands, however plain the heading looks."""
    return (HEADING, *(line.code for line in said if line.code == "SIGN" or line.stands == FOR and line.code == "CLOSE"))


def _cell(text, limit=CELL_CHARS):
    text = " ".join(str(text).split())
    if table_shape.money(text) is None and not table_shape.dated(text):
        text = _LONG.sub("〔长号码〕", text)
    return shown_text.as_data(text, options=(*options(), *options().values()), limit=limit).text


def _row(shape, rows, row, columns, limit=CELL_CHARS):
    return f"第{row}行：" + "，".join(f"{column}列{_cell(rows[row][column], limit)}" for column in columns if rows[row].get(column) not in (None, ""))


def _finding(said, limit, columns, *, kind=Finding, **numbers):
    text, cut = render(said, limit)
    return kind(text, numbers, tuple(("table", row, column) for row, column in columns), cut)


def _listing(shape, rows, column, said, shown, places, /, **numbers):
    """A finding that writes out whole rows. Where these show cells of the asked column on postings, each written in full,
    it is a reading of the original (`OriginalCells`) and cites the first of those cells; a count, a heading or a cell
    that is masked, shortened or empty never is."""
    read = [row for row in shown if row in shape.postings and _figure(rows, row, column) is not None
            and _cell(rows[row][column]) == _cell(rows[row][column], len(str(rows[row][column])) + 1)]
    if not read:
        return _finding(said, LIST_CHARS, places, **numbers)
    return _finding(said, LIST_CHARS, [(row, column) for row in read[:PROVED]], kind=OriginalCells, **numbers, original_rows=len(read))


def _picked(text):
    """The rows a request like "12-20" or "5,9,12" names, in its order."""
    found = []
    for part in text.split(","):
        first, _, last = part.partition("-")
        found += range(int(first), min(int(last or first), int(first) + PAGE) + 1)
    return list(dict.fromkeys(found))


def _closes(shape, rows, received, paid, amount, balance, before, owed):
    """[(row, whether the figures the layout names account for the balance's movement)] of every row it can compare."""
    sign = -1 if owed else 1
    figure = lambda row, column: (_figure(rows, row, column) if column else None) or 0
    signed = bool(amount) and any(figure(row, amount) < 0 for row in shape.postings)
    told = []
    for row, (one, after) in _neighbours(shape, rows, balance, before).items():
        moved = after - one
        if amount:
            told.append((row, moved == sign * figure(row, amount) if signed else abs(moved) == abs(figure(row, amount))))
        else:
            told.append((row, moved == sign * (abs(figure(row, received)) - abs(figure(row, paid)))))
    return told


def tools(shape, rows, column):
    """({name: Tool}, {name: schema}) over this one table: its heading and what stands above and below it, chosen rows,
    what a column's cells are, a layout the model proposes, and the rows by which a column rises and falls. No tool
    says which layout is right. The other party's long numbers are never shown."""
    figures = table_question.figures(shape, rows)
    columns = sorted({one for row in shape.postings for one in rows[row]})
    # A clock, a serial and an account say nothing about what a posting is for.
    words = [one for one in columns if one not in figures and one not in shape.dates
             and any(re.search(r"[^\W\d_]{2}", str(rows[row].get(one, ""))) for row in shape.postings)]
    span = f"流水在第{shape.postings[0]}到{shape.postings[-1]}行，共{len(shape.postings)}行"
    written = lambda row: [one for one, text in sorted(rows[row].items()) if str(text or "").strip()]

    def headings(_binding, _target):
        above = [row for row in sorted(rows) if row < shape.header and written(row)]
        said = [f"表头在第{shape.header}行。{span}。", "表头：" + "，".join(f"{one}列{_cell(name, WORDS_CHARS)}" for one, name in sorted(shape.headings.items())),
                "表头以上：" + ("" if above else "没有文字"), *(_row(shape, rows, row, written(row), WORDS_CHARS) for row in above)]
        return _finding("\n".join(said), LIST_CHARS, [(row, one) for row in (*above, shape.header) for one in written(row)], above=len(above))

    def notes(_binding, _target):
        beside = [row for row in sorted(rows) if row > shape.header and row not in shape.postings and written(row)]
        said = [f"{span}。不是流水的行共{len(beside)}行：" if beside else f"{span}。表头以下没有别的文字行。",
                *(_row(shape, rows, row, written(row), WORDS_CHARS) for row in beside)]
        return _finding("\n".join(said), LIST_CHARS, [(row, one) for row in beside for one in written(row)], notes=len(beside))

    def picked(_binding, target):
        asked = _picked(target["rows"])[:PAGE]
        shown = [row for row in asked if row in rows and written(row)]
        missing = [row for row in asked if row not in shown]
        return _listing(shape, rows, column, f"{span}。\n" + "\n".join(_row(shape, rows, row, written(row)) for row in shown)
                        + (f"\n没有文字或不在表内的行：{len(missing)}行。" if missing else ""), shown, [(row, one) for row in shown for one in written(row)][:PROVED], rows=len(shown))

    def facts(_binding, target):
        one = target["column"]
        filled = [row for row in shape.postings if str(rows[row].get(one) or "").strip()]
        texts = [str(rows[row][one]).strip() for row in filled]
        numbers = [table_shape.money(text) for text in texts]
        dates, sums = sum(map(table_shape.dated, texts)), [n for n, text in zip(numbers, texts) if n is not None and not table_shape.dated(text)]
        counts = dict(filled=len(filled), different=len(set(texts)), dates=dates, figures=len(sums), below=sum(n < 0 for n in sums), zero=sum(n == 0 for n in sums))
        return _finding(f"第{one}列{_cell(shape.headings.get(one, '（无表头）'), WORDS_CHARS)}：{len(shape.postings)}行流水里{len(filled)}行有值，{counts['different']}种不同的值。"
                        f"日期{dates}行，数字{len(sums)}行（负数{counts['below']}行，零{counts['zero']}行，带小数{sum('.' in text for text in texts if table_shape.money(text) is not None)}行），"
                        f"其他文字{len(filled) - dates - len(sums)}行。", SHORT_CHARS, [(row, one) for row in filled[:ROWS]], **counts)

    def layout(_binding, target):
        received, paid, amount, balance = (target[name] for name in ("received", "paid", "amount", "balance"))
        named = [one for one in (received, paid, amount, balance) if one]
        if len(set(named)) != len(named) or bool(amount) == bool(received or paid):
            return _finding("这样的读法不成立：同一列只能用一次；金额列与收、付两列二选一，不用的填0。", SHORT_CHARS, [], steps=0, closed=0)
        told = _closes(shape, rows, received, paid, amount, balance, target["when"] == "before", target["kind"] == "owed")
        broken = [row for row, fits in told if not fits]
        return _finding(f"按这样的读法，能比的{len(told)}步里合上{len(told) - len(broken)}步。"
                        + (f"没合上的行：{'、'.join(map(str, broken[:BREAKS]))}{'等' if len(broken) > BREAKS else ''}。" if broken else "")
                        + "合上不说明收付的方向，也不说明是谁的钱。", SHORT_CHARS, [(row, balance) for row, _ in told[:ROWS]], steps=len(told), closed=len(told) - len(broken))

    def ways(_binding, target):
        one = target["column"]
        sides = {way: [row for row, (first, after) in _neighbours(shape, rows, one).items() if first != after and (after > first) is way] for way in (True, False)}
        said, shown = [], []
        for way, name in ((True, "增加"), (False, "减少")):
            kept, known = [], set()
            for row in sides[way]:  # one row for each different wording first
                wording = tuple(str(rows[row].get(word, "")) for word in words if not _LONG.search(str(rows[row].get(word, ""))))
                if wording not in known:
                    known.add(wording)
                    kept.append(row)
            kept = kept[:SIDE]
            shown += kept
            said.append(f"第{one}列的数比上一笔{name}的行（{len(sides[way])}行，列出{len(kept)}行）：\n"
                        + "\n".join(_row(shape, rows, row, [*words, *figures]) for row in kept))
        return _listing(shape, rows, column, "\n".join(said), shown, [(row, one) for row in shown][:PROVED], rises=len(sides[True]), falls=len(sides[False]))

    closed = lambda **properties: {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}
    whole = lambda among: {"type": "integer", "enum": among}
    lent = {
        "table_headings": (LIST_CHARS, headings, "读整行表头，和表头以上的全部文字。", closed()),
        "table_notes": (LIST_CHARS, notes, "读表头以下不是流水的行：表后说明、合计、图例。", closed()),
        "table_rows": (LIST_CHARS, picked, f"读指定的行，带全部格。rows 写行号，如 5,9,12 或 12-20，一次最多{PAGE}行。",
                       closed(rows={"type": "string", "pattern": r"^[1-9][0-9]{0,6}(-[1-9][0-9]{0,6})?(,[1-9][0-9]{0,6}(-[1-9][0-9]{0,6})?)*$", "maxLength": 16})),
        "column_facts": (SHORT_CHARS, facts, "数一列有值的行、不同的值、日期、数字、负数和文字各多少。", closed(column=whole(columns))),
        "check_layout": (SHORT_CHARS, layout, "验算你提出的读法：收、付、金额、余额各是哪一列（不用的填0），余额是每笔以后还是以前的数，按账户里的钱还是欠款算。"
                         "只回答合上几步、哪些行没合上。", closed(received=whole([0, *figures]), paid=whole([0, *figures]), amount=whole([0, *figures]), balance=whole(figures),
                                                 when={"type": "string", "enum": ["after", "before"]}, kind={"type": "string", "enum": ["held", "owed"]})),
        "balance_ways": (LIST_CHARS, ways, "对一列数，分开列出比上一笔增加的行和减少的行，连同摘要等文字，用来看是什么事让它增加。", closed(column=whole(figures))),
    }
    return {name: Tool(limit, run, text, schema) for name, (limit, run, text, schema) in lent.items()}, {name: one[3] for name, one in lent.items()}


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
