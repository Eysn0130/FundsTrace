"""Whether an unread column holds the other party's account, told by payments that stand in a second book of the case.

A payment whose number, amount, currency and second another book writes the other way round went to that book. Where the
column holds that book's own account on such rows, for several different people by the names the rows write, and
nothing speaks against it, the count and the models' reading of the heading say the same from two sides. The count alone
never decides: a guarantor's column agrees as well where every proved payee stands for itself. So the heading must say
something, no other column may agree, no number of the column may belong to somebody the row does not name, and the
accepted rows keep everything they state. A cell that is no whole number gives its row no account
(table_import.ADMITTED_PARTY). The proof rests on the rest of the case: it is made again inside the write.

The count is `second_book.count`; the least numbers and what speaks against a column are here."""
from collections import defaultdict
import re
from typing import NamedTuple
import unicodedata

from ... import account_identity, counterparty, db, table_import
from . import claims, registry, second_book

FIELD = "counter_account"
VERSION = "party-second-book-v2"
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
registry.register_reasons({FEW, AGAINST, HEADING}, kind="improvable")
_AGREES, _APART, _NO_NUMBER = "second_book_agrees", "second_book_apart", "no_full_numbers"
claims.register_kinds({_AGREES, _APART, _NO_NUMBER, "party_names_agree"})

# Another holder or purpose than the party the money went to or came from.
_OTHER_HOLDER = re.compile(
    r"担保|保证|保人|增信|抵押|质押|代理|代收|代付|代扣|代办|经办|经手|经由|中介|居间|通道|第三方|他行|过桥"
    r"|子[账帐]|分户|副卡|附属|附卡|主卡|手续费|费用|收费|结息|利息|计息|还款|垫款|垫付|退款|退回|冲正|撤销"
    r"|原[账帐卡]|旧|前[账帐卡]|换卡|换号|曾用|历史|注销|挂失|补卡|新[账帐卡]|变更"
    r"|清算|结算|归集|备付|过渡|中间|中转|监管|共管|托管|资管|上手|下手|上家|下家|上级|下级|上游|下游"
    r"|联系|推荐|介绍|受益|控制|实控|配偶|亲属|法人|法定|委托|授权|关联|绑定|签约|主[账帐卡]|母[账帐]|虚拟|限额"
    r"|本方|本端|本人|我方|己方|自己|自有|持卡|开户|登记|查询|冻结|扣划"
    r"|guarant|agent|fee|interest|former|old|prev|clearing|settle|escrow|virtual|refund|sub|own|self|open", re.I)
# What is left of a heading that names no more than a number of some kind.
_NOTHING_SAID = re.compile(
    r"(?:字段|列|栏目?|项目?|数据|信息|内容|备用|预留|扩展|其他|其它|未命名|unnamed|column|field|col|ext|reserved?|data|value)"
    r"|银行|交易|业务|客户|资金|储蓄|存款|流水|明细|记录|bank|trade|txn|trans(?:action)?|customer|fund"
    r"|[账帐][号户]|卡号|户号|号码|编号|编码|代码|代号|标识|序号|号|码|account|acct|acc|card|number|num|no|id|code", re.I)


def heading_speaks(heading):
    """Whether a heading says anything a reader could tell the other party by, and names no other holder.
    What it means is for the models: 字段7, a letter or 账号二 tells nobody anything."""
    plain = unicodedata.normalize("NFKC", str(heading or ""))
    if _OTHER_HOLDER.search(plain) or table_import._NO_PARTY_ACCOUNT.search(plain):
        return False
    left = re.sub(r"[\W\d_]+|[一二三四五六七八九十甲乙丙丁]", "", _NOTHING_SAID.sub("", plain))
    return len(re.findall(r"[\u3400-\u9fff]", left)) >= 1 or len(left) >= 3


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
    if not possible(region, column):
        return refused("refuted", SHAPE)
    partners = second_book.partners(case_id, region) if partners is None else partners
    count = second_book.count(case_id, region, column, partners)
    if not count or not count.proved:
        return refused("insufficient", FEW)
    holders = _holders(case_id) if holders is None else holders
    told = support(region, count, partners, holders)
    if count.against or told.against or names_against(region, column, holders, count.rows):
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
    columns = [n for n in sorted(region.cells) if possible(region, n)]
    if not columns or not (partners := second_book.partners(case_id, region)):
        return []
    holders = _holders(case_id)
    checks = [(n, verify(case_id, region, n, partners=partners, holders=holders)) for n in columns]
    return [(n, check) for n, check in checks if check.supported]
