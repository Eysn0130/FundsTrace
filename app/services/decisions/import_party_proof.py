"""Whether an unread column holds the other party's account, told by payments that stand in a second book of the case.

A payment whose number, amount, currency and second another book writes the other way round went to that book. Where the
column holds that book's own account on such rows, for several different people by the names the rows write, and
nothing speaks against it, the count and the models' reading of the heading say the same from two sides. The count alone
never decides: a guarantor's column agrees as well where every proved payee stands for itself. So the heading must say
something, no other column may agree, no other account column may stand undecided beside it (`rivals`), no number of the
column may belong to somebody the row does not name, and the accepted rows keep everything they state. A cell that is no whole number gives its row no account
(table_import.ADMITTED_PARTY). The proof rests on the rest of the case: it is made again inside the write.

The count is `second_book.count`; the least numbers and what speaks against a column are here."""
from collections import defaultdict
import re
from typing import NamedTuple
import unicodedata

from ... import account_identity, counterparty, db, party_sides, table_import
from . import claims, heading_meaning, registry, second_book

FIELD = "counter_account"
VERSION = "party-second-book-v4"
PATH = f"{FIELD}__second_book"
# The least a question needs (coordinator's ruling, 2026-12-26): payments, and the people they went to or came from. One
# payee who stands for itself agrees on every payment and with every account it has.
LEAST_ROWS, LEAST_PARTIES = 4, 3
_PEOPLE = 20  # Counting stops here: more tell nothing further.
# One number in this many may stand beside two names. Of the true columns counted on real tables, at most one in 13 did.
TWO_NAMES = 10

FEW = "assessed_party_unproved"
AGAINST = "assessed_party_contradicted"
HEADING = "assessed_party_heading"
BESIDE = "assessed_party_beside_account"
registry.register_reasons({FEW, AGAINST, HEADING, BESIDE}, kind="improvable")
_AGREES, _APART, _NO_NUMBER = "second_book_agrees", "second_book_apart", "no_full_numbers"
claims.register_kinds({_AGREES, _APART, _NO_NUMBER, "party_names_agree"})

# Another holder or purpose than the party the money went to or came from.
_OTHER_HOLDER = re.compile(
    r"担保|保证|保人|增信|抵押|质押|代理|代收|代付|代扣|代办|经办|经手|经由|中介|居间|通道|第三方|他行|过桥"
    r"|子[账帐]|分户|副卡|附属|附卡|主卡|手续费|费用|收费|结息|利息|计息|还款|垫款|垫付|退款|退回|冲正|撤销"
    r"|原[账帐卡]|旧|前[账帐卡]|换卡|换号|曾用|历史|注销|挂失|补卡|新[账帐卡]|变更"
    r"|清算|结算|归集|备付|过渡|中间|中转|监管|共管|托管|资管|上手|下手|上家|下家|上级|下级|上游|下游"
    r"|联系|推荐|介绍|受益|控制|实控|配偶|亲属|法人|法定|委托|授权|关联|绑定|签约|被查|查控|协查|主[账帐卡]|母[账帐]|虚拟|限额"
    r"|本方|本端|本人|我方|己方|自己|自有|持卡|开户|登记|查询|冻结|扣划"
    r"|guarant|agent|fee|interest|former|old|prev|clearing|settle|escrow|virtual|refund|sub|own|self|open", re.I)
# What is left of a heading that names no more than a number of some kind.
_NOTHING_SAID = re.compile(
    r"(?:字段|列|栏目?|项目?|数据|信息|内容|备用|预留|扩展|其他|其它|未命名|unnamed|column|field|col|ext|reserved?|data|value)"
    r"|银行|交易(?!对象)|业务|客户|资金|储蓄|存款|流水|明细|记录|bank|trade|txn|trans(?:action)?|customer|fund"
    r"|[账帐][号户]|卡号|户号|号码|编号|编码|代码|代号|标识|序号|号|码|account|acct|acc|card|number|num|no|id|code", re.I)
# Somebody or something, without saying who: 对应方, 相关人, 涉及单位, 目标对象, 操作员.
_NOBODY = re.compile(r"(?<!交易)对象|主体|单位|个人|企业|公司|机构|人员|[人方者员户的所卡次]|[一二三四五六七八九十甲乙丙丁]|[\W\d_]+|person|entity|object|user", re.I)
# Words that tie the account to the payment without saying on which side it stands. A heading with nothing else is no
# reading of the column (对应账号, 对应方账号); beside any other word (对应往来账号) they take nothing away.
_VAGUE = re.compile(
    r"相关|有关|涉及|所涉|涉案|另一(?!方)|对应|关系|参考|目标|指定|附加|该笔|本笔|本次|当前|匹配|映射|外部|内部|第二|补充|辅助|联动|挂接|归属|所属"
    r"|使用|操作|处理|相应|相对应|[与和][之其此](?:相?对应|相关|有关)|有效|实际|真实|最终|related|linked|associated|corresponding|ref(?:erence)?|external|target|mapped|involved|second(?:ary)?"
    r"|other(?![\W_]*(?:party|side))", re.I)
# What happens to the money or what an account is for (划转, 周转, 货款, 专用), and the bookkeeping entry against it
# (contra, 对方科目): no person, so nobody can say whose account it is.
_PURPOSE = re.compile(
    r"交割|划转|划拨|周转|清分|调拨|流转|挂账|转存|转账|落地|承接|扣账|扣款|出账|入账|记账|进账|到账|汇划|存放|核对|对账(?![号户])|回单|拆借|统筹|工程|项目|货款|贸易|专用|专户|一般|基本"
    r"|渠道|交互|合作|集团|总行|分行|支行|联行|对公|对私|往账|来账|科目|结转|轧差|对冲|冲抵|缴费|充值|提现|消费|投资|理财|贷款|借款|融资"
    r"|contra(?![\W_]*party)|nostro|vostro|loro|(?<![a-z])pay(?![a-z])|offset|transfer(?!or|ee)|cash|payment|deposit|withdraw|channel|project|group|ledger|book|entry|special|general|loan|invest", re.I)
# The side the money goes to, the side it comes from, and words that name both sides or the other one. A heading of one
# side alone is the holder's own account on every second row.
_TO = re.compile(r"收款|收方|收钱|转入|汇入|存入|付给|付往|付至|汇往|汇给|汇至|转给|转往|转至|转到|打给|打到|去向|去处|去路|流向|payee|benefi|(?<![a-z])(?:ben|bene|rcv|rcpt|in)(?![a-z])|recei|transferee|recipient|dest|credit|(?<![a-z])to(?![a-z])", re.I)
_FROM = re.compile(r"付款|付方|转出|汇出|支出|打款|出款|来源|来自|来处|来路|汇自|转自|收自|payer|(?<![a-z])out(?![a-z])|remit|sender|transferor|origin|source|debit|(?<![a-z])from(?![a-z])", re.I)
_OTHER_SIDE = re.compile(r"对[方手端家面向]|相对(?!应)|交易(?:另一)?方|往来|来往|彼|他方|另一方|收付|counter|oppo?s?|other[\W_]*(?:party|side)", re.I)
# What a heading must say itself before anybody is asked: that the other party of the payment is meant, and that the
# number is an account's or a card's. A side alone, a word for opposite (对面, 对应, opposite) or a number of no named
# kind (对方编号, 对方户号) says too little, in any language.
_SAYS_OTHER_PARTY = re.compile(r"对方|对手|对端|(?:交易|收付款?)对象|交易另一方|往来(?:方|单位|客户|对象|人|企业|公司)|来往(?:方|单位|客户|对象)|另一方|彼方|他方|相对[方人]|(?:counter|contra)[\W_]*part(?:y|ies)|counterpart(?![a-z])|(?<![a-z])cpty(?![a-z])"
                               r"|(?:other|opposite|opposing)[\W_]*(?:party|parties|side)", re.I)
_SAYS_ACCOUNT = re.compile(r"[账帐][号户/卡]|卡片?号|卡[/、或]?账号|(?<![a-z])(?:acc(?:oun)?t|acnt|a/c|iban|card)(?:s|no|num(?:ber)?|id)?(?![a-z])", re.I)
# The other party first and its account or card last, as the heading's last noun, with no more between them than words that
# change neither: 对方银行账号, 交易对方银行卡号, counterparty bank account no, account of the other party. What follows the
# account (对方账户交易号), another number (counterparty bank no / account), a second account or a joining word beside them
# (客户账号/对方账号, 客户及对方账号) and any word nobody has read (非对方账号) leave the heading to the user.
_BETWEEN = r"(?:交易|收款|付款|收付款?|银行|单位|客户(?![号经])|主体|的|(?<![a-z])(?:bank|the|of|s|transaction|trade|txn|trans|transfer)(?![a-z])|[\W_])*"
_ITS_ACCOUNT = (rf"(?:{_SAYS_ACCOUNT.pattern})(?:号码?)?(?:[\W_]*(?<![a-z])(?:no|num|number|nbr|id)(?![a-z]))?"
                rf"(?:[/、或\s]*(?:{_SAYS_ACCOUNT.pattern})(?:号码?)?(?:[\W_]*(?<![a-z])(?:no|num|number|nbr|id)(?![a-z]))?)?")
_SAYS_BOTH = re.compile(rf"[\W_]*(?:(?:交易|收款|付款|收付款?|transfer|transaction|trade|txn|the)[\W_]*)?(?:{_SAYS_OTHER_PARTY.pattern}){_BETWEEN}{_ITS_ACCOUNT}[\W_]*"
                        rf"|[\W_]*{_ITS_ACCOUNT}[\W_]*(?:(?<![a-z])(?:of|the)(?![a-z])[\W_]*)*(?:{_SAYS_OTHER_PARTY.pattern})[\W_]*", re.I)



# A heading that speaks of an account or a card. Booking and transferring (记账, 转账) are no account.
_BOOKING = re.compile(r"[转轉记記挂冲补入到出对結结销登过][账帐賬帳](?![号號户戶])")
_ACCOUNT_WORDS = re.compile(r"[账帐賬帳]|卡|存[折摺]|折[号號]|(?<!客)[户戶][号號]|[户戶][口头頭]"
                            r"|acc(?:oun)?t|acnt|acc(?=n|id|$)|a/c|ac(?=no|num)|(?-i:(?<=[a-z])AC$)|card|iban", re.I)
# One that names the number itself: whatever else it says (账号及开户行, 账号/户名), the column writes an account.
_ACCOUNT_NUMBER = re.compile(r"[账帐賬帳卡折][号號]|[户戶][口头頭]?[号號]码?|(?:acc(?:oun)?t?|a/c|ac|card)(?:no|num|nbr|id)|iban", re.I)
# What a heading without such a word may name of the account other than its number.
_OF_AN_ACCOUNT = re.compile(
    r"是否|(?:日期?|时间|時間|金额|金額|余额|餘額|类型|類型|类别|類別|种类|種類|性质|状态码?|狀態|标志|标识|标示|标记|币种|币别"
    r"|银行|銀行|开户行|机构|序号|归属地|归属省|归属市|柜员|date|time|amount|amt|balance|bal|type|status|currency|ccy|bank)$", re.I)
# A heading that as a whole names a number of another kind: it says what the column holds, so digits in it are no
# account. As a whole, since 承运商户号 is the carrier's 户号. A customer's number is not among them.
_OTHER_NUMBER = re.compile(r"(?:交易|银联|特约|收单)?(?:(?:商户|订单|凭证|传票|流水|日志|证件|身份证|发票|合同|柜员|网点|机构|终端)"
                           r"(?:编号|号码|代码|号))")
# An account and a card named at once (交易账卡号, 账/卡号): the import does not settle which.
_MIXED = re.compile(r"[账帐賬帳][号號]?[/、或]?卡|卡[号號]?[/、或]?[账帐賬帳]")
# A cell that shows an account: a long run of digits, digits beside a mask, nothing but a mask, or the words for one hidden.
_HIDDEN = r"脱敏|脫敏|隐藏|隱藏|屏蔽|保密"
_SHOWS_ACCOUNT = re.compile(rf"\d{{10}}|\d(?:[*＊×•●#]|[xX]{{2}})|[*＊×•●#]\d|^[\W_xX]+$|{_HIDDEN}")
_ONLY_LAID_OUT = re.compile(r"[\s_()\[\].#:]+")


def _plain(heading):
    return _ONLY_LAID_OUT.sub("", unicodedata.normalize("NFKC", str(heading or "")))


def _shows_account(text):
    return bool(_SHOWS_ACCOUNT.search(re.sub(r"[\s-]+", "", str(text))))


def heading_of_account(heading):
    """Whether a heading speaks of an account or card number: it names the number, or it has a word for an account
    and names neither a name nor something else of the account. A doubtful one counts as speaking of it."""
    plain = _plain(heading)
    if _OTHER_NUMBER.fullmatch(plain):
        return False
    return bool(_ACCOUNT_NUMBER.search(plain) or _ACCOUNT_WORDS.search(_BOOKING.sub("", plain))
                and not heading_meaning.names_a_name(heading) and not _OF_AN_ACCOUNT.search(plain))


def rivals(region, column):
    """The other columns that may be the other party's account as well, so that `column` is not asked about.

    A precaution: the question offers one heading and no choice between two, and of a consignee's account beside a
    carrier's each may pass alone. No test has shown that the models would take the wrong one; the rule can only leave a
    column open. Every other column counts that the import has not
    settled and that is an account column, by its cells or by its heading:

    - by its cells: they write at least `LEAST_PARTIES` different whole account numbers, under any heading but one that
      as a whole names another kind of number (`_OTHER_NUMBER`: 商户号, 凭证号), since a heading fixes what its column holds;
    - by its heading (`heading_of_account`), unless its cells tell otherwise;
    - by both: the heading has a word for an account, whatever else it names, and a cell shows an account, whole, masked or
      together with a bank or a name (`_shows_account`).

    Not settled is a column without a meaning, and one of several the import reads as the same own account or card, or
    whose heading names an account and a card at once.

    No rival is a column that writes the row's own account or card, as another column has it, wherever it writes
    anything, nor, under a heading that speaks of an account, one that writes words without a digit or a mask; both
    take at least `LEAST_ROWS` filled cells, and a placeholder (-, 无, null) fills none. One that writes the own number
    only on some rows is a rival, and so is one with too few cells to judge."""
    uses = {n: role for n, role in region.decided.items() if role in ("self_account", "self_card")}
    own = {n: [_full(text) for text in region.cells[n]] for n in uses if n in region.cells}
    open_own = {n for n, role in uses.items() if list(uses.values()).count(role) > 1 or _MIXED.search(_plain(region.headings.get(n)))}
    found = []
    for n in sorted(({*region.headings, *region.cells} - {*region.decided} | open_own) - {column}):
        written = [(index, text) for index, text in enumerate(region.cells.get(n, ())) if counterparty.given(text)]
        numbers = [(index, _full(text)) for index, text in written]
        judged, heading = len(written) >= LEAST_ROWS, region.headings.get(n, "")
        if judged and all(number and any(number == cells[index] for other, cells in own.items() if other != n) for index, number in numbers):
            continue
        by_cells = (len({number for _, number in numbers if number}) >= LEAST_PARTIES
                    and not _OTHER_NUMBER.fullmatch(_plain(heading)))
        wordy = judged and not any(re.search(rf"[\d*＊×•●#]|[xX]{{3}}|{_HIDDEN}", text) for _, text in written)
        # An account word beside another one (账户及开户行, 账户/户名): its cells tell which of them they hold.
        shown = _ACCOUNT_WORDS.search(_BOOKING.sub("", _plain(heading))) and any(_shows_account(text) for _, text in written)
        if n in open_own or by_cells or shown and not _OTHER_NUMBER.fullmatch(_plain(heading)) or heading_of_account(heading) and not wordy:
            found.append(n)
    return tuple(found)


def heading_speaks(heading):
    """Whether a heading says itself that it means the other party and an account or a card, and names no other holder.
    What it means is for the models: 字段7, a letter, 账号二 or 相关账号 tells nobody anything, 划转账号 or 货款账号 says
    what the money does, and 付给谁的账号 names one side, which is the holder's own on the other rows."""
    plain = unicodedata.normalize("NFKC", str(heading or "")).translate(party_sides.SIMPLER)
    if _OTHER_HOLDER.search(plain) or table_import._NO_PARTY_ACCOUNT.search(plain):
        return False

    def left(text):
        rest = _NOBODY.sub("", _NOTHING_SAID.sub("", text))
        return len(re.findall(r"[\u3400-\u9fff]", rest)) >= 1 or len(rest) >= 3
    if not _OTHER_SIDE.search(plain) and bool(_TO.search(plain)) != bool(_FROM.search(plain)):
        return False
    latin = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", plain)  # counterpartyAccountNo
    if not _SAYS_OTHER_PARTY.search(latin) or not _SAYS_ACCOUNT.search(_BOOKING.sub("", latin)) or _OF_AN_ACCOUNT.search(_plain(plain)):
        return False
    if not _SAYS_BOTH.fullmatch(latin.casefold()):
        return False
    # Each way, so that a vague word cut out of another one (项目标识) can only refuse a heading.
    return left(plain) and left(_VAGUE.sub(" ", plain)) and left(_PURPOSE.sub(" ", _VAGUE.sub(" ", plain)))


def _full(text):
    """The key of a cell that writes a whole account number, else None."""
    text = str(text or "").strip()
    return table_import._party_key(text) if text and table_import.whole_party_number(text) else None


def _name(text):
    """A name as it is compared: its letters and digits, with a mask as one asterisk."""
    plain = unicodedata.normalize("NFKC", str(text or ""))
    return re.sub(r"\*+", "*", re.sub(r"[^\w*]+|_+", "", plain)).casefold()


def surely_apart(one, other):
    """Whether two names cannot be one holder's: neither is part of the other, and what a mask leaves visible at the two
    ends differs. A name that is blank or all mask tells nothing."""
    one, other = _name(one), _name(other)
    if not one.strip("*") or not other.strip("*"):
        return False
    if "*" not in one + other:
        return one not in other and other not in one
    (first, last), (start, end) = ((name.split("*")[0], name.split("*")[-1]) if "*" in name else (name, name) for name in (one, other))
    return not (first.startswith(start) or start.startswith(first)) or not (last.endswith(end) or end.endswith(last))


def _somebody(name):
    """Whether a cell names a holder: not blank, no placeholder and no account of the bank's own bookkeeping."""
    text = str(name or "").strip()
    return bool(_name(text).strip("*")) and counterparty.given(text, name=True) and not account_identity._NO_HOLDER.search(text)


def possible(region, column):
    """Whether the question can be put at all, from the table alone: what the count needs is read, no other party's
    account is, and the column writes several whole numbers that are not the rows' own."""
    uses = set(region.decided.values())
    if (column in region.decided or uses & table_import._MODEL_COVERS[FIELD] or not {"trade_no", "trade_time", "counter_name"} <= uses
            or not uses & {"self_account", "self_card"} or not heading_speaks(region.headings.get(column, ""))):
        return False
    own = [region.cells[n] for n, role in region.decided.items() if role in ("self_account", "self_card")]
    numbers = set()
    for index, text in enumerate(region.cells.get(column, ())):
        if (number := _full(text)) is None:
            continue
        if any(number == _full(cells[index]) for cells in own):
            return False
        numbers.add(number)
    return len(numbers) >= LEAST_PARTIES


def _texts(region, use):
    return next((region.cells[n] for n, role in sorted(region.decided.items()) if role == use), None)


def _names(region, column):
    """{number: the names written beside it} of the whole numbers of a column."""
    beside = defaultdict(set)
    for number, name in zip(map(_full, region.cells[column]), _texts(region, "counter_name") or ()):
        if number and _name(name).strip("*"):
            beside[number].add(str(name).strip())
    return beside


def _holders(case_id):
    """{number: the names of its holder} of the books of the case."""
    found = defaultdict(set)
    for row in db.q_raw("""select distinct self_account account,self_name name from flows where case_id=?
            and coalesce(self_account,'')<>'' and coalesce(self_name,'')<>''""", [int(case_id)]):
        found[table_import._party_key(row["account"])].add(row["name"])
    return found


class Support(NamedTuple):
    """The proved rows that count: the row names the party in full, as the second book does where it names its holder,
    and the party is not the table's own holder."""
    payments: int
    parties: int
    books: int
    against: bool
    needed: int
    digest: str


def support(region, count, partners, holders):
    """What the names of the proved rows say. Bank files seldom write the holder of the book itself, so an unknown name
    on that side is no evidence either way; where the table's own holder is unknown, one party more is needed, because
    one of them may be the holder's own."""
    from .import_assessed import _digest

    own = set(_texts(region, "self_name") or ())
    for use in ("self_account", "self_card"):
        own.update(*(holders.get(_full(text), ()) for text in _texts(region, use) or ()))
    own = {str(name).strip() for name in own if _somebody(name)}
    names, proved, told, against, counts = _texts(region, "counter_name"), set(count.rows), [], False, {}
    for index, partner in sorted(partners.items()):
        if region.rows[index] not in proved:
            continue
        name = str(names[index] or "").strip()
        if any(surely_apart(name, holder) for holder in (partner.holder, *holders.get(table_import._party_key(partner.account), ()))):
            against = True
            continue
        if name not in counts:
            counts[name] = _somebody(name) and "*" not in _name(name) and all(
                account_identity.strangers([name], [one]) for one in own)
        if counts[name]:
            told.append((name, partner.flow, partner.source))
    # People who are strangers to each other, whatever the spelling: a name that may be one already counted adds nobody.
    people = []
    for name in sorted({name for name, *_ in told}):
        if len(people) < _PEOPLE and all(account_identity.strangers([name], [one]) for one in people):
            people.append(name)
    return Support(len({flow for _, flow, _ in told}), len(people), len({source for *_, source in told}), against,
                   LEAST_PARTIES + (not own), _digest([sorted(own), sorted(map(list, told))]))


def names_against(region, column, holders, proved=()):
    """Whether the names of the rows speak against the column: a number that belongs in this case to somebody the row
    does not name, too many numbers beside two names, or one of the ``proved`` rows' numbers among those."""
    beside, proved = _names(region, column), set(proved)
    if not beside:
        return True
    if any(all(surely_apart(name, holder) for holder in holders[number])
           for number, names in beside.items() if holders.get(number) for name in names):
        return True
    split = {number for number, names in beside.items() if any(surely_apart(one, other) for one in names for other in names)}
    told = {_full(text) for row, text in zip(region.rows, region.cells[column]) if row in proved}
    return bool(split & told) or len(split) * TWO_NAMES > len(beside)


def another_each_time(region, column, proved=()):
    """Whether, on the rows no second book proves, the column writes another number nearly each time it names somebody
    again, on `LEAST_ROWS` such payments or more: a number of the payment, not of the people. An account comes back with
    its holder. A payment that the table prints twice is one."""
    seen, payments, again, known, proved = defaultdict(set), set(), 0, 0, set(proved)
    told = [texts for use in ("trade_no", "trade_time", "time_part", "direction", "amount", "income_amt", "expense_amt")
            if (texts := _texts(region, use))]
    for index, (row, number, name) in enumerate(zip(region.rows, map(_full, region.cells[column]), _texts(region, "counter_name") or ())):
        if not number or row in proved or not _somebody(name) or "*" in (plain := _name(name)):
            continue
        payment = (plain, number, *(str(texts[index] or "").strip() for texts in told))
        if told and payment in payments:
            continue
        payments.add(payment)
        again += bool(seen[plain])
        known += number in seen[plain]
        seen[plain].add(number)
    # One known number in ten, of a payment sent back or of a counter that starts anew, says nothing of an account:
    # in the books counted on real tables it was never less than seven in ten.
    return again - known >= LEAST_ROWS and known * TWO_NAMES < again


def writes_own(case_id, region, column):
    """Whether the column writes on some row an account that the case's register joins with the row's own: the holder's
    card beside the holder's account. `possible` compares only how the two are written."""
    own = [region.cells[n] for n, role in region.decided.items() if role in ("self_account", "self_card")]
    written = [(index, str(text).strip()) for index, text in enumerate(region.cells[column]) if _full(text)]
    register = second_book._register(case_id, {str(text).strip() for texts in (region.cells[column], *own) for text in texts if text})

    def subject(text):
        text = str(text).strip()
        return register.get(text) or table_import._party_key(text)
    return any(subject(text) == subject(cells[index]) for index, text in written for cells in own if str(cells[index] or "").strip())


def verify(case_id, region, column, *, partners=None, holders=None):
    """`claims.Verified` of the column as the other party's account, from the original's cells and the case's books.
    `partners` and `holders`: what is read of the case once where several columns are judged."""
    from .import_assessed import CLAIM, RIVAL, SHAPE, UNREADABLE, _digest

    def refused(status, reason, **more):
        return claims.checked(claims.Verified(status, CLAIM, reason=reason, **more))

    def fact(kind, n, numbers, read):
        return claims.Fact(kind, ((region.member_path, region.header_row, n),), numbers, _digest([VERSION, kind, n, read]))

    if not region or not region.rows or column not in region.cells:
        return refused("insufficient", UNREADABLE)
    if not heading_speaks(region.headings.get(column, "")):
        return refused("insufficient", HEADING)
    if not possible(region, column) or writes_own(case_id, region, column):
        return refused("refuted", SHAPE)
    if rivals(region, column):
        return refused("insufficient", BESIDE)
    partners = second_book.partners(case_id, region) if partners is None else partners
    count = second_book.count(case_id, region, column, partners)
    if not count or not count.proved:
        return refused("insufficient", FEW)
    holders = _holders(case_id) if holders is None else holders
    told = support(region, count, partners, holders)
    if count.against or told.against or names_against(region, column, holders, count.rows) or another_each_time(region, column, count.rows):
        return refused("refuted", AGAINST)
    if told.payments < LEAST_ROWS or told.parties < told.needed:
        return refused("insufficient", FEW)
    beside = _names(region, column)
    facts = (fact(_AGREES, column, {"rows": told.payments, "parties": told.parties, "books": told.books, "silent": count.partial}, [count.digest, told.digest]),
             fact("party_names_agree", column, {"numbers": len(beside)},
                  [[number, sorted(names)] for number, names in sorted(beside.items())]))
    exclusions = []
    for n in sorted(region.cells):
        if n == column:
            continue
        if not any(map(_full, region.cells[n])):
            apart = fact(_NO_NUMBER, n, {"rows": len(region.rows)}, list(region.cells[n]))
        else:
            other = second_book.count(case_id, region, n, partners)
            # One payment that also agrees is enough to leave it standing.
            apart = None if other.proved and not other.against else fact(
                _APART, n, {"rows": other.proved, "against": other.against}, other.digest)
        exclusions.append(claims.Exclusion(f"column:{n}", apart))
    scope = _digest([VERSION, region.member_path, region.header_row, list(region.rows), column, count.digest, told.digest,
                     [[item.rival, item.fact and item.fact.digest] for item in exclusions], [item.digest for item in facts]])
    if any(not item.excluded for item in exclusions):
        return refused("insufficient", RIVAL, facts=facts, exclusions=tuple(exclusions), scope_digest=scope)
    return claims.checked(claims.Verified("supported", CLAIM, PATH, None, facts, tuple(exclusions), scope))


def proved(case_id, region):
    """[(column, its `claims.Verified`)] of the columns of a region the check supports: what may be asked about."""
    columns = [n for n in sorted(region.cells) if possible(region, n) and not rivals(region, n)]
    if not columns or not (partners := second_book.partners(case_id, region)):
        return []
    holders = _holders(case_id)
    checks = [(n, verify(case_id, region, n, partners=partners, holders=holders)) for n in columns]
    return [(n, check) for n, check in checks if check.supported]
