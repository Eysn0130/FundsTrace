"""Headings that name the payer for money in and the payee for money out (2026-12-29).

收入时付款人账号/支出时收款人账号 has one meaning: on every row the party that is not the holder. The words are read one by
one, and any word this list does not hold leaves the heading to the user. The other way round (收入收款人/支出付款人) it is
the holder's own account, and nothing is read either. This module is pure."""
import re
import unicodedata

# The characters of the word lists for headings in traditional writing, and 帐 for 账.
SIMPLER = str.maketrans(
    "與專業個親體儲關內衝凍辦務動協單歷參變號員團墊處備實對屬帳應開歸當錄總戶擴擔擬撥掛換據數舊機權來構標欄橋匯現監碼筆籌簽約"
    "級細終紹經綁結給統續編繳聯薦虛補計記證識詢該調財賬貨質貸貿費資軋轉輔過還進錢銀銷間際項預額介繫係註劃週裡沖併佔擡託庫户臺"
    "檯羣滙帐",
    "与专业个亲体储关内冲冻办务动协单历参变号员团垫处备实对属账应开归当录总户扩担拟拨挂换据数旧机权来构标栏桥汇现监码笔筹签约"
    "级细终绍经绑结给统续编缴联荐虚补计记证识询该调财账货质贷贸费资轧转辅过还进钱银销间际项预额介系系注划周里冲并占抬托库户台"
    "台群汇账")

_IN, _OUT, _PAYER, _PAYEE, _ACCOUNT, _NOTHING, _MORE = "in", "out", "payer", "payee", "account", "", "more"
# In this order: 收款人 before 收, 付款时 (when paying) before 付款.
_CHINESE = [(re.compile(pattern), kind) for pattern, kind in (
    (r"收付款?|付收款?", None),
    (r"(?:付款|支付|转出|汇出)(?=时|则|的?时候|交易)", _OUT), (r"(?:收款|收到|转入|汇入)(?=时|则|的?时候|交易)", _IN),
    (r"(?:付款|支付|汇款|打款|转出|汇出|来款)(?:方|人|单位|户(?!号))|付方|付款(?=[账卡])|来源方?", _PAYER),
    (r"(?:收款|转入|汇入|受款)(?:方|人|单位|户(?!号))|收方|收款(?=[账卡])|去向方?", _PAYEE),
    (r"账[/、或]?卡号|卡[/、或]?账号|账户号码?|账户|账号|卡号", _ACCOUNT),
    (r"收入|入账|进账|来账|转入|汇入|贷方|贷记|[收入进贷]", _IN), (r"支出|出账|往账|转出|汇出|借方|借记|[支出付借]", _OUT),
    (r"交易|对方|方向|的|行|方|款", _MORE), (r"时候?|则|为|是|即|填写?|写|记|显示|或者?|及|和", _NOTHING))]
_ENGLISH = {**dict.fromkeys(("incoming", "inflow", "inflows", "credit", "credits", "cr", "in", "received", "receipts", "deposits", "deposit"), _IN),
            **dict.fromkeys(("outgoing", "outflow", "outflows", "debit", "debits", "dr", "out", "paid", "payments", "sent", "withdrawals", "withdrawal"), _OUT),
            **dict.fromkeys(("payer", "remitter", "sender", "originator"), _PAYER),
            **dict.fromkeys(("payee", "beneficiary", "receiver", "recipient"), _PAYEE),
            **dict.fromkeys(("account", "acct", "accounts", "card", "iban"), _ACCOUNT),
            **dict.fromkeys(("rows", "transactions", "transfers"), _MORE),
            **dict.fromkeys(("for", "when", "if", "on", "of", "the", "is", "or", "and", "a", "no", "number", "s"), _NOTHING)}


def _words(heading):
    """The kinds of the words of a heading, or None where one is not known."""
    text = unicodedata.normalize("NFKC", str(heading or "")).replace("戶口", "账户").translate(SIMPLER)
    text = re.sub(r"\ba/c\b", "acct", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).casefold())
    found, at = [], 0
    while at < len(text):
        if match := re.compile(r"[a-z]+").match(text, at):
            kind = _ENGLISH.get(match[0])
        elif match := re.compile(r"[\W_]+").match(text, at):
            kind = _NOTHING
        else:
            match, kind = next(((match, kind) for pattern, kind in _CHINESE if (match := pattern.match(text, at))), (None, None))
        if kind is None:
            return None
        found.append(kind)
        at = match.end()
    return [kind for kind in found if kind]


def names_payer_and_payee(heading):
    """Whether a heading names the payer's account for money in and the payee's for money out, each beside its own
    direction, and nothing else."""
    words = _words(heading)
    if words is None or _ACCOUNT not in words:
        return False
    # What follows an account changes what is meant (…的交易行 is a bank), unless it belongs to the direction (支出的交易).
    held = None
    for word in words:
        if word == _MORE and held == _ACCOUNT:
            return False
        held = word if word != _MORE else held
    return "".join({_IN: "i", _OUT: "o", _PAYER: "f", _PAYEE: "t"}.get(word, "") for word in words) in {"ifot", "otif", "fito", "tofi"}


_EITHER = re.compile(r"(?:交易|实时)?(?:收付款?|付收款?|(?:收款|付款|收|付)(?:人|方)?[/、或(](?:收款|付款|收|付)[)]?)(?:款)?(?:人|方|单位)(?:的)?(?:账[/、]?卡?号码?|账户号?码?|卡号码?|账号)"
                     r"|(?:收款人|收款方|付款人|付款方)(?:账号|账户|卡号)[/、或](?:收款人|收款方|付款人|付款方)(?:账号|账户|卡号)"
                     r"|(?:来源|去向)方?(?:账号|账户|卡号)?[/、或](?:来源|去向)方?(?:账号|账户|卡号)|(?:payer|payee)[/ ]+(?:payer|payee) (?:account|acct|card)(?: (?:number|no))?")


def names_either_side(heading):
    """收付方账号, 付款人/收款人账号: the payer or the payee, without a word on which. It is read as the other party only
    beside an own account that never stands in the column, and by each row's proved direction (``_said_party``)."""
    text = unicodedata.normalize("NFKC", str(heading or "")).translate(SIMPLER).casefold()
    match = _EITHER.fullmatch(re.sub(r"[\s_.\-]+", " ", text).strip())
    sides = re.findall(r"来源|去向|payer|payee|收|付", match[0]) if match else ()
    return len(set(sides)) == 2


# The words of a heading that names the other party's account, by class. A word that is in no class leaves the heading
# to the user, and so does one that may point to somebody else: 实际 (a payer behind the payer), 资金账号 (at a broker),
# 往来客户 (a bank's word for the customer it keeps the account for), 收款 or 付款 alone (one side of the payment).
_OTHER, _BETWEEN, _KIND, _WHOSE, _ACCOUNTS, _CLASS_OF, _NUMBER, _OR, _OF, _OPEN, _CLOSE = "PbkwAcn|o()"
_PARTY_WORDS = [(re.compile(pattern), kind) for pattern, kind in (
    # Whose other party: the holder, only before the party itself (客户交易对手账号, 被查询账户的对方账号).
    (r"(?:(?:被?查询|涉案|主体|本|该|此|我的?)(?:账户|账号|卡|人)|持卡人|纳税人|被执行人|账户持有人|存款人|(?:客户|账户)(?=的?交易))(?:以外)?的?(?=(?:的|交易|往来)*(?:对方|对手|对端|另一方))", _WHOSE),
    (r"(?:本单位|本人|本方|我方)以外的?(?=(?:交易)?(?:对方|对手))", _WHOSE),
    (r"(?:转给|汇往|汇给|付给)(?:或|/|、|及|和)(?:转自|汇自|收自|来自)|(?:转自|汇自|收自|来自)(?:或|/|、|及|和)(?:转给|汇往|汇给|付给)", _OTHER),
    (r"交易(?:的)?(?:对手方?|对方|相?对人|对象|另一方)|(?:与|和|跟|同)(?:[之其]|我|我们|本人|本卡|本账户|谁)(?:发生)?(?:交易|往来)(?:的)?(?:另一方|对方|者|人|方)?"
     r"|(?:往来|来往)?(?:对手方?|对方|对端)|对家|对面方?|对向|彼[端方]|另一方|他方|相对[方人]"
     r"|(?:往来|来往)(?:方|单位|对象|企业|公司)|收付款?对象", _OTHER),
    (r"(?:银行|借记|贷记|信用|储蓄|结算|一卡通|绿)卡?卡(?:片)?号码?|存折账号码?|账[/、或]?卡[/、或]?折?号码?|卡[/、或]?账号码?|账户号码?|账户|账号码?|卡号码?|卡片号码?", _ACCOUNTS),
    # What kind of account it is, behind the party: every kind is that party's own.
    (r"(?:银行|结算|支付|储蓄|存款|活期|定期|核心|基本|理财|期货|对公|对私|个人|私人|企业|公司|单位|私行|开户|开立的?|借记|贷记|所用|使用|农信|转账)", _CLASS_OF),
    # How or for what the payment is made, before the party.
    (r"资金|款项|钱款|流水中?|明细|转账|汇款|划款|调拨|收支|进出账?|出入[账金]|往来|来往|跨行|行内外?|行外|可疑"
     r"|(?:收款|付款|转入|转出|缴存|支取|存入)(?:或|/|、|及|和)(?:收款|付款|转入|转出|缴存|支取|存入)", _BETWEEN),
    (r"完整|全|原始|交易|本次|该笔|本笔|此笔|每笔|收付款?", _KIND), (r"号码|号", _NUMBER), (r"或者?|及|和|与|含", _OR), (r"的|之|方", _OF))]
_PARTY_ENGLISH = [(re.compile(rf"(?:{pattern})(?![a-z])"), kind) for pattern, kind in (
    (r"(?:counter ?part(?:y|ies)|counterpart|c(?:oun)?te?r?ptr?y|cntrprty|cntrpty|ctpty|ctpy|cpty|contra ?party)|(?:other|opposite|opposing) (?:party|side)"
     r"|opposite|opposing|opp|peer|far end|remote", _OTHER),
    (r"(?:account|acct|acnt|acc|iban|bban|card)s?", _ACCOUNTS), (r"numbers?|num|nbr|no", _NUMBER),
    (r"bank|deposit|settlement|current|savings|debit|credit(?= card)", _CLASS_OF),
    (r"full|complete|the|transaction|transfer|trade|trading|payment|txn|trans|tran|trx", _KIND), (r"'?s", _OF), (r"or|and", _OR), (r"of", "f"))]
# (账号)对方 is no such heading: what ends in the party asks for the party, so 账号(对方) takes brackets and English "of".
_PARTY_FORM = re.compile(r"(?:[bcko]|wo?)*P[cko]*(?:An?k?|[(]c*An?[)])(?:[|]*o?P?c*An?k?)*(?:[(][bckno|PA]+[)])?|[bck]*An?[(][bkw]*P(?:c*An?)?[)]|[bck]*An?fk*P")


def names_the_other_party(heading):
    """Whether a heading says by its own words that it holds the account or card of the payment's other party.

    It names that party, and an account or a card as its last noun (对方银行账号, 交易对手本次完整账号, counterparty bank
    account no, account of the other party), and every other word changes neither. The own side, one side of the payment
    alone, a second thing beside the account, or a word nobody has read (非对方账号, 对方账户交易号) says no."""
    written = unicodedata.normalize("NFKC", str(heading or "")).replace("戶口", "账户")  # Hong Kong's word for an account.
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", written.translate(SIMPLER)).casefold()
    text = re.sub(r"账\(卡\)号|卡\(账\)号", "账卡号", re.sub(r"\ba/c\b", "acct", text))
    text = re.sub(r"[\[【{]", "(", re.sub(r"[\]】}]", ")", text))
    text = re.sub(r"[\s_\-.:#]+", " ", re.sub(r"counter[- ]party", "counterparty", text)).strip()
    said, at = [], 0
    while at < len(text):
        if text[at] in " ()/、|":
            said.append({" ": "", "(": _OPEN, ")": _CLOSE}.get(text[at], _OR))
            at += 1
            continue
        match, kind = next(((match, kind) for pattern, kind in (_PARTY_ENGLISH if text[at].isascii() else _PARTY_WORDS)
                            if (match := pattern.match(text, at))), (None, None))
        if not match:
            return False
        said.append(kind)
        at = match.end()
    return bool(_PARTY_FORM.fullmatch("".join(said)))


_LAID_OUT = re.compile(r"[\s\-‐–—_/.·]+")
_MASKED = re.compile(r"[^\d]+")


def writes_number(cell):
    """Whether a cell writes one number of an account's length, with dashes or a few letters before it, and nothing else."""
    text = _LAID_OUT.sub("", unicodedata.normalize("NFKC", str(cell or ""))).casefold()
    return bool(re.fullmatch(r"[a-z]{0,6}[0-9*]{8,32}", text)) and sum(map(str.isdigit, text)) >= 4


def may_be_one_number(cell, own):
    """Whether a cell may write this own account in any way: with dashes, a label or a name around it, a sub-number behind
    it, some of its digits hidden, or its last digits alone. Only what surely is another number says no."""
    cell, own = (_LAID_OUT.sub("", re.sub(r"[.。]{2,}", "*", unicodedata.normalize("NFKC", str(text or "")))).casefold() for text in (cell, own))
    if not cell or not own:
        return False
    runs = [[_MASKED.sub("*", run) for run in re.findall(r"[\d*•●#x×]+", text) if any(map(str.isdigit, run))] for text in (cell, own)]
    return cell == own or any(_may_agree(one, other) for one in runs[0] for other in runs[1])


def _may_agree(one, other):
    """``one``, ``other``: digits, hidden ones as an asterisk."""
    if "*" not in one + other:
        short, long = sorted((one, other), key=len)
        return len(short) >= 4 and long.endswith(short) or len(short) >= 8 and short in long
    heads, tails = ([text.split("*")[end] for text in (one, other)] for end in (0, -1))
    shown = min(map(len, heads))
    short, long = sorted(tails, key=len)
    return heads[0][:shown] == heads[1][:shown] and (long.endswith(short) or "*" not in one or "*" not in other) and short in long
