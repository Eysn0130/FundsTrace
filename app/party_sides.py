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

_IN, _OUT, _PAYER, _PAYEE, _ACCOUNT, _NOTHING = "in", "out", "payer", "payee", "account", ""
# In this order: 收款人 before 收, 付款时 (when paying) before 付款.
_CHINESE = [(re.compile(pattern), kind) for pattern, kind in (
    (r"(?:付款|支付|转出|汇出)(?=时|则|的?时候|交易)", _OUT), (r"(?:收款|收到|转入|汇入)(?=时|则|的?时候|交易)", _IN),
    (r"(?:付款|支付|汇款|打款|转出|汇出|来款)(?:方|人|单位|户(?!号))|付方|付款(?=[账卡])|来源方?", _PAYER),
    (r"(?:收款|转入|汇入|受款)(?:方|人|单位|户(?!号))|收方|收款(?=[账卡])|去向方?", _PAYEE),
    (r"账[/、或]?卡号|卡[/、或]?账号|账户号码?|账户|账号|卡号", _ACCOUNT),
    (r"收入|入账|进账|来账|转入|汇入|贷方|贷记|[收入进贷]", _IN), (r"支出|出账|往账|转出|汇出|借方|借记|[支出付借]", _OUT),
    (r"交易|对方|方向|时候?|则|的|为|是|即|填写?|写|记|显示|或者?|及|和|行|方|款", _NOTHING))]
_ENGLISH = {**dict.fromkeys(("incoming", "inflow", "inflows", "credit", "credits", "cr", "in", "received", "receipts"), _IN),
            **dict.fromkeys(("outgoing", "outflow", "outflows", "debit", "debits", "dr", "out", "paid", "payments"), _OUT),
            **dict.fromkeys(("payer", "remitter", "sender", "originator"), _PAYER),
            **dict.fromkeys(("payee", "beneficiary", "receiver", "recipient"), _PAYEE),
            **dict.fromkeys(("account", "acct", "accounts", "card", "iban"), _ACCOUNT),
            **dict.fromkeys(("for", "when", "if", "on", "of", "the", "is", "or", "and", "a", "rows", "no", "number", "transactions", "transfers", "s"), _NOTHING)}


def _words(heading):
    """The kinds of the words of a heading, or None where one is not known."""
    text = unicodedata.normalize("NFKC", str(heading or "")).translate(SIMPLER)
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).casefold()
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
    return "".join({_IN: "i", _OUT: "o", _PAYER: "f", _PAYEE: "t"}.get(word, "") for word in words) in {"ifot", "otif", "fito", "tofi"}
