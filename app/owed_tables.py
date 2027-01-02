"""Tables whose balance is not money held on the own account.

A balance step tells which way a payment went only where the balance is money held on that account. Money owed
closes just as well with every way turned: a card's debt grows by what is spent, an overdraft by what is paid, and
a trading partner's ledger counts what one company owes another. Nothing here turns a direction by a word alone.

``title``       what the lines above a header, its sheet's name and its columns say the table is.
``word``        whether a row says that money was spent on a card or a card's debt repaid.
``side``        the side (借, 贷, OD) a column beside the balance gives it.
``signed``      balances written without a sign that a column calls overdrawn in the minority of rows, with their minus.
``verdicts``    the books read as a card's debt, and those whose rows wait, each with one question for all of them.
``mirrored``    the books whose 借方 is money received: a company's own book of its bank account.
``follow``      the rows of a waiting book that one answered row of it settles.

Evidence of a debt (coordinator ruling of 2026-12-29) is the clear majority of 消费 that raises the balance and
还款 that lowers it, taken together; one constant 借 or OD beside the balance while it rises and falls; or a title of
a ledger between two companies. An ordinary account has some of either: a refund written 消费, a loan repaid. A card
is read as one only where its document names itself so, several rows of both words agree and none denies it.

A bank writes money paid out as 借, a company's own book of its bank account (银行存款日记账) money received. The balance
steps of the whole book say which it is. A bank's statement whose steps all oppose its columns is overdrawn, and keeps
its columns; without a balance only the title of the book tells.
"""
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
import json
import re
import unicodedata

PARTY, CARD, OWN = "party", "card", "own"
# 日记账 is no bank's book, but may be of any subject; 明细账 may be a bank's or a company's.
DIARY, BOOK = "diary", "book"
# A table of a card's purchases that names no kind of card: 卡号 above it and a column of shops.
SHOPS = "shops"
# The rows wait, and one answer reads the table (table_amount_sign.decide, "question").
WAITS = {
    PARTY: "party_ledger_open",
    CARD: "owed_balance_open",
    "side": "overdrawn_balance_open",
    BOOK: "ledger_side_open",
    "held": "balance_holder_open",
}
_ONCE = "；全表只问这一次，回答对同表余额能核对的各行一并生效"
REASONS_V31 = {
    WAITS[PARTY]: "标题写明是往来账，记的是双方欠款的增减，不是银行账户自己的流水，不能按金额正负或余额认定收付" + _ONCE,
    WAITS[CARD]: "表里的写法像信用卡账（消费、提款使余额增加、还款使余额减少，或标题写明是卡而没有凭据说明余额），余额可能是欠款，不能按存款余额认定收付" + _ONCE,
    WAITS["side"]: "余额旁一列整列都写借或 OD，余额可能是透支欠款，不能按存款余额认定收付" + _ONCE,
}
BOOK_QUESTIONS = frozenset((WAITS[CARD], WAITS["side"]))
_BOOK_SCOPE = "；回答只适用于本表区同一账卡、同一币种中凭同一余额或符号规则判定的行。没有变动依据的行只指定本行"
REASONS = {name: reason.removesuffix(_ONCE) + _BOOK_SCOPE if name in BOOK_QUESTIONS else reason
           for name, reason in REASONS_V31.items()}

# Where the original writes a direction itself, its rows count as written, and the first asks for all
# (Atlas, 2026-12-24: what is not certain is not held back).
_COUNTED = "；各行已按原表写明的借贷计入，全表只问这一次，回答对同表各行一并生效"
COUNTED = {
    WAITS[PARTY]: "标题写明是往来账，记的是双方欠款的增减，不是银行账户自己的流水" + _COUNTED,
    WAITS[BOOK]: "借方、贷方两种读法都有：银行的账借方是付出，企业自己的银行存款账借方是收入；标题没有写明是哪一种，余额也不能证明" + _COUNTED,
}
_HELD = "原表没有写明余额是本账户自己的存款；欠款账、往来账整张反着读，余额同样接得上。各行已按存款账的余额或正负号计入"
HELD_V31 = _HELD + "，全表只问这一次，回答对同表各行一并生效"
COUNTED[WAITS["held"]] = _HELD + "，回答只适用于本账同一币种中依此判断收付方向的行"
COUNTED_REASONS = (*COUNTED.values(), HELD_V31)

_ACCOUNT = "[账帐]"
# 往来户 and 往来账户 are a bank's current account, and 资金往来明细 or 银行往来 lists what a bank account did.
_BETWEEN = re.compile(
    rf"(?<!资金)(?<!银行)(?<!{_ACCOUNT}户)(?<!交易)(?<!现金)(?<!存款)(?<!同业)往来(?:款项?|{_ACCOUNT}款)?"
    rf"(?:对{_ACCOUNT}[单函表]?|明细{_ACCOUNT}(?![户号])|{_ACCOUNT}(?![户号卡])|询证函)"
    rf"|(?:客户|供应商|供货商|经销商|代理商|购销)往来(?!{_ACCOUNT}?[户号卡])"
    rf"|(?:供应商|供货商?|经销商|代理商|购销|货款|应[收付]{_ACCOUNT}?款?|销售|采购)(?:明细)?对{_ACCOUNT}[单函]"
    rf"|(?:其他)?(?:应[收付]|预[收付]){_ACCOUNT}?款(?!项?(?:专户|{_ACCOUNT}[户号]))|应[收付](?:明细)?(?:{_ACCOUNT}|台{_ACCOUNT})(?![户号])")
_CARDS = re.compile(r"信用卡|贷记卡|公务卡|白金卡|钻石卡|钛金卡?|金卡|普卡|贵宾卡|运通|银联卡|visa|master\s?card|\bjcb\b|amex|american express"
                    r"|(?:credit|platinum|gold|titanium|signature)\s?card", re.I)
_HELD_CARDS = re.compile(r"借记|储蓄|存款|活期|工资|代发|社保|还款|\bdebit\b|\bsavings\b", re.I)
# Named by its grade alone, a card may as well be a debit card.
_CREDIT_CARDS = re.compile(r"信用卡|贷记卡|公务卡|白金卡|钻石卡|钛金卡?|运通|visa|master\s?card|\bjcb\b|amex|american express|(?:credit|platinum|titanium|signature)\s?card", re.I)
# 银行存款 in the name of a ledger is a company's own book where nothing else stands before it than words no bank is named
# by, or the holder's own name. Anything else may be a bank's name (中国银行存款明细账), and that title is open: a word
# missing here costs a question, never a direction.
_DEPOSIT_BOOK = re.compile(rf"银行存款 ?(?:日记|明细|总|序时)?(?:分类)?{_ACCOUNT}(?![户号卡单])")
# Named after one account (银行存款-招商银行 明细账) or by its form (三栏明细账, 台账), the ledger is as open.
_DEPOSIT_MONEY = re.compile(r"^[^:：]*银行存款(?!利息)")
_OLD_FORMS = str.maketrans("銀賬帳細總記類臺戶單", "银账账细总记类台户单")
_SPACED = re.compile(r"(?<![一-龥])(?:[一-龥] ){3,}[一-龥](?![一-龥])")
_NAMED_HOLDER = re.compile(r"(?:单位|户名|名称|公司|企业)[:：]\s*([^\s:：]{2,})")
_NO_BANKS_NAME = re.compile(
    r"[一-龥()·]*(?:公司|集团|项目部?)|[本我](?:单位|司|部|校|院|厂|店|年度?|月|期)|单位|编制|名称|科目|工厂|门店|学校|医院|食堂|工会"
    r"|财务[部处科室]?|会计[部处科室]?|出纳|工程部?|销售部|采购部|办公室|总部|本部|基建[部处科]?|后勤[部处科]?"
    r"|人民币|美元|美金|港[币元]|欧元|日元|英镑|澳元|加元|外币|本币|(?<![a-z])(?:rmb|cny|usd|hkd|eur|jpy|gbp|aud|cad|sgd)(?![a-z])"
    r"|\d+(?:年度|月份|[年月日/.~至到-]|\s|(?=[\s/.~至到-]))|第?[一二三四1-4]季度|[上下]半年|全年|年度|月[份度]"
    r"|(?:基本|一般|专用)(?:存款)?(?:账?户)?|专户|募集资金|专项资金|的|[\s/.~至到_:,、()\[\]《》【】—-]", re.I)
# A firm that keeps accounts for others may print such a title over a customer's statement.
_INSTITUTION = re.compile(r"银行|商行|农商|农信|农合|信用|联社|合作社|储蓄|邮政|邮储|村镇|财务(?:有限|股份|责任)*公司|金融|信托|证券|期货|基金|保险|支付|结算|清算|小额贷款|小贷|bank", re.I)
_OWN_BOOK = re.compile(rf"(?:银行|存款|现金|出纳)日记{_ACCOUNT}"
                       r"|科目.{0,14}银行存款|(?<!\d)1002\d{0,8}[\s\-_:.]*银行存款")
_ANY_BOOK = re.compile(rf"(?:明细|总|台|流水|辅助(?:明细|核算)?){_ACCOUNT}(?![户号卡单])|资金日报|科目明细")
_DIARY = re.compile(rf"(?:日记|序时|出纳|(?<=银行)|(?<=现金)){_ACCOUNT}(?![户号卡单])")
_BANK_PRINT = re.compile(rf"分户|{_ACCOUNT}户|(?:银行|存款)对{_ACCOUNT}单|交易明细|明细查询|流水(?!台?{_ACCOUNT})|回单|储蓄|活期|\b(?:bank|account|card) statement|\bcard\b", re.I)
# 流水账 and 台账 are a company's words, but a bank's own title or an account's heading may hold them (建设银行流水账).
_BANK_BOOK = re.compile(rf"(?:[一-龥]{{2}}(?<!开户)(?<!对方)银行|信用社|{_ACCOUNT}户)(?:交易|资金|收支)?(?:流水|台|流水台){_ACCOUNT}(?![户号卡单])")
_FIRM = re.compile(r"公司|集团|厂")
# The signs that the balance is money held, as the import's question on whole tables reads them (PR 910, table_question.money_held).
HOLDING = re.compile(r"活期|储蓄|儲蓄|存折|存款(?:账户|帐户|户)|(?:结算|結算|基本存款|一般存款|专用存款|备付金|监管|托管|资金|第三方存管)(?:账户|帐户|賬戶|专户|户(?![名口]))|借记卡|一卡通"
                     r"|savings|(?:current|checking|chequing|deposit) account|debit card", re.I)
STATEMENT = re.compile(r"(?:账户|帐户|賬戶)(?:交易|资金|收支|历史)*(?:明细|明細|流水|对账单|對賬單)|(?:银行|銀行)(?:交易)?(?:流水|对账单|對賬單)|account (?:statement|transactions?|activity)|statement of account", re.I)
HOLDER = re.compile(r"(?:户名|戶名|账户名称|帐户名称|account (?:name|holder))\s*[:：]?\s*\S", re.I)
NUMBER = re.compile(r"(?:账号|帐号|賬號|卡号|account (?:no|number)\.?)\s*[:：]?\s*[\d*][\d* -]{7,}", re.I)
PAID_IN = re.compile(r"工资|薪资|薪金|奖金|代发|公积金|养老金|存款|现金存入|存入现金|结息|存款利息|利息收入|salary|payroll|deposit|interest paid", re.I)
LENT = re.compile(r"贷|貸|借款|放款|垫|分期|额度|loan|advance|drawdown", re.I)
SAYS_NOTHING = re.compile(r"退|返|冲|沖|撤|费|費|证明|證明|失败|失敗|refund|return|revers|fee|charge|certificate", re.I)
# The two sides of a ledger, where no heading says itself which is money received.
_LEDGER_SIDE = re.compile(r"借方|贷方|借记|贷记|^[借贷]$|debit|credit|^[dc]r\.?$", re.I)
_SAYS_WAY = re.compile(r"收入|支出|存入|取出|支取|转入|转出|付出|收款|付款|deposit|withdraw|paid", re.I)
_BANK_ALONE = re.compile(r"柜员|卡号|网点|\bteller\b", re.I)
_BANK_COLUMN = re.compile(r"对方|对手|对端|交易(?:流水|网点|机构|渠道|时间|类型|场所|柜员|卡号|账号|帐号|户名|地点|代码)|流水号|柜员|网点|终端|卡号|本方|钞汇"
                          r"|counterpart|beneficiary|teller|branch|reference", re.I)
_COMPANY_COLUMN = re.compile(r"(?:对方|对应|会计|往来)(?:科目|单位)|科目|凭证|记账人|制单|经办人?|复核|\bvoucher\b", re.I)
OWN_CONVENTION = "企业自己的银行存款账：借方为收入、贷方为付出"
_ACCOUNT_LINE = re.compile(rf"(?:银行)?(?:{_ACCOUNT}[户号]|开户)[^:：]{{0,8}}[:：]")
_CARD_NUMBER = re.compile(r"(?<!借记)卡号|card\s?(?:no|number|ending)", re.I)
_SHOP = re.compile(r"商店|超市|便利店|餐厅|餐饮|饭店|酒店|宾馆|药店|药房|加油站|影城|影院|百货|商场|专卖|咖啡|书店|面包|火锅|外卖|\b(?:store|market|mart|cafe|restaurant|hotel|pharmacy)\b", re.I)
_MERCHANT = re.compile(r"商户|特约商店|merchant", re.I)

# On a credit line 提款 raises what is owed and 归还 lowers it; drawn from money held, 提款 lowers the balance.
_SPENT = re.compile(r"消费|消費|签[账帐]|簽賬|提款(?!机)|支用|\bpurchases?\b", re.I)
_REPAID = re.compile(r"还款|還款|归还|歸還|缴款|\brepayments?\b|\bpayment\b.*\b(?:received|thank)|\bautopay\b", re.I)
# A refund, a reversal, a loan and an instalment say something else of the money.
_OTHERWISE = re.compile(r"退|撤|冲|沖|返|减免|抵扣|贷|分期|金融|失败|未|\brefund|\brevers|\breturn", re.I)

_DEBIT, _CREDIT = frozenset(("借", "借方", "OD", "DR", "D", "DEBIT", "透支", "欠")), frozenset(("贷", "贷方", "CR", "C", "CREDIT"))
_NO_SIDE = frozenset(("", "平", "-", "—", "/", "0"))


def _plain(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()) if isinstance(text, str) else ""


def _spelled(text):
    """The title without its old forms and the spaces that only spread it out (銀行存款明細賬, 银 行 存 款 明 细 账)."""
    return _SPACED.sub(lambda found: found[0].replace(" ", ""), text.translate(_OLD_FORMS))


def _names_deposit(text):
    text = _spelled(text)
    return bool(_DEPOSIT_BOOK.search(text) or _DEPOSIT_MONEY.search(text))


def _own_deposit(texts):
    """Whether a title names a ledger of 银行存款 and nothing before it can be a bank's name."""
    holders = {name for text in texts for name in _NAMED_HOLDER.findall(_spelled(text)) if not _INSTITUTION.search(name)}
    for text in map(_spelled, texts):
        for found in _DEPOSIT_BOOK.finditer(text):
            before = text[:found.start()]
            if _INSTITUTION.search(before):
                continue
            for name in sorted(holders, key=len, reverse=True):
                before = before.replace(name, "")
            if not _NO_BANKS_NAME.sub("", before):
                return True
    return False


def title(cells, headers=(), sheet_name=""):
    """PARTY, CARD, SHOPS, OWN (a company's own cash book, in which 借 is money held) or None."""
    # The lines above may come with the header itself, whose names (往来账号) say whose the other end is, not what the table is.
    named = {_plain(name) for name in headers}
    # A long line is a note about something, not the name of the table.
    texts = [text for cell in (*cells, sheet_name) if (text := _plain(cell)) and text not in named and len(text) <= 60]
    if any(_OWN_BOOK.search(text) for text in texts) or _own_deposit(texts):
        return OWN
    if any(_DIARY.search(text) for text in texts):
        return DIARY
    if any(_BETWEEN.search(text.replace(" ", "")) for text in texts):
        return PARTY
    if any(_names_deposit(text) for text in texts):
        return None if names_bank(texts, headers) else BOOK
    if any(_HELD_CARDS.search(text) for text in texts):
        return None
    # 银行卡 names a card without naming a debt. It can qualify the
    # existing two-purchases and two-repayments test, never a credit title.
    from . import table_structure_reading
    if (any(_CARDS.search(text) for text in texts)
            or table_structure_reading.named_directions() and "银行卡" in texts):
        return CARD
    if any(_ANY_BOOK.search(text) for text in texts) and not names_bank(texts, headers):
        return BOOK
    return SHOPS if any(_CARD_NUMBER.search(text) for text in texts) and names_merchant(headers) else None


def names_bank(cells, headers=()):
    """Whether a line above the header is one a bank prints over its own statement of an account. ``headers`` with a
    company's own columns: a bank's name before 流水账 or 台账 is then the company's word for its book of that account."""
    book = not company_columns(headers)
    return any(_BANK_PRINT.search(text) or book and _BANK_BOOK.search(text) and not _FIRM.search(text) for cell in cells if (text := _plain(cell)) and len(text) <= 60 and not _ACCOUNT_LINE.match(text))


def another_account(book):
    """Whether an account number above the table may be another party's: a ledger of dealings prints the bank account of
    the customer or supplier it is about, and says nowhere whose it is."""
    return book["titled"] == PARTY or bool(book["branch"]) and not book["bank"] and book["money"] != "deposit" and (
        book["titled"] == BOOK or book["titled"] is None and bool(book["company"]) and not book["exported"])   # Banks print 凭证号 too.


def names_branch(cells):
    """Whether a line above the header names the bank where an account is held."""
    return any(re.search(r"开户(?:银行|行|网点)", _plain(cell) or "") for cell in cells)


def names_money(cells):
    """Whether the lines above the header name an account that holds money: its kind, or a statement with holder and number."""
    text = " ".join(filter(None, map(_plain, cells)))
    return "deposit" if HOLDING.search(text) or any(_names_deposit(_plain(cell)) for cell in cells) else "statement" if STATEMENT.search(text) and HOLDER.search(text) and NUMBER.search(text) else None


def received(text):
    """Whether the row says what a holder is paid and no debt rises by: a salary, a deposit, interest."""
    return bool(PAID_IN.search(text or "")) and not (SAYS_NOTHING.search(text) or LENT.search(text))


def drawn(text):
    """Whether the row says what a holder spends or draws: a debt rises by it, money held falls."""
    return bool(re.search(r"消费|消費|购物|购買|快捷支付|取现|取現|取款|提款|年费|purchase|withdrawal|\batm\b", text or "", re.I)) and not re.search(
        "退|返|冲|沖|撤|refund|revers", text, re.I)


def collected(text):
    """Whether the row says that its holder was paid for something: 销售收款, 回款. No payer writes that of money received here."""
    return bool(re.search(r"(?<!代)收款(?!人|方|账|帐|码|行)|回款", text or "")) and not re.search("退|返|冲|沖|撤|付", text)


def due(text):
    """Whether the row says that something was charged to an account: goods taken, a fee counted, rent due."""
    return bool(re.search(r"计费|进货(?!款)|应[交缴](?!款)", text or "")) and not re.search("退|返|冲|沖|撤", text)


_TRADE = (("came", re.compile(r"(?<!确认)(?:收货|到货|入库)(?!款|费)")), ("bought", re.compile(r"(?:进货|购货|采购)(?!款)|应付(?!款?[账帐])")),
          ("went", re.compile(r"(?:发货|出货|出库)(?!款|费)")), ("sold", re.compile(r"(?:销售|销货)(?!款|收入|收款|回款)")),
          ("paid", re.compile(r"(?:付款|付货款|支付货款|实付)(?!人|方|账|帐|户|行|码)")),
          ("received", re.compile(r"(?<!代)收款(?!人|方|账|帐|户|行|码)|回款|收货款")))


def trade(text):
    """Whether the row names goods that came or went, or the money for them; None where it names both or a return."""
    if not text or re.search("退|返|冲|沖|撤", text):
        return None
    found = {name for name, words in _TRADE if words.search(text)}
    for goods, order in (("came", "bought"), ("went", "sold")):   # 采购入库 and 销售出库 name the goods themselves.
        if goods in found:
            found.discard(order)
    return found.pop() if len(found) == 1 else None


def traded(rows, moved):
    """Whether goods stand on one sign and the money for them on the other, each at least twice and nearly always so: a
    running account with a supplier or a customer. 进货 on money paid and a customer's 付款 on money received are what a
    bank prints too, so against that way round only words that name the goods themselves count."""
    told = Counter((fact.get("trade"), moved[fact["row"]] > 0) for fact in rows if fact.get("trade") and moved.get(fact["row"]))

    def stands(names, side):
        ours, others = sum(told[name, side] for name in names), sum(told[name, not side] for name in names)
        return ours >= 2 and ours > 4 * others
    return any(stands(goods, True) and stands((money,), False) or stands(goods[:1], False) and stands((money,), True)
               for goods, money in ((("came", "bought"), "paid"), (("went", "sold"), "received")))


def says(text):
    """What the row's words say of its money: "out" (spent, paid), "in" (wages, a receipt), "lent" (what is owed on a
    loan rises by it), "back" (it falls by it) or None."""
    if not text or re.search("退|返|冲|沖|撤|refund|revers", text, re.I):
        return None
    if re.search(r"还本|归还|还款|偿还|收回|\brepay|\bautopay\b|payment.*thank", text, re.I):
        return "back"
    if re.search(r"放款|借款|贷款|透支|支用|\bdrawdown\b", text, re.I):
        return "lent"
    # 付款, 支付货款 and the like are as often a customer's own words on money that came in, so they say nothing.
    went = drawn(text) or bool(_SPENT.search(text) or shop(text) or re.search(r"\b(?:shop|shopping|grocer(?:y|ies))\b", text, re.I))
    came = received(text)
    return None if went == came else "out" if went else "in"


def contradicted(rows, moved):
    """Whether the words speak against how the rows moved (``moved``: a plus is money in): most of what they call
    spending came in, or loans were paid out and repaid the way a balance of debt has it. A reason to ask, and no proof
    of a direction."""
    told = Counter((fact.get("says"), moved[fact["row"]] > 0) for fact in rows if fact.get("says") and moved.get(fact["row"]))
    against, agreeing = told["out", True] + told["in", False], told["out", False] + told["in", True]
    lent, back = told["lent", True], told["back", False]
    gained = Counter(moved[fact["row"]] > 0 for fact in rows if fact.get("collected") and moved.get(fact["row"]))
    if gained[False] > gained[True] and (gained[False] >= 2 or len(rows) <= 3):
        return True
    # A payer may write 应交物业费 on money received; where nearly every rise is such a charge, the table lists a debt.
    rises = [bool(fact.get("due")) for fact in rows if (moved.get(fact["row"]) or 0) > 0]
    if sum(rises) * 5 >= len(rises) * 4 and (sum(rises) >= 2 or rises and len(rows) <= 3):
        return True
    return (against > agreeing and bool(told["out", True]) and (against >= 2 or len(rows) <= 3)
            or bool(back and (lent or told["out", True])) and (lent + back + told["out", True]) * 2 >= len(rows))


def held(rows, moved):
    """Whether the table itself shows that its balance is money held: a debt or another party's book closes as well with
    every way turned, and no list of their names is ever whole."""
    fell = Counter(moved[fact["row"]] < 0 for fact in rows if fact.get("drawn") and fact["row"] in moved)
    return bool(rows[0].get("money") == "deposit" or rows[0].get("money") and not contradicted(rows, moved) or fell[True] >= 2 and fell[True] > 3 * fell[False] or sum(moved.get(fact["row"], 0) > 0 and bool(fact.get("received") or fact.get("earned")) for fact in rows) >= 2)


def names_debt(rows, movements):
    """Whether the title of the table or the words of its rows speak of a debt or of dealings with another party."""
    moved = _moved(rows, movements)
    return bool(rows[0].get("titled") in {PARTY, CARD, SHOPS} or rows[0].get("owed") or rows[0].get("balance_kind") in {"owed", "unclear"}
                or contradicted(rows, moved) or classed(rows, moved) or traded(rows, moved))


def classed(rows, moved):
    """Whether the bank's own class of a posting, in its own column, shows a card's debt: the account is written as a
    card, three purchases or more raise the balance, one in ten at most lowers it, and a repayment lowers it as well,
    which no shop's sales have. The same words in a remark show less, and such a table waits."""
    if not all(fact.get("by_card") for fact in rows) or any(fact.get("balance_kind") == "held" for fact in rows):
        return False
    told = Counter((fact["card_kind"], moved[fact["row"]] > 0) for fact in rows if fact.get("card_kind") and moved.get(fact["row"]))
    way = Counter(moved[fact["row"]] > 0 for fact in rows if fact.get("kind_way") == "out" and not fact.get("reversal") and moved.get(fact["row"]))
    return way[True] >= 3 and way[False] * 10 < way.total() and told["repaid", False] > 0 and not told["repaid", True]


def agreed(rows, moved):
    """Whether two rows or more move as the bank's own class of them says (消费 paid, 退货 received), and none otherwise:
    read the other way round, the table would deny every one of its classes."""
    told = Counter((fact["kind_way"] == "in") == (moved[fact["row"]] > 0) for fact in rows
                   if fact.get("kind_way") and not fact.get("reversal") and moved.get(fact["row"]))
    # A payment (付款) lowers a debt to a supplier as it lowers money held; only spending raises the one and lowers the other.
    spent = any(fact.get("card_kind") == "spent" and (moved.get(fact["row"]) or 0) < 0 for fact in rows)
    return spent and told[True] >= 2 and not told[False] and rows[0].get("titled") != PARTY and not rows[0].get("owed")


def asks_of_an_account(asked):
    """Whether a question is the one each own account of a table asks for itself: whether its balance is money held."""
    return bool(asked) and str(json.loads(asked).get("reason")).startswith((COUNTED[WAITS["held"]], HELD_V31))


def exported(rows):
    """Whether the table is one a bank or a lender wrote: its columns say so, or each row prints the holder's own number
    beside the other party's. That tells whose word 借 is, and nothing of whether the balance is held or owed. A
    company's cash book prints both too, and its own columns (对方科目, 凭证号) tell it apart."""
    return bool(rows[0].get("exported") or not rows[0].get("company") and all(fact.get("own_written") for fact in rows) and (
        rows[0].get("parties") or sum(bool(fact["counter"]) for fact in rows) * 2 >= len(rows)))


def unshown(facts, outcomes, bases, apart, movements, *, separate=True, asked=(), edges=()):
    """Return (rows to check for other questions, dependent books, steps by row).

    Keep the whole book for the evidence, but let an answer reach only directions resting on
    that evidence. Earlier readings checked flags, signs and competing questions across a header
    and let an answer reach every row of an account, even across currencies.
    """
    found, groups = [], defaultdict(list)
    without_steps = defaultdict(lambda: ([], [], {}))
    scope = book_key if separate else _region
    for fact in facts:
        if fact["status"] != "other" and _region(fact) not in apart and (key := scope(fact)) not in apart:
            groups[key].append(fact)
    for rows in groups.values():
        if any(_written(fact) for fact in rows) or rows[0].get("titled") in {OWN, DIARY} or rows[0].get("balance_kind"):
            continue
        read = [(fact, told) for fact in rows if (told := outcomes(fact)) and told[0] == "direction" and told[2] in bases]
        if not read:
            continue
        moved = _moved(rows, movements(rows))
        both = any(fact["sign"] == "-" for fact in rows)
        signs = {fact["row"]: 1 if fact["sign"] == "+" else -1 for fact in rows if fact["sign"] in {"+", "-"}} if both else {}
        evidence = signs | moved if signs else moved
        # An own number beside the other party in each row is a bank's or a lender's print. Where it signs its amounts and its words say nothing
        # against it, it passes for a bank's statement (a named limit: a loan printed so, whose words say nothing).
        def proved(book):
            return held(book, moved) or agreed(book, evidence) or (
                signs and exported(book) and rows[0].get("titled") != PARTY and not rows[0].get("owed")
                and not contradicted(book, evidence) and not traded(book, evidence))

        if not separate:
            resting = {fact["row"] for fact, _ in read}
            books = [book for book in _accounts(rows) if any(fact["row"] in resting for fact in book) and not proved(book)]
            if books:
                found.append((rows, books, moved))
            continue
        # A sign may agree with an independent before/after pair, or have its own
        # question. Neither takes the book's answer. An edge follows and still asks.
        dependants = []
        if not proved(rows):
            for fact, told in read:
                key = fact["path"], fact["row"]
                if fact.get("witness") == told[1] or key not in edges and (key in asked or any(told[4:5])):
                    continue
                dependants.append(fact)
        # With no steps, a question about the column's signs can stand for several
        # accounts. Check for that question together, but never pool their evidence.
        if not moved:
            table, waiting, _ = without_steps[_region(rows[0])]
            table.extend(rows)
            if dependants:
                waiting.append(dependants)
            continue
        if dependants:
            found.append((rows, [dependants], moved))
    found.extend(group for group in without_steps.values() if group[1])
    return found


_OWED = re.compile(r"赊|欠[款账帐费条]|借据|借条|白条|花呗|借呗|应[付收][账帐]?款|贷款|透支|\bloan\b|\bcredit line\b", re.I)


def names_owed(cells):
    """Whether a line above the header calls the table one of what is owed: 赊账本, 借据明细, 花呗."""
    return any(_OWED.search(text) for cell in cells if (text := _plain(cell)) and len(text) <= 60 and not _ACCOUNT_LINE.match(text))


def bank_columns(headers):
    """Whether the columns are those only a bank prints, or two that banks mostly print. A company numbers its entries too."""
    names = [_plain(name) for name in headers]
    return any(map(_BANK_ALONE.search, names)) or sum(bool(_BANK_COLUMN.search(name)) and not _COMPANY_COLUMN.search(name) for name in names) >= (
        3 if company_columns(headers) else 2)


def unread_columns(headers, read):
    """The columns nobody reads that may say in a word what a row is, never a name's or a number's."""
    return [index for index, name in enumerate(headers) if index not in read and _plain(name)
            and not re.search(r"名|户|单位|对方|对手|商|[账帐]|号|行|科目|人|name|account|number", _plain(name), re.I)]


def unread_words(row, columns):
    return " ".join(text for index in columns if index < len(row) and (text := _plain(row[index])) and len(text) <= 12)


def company_columns(headers):
    """Whether a column is one of a company's own books: the subject on the other side, the voucher."""
    return any(_COMPANY_COLUMN.search(_plain(name)) for name in headers)


def names_parties(headers):
    """Whether a column names the other party: beside the holder's own number in each row, a bank's list of transfers."""
    return any(re.search("对方|对手|对端|counterpart|beneficiary", _plain(name), re.I) for name in headers)


def ledger_side(text):
    """Whether a heading or a flag names a side of a ledger (借方, Credit) and not which way money went."""
    text = _plain(text)
    return bool(_LEDGER_SIDE.search(text)) and not _SAYS_WAY.search(text)


_KEPT, _TAKEN = (re.compile(rf"{words}(?:$|[)）\]】])") for words in ("存入?", "(?:支取|取出?)"))


def says_sides(income, expense):
    """Whether both money headings add the holder's own word to the ledger's side: 贷方发生额_存 beside 借方发生额_取."""
    income, expense = _plain(income), _plain(expense)
    return all(own.search(text) and not other.search(text) for own, other, text in ((_KEPT, _TAKEN, income), (_TAKEN, _KEPT, expense)))


def names_credit(cells):
    """Whether a line above the header names a card as banks mostly name those that lend."""
    return any(_CREDIT_CARDS.search(text) for cell in cells if (text := _plain(cell)) and len(text) <= 60)


def shop_column(headers):
    """The column that names the shops a card was used at, or None."""
    return next((index for index, name in enumerate(headers) if _MERCHANT.search(_plain(name))), None)


def shop(text):
    """What the row says where it names a shop."""
    return text if _SHOP.search(text or "") and not wages(text) else ""


def names_merchant(headers):
    return shop_column(headers) is not None


def word(*texts):
    """"spent" or "repaid" where a row says so of money on a card, else None."""
    text = " ".join(filter(None, texts))
    if not text or _OTHERWISE.search(text):
        return None
    spent, repaid = bool(_SPENT.search(text)), bool(_REPAID.search(text))
    return None if spent == repaid else "spent" if spent else "repaid"


def wages(text):
    return bool(re.search("工资|代发|薪", text or "")) and not _OTHERWISE.search(text)


def subject_column(headers):
    """The column of the ledger's subject (科目名称), or None."""
    return next((index for index, name in enumerate(headers) if re.fullmatch("(?:会计)?科目(?:名称|代码|编码)?", _plain(name).replace(" ", ""))), None)


def own_subject(text):
    return bool(re.match(r"银行存款|1002(?:\D|\d{2,8}(?:\D|$)|$)", _plain(text)))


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


def marks_debt(value):
    """Whether the cell itself says overdrawn, whatever its heading."""
    return _plain(value).upper().strip("()[] ") in {"OD", "O/D", "透支"}


def _region(fact):
    return fact["path"], fact["header"]


def book_key(fact, region=None):
    """The chain's stream. The importer still holds the region separately when it writes a question."""
    return (region or _region(fact)) + (fact["own"], fact["card"], fact["currency"])


def _books(facts):
    found = defaultdict(list)
    for fact in facts:
        found[book_key(fact)].append(fact)
    return found


def book_reprints(facts, copies):
    """Keep card evidence local even when consecutive rows match another table.

    A repeated run may have several prints in each region. Within each
    book keep the first physical print, including when the first print in
    the file belongs to a different book. Leave unrelated ledgers alone.
    """
    def card(fact):
        return fact.get("card_ledger") or fact.get("titled") in {CARD, SHOPS}

    if not copies or not any(map(card, facts)):
        return copies
    originals = {(path, first) for (path, _), first in copies.items()}
    groups = defaultdict(list)
    for fact in facts:
        key = fact["path"], fact["row"]
        if key in originals or key in copies:
            groups[key[0], copies.get(key, key[1])].append(fact)
    for group in groups.values():
        if not any(map(card, group)):
            continue
        first = {}
        for fact in sorted(group, key=lambda f: f["row"]):
            key = fact["path"], fact["row"]
            original = first.setdefault(book_key(fact), fact["row"])
            if original == fact["row"]:
                copies.pop(key, None)
            else:
                copies[key] = original
    return copies


def sign_groups(regions, proven, *, by_currency=False):
    """Which rows can testify to the same sign convention, never to ownership of a balance.

    A book must itself show both signs moving the same way before it can share
    the column's evidence for a minus. Rows without steps still ask once.
    """
    for rows in regions:
        if any(fact.get("card_ledger") for fact in rows):
            # Neither the sign of a card charge nor the meaning of a repayment
            # can be borrowed from another account on the same page.
            yield from _books(rows).values()
            continue
        if by_currency and any(f["currency"] != rows[0]["currency"] for f in rows):
            currencies = defaultdict(list)
            for f in rows:
                currencies[f["currency"]].append(f)
            yield from sign_groups(currencies.values(), proven)
            continue
        if not any(fact["sign"] == "-" and not _written(fact) for fact in rows):
            yield rows
            continue
        moving = defaultdict(set)
        for fact in rows:
            if change := proven.get((fact["path"], fact["row"])):
                shown = moving[book_key(fact)]
                if not _written(fact) and not fact.get("reversal"):
                    shown.add((fact["sign"], change > 0))
        if not moving:
            yield rows
            continue
        same_signs = {key for key, seen in moving.items() if seen == {("+", True), ("-", False)}}
        groups = defaultdict(list)
        for fact in rows:
            book = book_key(fact)
            if book in same_signs:
                groups[fact["currency"]].append(fact)
            else:
                groups[book if book in moving else None].append(fact)
        yield from groups.values()


def _accounts(rows):
    """The rows of a table by the own account whose balance they move."""
    found = defaultdict(list)
    for fact in rows:
        found[fact["own"], fact["card"]].append(fact)
    return list(found.values())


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
        if (told["debit"] and told["debit"] < told["credit"] and rows[0].get("titled") not in {OWN, DIARY}
                and not any(fact.get("balance") is not None and Decimal(fact["balance"]) < 0 for fact in rows)):
            turned.update((fact["path"], fact["row"]) for fact in rows if fact["side"][0] == "debit" and fact.get("balance") is not None)
    return [{**fact, "balance": format(-Decimal(fact["balance"]), "f")} if (fact["path"], fact["row"]) in turned else fact
            for fact in facts] if turned else facts


def _written(fact):
    """Whether the row states its own way: its column, or a flag other than the side of its balance."""
    return bool(fact["column"] or fact.get("declared") or fact["flag"] and not (fact.get("side") or (None,))[0])


def _card_pairs(rows):
    """The signed change of each card action with an exact pair of book balances on the row itself.

    The reader has validated the pair and its amount. A witness alone can also come from a
    separate opening statement, so require the printed before-balance as well.
    """
    pairs = {}
    for fact in rows:
        if (fact.get("card_word") and fact.get("witness") in {"in", "out"} and not fact.get("opening")
                and fact.get("before_balance") is not None
                and fact.get("chain_balance") and fact.get("balance") is not None and fact.get("countable")
                and fact["own"] and fact["currency"] and not fact.get("reversal")):
            amount = Decimal(fact["amount"])
            pairs[fact["row"]] = amount if fact["witness"] == "in" else -amount
    return pairs


def _opposed_pair(fact):
    """Even a bare before/after pair may contradict, never prove, a card reading."""
    if (not fact.get("card_word") or fact.get("witness") or not fact.get("chain_balance")
            or None in (fact.get("before_balance"), fact.get("balance"), fact.get("amount"))):
        return False
    with localcontext() as context:
        context.prec = max(context.prec, 50)
        change = Decimal(fact["balance"]) - Decimal(fact["before_balance"])
    return (change.copy_abs() == Decimal(fact["amount"]) != 0
            and (change > 0) != (fact["card_word"] == "spent"))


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


def _eligible_step(fact):
    return (fact.get("countable") and not fact.get("pair_conflict") and not fact.get("reversal")
            and not fact.get("reversed") and not fact.get("standing") and not fact.get("open_currency"))


def _independent_card_steps(rows, moved, reprints):
    """Count each supported action once within this book, even on a repeated page.

    The caller has already vetoed any opposing steps. Copies keep their
    observations and cannot supply a missing second purchase or repayment.
    """
    seen = {"spent": set(), "repaid": set()}
    for fact in rows:
        word = fact.get("card_word")
        if word in seen and len(seen[word]) < 2 and fact["row"] in moved and _eligible_step(fact):
            seen[word].add(reprints.get((fact["path"], fact["row"]), fact["row"]))
            if len(seen["spent"]) >= 2 and len(seen["repaid"]) >= 2:
                return True
    return False


def verdicts(facts, movements, *, separate=False, reprints=None):
    """({book read as a card's debt, or region on earlier readings}, [(reason, rows that wait, {row: how its balance moved})]).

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
            constant = titled not in {OWN, DIARY} and constant["debit"] >= 2 and constant["debit"] == constant.total()
            named = titled == CARD and rows[0].get("credit")
            shops = not titled and len({fact["shop"] for fact in rows if fact.get("shop")}) >= 3 and all(
                fact.get("shop") or fact.get("card_word") == "repaid" for fact in rows)
            pairs = _card_pairs(rows) if separate else {}
            if constant or named or shops or pairs or any(fact.get("card_word") for fact in rows) and _steps(rows):
                read[key] = rows, constant, named, shops, pairs
        if not read:
            continue
        proven = movements([fact for rows, *_ in read.values() for fact in rows])
        for key, (rows, constant, named, shops, pairs) in read.items():
            moved = _moved(rows, proven)
            # D4: the row's own pair precedes a neighboring balance. Each row votes once.
            moved.update(pairs)
            told = Counter((fact["card_word"], moved[fact["row"]] > 0) for fact in rows if fact.get("card_word") and fact["row"] in moved)
            spent, saved, repaid, lent = (told["spent", True], told["spent", False], told["repaid", False], told["repaid", True])
            against = saved + lent
            opposed = separate and titled == CARD and any(_opposed_pair(fact) for fact in rows)
            if (titled in {CARD, SHOPS} and (separate or len(books) == 1)
                    and spent >= 2 and repaid >= 2 and not against and not opposed
                    and (not separate or _independent_card_steps(rows, moved, reprints or {}))):
                cards.add(key if separate else region)
                continue
            owed = spent > saved and repaid > lent and spent + repaid > 3 * against
            # A card's month without a repayment, or whose rows say nothing, shows no more than its title.
            # Wages or interest paid in show a card that holds money.
            unsaid = titled in {CARD, SHOPS} and moved and (spent > saved and not repaid + lent or named and not told and not any(
                (fact.get("earned") or fact.get("wages")) and moved.get(fact["row"], 0) > 0 for fact in rows))
            ups = sum(change > 0 for change in moved.values())
            overdrawn = constant and (rows[0]["side"][1] or not any(fact["flag"] for fact in rows) or ups * 5 >= len(moved) and ups)
            # The bank itself marks the balance overdrawn, and it moves both ways: what raises it was paid out.
            if (overdrawn and rows[0].get("bank") and len(books) == 1 and all(fact["side"][1] for fact in rows if (fact.get("side") or (None,))[0])
                    and min(ups, len(moved) - ups) >= 2 and not against and not any(
                        (fact.get("earned") or fact.get("wages")) and moved.get(fact["row"], 0) > 0 for fact in rows)):
                cards.add(key if separate else region)
                continue
            # Nothing but shops, and more bought than received: as well a card's debt as money held.
            if owed or unsaid or overdrawn or opposed or (shops and not against and ups > len(moved) - ups and not any(
                    fact.get("earned") or fact.get("wages") for fact in rows)):
                waiting = [fact for fact in rows if not _written(fact)]
                if waiting:
                    waits.append((WAITS["side" if overdrawn and not owed else CARD], waiting, moved))
    return cards, waits


def mirrored(facts, movements):
    """({(path, row)} whose 借 is money received, [(reason, rows that wait, how their balances moved)])."""
    turned, waits = set(), []
    sided = [fact for fact in facts if fact["status"] != "other" and fact.get("ledger_side") and (fact["column"] or fact["flag"])]
    if not sided:
        return turned, waits
    regions = defaultdict(list)
    for fact in sided:
        regions[_region(fact)].append(fact)
    for members in regions.values():
        titled, bank = members[0].get("titled"), members[0].get("bank")
        if titled == PARTY or any(fact.get("card_ledger") for fact in members):
            continue
        books = [rows for rows in _books(members).values() if rows[0]["column"] or titled in {OWN, DIARY} or not all(
            fact.get("side") and all(fact["side"]) for fact in rows)]
        proven = movements([fact for fact in facts if _region(fact) == _region(members[0])]) if books and any(
            fact.get("balance") is not None for fact in members) else {}
        for rows in books:
            own = titled == OWN or all(fact.get("subject") for fact in rows)
            wrote = bank or exported(rows)
            moved, told = _moved(rows, proven), Counter()
            for fact in rows:
                if fact["row"] in moved and fact["sign"] == "+" and not fact.get("reversal"):
                    told[(moved[fact["row"]] > 0) == (_way(fact) == "in")] += 1
            keys = {(fact["path"], fact["row"]) for fact in rows}
            agree, oppose = told[True], told[False]
            if all(fact.get("says_sides") for fact in rows):
                # Its headings say whose side they mean; only balances that move the other way leave that open.
                if oppose > agree:
                    waits.append((WAITS[BOOK], rows, moved))
                continue
            sides, words = _sides(rows), {fact.get("card_word") for fact in rows}
            debt = not own and (titled in {CARD, SHOPS} or rows[0].get("balance_kind") in {"owed", "unclear"} or words >= {"spent", "repaid"}
                                or titled != DIARY and sides["debit"] >= 2 and sides["debit"] == sides.total())
            # A debt that its document names, or that its bank marks 借 in every row, rises with the money paid out.
            shown_debt = debt and (titled in {CARD, SHOPS} or bank or rows[0].get("balance_kind") == "owed" or words >= {"spent", "repaid"})
            if oppose > agree:
                if agree * 10 <= oppose and own:
                    turned |= keys
                elif agree * 10 <= oppose and not debt and (not bank or rows[0].get("money") == "deposit") and (
                        titled == DIARY or rows[0]["column"] and oppose >= 3 and held(rows, moved)):
                    turned |= keys
                elif agree * 10 <= oppose and shown_debt or not rows[0]["column"] and len(rows) > 3:
                    continue  # Flags have their own question (_flag_books), where there are rows enough for it.
                else:
                    waits.append((WAITS[BOOK], rows, moved))
            elif agree:
                # The bank's way round. A supplier's account or a loan in a company's books reads so too.
                if not (own or wrote or titled == DIARY or shown_debt or held(rows, moved)):
                    waits.append((WAITS[BOOK], rows, moved))
            else:
                if own:
                    turned |= keys
                elif not bank and (titled in {BOOK, DIARY} or not titled and not wrote and not debt and not held(rows, moved)) or contradicted(
                        rows, {fact["row"]: 1 if _way(fact) == "in" else -1 for fact in rows if fact["sign"] == "+"}):
                    waits.append((WAITS[BOOK], rows, moved))
    return turned, waits


def _way(fact):
    return {"income": "in", "expense": "out"}.get(fact["column"]) or fact["flag"]


def turn(fact):
    """A row of a mirrored book, read as it moved. The side of its balance is no flag of the row."""
    other = {"in": "out", "out": "in", "income": "expense", "expense": "income"}
    flag = None if fact["column"] and (fact.get("side") or (None,))[0] else other.get(fact["flag"], fact["flag"])
    return {**fact, "column": other.get(fact["column"], fact["column"]), "flag": flag, "direction": other.get(fact["direction"], fact["direction"])}


def _moved(rows, proven):
    return {fact["row"]: change for fact in rows if (change := proven.get((fact["path"], fact["row"])))}


def counted(reason, rows):
    """What the first row asks where all of them count as written, or None where they wait."""
    return COUNTED.get(reason) if all(_written(fact) or fact["flag"] and fact.get("ledger_side") for fact in rows) else None


def sign_eligible(fact):
    """A usable amount in one book. Written sides and pairs are excluded by the caller before voting."""
    return _eligible_step(fact) and not fact.get("coded") and fact["sign"] in {"+", "-"}


def positive_rises(marks):
    """Whether a positive amount raises this book's balance, or None without proof.

    The parser labels unsigned magnitudes "+" too. As for an unreached sign in
    D4, require two independently checked minuses. Both signs must occur on
    actual steps, with no counterexample, before filling in a missing step.
    """
    evidence = Counter(marks)
    for rises in (True, False):
        if (evidence["-", not rises] >= 2 and evidence["+", rises]
                and not evidence["-", rises] and not evidence["+", not rises]):
            return rises
    return None


def changes(rows, moved, *, balance_marks=False, reprints=()):
    """{row: whether it raised what the table counts} for the rows an answer can settle together."""
    if balance_marks:
        # One book from verdicts, after excluding written directions and pairs.
        rows = [fact for fact in rows if sign_eligible(fact)]
        plus_rises = positive_rises((fact["sign"], moved[fact["row"]] > 0) for fact in rows
                                    if fact["row"] in moved and (fact["path"], fact["row"]) not in reprints)
    else:
        plus_rises = True if {fact["sign"] for fact in rows} >= {"+", "-"} else None

    def change(fact):
        if fact["row"] in moved:
            return moved[fact["row"]] > 0
        # A 借 marking the balance itself tells no movement of this row.
        if fact.get("ledger_side") and _way(fact) and not (balance_marks and (fact.get("side") or (None,))[0]):
            return _way(fact) == "in"
        if plus_rises is not None and fact["sign"] in {"+", "-"}:
            return (fact["sign"] == "+") == plus_rises
        return None
    return {fact["row"]: rose for fact in rows if (rose := change(fact)) is not None}


def follow(rows, rises, answers):
    """({row: its way}, whether the balance is owed, or None where the answers settle nothing for the others).

    One answered row says what a rise of the balance means, or a sign under the same rule; answers that
    disagree speak for their own rows alone."""
    said = {(way == "in") == rose for fact in rows if (way := answers.get((fact["path"], fact["row"])))
            and (rose := rises.get(fact["row"])) is not None}
    if len(said) != 1:
        return {}, None
    [held] = said
    return {row: "in" if rose == held else "out" for row, rose in rises.items()}, not held
