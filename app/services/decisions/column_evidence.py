"""What the program itself can say for and against one possible use of an unread column, as fixed lines.

A review that only reads a column's profile gets the same figures for a right and a wrong use. These lines are the
comparisons that tell them apart, made by the program over the whole region: each says whether it speaks for the use,
against it, or could not be checked, and carries a code an answer can cite and the places it rests on. A model weighs
what the program cannot work out; it neither counts nor compares, and it cannot argue a line away (`evidence_lines.refusal`).

`companion` compares a column with the table alone and is a pure function. `party_lines` asks the case's books whether
a column is the other party's account, `use_lines` puts the whole-column check of any other use (`import_assessed`)
into lines. No line holds a name, a number or an amount: columns, rows and counts only. A heading is quoted nowhere;
a line names a column by its number.
"""
from collections import defaultdict
import re
from typing import NamedTuple
import unicodedata

from ... import account_identity, table_import
from . import evidence_lines
from . import import_party_proof as party
from . import second_book
from .evidence_lines import AGAINST, FOR, HEADING, ROWS, UNKNOWN, Line

# Short: a calibration entry names the whole question in 256 characters.
VERSION = f"cols-v4|{evidence_lines.VERSION}"
# The codes a line may carry.
PARTY_CODES = ("BOOKS", "WAYS", "NAMES", "PAIRS", "OWN", "ALONE", "COMPANION", "REST")
USE_CODES = ("FITS", "BALANCE", "DAYS", "ONLY")
# "Same" says something only for several people: the least different names, as for the payments the books prove.
LEAST_NAMES = party.LEAST_PARTIES


# --- a name column of the same word ------------------------------------------------------------------------------

_LAID_OUT = re.compile(r"[\W_]+")
_ACCOUNT_END = re.compile(r"(?:的)?(?:银行)?(?:[账帐賬帳]户?[号號户戶]码?|[账帐賬帳]户[号號]码?|卡[号號]码?|[户戶][号號]|号码|"
                          r"(?:bank)?(?:account|acct|acc|card)(?:number|num|no|id)?)$", re.I)
_NAME_END = re.compile(r"(?:的)?(?:[账帐賬帳]?[户戶]名称?|名称|名稱|全称|姓名|名字|名|(?:account|acct|acc)?(?:fullname|name|nm))$", re.I)


def _stem(heading, end):
    """The word of a heading before its ending (兜底人 of 兜底人账号), or None where nothing or no such ending is there."""
    plain = _LAID_OUT.sub("", unicodedata.normalize("NFKC", str(heading or ""))).casefold()
    found = end.search(plain)
    return plain[:found.start()] or None if found else None


def companions(region, column):
    """The columns that name whoever the asked heading speaks of: the whole word before 账号 is theirs before 名称."""
    word = _stem(region.headings.get(column), _ACCOUNT_END)
    return () if word is None else tuple(n for n in sorted(region.headings) if n != column and n in region.cells
                                        and _stem(region.headings[n], _NAME_END) == word)


def _named(text):
    """Whether a cell names a holder whole: somebody, and without a mask."""
    return party._somebody(text) and "*" not in party._name(text)


def _apart(one, other):
    """One clear other holder: whole names no cut, bracket or slip could make one. Told as the product
    tells names; a single character that differs in a name of three or more may be a slip of the pen, and is not clear."""
    if not _named(one) or not _named(other):
        return False
    one, other = (str(name) for name in (one, other))
    left, right = party._name(one), party._name(other)
    if len(left) == len(right) >= 3 and sum(a != b for a, b in zip(left, right)) <= 1:
        return False
    return party.surely_apart(one, other) and account_identity.strangers([one], [other])


def _different(names):
    """How many of the names are strangers to each other: a second spelling adds nobody."""
    people = []
    for name in sorted(names):
        if len(people) >= party._PEOPLE:
            break
        if all(account_identity.strangers([name], [one]) for one in people):
            people.append(name)
    return len(people)


class _Read(NamedTuple):
    stands: str
    same: int = 0
    people: int = 0
    blank: int = 0  # the companion names somebody and the row's party-name cell nobody
    unsure: int = 0
    rows: tuple = ()
    own: bool = False


def _compared(region, n):
    names = party._texts(region, "counter_name")
    own = {party._name(text) for text in party._texts(region, "self_name") or () if _named(text)}
    same, apart, blank, unsure = [], [], 0, 0
    for index, text in enumerate(region.cells[n]):
        if not party._somebody(text):
            continue
        beside = names[index]
        if not party._somebody(beside):
            blank += 1
        elif _named(text) and party._name(text) == party._name(beside):
            # The holder's own name on both sides is a transfer between own accounts, in the right column too.
            if party._name(text) not in own:
                same.append(index)
        elif _apart(text, beside):
            apart.append(index)
        else:
            unsure += 1
    people = _different({str(region.cells[n][index]).strip() for index in same})
    # One pair of names may be a short form or a slip, however many rows repeat it.
    pairs = {(party._name(region.cells[n][index]), party._name(names[index])) for index in apart}
    rows = tuple(region.rows[index] for index in (apart or same)[:ROWS])
    if len(pairs) > 1:
        return _Read(AGAINST, len(same), people, blank, unsure, rows, all(party._name(region.cells[n][index]) in own for index in apart))
    unsure += len(apart)
    enough = len(same) >= party.LEAST_ROWS and people >= LEAST_NAMES and not unsure
    return _Read(FOR if enough else UNKNOWN, len(same), people, blank, unsure, rows)


def companion(region, column):
    """The COMPANION line: whether a name column of the same word (兜底人名称 beside 兜底人账号) names, row by row, whom the
    decided party-name column names. Two different clear pairs of names speak against, one pair may be a short form; the same holder on
    enough rows and for enough different people speaks for. A mask, a cut or another spelling, few people, no such
    column, and several that do not all say one thing cannot be checked. Pure: the table alone."""
    found = companions(region, column)
    name = next((n for n, use in sorted(region.decided.items()) if use == "counter_name" and n in region.cells), None)
    if name is None or not found:
        return Line("COMPANION", UNKNOWN, "表里没有与这个表头同一称呼的户名列可以对照。", (column, *found))
    if name in found:
        if len(found) == 1:
            return Line("COMPANION", FOR, f"第{name}列与这个表头是同一称呼，规则已把它读作对方户名。", (column, name))
        return Line("COMPANION", UNKNOWN, "有几列与这个表头同一称呼，分不清是哪一列。", (column, *found))
    read = [_compared(region, n) for n in found]
    columns, listed = (column, *found, name), "、".join(f"第{n}列" for n in found)
    if len({item.stands for item in read}) > 1:
        return Line("COMPANION", UNKNOWN, f"{listed}都与这个表头同一称呼，但各列核对的结果不一致。", columns)
    [first, *_], blank = read, max(item.blank for item in read)
    numbers = {"same_rows": min(item.same for item in read), "people": min(item.people for item in read),
               "blank_rows": blank, "unsure_rows": max(item.unsure for item in read)}
    left = f"另有{blank}行没有写对方户名，核对不了。" if blank else ""
    said = {FOR: f"{listed}与这个表头同一称呼，逐行写的就是对方户名，涉及{numbers['people']}个不同的人或单位。",
            AGAINST: (f"{listed}与这个表头同一称呼，对方是别人的行里写的却是本账户自己的户名。" if first.own else
                      f"{listed}与这个表头同一称呼，写的人和同一行的对方户名明显不是同一个。"),
            UNKNOWN: f"{listed}与这个表头同一称呼，但能对上的行或人太少，或只是写法不同，说明不了。"}[first.stands]
    return Line("COMPANION", first.stands, said + left, columns, first.rows, numbers)


# --- the other party's account -----------------------------------------------------------------------------------

def party_lines(case_id, region, column):
    """The lines about a column as the other party's account, in the order of `PARTY_CODES`."""
    partners = second_book.partners(case_id, region)
    count = second_book.count(case_id, region, column, partners)
    holders = party._holders(case_id)
    index_of = {row: index for index, row in enumerate(region.rows)}
    lines = []

    def line(code, stands, said, columns=(column,), rows=(), **numbers):
        lines.append(Line(code, stands, said, tuple(columns), tuple(rows)[:ROWS], numbers))

    proved = [index_of[row] for row in count.rows] if count else []
    if count is None or not partners:
        line("BOOKS", UNKNOWN, "本案没有第二本账写着这些付款，核对不了号码是谁的。")
        line("WAYS", UNKNOWN, "没有第二本账可以分收入和支出核对。")
    else:
        if count.against:
            line("BOOKS", AGAINST, "能在本案另一本账里找到的付款，有的行写的不是那本账自己的账号。", rows=count.against_rows,
                 proved=count.proved, against=count.against)
        elif count.proved >= party.LEAST_ROWS and count.parties >= party.LEAST_PARTIES:
            line("BOOKS", FOR, "能在本案另一本账里找到的付款，这一列写的都是那本账自己的账号。", rows=count.rows,
                 proved=count.proved, parties=count.parties)
        else:
            line("BOOKS", UNKNOWN, "能在另一本账里找到的付款或对方太少，说明不了。", rows=count.rows,
                 proved=count.proved, parties=count.parties)
        ways = {way: sum(region.written.get(region.rows[index]) == way for index in proved) for way in ("up", "down")}
        if all(ways.values()):
            line("WAYS", AGAINST if count.against else FOR, "收入的行和支出的行都有这样核对过的。" if not count.against else
                 "收入和支出的行里，有对不上的。", money_in=ways["up"], money_out=ways["down"])
        else:
            line("WAYS", UNKNOWN, "核对过的付款只有一个方向，或方向没有读出，另一个方向没有核对到。", money_in=ways["up"], money_out=ways["down"])
    names = party._texts(region, "counter_name") or (None,) * len(region.rows)
    other, known, unsure = [], set(), 0
    done = set(proved)
    for index, text in enumerate(region.cells[column]):
        number = party._full(text)
        held = {name for name in (*holders.get(number, ()), *([partners[index].holder] if partners and index in partners
                                                               and index in done else ())) if party._somebody(name)} if number else ()
        if not held or not party._somebody(names[index]):
            continue
        # As the proof in force does: on a row it rests on every holder has to be the one named, elsewhere one of
        # them, because an account keeps its number when its holder is renamed.
        if (any if index in done else all)(party.surely_apart(names[index], name) for name in held):
            other.append(region.rows[index])
        elif all(party._name(names[index]) == party._name(name) for name in held):
            known.add(index)
        else:
            unsure += 1
    if other:
        line("NAMES", AGAINST, "有的账号在本案里的户主，不是同一行写的对方。", rows=other, rows_apart=len(other))
    elif len(known) >= party.LEAST_ROWS and not unsure:
        line("NAMES", FOR, "这些账号在本案里的户主，与同一行写的对方户名一致。", rows_same=len(known))
    else:
        line("NAMES", UNKNOWN, "本案的账本没有写出足够的户主，不能与同一行的对方户名比较。", rows_same=len(known), rows_unsure=unsure)
    beside = party._names(region, column)
    split = {number for number, called in beside.items() if any(party.surely_apart(a, b) for a in called for b in called)}
    again = defaultdict(int)
    for text in region.cells[column]:
        if number := party._full(text):
            again[number] += 1
    returning = sum(times > 1 and number in beside for number, times in again.items())
    told = {party._full(region.cells[column][index]) for index in proved}
    if split & told or len(split) * party.TWO_NAMES > len(beside):
        rows = [region.rows[index] for index, text in enumerate(region.cells[column]) if party._full(text) in split]
        line("PAIRS", AGAINST, "同一个号码旁边出现过明显不同的对方户名。", rows=rows, numbers_split=len(split))
    elif split:
        line("PAIRS", UNKNOWN, "个别号码旁边出现过不同的对方户名，正确的列也会这样。", numbers_split=len(split))
    elif returning:
        line("PAIRS", FOR, "同一个号码每次出现，旁边都是同一个对方户名。", numbers_again=returning)
    else:
        line("PAIRS", UNKNOWN, "没有号码重复出现，看不出它旁边的户名是否固定。")
    own = [region.cells[n] for n, use in region.decided.items() if use in ("self_account", "self_card") and n in region.cells]
    written = [str(cells[index] or "").strip() for cells in own for index in range(len(region.rows))]
    every = {number for text in written if (number := party._full(text))}
    # One whole number and nothing masked beside it: rows that leave the cell empty belong to it as well.
    alone = every if len(every) == 1 and all(party._full(text) for text in written if text) else set()
    mine, compared, untold = [], 0, 0
    for index, text in enumerate(region.cells[column]):
        if number := party._full(text):
            here = {found for cells in own if (found := party._full(cells[index]))} or alone
            if number in here:
                mine.append(region.rows[index])
            elif here and all(party._full(cells[index]) or not str(cells[index] or "").strip() for cells in own):
                compared += 1
            else:
                untold += 1
    if mine:
        line("OWN", AGAINST, "有的行写的就是本账户自己的账号。", rows=mine)
    elif compared and not untold:
        line("OWN", FOR, "这一列从不写本账户自己的账号。", rows_compared=compared)
    else:
        line("OWN", UNKNOWN, "本账户自己的账号没有读出，或有的行没有写全，不能逐行比较。", rows_compared=compared, rows_untold=untold)
    also = [n for n in sorted(region.cells) if n != column and n not in region.decided and any(map(party._full, region.cells[n]))
            and partners and (read := second_book.count(case_id, region, n, partners)).proved and not read.against]
    beside_it = [n for n in party.rivals(region, column) if n not in also]
    if also or beside_it:
        line("ALONE", UNKNOWN, "表里还有别的未认定的列也可能是对方账号，分不清是哪一列。", (column, *also, *beside_it))
    else:
        line("ALONE", FOR, "表里没有别的未认定的列也可能是对方账号。")
    lines.append(companion(region, column))
    rest = sum(1 for index, text in enumerate(region.cells[column]) if str(text or "").strip() and index not in (partners or ()))
    # Rows whose number neither a second book nor a known holder checks. A backer who also received some of the
    # payments passes every line above on those rows, and only here is the rest told apart (`bears_alone`).
    unchecked = sum(1 for index, text in enumerate(region.cells[column]) if str(text or "").strip() and index not in done and index not in known)
    if rest > 0:
        line("REST", UNKNOWN, f"另有{rest}行的付款在本案没有第二本账。", rows_alone=rest, rows_unchecked=unchecked)
    elif unchecked:
        line("REST", UNKNOWN, f"另有{unchecked}行的号码没有核对到。", rows_unchecked=unchecked)
    return tuple(lines)


# --- any other use -----------------------------------------------------------------------------------------------

# What each refusal of the whole-column check says about the use: (code, how it stands, the sentence).
_REFUSALS = {
    "assessed_chain_missing": ("BALANCE", UNKNOWN, "余额不足以证明或否定这种用途。"),
    "assessed_sum_not_its_own": ("BALANCE", UNKNOWN, "余额的变动别的列也能说明，不能只归到这一列。"),
    "assessed_day_unwitnessed": ("DAYS", UNKNOWN, "表里没有别的内容能证明这是交易本身的时间。"),
    # One payment booked late is enough for it, in the right column too.
    "assessed_time_against_order": ("DAYS", UNKNOWN, "有的行的时间与余额排出的先后相反；个别交易晚记也会这样。"),
}
_FITS = {"column_fits": ("FITS", "每一格都能按这种用途读。"), "chain_closes": ("BALANCE", "按这种用途读，余额逐笔都接得上。"),
         "balance_moves": ("BALANCE", "余额每一步的变动都等于这一列的数。"),
         "days_in_numbers": ("DAYS", "交易自己的流水号里写着同一天。")}


def _broken(region, field, column):
    """The line for a balance that does not close with the column read as this use. That alone says nothing against
    it: a payment left out, a reversal under its old word, rows out of order or two accounts in one table break the
    right column as well. Only where the same rows close with another open column in its place is the reading of the
    rows settled and this column shown not to be the one. Never for a direction: the holder's own books write the two
    words the other way round, and the column is the direction all the same."""
    from . import import_assessed

    compared, broken = import_assessed.broken_steps(region, field, column)
    closing = [n for n in sorted(region.cells) if n != column and n not in region.decided and field != "direction"
               and (told := import_assessed.broken_steps(region, field, n))[0] >= ROWS and not told[1]]
    against = bool(closing) and broken >= ROWS and broken * 2 > compared
    if compared and not broken:
        return Line("BALANCE", UNKNOWN, f"按这种用途读，余额核对的{compared}步都接得上，但还有别的读法，定不下来。", (column,), numbers={"steps": compared, "broken": 0})
    return Line("BALANCE", AGAINST if against else UNKNOWN, f"按这种用途读，余额核对了{compared}步，有{broken}步接不上" + (
        f"；换成第{closing[0]}列则全部接得上。" if against else "；漏列、冲正、行的次序或记账口径都会这样，说明不了。"),
        (column, *closing[:1]) if against else (column,), numbers={"steps": compared, "broken": broken})


def _unfit(region, field, column, profile):
    """The line for a column the whole check refused by its look. Only what cannot be this use at all speaks against
    it. A way of writing the rules do not know, such as J and D for the two directions, an empty cell or a single code
    leaves the program unable to check it: called evidence against, it would end a right answer."""
    from . import import_assessed, import_proofs, import_queue

    if column in region.decided:
        return Line("FITS", AGAINST, "这一列已经另有用途。", (column,))
    if import_assessed.names_other(field, region.headings.get(column, ""), profile):
        return Line("FITS", AGAINST, "表头的字样写明是别的用途。", (column,))
    if field == "direction":
        if import_queue._direction_refusal(region, column, require_pair=False) == import_proofs.DIRECTION_CONFLICT:
            return Line("BALANCE", UNKNOWN, "有的行写的收付与余额的增减相反；冲正或记账口径不同也会这样，说明不了。", (column,))
    elif import_queue._field_shape(field, column, region, profile) == "misfits":
        return Line("FITS", AGAINST, "这一列的表头或内容与这种用途不合，或这种用途已有别的列。", (column,))
    return Line("FITS", UNKNOWN, "有的写法程序认不出，或有空格，或整列只有一种写法，核对不了。", (column,))


def use_lines(case_id, region, field, column, profile):
    """The lines about a column under one possible use: the program's own whole-column check of it, with every other
    column that could have the same use. The other party's account has its own (`party_lines`)."""
    from . import import_assessed

    if field == party.FIELD:
        return party_lines(case_id, region, column)
    check, lines = import_assessed.check(case_id, region, field, column, profile), []
    for fact in check.facts:
        if fact.kind == "column_fits" and field in import_assessed._TEXT:
            # Any column of words passes this: said as support it would only lend a wrong use weight.
            lines.append(Line("FITS", UNKNOWN, "整列都是文字，换成别的说明也一样写得下，内容本身说明不了用途。", (column,)))
        elif fact.kind in _FITS:
            code, said = _FITS[fact.kind]
            lines.append(Line(code, FOR, said, (column,), numbers=dict(fact.numbers)))
    if check.reason == import_assessed.SHAPE:
        lines.append(_unfit(region, field, column, profile))
    elif check.reason == import_assessed.CHAIN_BROKEN:
        lines.append(_broken(region, field, column))
    elif check.reason == import_assessed.OTHER_DAY:
        rows, other = len(region.rows), import_assessed._days_in_numbers(region, column, profile)[0]
        against = other >= ROWS and other * 2 > rows
        lines.append(Line("DAYS", AGAINST if against else UNKNOWN, f"{rows}行里有{other}行的交易流水号写着另一天" + (
            "。" if against else "；个别交易隔日入账也会这样，说明不了。"), (column,), numbers={"rows": rows, "other": other}))
    elif check.reason in _REFUSALS:
        code, stands, said = _REFUSALS[check.reason]
        lines = [line for line in lines if line.code != code]
        lines.append(Line(code, stands, said, (column,)))
    open_ = tuple(int(item.rival[7:]) for item in check.exclusions if not item.excluded)
    if open_:
        named = "、".join(f"第{n}列" for n in open_[:6]) + (f"等{len(open_)}列" if len(open_) > 6 else "")
        lines.append(Line("ONLY", UNKNOWN, f"{named}也可能是这种用途，还没有排除。", (column, *open_), numbers={"open": len(open_)}))
    elif check.exclusions or any(fact.kind == "rival_none" for fact in check.facts):
        # Nearly any column of words finds no rival, a wrong one too: as support it would lend the use weight.
        lines.append(Line("ONLY", UNKNOWN, "表里别的列都不是这种用途；文字列大多如此，说明不了这一列就是。", (column,)) if field in import_assessed._TEXT
                     else Line("ONLY", FOR, "表里别的列都不是这种用途。", (column,)))
    if not lines:
        lines.append(Line("FITS", UNKNOWN, "这一列现在核对不了这种用途。", (column,)))
    return tuple(lines)


def rows_unchecked(lines):
    """The rows of the column whose number nothing in the case checks."""
    return next((line.numbers["rows_unchecked"] for line in lines if "rows_unchecked" in line.numbers), 0)


def bears_alone(lines):
    """Whether the comparisons carry the other party's account without the judges: the books' accounts stand in the
    column, those accounts belong in this case to the very people the rows name as the party, the own number never
    stands there, no other column could be it, nothing speaks against it, and no row is left unchecked. The last keeps
    a backer's column out: where some payees back themselves, only the other rows show it."""
    stands = {line.code: line.stands for line in lines}
    return not rows_unchecked(lines) and AGAINST not in stands.values() and all(stands.get(code) == FOR for code in ("BOOKS", "NAMES", "OWN", "ALONE"))


def needs(lines):
    """The codes an answer for this use has to cite. Where the balance bears the use out, the balance; else the heading,
    since only its words say what the column is, and for the other party's account the books beside it where they do."""
    stands = {line.code for line in lines if line.stands == FOR}
    if "BALANCE" in stands:
        return ("BALANCE",)
    return (HEADING, "BOOKS") if "BOOKS" in stands else (HEADING,)
