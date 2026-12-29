"""Tables whose balance is not money held on the own account.

A balance step tells which way a payment went only where the balance is money held on that account. Money owed
closes just as well with every way turned: a card's debt grows by what is spent, an overdraft by what is paid, and
a trading partner's ledger counts what one company owes another. Nothing here turns a direction by a word alone.

``title``       what the lines above a header, its sheet's name and its columns say the table is.
``word``        whether a row says that money was spent on a card or a card's debt repaid.
``side``        the side (借, 贷, OD) a column beside the balance gives it.
``signed``      balances written without a sign that a column calls overdrawn in the minority of rows, with their minus.
``verdicts``    the books read as a card's debt, and those whose rows wait, each with one question for all of them.
``follow``      the rows of a waiting book that one answered row of it settles.

Evidence of a debt (coordinator ruling of 2026-12-29) is the clear majority of 消费 that raises the balance and
还款 that lowers it, taken together; one constant 借 or OD beside the balance while it rises and falls; or a title of
a ledger between two companies. An ordinary account has some of either: a refund written 消费, a loan repaid. A card
is read as one only where its document names itself so, several rows of both words agree and none denies it.
"""
from collections import Counter, defaultdict
from decimal import Decimal
import re
import unicodedata

PARTY, CARD, OWN = "party", "card", "own"
# A table of a card's purchases that names no kind of card: 卡号 above it and a column of shops.
SHOPS = "shops"
# The rows wait, and one answer reads the table (table_amount_sign.decide, "question").
WAITS = {
    PARTY: "party_ledger_open",
    CARD: "owed_balance_open",
    "side": "overdrawn_balance_open",
    "loan": "loan_balance_open",
}
_ONCE = "；全表只问这一次，回答对同表余额能核对的各行一并生效"
REASONS = {
    WAITS[PARTY]: "标题写明是往来账，记的是双方欠款的增减，不是银行账户自己的流水，不能按金额正负或余额认定收付" + _ONCE,
    WAITS[CARD]: "表里的写法像信用卡账（消费使余额增加、还款使余额减少，或标题写明是卡而没有凭据说明余额），余额可能是欠款，不能按存款余额认定收付" + _ONCE,
    WAITS["loan"]: "标题写明是贷款账户，余额是欠款，不能按存款余额认定收付" + _ONCE,
    WAITS["side"]: "余额旁一列整列都写借或 OD，余额可能是透支欠款，不能按存款余额认定收付" + _ONCE,
}

_ACCOUNT = "[账帐]"
# 往来户 and 往来账户 are a bank's current account, and 资金往来明细 or 银行往来 lists what a bank account did.
_BETWEEN = re.compile(
    rf"(?<!资金)(?<!银行)(?<!{_ACCOUNT}户)(?<!交易)(?<!现金)(?<!存款)(?<!同业)往来(?:款项?|{_ACCOUNT}款)?"
    rf"(?:对{_ACCOUNT}[单函表]?|明细{_ACCOUNT}|{_ACCOUNT}(?!户)|询证函)"
    rf"|(?:客户|供应商|供货商|经销商|代理商|单位|购销|业务)往来(?!{_ACCOUNT}?户)"
    rf"|(?:供应商|供货商?|经销商|代理商|购销|货款|应[收付]{_ACCOUNT}?款?|销售|采购)(?:明细)?对{_ACCOUNT}[单函]"
    rf"|(?:其他)?(?:应[收付]|预[收付]){_ACCOUNT}?款(?!项?(?:专户|{_ACCOUNT}户))|应[收付](?:明细)?(?:{_ACCOUNT}|台{_ACCOUNT})(?!户)")
_CARDS = re.compile(r"信用卡|贷记卡|公务卡|白金卡|钻石卡|钛金卡?|金卡|普卡|贵宾卡|运通|银联卡|visa|master\s?card|\bjcb\b|amex|american express"
                    r"|(?:credit|platinum|gold|titanium|signature)\s?card", re.I)
_HELD_CARDS = re.compile(r"借记|储蓄|存款|活期|工资|代发|社保|还款|\bdebit\b|\bsavings\b", re.I)
# Named by its grade alone, a card may as well be a debit card.
_CREDIT_CARDS = re.compile(r"信用卡|贷记卡|公务卡|白金卡|钻石卡|钛金卡?|运通|visa|master\s?card|\bjcb\b|amex|american express|(?:credit|platinum|titanium|signature)\s?card", re.I)
_OWN_BOOK = re.compile(rf"日记{_ACCOUNT}|出纳|(?:银行存款|库存现金|现金)(?:明细|总)?{_ACCOUNT}")
_CARD_NUMBER = re.compile(r"(?<!借记)卡号|card\s?(?:no|number|ending)", re.I)
_MERCHANT = re.compile(r"商户|特约商店|merchant", re.I)

_SPENT = re.compile(r"消费|消費|签[账帐]|簽賬|\bpurchases?\b", re.I)
_REPAID = re.compile(r"还款|還款|缴款|\brepayments?\b|\bpayment\b.*\b(?:received|thank)|\bautopay\b", re.I)
# A refund, a reversal, a loan and an instalment say something else of the money.
_OTHERWISE = re.compile(r"退|撤|冲|沖|返|减免|抵扣|贷|分期|金融|失败|未|\brefund|\brevers|\breturn", re.I)

_DEBIT, _CREDIT = frozenset(("借", "借方", "OD", "DR", "D", "DEBIT", "透支", "欠")), frozenset(("贷", "贷方", "CR", "C", "CREDIT"))
_NO_SIDE = frozenset(("", "平", "-", "—", "/", "0"))


def _plain(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()) if isinstance(text, str) else ""


def title(cells, headers=(), sheet_name=""):
    """PARTY, CARD, SHOPS, OWN (a company's own cash book, in which 借 is money held) or None."""
    # A long line is a note about something, not the name of the table.
    texts = [text for cell in (*cells, sheet_name) if (text := _plain(cell)) and len(text) <= 60]
    if any(_OWN_BOOK.search(text) for text in texts):
        return OWN
    if any(_BETWEEN.search(text.replace(" ", "")) for text in texts):
        return PARTY
    if any(_HELD_CARDS.search(text) for text in texts):
        return None
    if any(_CARDS.search(text) for text in texts):
        return CARD
    return SHOPS if any(_CARD_NUMBER.search(text) for text in texts) and names_merchant(headers) else None


def names_credit(cells):
    """Whether a line above the header names a card as banks mostly name those that lend."""
    return any(_CREDIT_CARDS.search(text) for cell in cells if (text := _plain(cell)) and len(text) <= 60)


def names_merchant(headers):
    """Whether a column names the shops a card was used at."""
    return any(_MERCHANT.search(_plain(name)) for name in headers)


def word(*texts):
    """"spent" or "repaid" where a row says so of money on a card, else None."""
    text = " ".join(filter(None, texts))
    if not text or _OTHERWISE.search(text):
        return None
    spent, repaid = bool(_SPENT.search(text)), bool(_REPAID.search(text))
    return None if spent == repaid else "spent" if spent else "repaid"


def wages(text):
    return bool(re.search("工资|代发|薪", text or "")) and not _OTHERWISE.search(text)


def side_column(headers, balances, taken=()):
    """(the column that says on which side the balance stands, whether its heading names the balance), or None.
    ``balances``: the columns of the balance; ``taken``: those read as something other than a direction."""
    names = [_plain(name).replace(" ", "") for name in headers]
    for index, name in enumerate(names):
        if index not in balances and re.search("余额|结余|balance", name, re.I) and re.search("方向|借贷|标[志记识]|性质|dr/?cr|d/?c|side", name, re.I):
            return index, True
    beside = [index for balance in balances for index in (balance - 1, balance + 1)
              if 0 <= index < len(names) and index not in balances and index not in taken]
    found = [index for index in beside if not names[index] or re.search(
        "方向|借贷|借/贷|标[志记识]|性质|状态|dr|cr|d/?c|od|side|flag|type", names[index], re.I)]
    return (found[0], False) if len(found) == 1 else None


def side(value):
    """"debit", "credit", "" where the cell gives no side, or None for any other writing."""
    text = _plain(value).upper().strip("()[] ")
    return "debit" if text in _DEBIT else "credit" if text in _CREDIT else "" if text in _NO_SIDE else None


def _region(fact):
    return fact["path"], fact["header"]


def _book(fact):
    return fact["path"], fact["header"], fact["own"], fact["card"], fact["currency"]


def _books(facts):
    found = defaultdict(list)
    for fact in facts:
        found[_book(fact)].append(fact)
    return found


def _sides(rows):
    """How often the rows with a balance write either side of it; empty where the column writes anything else."""
    told = Counter()
    for fact in rows:
        if fact.get("balance") is not None and Decimal(fact["balance"]):
            if (mark := (fact.get("side") or (None,))[0]) is None:
                return Counter()
            told[mark] += 1
    return told


def signed(facts):
    """The facts, with a minus on the balances that a column headed as the balance's side calls overdrawn, where
    fewer rows of the book are than are not: there the bank writes a debt for some days without a sign."""
    turned = set()
    for rows in _books(fact for fact in facts if (fact.get("side") or (None, False))[1]).values():
        told = _sides(rows)
        if (told["debit"] and told["debit"] < told["credit"] and rows[0].get("titled") != OWN
                and not any(fact.get("balance") is not None and Decimal(fact["balance"]) < 0 for fact in rows)):
            turned.update((fact["path"], fact["row"]) for fact in rows if fact["side"][0] == "debit" and fact.get("balance") is not None)
    return [{**fact, "balance": format(-Decimal(fact["balance"]), "f")} if (fact["path"], fact["row"]) in turned else fact
            for fact in facts] if turned else facts


def _written(fact):
    """Whether the row states its own way: its column, or a flag other than the side of its balance."""
    return bool(fact["column"] or fact.get("declared") or fact["flag"] and not (fact.get("side") or (None,))[0])


def _steps(rows):
    """Whether either order of the page shows as many 消费 raised or 还款 lowered as the other way: a cheap look
    before the balances are chained."""
    rows = sorted((fact for fact in rows if fact.get("balance") is not None and fact.get("amount") is not None), key=lambda fact: fact["row"])
    for one, two in ((rows, rows[1:]), (rows[1:], rows)):
        votes = Counter()
        for before, fact in zip(one, two):
            if fact.get("card_word"):
                change = Decimal(fact["balance"]) - Decimal(before["balance"])
                if abs(change) == Decimal(fact["amount"]) != 0:
                    votes[(change > 0) == (fact["card_word"] == "spent")] += 1
        if votes[True] and votes[True] >= votes[False]:
            return True
    return False


def verdicts(facts, movements):
    """({region read as a card's debt}, [(reason, rows that wait, {row: how its balance moved})]).

    ``movements``: gives {(path, row): signed movement} the balances prove for the rows handed to it."""
    cards, waits, regions = set(), [], defaultdict(list)
    for fact in facts:
        if fact["status"] != "other":
            regions[_region(fact)].append(fact)
    for region, members in regions.items():
        titled = members[0].get("titled")
        if titled == PARTY and sum(bool(fact["counter"]) for fact in members) * 2 < len(members):
            waits.append((WAITS[PARTY], members, _moved(members, movements(members))))
            continue
        if any(fact.get("card_ledger") for fact in members):
            continue  # Its heading names a debt already (F53).
        books, read = _books(members), {}
        for key, rows in books.items():
            constant = _sides(rows)
            constant = titled != OWN and constant["debit"] >= 2 and constant["debit"] == constant.total()
            named = titled == CARD and rows[0].get("credit")
            loan = rows[0].get("balance_kind") == "owed"
            if constant or named or loan or any(fact.get("card_word") for fact in rows) and _steps(rows):
                read[key] = rows, constant, named, loan
        if not read:
            continue
        proven = movements([fact for rows, *_ in read.values() for fact in rows])
        for rows, constant, named, loan in read.values():
            moved = _moved(rows, proven)
            told = Counter((fact["card_word"], moved[fact["row"]] > 0) for fact in rows if fact.get("card_word") and fact["row"] in moved)
            spent, saved, repaid, lent = (told["spent", True], told["spent", False], told["repaid", False], told["repaid", True])
            against = saved + lent
            if titled in {CARD, SHOPS} and len(books) == 1 and spent >= 2 and repaid >= 2 and not against:
                cards.add(region)
                continue
            owed = spent > saved and repaid > lent and spent + repaid > 3 * against
            # A card's month without a repayment, or whose rows say nothing, shows no more than its title.
            # Wages or interest paid in show a card that holds money.
            unsaid = titled in {CARD, SHOPS} and moved and (spent > saved and not repaid + lent or named and not told and not any(
                (fact.get("earned") or fact.get("wages")) and moved.get(fact["row"], 0) > 0 for fact in rows))
            ups = sum(change > 0 for change in moved.values())
            overdrawn = constant and (rows[0]["side"][1] or not any(fact["flag"] for fact in rows) or ups * 5 >= len(moved) and ups)
            lent_out = loan and moved and not saved
            if owed or unsaid or overdrawn or lent_out:
                waiting = [fact for fact in rows if not _written(fact)]
                if waiting:
                    waits.append((WAITS["loan" if loan else "side" if overdrawn and not owed else CARD], waiting, moved))
    return cards, waits


def _moved(rows, proven):
    return {fact["row"]: change for fact in rows if (change := proven.get((fact["path"], fact["row"])))}


def follow(rows, moved, answers):
    """({row: its way}, whether the balance is owed, or None where the answers settle nothing for the others).

    One answered row says what a rise of the balance means, or a plus where the table writes both signs; answers that
    disagree speak for their own rows alone."""
    both = {fact["sign"] for fact in rows} >= {"+", "-"}

    def change(fact):
        """Whether the row raised what the table counts, or None."""
        if fact["row"] in moved:
            return moved[fact["row"]] > 0
        return fact["sign"] == "+" if both and fact["sign"] in {"+", "-"} else None
    said = {(way == "in") == rose for fact in rows if (way := answers.get((fact["path"], fact["row"])))
            and (rose := change(fact)) is not None}
    if len(said) != 1:
        return {}, None
    [held] = said
    return {fact["row"]: "in" if rose == held else "out" for fact in rows if (rose := change(fact)) is not None}, not held
