"""Whether an unread column holds the other party's account, told by payments that stand in a second book of the case.

A payment whose number, amount, currency and second another book writes the other way round went to that book. Where the
column holds that book's own account on such rows, for several different parties, and nothing speaks against it, the count
and the models' reading of the heading say the same from two sides. The count alone never decides: a guarantor's column
agrees as well where every proved payee stands for itself. So the heading must say something, no other column may agree,
no number of the column may belong to somebody the row does not name, and the accepted rows keep everything they state.

The count is `second_book.count`; the least numbers and what speaks against a column are here."""
from collections import defaultdict
import re
import unicodedata

from ... import db, table_import
from . import claims, registry

FIELD = "counter_account"
VERSION = "party-second-book-v1"
PATH = f"{FIELD}__second_book"
# The least a question needs (coordinator's ruling, 2026-12-26). Different parties count, not rows: one payee who stands
# for itself agrees on every payment it was sent.
LEAST_ROWS, LEAST_PARTIES = 4, 3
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
    r"担保|保证|抵押|质押|代理|代收|代付|代扣|代办|经办|经手|子[账帐]|分户|手续费|费用|收费|结息|利息|计息|还款|原[账帐卡]|曾用|历史|注销"
    r"|清算|结算|归集|备付|过渡|中间|中转|监管|共管|托管|联系|推荐|介绍|受益|委托|授权|关联|绑定|主[账帐卡]|母[账帐]|虚拟|限额"
    r"|本方|本端|本人|我方|己方|自己|查询|冻结|guarant|agent|fee|interest|former|clearing|settle|escrow|virtual|own|self", re.I)
# What is left of a heading that names no more than a number of some kind.
_NOTHING_SAID = re.compile(
    r"(?:字段|列|栏目?|项目?|数据|信息|内容|备用|预留|扩展|其他|其它|未命名|unnamed|column|field|col|ext|reserved?|data|value)"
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
    return table_import._party_key(text) if text and "*" not in text and table_import._party_number(text) else None


def _name(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", str(text or ""))).casefold()


def surely_apart(one, other):
    """Whether two names cannot be one holder's: neither is masked nor part of the other."""
    if "*" in unicodedata.normalize("NFKC", f"{one}{other}"):
        return False
    one, other = _name(one), _name(other)
    return bool(one and other) and one not in other and other not in one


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


def enough(count):
    return count is not None and not count.against and count.proved >= LEAST_ROWS and count.parties >= LEAST_PARTIES


def _names(region, column):
    """{number: the names written beside it, by row} of the whole numbers of a column."""
    [names] = [region.cells[n] for n, role in sorted(region.decided.items()) if role == "counter_name"][:1] or [()]
    beside = defaultdict(set)
    for number, name in zip(map(_full, region.cells[column]), names):
        if number and _name(name):
            beside[number].add(str(name).strip())
    return beside


def _holders(case_id, numbers):
    """{number: the names of its holder} for the numbers that are the own account of a book of the case."""
    found = defaultdict(set)
    if numbers:
        for row in db.q_raw("""select distinct self_account account,self_name name from flows where case_id=?
                and coalesce(self_account,'')<>'' and coalesce(self_name,'')<>''""", [int(case_id)]):
            if (key := _full(row["account"])) in numbers:
                found[key].add(row["name"])
    return found


def names_against(case_id, region, column, proved=()):
    """Whether the names of the rows speak against the column: a number that belongs in this case to somebody the row
    does not name, too many numbers beside two names, or one of the ``proved`` rows' numbers among those."""
    beside = _names(region, column)
    if not beside:
        return True
    holders = _holders(case_id, beside.keys())
    if any(all(surely_apart(name, holder) for holder in holders[number])
           for number, names in beside.items() if holders.get(number) for name in names):
        return True
    split = {number for number, names in beside.items() if any(surely_apart(one, other) for one in names for other in names)}
    told = {_full(text) for row, text in zip(region.rows, region.cells[column]) if row in set(proved)}
    return bool(split & told) or len(split) * TWO_NAMES > len(beside)


def verify(case_id, region, column):
    """`claims.Verified` of the column as the other party's account, from the original's cells and the case's books."""
    from . import second_book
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
    count = second_book.count(case_id, region, column)
    if count is not None and (count.against or names_against(case_id, region, column, count.rows)):
        return refused("refuted", AGAINST)
    if not enough(count):
        return refused("insufficient", FEW)
    beside = _names(region, column)
    facts = (fact(_AGREES, column, {"rows": count.proved, "parties": count.parties, "books": count.books}, count.digest),
             fact("party_names_agree", column, {"numbers": len(beside)},
                  [[number, sorted(names)] for number, names in sorted(beside.items())]))
    exclusions = []
    for n in sorted(region.cells):
        if n == column:
            continue
        if not any(map(_full, region.cells[n])):
            told = fact(_NO_NUMBER, n, {"rows": len(region.rows)}, list(region.cells[n]))
        else:
            other = second_book.count(case_id, region, n)
            # One payment that also agrees is enough to leave it standing.
            told = (None if other is None or other.proved and not other.against else
                    fact(_APART, n, {"rows": other.proved, "against": other.against}, other.digest))
        exclusions.append(claims.Exclusion(f"column:{n}", told))
    scope = _digest([VERSION, region.member_path, region.header_row, list(region.rows), column, count.digest,
                     [[item.rival, item.fact and item.fact.digest] for item in exclusions], [item.digest for item in facts]])
    if any(not item.excluded for item in exclusions):
        return refused("insufficient", RIVAL, facts=facts, exclusions=tuple(exclusions), scope_digest=scope)
    return claims.checked(claims.Verified("supported", CLAIM, PATH, None, facts, tuple(exclusions), scope))
