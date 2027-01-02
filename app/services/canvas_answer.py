"""The answer as the person is shown it.

A question about the books is answered by what the program read (`canvas_flows`, `canvas_library`), whole and in its
own words. The model chooses what to read. Its sentences are not shown beside the results: one that names the wrong
month, side or "largest" reads as well as a right one, and checking free text for that has no end.
"""
from decimal import Decimal
import re
import unicodedata

from ..money import money_decimal
from . import canvas_asked, canvas_free, canvas_claims, canvas_dates, canvas_flows, canvas_hours, canvas_kept, canvas_library, canvas_limits, canvas_named, case_database
from .canvas_flows import CURRENCIES

ANSWER_TOOL = "case_db_answer"
_SIGNS = "|".join(sorted(map(re.escape, {*CURRENCIES, *CURRENCIES.values()}), key=len, reverse=True))
_MONEY = re.compile(rf"(?P<before>{_SIGNS})?\s*(?<![\w.])(?P<number>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)"
                    rf"\s*(?P<unit>万|亿|千)?\s*(?P<after>{_SIGNS})?", re.I)
# A price needs the entire expression. Neither a search hit nor a number left after
# stripping dates and identifiers proves the sign, currency or scale of a contract.
_POWERS = {"十": 1, "百": 2, "千": 3, "万": 4, "十万": 5, "百万": 6, "千万": 7, "亿": 8,
           "十亿": 9, "百亿": 10, "千亿": 11, "万亿": 12}
_PRICE_UNIT = re.compile(rf"(?P<scale>{'|'.join(_POWERS)})?\s*+(?P<after>元人民币|人民币元|圆|{_SIGNS})?", re.I)
_PRICE_MONEY = re.compile(
    rf"(?P<sign>[+-])?\s*+(?:(?P<before>{_SIGNS})\s*+(?P<inner>[+-])?\s*+)?"
    rf"(?P<number>(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?|\.\d+)\s*+{_PRICE_UNIT.pattern}整?", re.I)
_PRICE_MARKS = str.maketrans("＋－−负，．", "+---,.")
_FIGURE = r"[\d零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟]"
_OTHER_MONEY = re.compile(rf"(?:{_SIGNS})\s*[+-]?\s*{_FIGURE}|{_FIGURE}\s*(?:{_SIGNS}|圆|角)", re.I)
_DATES = re.compile(r"(?:(\d{4})\s*[-年/.]\s*)?(\d{1,2})\s*[-月/]\s*(\d{1,2})\s*日?(?!\d)")
_NOISE = re.compile(r"\d{4}\s*年(?:\s*\d{1,2}\s*月(?:份)?)?|\d{1,2}\s*月份?|\d{1,2}:\d{2}(?::\d{2})?|\d{1,2}\s*[点时分](?:钟)?|第\s*\d+\s*[行列页项笔条]"
                    r"|\d{9,}|[A-Za-z_]+[-_]?\d[\w-]*|\d+\s*(?:天|个月|周|年|行|列|页|项|小时|号)|(?:流水号|编号|序号)\D{0,3}\d+|^\s*\d+[.、)）]\s")
# A greeting or thanks from the person asks for no reading.
_CHAT = re.compile(r"(?:你好|您好|嗨|hi|hello|早上好|下午好|晚上好|谢谢|多谢|感谢|辛苦|好的?|嗯+|行|知道了|明白|再见|没事|没有了|不用|不必|可以|对|我|的|ok|你|您|了|啊|呀|哈|吧|[\s，,。.！!～~])+", re.I)
SHOWN, LARGEST = 3, 100_000
NOTHING = "这次没有得到能与流水核对的结果，请换个说法再问。"
WORDLESS = "这次没有写文字说明。如果做过操作，结果见上面的步骤。以上不是查账结果，要查账请再问一次。"
_CITED = re.compile(r"\[{1,2}\s*R(\d{1,3})\s*\]{1,2}")


def price_of(expression, declarations=()):
    """A single currency and an exact signed amount, or no proof. Scale before testing cents."""
    match = _PRICE_MONEY.fullmatch(expression.strip().translate(_PRICE_MARKS))
    if not match or match["sign"] and match["inner"]:
        return None
    marks = {mark.upper() for mark in (match["before"], match["after"]) if mark}
    if not marks:
        return None
    for kind, unit in declarations:
        declared = _PRICE_UNIT.fullmatch(unit)
        if not declared or not declared["after"] or declared["scale"] != (match["scale"] if kind == "单位" else None):
            return None
        marks.add(declared["after"].upper())
    codes = {"CNY" if mark in ("元人民币", "人民币元", "圆") else CURRENCIES.get(mark, mark) for mark in marks}
    if len(codes) != 1:
        return None
    sign = match["sign"] or match["inner"] or ""
    digits = match["number"].replace(",", "")
    # Multiplication under Decimal's current precision may erase a nonzero remainder.
    try:
        return money_decimal(f"{sign}{digits}e{_POWERS.get(match['scale'], 0)}"), codes.pop()
    except ValueError:
        return None


def _amounts(text):
    """(value, currency or None) of every number the sentence means as money."""
    found = []
    for match in _MONEY.finditer(text):
        number, before, after = match["number"], match["before"], match["after"]
        plain = Decimal(number.replace(",", ""))
        rest = text[match.end():].lstrip()
        if not (before or after or match["unit"]):
            if re.match(r"笔|条|次|对|个|家|方|%|％", rest) or "." not in number and "," not in number and plain < 100:
                continue
        elif match["unit"] and not (before or after) and re.match(r"笔|条|次|个", rest):
            continue
        value = plain * {"千": 1000, "万": 10_000, "亿": 100_000_000, None: 1}[match["unit"]]
        names = {CURRENCIES.get(mark.upper(), CURRENCIES.get(mark, mark.upper())) for mark in (before, after) if mark}
        if len(names) > 1:
            # 700.00 元 USD: the plain word gives way to the code.
            names.discard("CNY")
        found.append((value, names.pop() if len(names) == 1 else None))
    return found


def amounts_of(clause):
    return _amounts(_NOISE.sub(" ", _DATES.sub(" ", clause)))


def mentions_money(clause):
    """Even an unreadable second amount is evidence against a unique price."""
    return bool(_OTHER_MONEY.search(clause.translate(_PRICE_MARKS)) or amounts_of(clause))


_PAID = re.compile(r"实付|(?:转|付|打|汇|收)(?:给|了|到|过|款)|多少钱|流水")
_ASKS = re.compile(r"请问|请提供|请告[知诉]|请确认|哪一?[个年位家]|是指|您想|需要我")


def of_documents(facts):
    if set(canvas_library.contracts(facts.question)) - facts.trades or "知识库" in facts.question:
        return True
    if not facts.pieces:
        return bool(canvas_library.ABOUT.search(facts.question))
    # Beside 合同.docx on the disk, the contract is that file.
    return any(word not in "".join(facts.files) for word in canvas_library.ABOUT.findall(facts.apart)) or "本案" in facts.apart and bool(
        canvas_library.ABOUT.search(facts.apart))


def again(facts, text, described=False):
    """What to tell the model when it should read on before the person is answered, else None."""
    if facts.unread == case_database.BUSY or facts.uncompared:
        return None
    text = _CITED.sub("", text).strip()
    if of_documents(facts) and not facts.documents and (facts.used or described):
        return "用户还问到合同等资料。用 case_library_search 查原文。"
    if facts.documents and not facts.found() and not facts.flows and not facts.empties and _PAID.search(facts.question) and (
            canvas_claims.asks_books(facts.question) or not any("**资料《" in one for one in facts.documents)):
        return "用户还问了实际转了多少钱。" + ("用户点名了对方，就用 case_db_summary 按这个对方查流水。编号像流水号，就填 trade_no 查。都不是就直接结束，不要拿全案流水去凑。"
                                         if facts.absent - facts.trades else "用 case_db_summary 查流水。")
    if not facts.used:
        if described or not text or facts.earlier and not _CHAT.fullmatch(facts.question):
            return "先别回答，也别问用户。用 case_db_summary 查，没说哪个账户就按本案全部本方账户。"
        return None
    if facts.nothing and not facts.found() and not facts.flows:
        return "这个条件没有查到。换成 case_db_summary 填条件再核对一次。" + _reminder(facts)
    if facts.cut:
        return facts.cut + _reminder(facts)
    if facts.refused:
        return f"有一次查询没有执行：{facts.refused}那次要查的还没有查，改好再查一次。" + _reminder(facts)
    if facts.unshown or not facts.blocks and not facts.flows:
        return "刚才查到的数不会显示给用户。用 case_db_summary 填条件再查，或者在 case_db_query 里带上 flow_no。" + _reminder(facts)
    if _ASKS.search(text) and facts.empties and not facts.found():
        return "先别问用户。改条件再查一次，条件写全人名，不确定的条件不填。" + _reminder(facts)
    return None


def _reminder(facts):
    return f"本案出现过的对方有：{'、'.join(facts.parties)}。" if facts.parties else ""


def _whole(blocks, facts):
    """Without the ones another carries whole, such as the same passages found by fewer words."""
    return [one for one in blocks if not any(_carries(other, one, facts) for other in blocks)]


def _carries(other, one, facts):
    # How many a list leaves out is no part of what it has: the first two of six are in the six. The largest two are not
    # told by the same two somewhere in a list by time.
    if one in facts.orders and facts.orders[one] != facts.orders.get(other):
        return False
    lines, more = ({line for line in block.splitlines() if not line.startswith("以上按")} for block in (one, other))
    return one != other and (one in other or lines < more)


def uncited(text):
    return _CITED.sub("", text)


LIBRARY_CHANGED = "本案知识库的授权、版本或原件已变化，原引文与金额对照已撤下。请重新查证。"


def answer(facts, text, other=False):
    if not canvas_library.current(facts):
        return LIBRARY_CHANGED
    result = _answer(facts, text, other)
    return canvas_flows.presented(facts, result) if canvas_library.current(facts) else LIBRARY_CHANGED


def _words(text, *, markdown=False):
    # Reference definitions, HTML and auto-links must not turn the model's words into a canvas action.
    return re.sub("ftrow:", "ftrow：", canvas_flows.unlinked(text, markdown=markdown), flags=re.I)


def _answer(facts, text, other):
    """`other`: the person asked for more than the books, or the model did more, such as a file or a reminder."""
    cited, text = {int(number) for number in _CITED.findall(text)}, _words(_CITED.sub("", text)).strip()
    if other and text and canvas_claims.file_work(facts):
        # The books were looked at on the way, for nothing the person asked.
        return text + "\n\n以上不是查账结果。" + ("另外查到的流水和资料没有列出，可以单独再问。" if facts.used else "")
    if facts.used or facts.unfinished or facts.unread:
        results = _results(facts, cited)
        if other and text and results == NOTHING:
            return text + "\n\n以上内容没有和本案流水核对，不能当作查账结果。"  # What was done to a file stands without a word on the books.
        return results + (f"\n\n**其他部分**（不是查账结果）\n\n{text}" if other and text else "")
    if not text:
        # A file was worked on or a tool used, and the model closed without a word. What came of it stands in its steps.
        return WORDLESS if other else NOTHING
    if _CHAT.fullmatch(facts.question) and not facts.pieces:
        return text
    if facts.earlier and not other:
        # A retained result is history. Its references belong to the answer
        # that published them, even when this question has the same session.
        history = _results(facts.earlier, set())
        shown = _words(history, markdown=True)
        note = "原件位置仅作历史记录，请重新查账后再打开原件。" if history != shown else ""
        return "这一问没有重新查账，没有得到新的答复。下面是上一次查到的结果。" + note + "\n\n" + shown
    return text + "\n\n以上内容没有查本案流水，不能当作查账结果。"


def beside(facts, holds, text):
    if not canvas_library.current(facts):
        return LIBRARY_CHANGED
    result = _beside(facts, _words(holds), text)
    return canvas_flows.presented(facts, result) if canvas_library.current(facts) else LIBRARY_CHANGED


_FIGURE = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d{2}|\d+(?=\s*(?:笔|条|元|万元|美元)))(?![\d]|[.,]\d)")


_DIGITS = {digit: value for value, digits in enumerate(("零〇", "一壹", "二两贰", "三叁", "四肆", "五伍", "六陆", "七柒", "八捌", "九玖")) for digit in digits}
# 两笔. 每一笔, 另一笔 and a mere 一笔 count nothing, 待认定一笔 and 共一笔 do.
_IN_WORDS = re.compile(r"(?<![第每这那某另哪任逐同单几数一二三四五六七八九十百千万])(?!(?<!认定)(?<!确认)(?<!共)(?<!有)一\s*[笔条])([零〇一二两三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]+)(?=\s*[笔条])")
_OPEN = r"(?:待|未|没有?|尚未|不)(?:能|经|曾|予|作)?(?:认定|确认|确定|判定|核实|核对|核|定|决)|存疑|有疑问"
_SURE = r"(?:已经?|均|都)(?:确认|认定|判定|确定|核实)"
_NEAR = r"[^\d笔条元，,。；;\n]{0,8}?"
_STATES = re.compile(rf"(?:(?P<open>{_OPEN})|{_SURE}){_NEAR}(?P<number>\d+)\s*[笔条]|(?P<before>\d+)\s*[笔条]{_NEAR}(?:(?P<after>{_OPEN})|{_SURE})")
# 待认定 2 笔 CNY 37,300.00, and 待认定 1,200.00 元.
_STATED_SUMS = re.compile(rf"(?:(?P<open>{_OPEN})|{_SURE}){_NEAR}(?:\d+\s*[笔条]{_NEAR})?(?P<number>\d+(?:\.\d+)?)(?!\s*[笔条\d.])|(?P<before>\d+(?:\.\d+)?)\s*(?:元|[A-Z]{{3}}){_NEAR}(?:(?P<after>{_OPEN})|{_SURE})")


def _written_out(match):
    """两 is 2 and 一百零三 is 103. A count beyond that is no count the program shows."""
    total = part = 0
    for sign in match[1]:
        if sign in _DIGITS:
            part = part * 10 + _DIGITS[sign]
        else:
            total, part = total + (part or 1) * {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000}.get(sign, 10 ** 9), 0
    return f"{total + part} "


def _states(text):
    """{(open or not, payments or money, how many or how much)}"""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text)
    return {(bool(match["open"] or match["after"]), kind, Decimal(match["number"] or match["before"]))
            for kind, form in (("笔", _STATES), ("元", _STATED_SUMS)) for match in form.finditer(text)}


def _unnamed(block):
    """Whether a table names the confirmed or the open ones beside a count without its unit: whose it is depends on the heading."""
    return block.lstrip().startswith("|") and re.search(r"确认|认定|待核", block) and re.search(r"\|\s*\d+\s*(?=\|)", block)


_ARROW = re.compile(r"([^\s|：:，,。；;、（）()*]+)(?:\s*[（(][^（）()\n]*[）)])?\s*(?:→|->|⇒|=>|付给|转给|汇给|支付给)\s*([^\s|：:，,。；;、（）()*]+)")


def _paid_whom(text):
    """{(payer, payee)} that a text or its tables tell of."""
    text = unicodedata.normalize("NFKC", text).replace("**", "")
    pairs, at = set(_ARROW.findall(text)), None
    for line in text.split("\n"):
        if not line.lstrip().startswith("|"):
            at = None
            continue
        cells = [re.sub(r"\s*\([^()]*\)$", "", cell.strip()) for cell in line.strip().strip("|").split("|")]
        if "付款方" in cells and "收款方" in cells:
            at = cells.index("付款方"), cells.index("收款方")
        elif at and len(cells) > max(at) and all(cells[one] and not re.fullmatch(r":?-+:?", cells[one]) for one in at):
            pairs.add((cells[at[0]], cells[at[1]]))
    return pairs


def _borne_out(text, shown):
    """The model's words without the lines and tables whose counts or amounts the program does not show,
    or shows under another name: 待认定 15 笔 where 15 are confirmed; nor those in which somebody pays whom the program
    does not show as paid by them, whatever the amount."""
    said, paid = _states(shown), _paid_whom(shown)
    known = {one.replace(",", "") for one in re.findall(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?(?![\d]|[.,]\d)", shown)}
    known |= {one.removesuffix(".00") for one in known}

    def fits(block):
        block = _IN_WORDS.sub(_written_out, unicodedata.normalize("NFKC", block))
        return not _unnamed(block) and _paid_whom(block) <= paid and all(one.replace(",", "") in known for one in _FIGURE.findall(block)) and _states(re.sub(r"[*_`|]", " ", block)) <= said
    kept, table = [], []
    for line in [*text.split("\n"), None]:
        if line is not None and line.lstrip().startswith("|"):
            table.append(line)
            continue
        if table and fits("\n".join(table)):
            kept += table
        table = []
        if line is not None and fits(line):
            kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def _beside(facts, holds, text):
    """The contents of the files that were made, then what else was read, without what was read for a file, then the model's words."""
    cited, text = {int(number) for number in _CITED.findall(text)}, _words(_CITED.sub("", text)).strip()
    results = _results(facts, cited, True) if facts.used or facts.unfinished or facts.unread else NOTHING
    text = _borne_out(text, f"{holds}\n{results}") if holds else text
    return "\n\n".join(filter(None, [holds, results != NOTHING and results, text and f"**其他部分**（不是查账结果）\n\n{text}"]))


# People write what they like there. It says neither what was paid nor which way, nor what it was for.
_REMARK = "摘要、备注多由办理转账的人自行填写，只作线索，不能证明钱的实际用途，也不改变流水登记的金额、币种和收付方向。"
_BY_SUMMARY = "按摘要查的，摘要没有写这些字的流水不在内。"


OTHER = "以下是另外查到的，和问话的条件没有全部对上，不能当作对问话的回答。"


def _listed(block):
    return canvas_flows.listed_flows(block)


def _many(block):
    """How many payments a result counts, or None where it does not say."""
    many = re.search(r"共 (\d+) 笔", block)
    return int(many[1]) if many else None


def _linked_rows(block):
    for line in block.splitlines():
        if line.startswith("| "):
            for flow in _listed(line):
                yield flow, [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]


def _memo_result(block, clue):
    """A substring hit can be part of a larger number or refer to another item."""
    if block.startswith(canvas_flows.NONE):
        return block + "\n\n" + _REMARK
    item = clue["item"] or ""
    if item in ("款项", "转账", "流水"):
        item = ""
    wanted = {item + clue["word"], clue["word"] + item}
    rows = [cells for _, cells in _linked_rows(block)]
    unique = (_many(block) == 1 and len(rows) == 1 and len(rows[0]) == len(canvas_flows.LINE)
              and re.sub(r"\s", "", rows[0][canvas_flows.LINE.index("摘要")]) in wanted)
    warning = "" if unique else "仅凭摘要不能确定所问的是哪一笔。以下是按字样查到的流水，请核对原件。\n\n"
    return warning + block + "\n\n" + _REMARK + _BY_SUMMARY


def _condition(block):
    """What a result was asked for, from its first line."""
    line = block.splitlines()[0].removeprefix(canvas_flows.NONE + "符合条件的流水**：")
    return re.sub(r"（本案本方账户.*", "", line).strip("*")[:120]


def _twice(blocks):
    """The payments listed in more than one result: a reader may take them for several."""
    places, numbers = {}, {}
    for at, block in enumerate(blocks):
        for flow, cells in _linked_rows(block):
            places.setdefault(flow, set()).add(at)
            if len(cells) == len(canvas_flows.LINE) and cells[6] != "未写":
                numbers[flow] = cells[6]
    again = [flow for flow, some in places.items() if len(some) > 1]
    if not again:
        return ""
    return f"流水 {'、'.join(numbers[one] for one in again)} " if len(again) <= 3 and numbers.keys() >= {*again} else f"有 {len(again)} 笔流水"


def _results(facts, cited, held=False):
    """The results that answer. The model's choice may add to them, but leaves out nothing of a short answer:
    asked what came in and what went out, it may well name one of the two. What is left out is named."""
    numbered = canvas_asked.of_numbers(facts)
    if facts.settled:
        settled = [one for one in facts.blocks if one in facts.settled]
        if clue := canvas_asked.memo(facts):
            if len(settled) != 1 or not any(one.block == settled[0] and one.given.get("summary") == clue["word"]
                                            for one in facts.searches):
                return NOTHING
            return _memo_result(settled[0], clue)
        return "\n\n".join(settled)
    if facts.only and numbered:
        # Nothing but this payment was asked for. Whatever else was searched says nothing of it.
        return "\n\n".join(_whole(numbered, facts))
    shorter = [*canvas_hours.fuller(facts), *canvas_limits.dropped(facts), *canvas_named.aside(facts)]
    longer = [one for one in facts.searches if one not in shorter]
    # The whole case is no answer to what was named, and never stands before one.
    broad = {one.block for one in facts.searches if canvas_asked.everything(one)} - {one.block for one in facts.searches if not canvas_asked.everything(one)}
    fits = {one.block for one in facts.searches if canvas_asked.named(facts, one)}
    wide = {one.most for one in facts.searches if one.block in broad} - {one.most for one in facts.searches if one.block not in broad} if fits else ()
    most = {key: text for key, text in facts.most.items() if key not in wide and not any(one.most == key for one in shorter) or key not in wide and any(one.most == key for one in longer)}
    shorter = {one.block for one in shorter} - {one.block for one in longer}
    every = _whole([one for one in dict.fromkeys(facts.blocks) if one not in shorter and not (held and one in facts.carried)], facts)
    # What a longer one took in is told by it, and keeps its place.
    told = lambda block: {one for one in every if one == block or _carries(one, block, facts)}  # noqa: E731
    first = {one for one in every if facts.first and (facts.first in one or _carries(one, facts.first, facts))}
    first |= canvas_named.first(facts) & {*every}
    cited = {facts.blocks[number - 1] for number in cited if 0 < number <= len(facts.blocks)}
    cited = set().union(*map(told, cited))
    unasked = canvas_asked.aside(facts)
    # The whole book is no answer to a question that names a time nothing kept to.
    unapplied = canvas_asked.unapplied(facts)
    if unapplied:
        unasked = unasked | broad
    aside = [one for one in every if one not in facts.documents and (one in unasked or canvas_claims.unasked(facts, one))]
    every = [one for one in every if one not in aside]
    words, exact, off, whole = ([], set(), set(), False) if held else canvas_kept.told(facts)
    exact = {one for one in exact if not canvas_claims.unasked(facts, one)}  # A paper answered it.
    if exact:
        # What was found by other days, people or amounts is no answer beside the result that kept to all of it.
        # A shorter list that a longer one of the same search took in is told by that.
        exact = {one for one in facts.blocks if one in exact and (one in every or one in aside or not any(_carries(other, one, facts) for other in exact if other != one))}
        aside = [one for one in aside if one not in exact]
        every = [one for one in dict.fromkeys([*every, *exact]) if one in every or one in exact]
    lead = canvas_asked.lead(facts) | exact
    found = [one for one in every if one in facts.found()]
    empty = [one for one in every if one not in found and one not in facts.documents]
    kept = {*facts.documents, *(found if len(found) <= SHOWN else cited & {*found} or found[-SHOWN:]), *(set().union(*map(told, facts.ahead)) & {*found}), *(() if found else empty[-SHOWN:]),
            *first, *exact, *numbered, *(lead & {*every}), *(facts.total & {*every})}
    if found and {*found} <= broad:
        kept |= {*[one for one in empty if one in fits][-SHOWN:]}
    shown = [one for one in every if one in kept]
    # Beside the payments of 测试周二, a table of the model's own about others is none that was asked for.
    if (listed := canvas_flows.listing(facts)) and (canvas_claims.unasked(facts, listed) or facts.weekdays and fits & {*found} or facts.everything and (unapplied or canvas_free.narrower(facts))):
        if not (facts.weekdays and fits & {*found} or unapplied):
            aside = [*aside, listed]
        listed = ""
    if listed and exact:
        off = off | {listed}
    if listed:
        shown = [one for one in shown if one not in facts.documents and (found or one in fits or one in exact)] + [listed] + [
            one for one in shown if one in facts.documents]
    # The two people the question names, and the way it asks about, come before all else.
    # So does the payment whose number it names. The whole case comes after what was named.
    apart = broad if any(one in fits for one in shown) else ()
    # Asked one way, both ways of the same person come after that way.
    both = canvas_asked.both_ways(facts)
    shown.sort(key=lambda one: (one in off, one not in exact and bool(exact) and one not in numbered and one not in facts.documents, one not in facts.total, one not in numbered, one not in lead, one not in first and one not in facts.beside, one in apart, one in both))
    if exact:
        # The same payments a second time, only searched for with less of what was asked, add nothing.
        seen = {row for one in exact for row in _listed(one)}
        shown = [one for one in shown if one not in off or one in numbered or not _listed(one) or not {*_listed(one)} <= seen or len(_listed(one)) != _many(one)]
    room, blocks, left = LARGEST, [], [one for one in found if one not in kept] + [
        one for one in aside if one not in unasked and (one in facts.found() or one not in facts.blocks)]
    for one in shown:
        room -= len(one.encode())
        if room < 0:
            left.append(one)
        else:
            blocks.append(one)
    if exact and (at := next((at for at, one in enumerate(blocks) if one in off), 0)):
        blocks.insert(at, OTHER)
    said = []
    by_word = any("摘要含“" in one and not one.startswith(canvas_flows.NONE) for one in blocks)
    listed = any("| 摘要 |" in one for one in blocks)
    if by_word or listed and (any("摘要含“" in one or "| 摘要 | 付款方" in one for one in blocks) or re.search(
            "摘要|备注|附言|借|退", facts.question) or canvas_flows._REPAID.search(facts.question)):
        said.append(_REMARK + (_BY_SUMMARY if by_word else ""))
    said += filter(None, (not whole and canvas_hours.told(facts), not whole and canvas_limits.told(facts), blocks and facts.books and canvas_dates.beyond(facts.question, *facts.books)))
    if unapplied or facts.everything and canvas_free.narrower(facts) and not blocks:
        said.insert(0, f"没有按“{unapplied or canvas_free.narrower(facts)}”筛选，所以没有列出流水。请写成具体日期再问，如 6月1日到6月15日。" if not blocks else f"以上没有按“{unapplied}”筛选。")
    if facts.cut:
        said.append("模型自己写的一次查询漏掉了首日或末日的流水，那次的结果没有列出。")
    if facts.late:
        said.append("资料里写到的编号、对方和金额没有在流水里全部查完。")
    if left and canvas_library.selected_items(facts, blocks):
        # Only an unasked summary is redundant here. A query by the
        # question's own words, an omitted quote or a free query survives.
        unrelated = {one.block for one in facts.searches if one.block in aside and canvas_claims.unasked(facts, one.block)}
        left = [one for one in left if one not in unrelated]
    if left:
        said.append(f"另有 {len(left)} 项查到的结果没有列出：" + "；".join(map(_condition, left)) + "。可以单独再问。")
    if again := _twice(blocks):
        said.append(f"{again}在上面不止一项结果里列出，每笔都还是同一笔流水。各项合计分别计算，不要相加。")
    unrelated = {one.block for one in facts.searches if canvas_asked.beside(facts, one)}
    if missing := [one for one in empty if one not in shown and one not in unrelated]:
        said.append("另外按以下条件没有查到流水：" + "；".join(dict.fromkeys(map(_condition, missing))) + "。")
        said += [canvas_flows.UNREAD] * any(canvas_flows.UNREAD in one for one in missing)
        said += dict.fromkeys(note for one in missing for note in re.findall(r"本案流水里没有出现“[^”]*”。", one))
    if (absent := facts.absent - facts.trades) and _PAID.search(facts.question):
        said.append(f"没有找到写有 {'、'.join(sorted(absent))} 的合同，" + (
            "以上流水没有和这份合同核对。" if found or facts.flows else "这份合同实际付了多少没有核对。"))
    if of_documents(facts) and not facts.documents:
        said.append("合同等资料这次没有查。")
    if facts.unread == case_database.BUSY:
        said.append("后台正在核对流水，" + ("这一问没有查完，以上结果不全。" if blocks else "这一问还没有查账。") + "请稍后再问一次。")
    elif facts.uncompared:
        said.append(facts.unread + ("这一问没有查完，以上结果不全。" if blocks else "这一问还没有查账。"))
    elif facts.unread or facts.unfinished - {canvas_flows.PAIR}:
        said.append(("另有一次查询涉及的流水太多，超出内存或时间上限，没有算出来，以上不含那次的结果。" if blocks else
                     "这次要查的流水太多，超出内存或时间上限，没有算出来，这里不给数。") + "可以按时间、对方或金额缩小范围再问。")
    if canvas_flows.PAIR in facts.unfinished and not (whole and exact & {*blocks}):
        said.append("核对问话里的付款方和收款方时没有做完。如果问的是两方之间的合计，这次没有算出来" + (
            "，以上结果不能代替。" if blocks else "。"))
    if facts.nothing and (not (shown and facts.found()) or any(canvas_free.unanswered(facts, one, shown) for one in facts.lost)):
        said.append("另有一次查询没有查到流水，那次的条件可能与问题不符。" if shown else
                    "这次查询没有查到流水，但查询的条件可能与问题不符，不能说明没有这样的流水。请换个说法再问。")
    claim = facts.against
    if (claim.startswith(canvas_claims.TITLE) and facts.agreed and facts.agreed.open
            and canvas_library.contracts(facts.question) == [facts.agreed.number] and canvas_library._PRICE.search(facts.question)):
        # A separately reported payment cannot stand in for an unproved numbered
        # price. Keep the original quotes and the ledger, without that verdict.
        claim = "资料里另有收付记载，不能用来确定这份合同的价款。请对照下列原文和流水。"
    return "\n\n".join(filter(None, [claim, canvas_kept.said(words, blocks) if blocks else "", *(most.values() if blocks else ()), *blocks, canvas_library.compared(facts), *said])) or NOTHING
