"""Whether a number no book of the case bears is another number of one of its books.

A book is often known under its account number while other books write its card, or the reverse. Their rows then name an
end the case has no book for, though the book is there. ``survey`` lists such numbers with every book that may be meant,
``prove`` says whether the case proves one of them, and which payments it then shows to be one transfer.

Where only the amount of proof is short (``FEW``), one thing may make up for it: a place in the book's own original that writes
the number (``witness``). ``prove`` then checks what a program can: ``_witnessed``. Whether an unfamiliar heading names the
account's own number is not among it; who writes an answer needs that judged as well, and writes only what ``confirm`` returns.

The numbers alone speak, never a remark or a name: rows that write the number, and rows of the candidate that move the
same amount the other way within ``mirror_pairs.TOLERANCE`` and name the writing book. A pair is ``open`` unless one of its
rows is one transfer with a third row, and ``free`` where each row is also the other's only one in the whole case: nor is
there a second payment, or a second receipt, in either book that may be meant (it names the other book, a number the case
does not know, or nobody). The
book is proved (``RULE``) where no open pair stands in another book and its free pairs lie on at least ``DAYS`` days, with
at least ``AMOUNTS`` amounts, from at least ``BOOKS`` books that write the number. The limits were fixed before they were tried on a case they were not found on; do not tune them.

A row of the number with no counterpart says nothing against a book: that is common for numbers known to be right. Nothing
here is stored, and nothing is read as proved because a model said so.

What is proved is that these payments and receipts are one transfer each, no more: the number may be a card of several
accounts, or one money is collected under. ``folds`` gives the mirror rules those pairs alone. No other payment to the number
is read, and the number is never tied to the account.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import re
from typing import NamedTuple
import unicodedata

from . import account_keys, counterparty, db, mirror_cards, mirror_doubts, mirror_pairs

# The reason of a proof, and the code of the mirror rule that rests on it.
RULE, CODE = "one_book_only", "number"
DAYS, AMOUNTS, BOOKS = 3, 3, 2
# The reason of a proof a place in the original made up for, and the reasons it may make up for: every other one stands.
STATED, FEW = "stated_link", ("few_books", "few_days", "few_amounts")
# A witness's heading speaks of an account's or a card's number, and has no word for another party, for a number that is
# no longer the account's, or for a number of another kind. What none of these words tells is not told here.
_NUMBERED = re.compile("[账帐卡折]|户号|(?i:card|account|acct|a/c)")
_FOREIGN = re.compile(
    "对方|对手|交易方|收款|付款|收方|付方|转入|转出|汇入|汇出|来源|去向|受益|担保|代办|代理|经办|委托|受托|上级|归集|母|他行|他人|第三方|关联|绑定|"
    "原|旧|前|曾|销|注销|作废|挂失|换|历史|失效|停用|停止|冻结|"
    "商户|凭证|流水|单号|订单|批次|序号|柜员|网点|机构|终端|设备|手机|电话|证件|身份|合同|协议|支票|票据|摘要|备注|说明|附言|用途|类型|种类|名称|户名|余额|"
    "(?i:other|counter|payee|payer|beneficiary|opposite|merchant|former|old|previous|voucher|serial|type|name|balance)")
_WITHIN = f"interval {int(mirror_pairs.TOLERANCE.total_seconds())} second"


class Answer(NamedTuple):
    proved: bool
    # RULE, or why nothing is proved.
    reason: str
    # ((payment, receipt), ...): the records shown to be one transfer. Empty unless proved.
    payments: tuple = ()


class Pair(NamedTuple):
    """A row that writes the number and a row that may be its other side."""
    writer: int
    other: int
    # The writing row's book, day and amount; the other row's book.
    own: str
    day: object
    amount: object
    book: str
    paying: bool
    open: bool
    free: bool


def _written(number):
    """The number as its key, or None where it identifies nobody."""
    if account_keys.unusable_identifier(number) or counterparty.is_placeholder(number) or account_keys.partial_number(number):
        return None
    key = account_keys.spelling_key(number)
    return key if key and key.isdigit() and len(key) >= account_keys.ACCOUNT_DIGITS else None


class Case:
    """One case's open numbers and the rows that may answer for them, read once."""

    def __init__(self, case_id, numbers=None, *, links=None, settled=None, apart=frozenset(), marked=frozenset()):
        """``settled``: the records already decided, in place of the stored pairs, which a rebuild is about to replace;
        ``apart``: the pairs told apart; ``marked``: records that are no transfer, or whose balances speak against theirs."""
        self.case_id, self.links = case_id, links or mirror_cards._Links(case_id)
        self.settled, self.marked = settled, marked
        # Of a stored case the user's own answers say it; a rebuild has them at hand.
        self.apart = apart if settled is not None else apart | {
            pair for pair, fact in mirror_pairs._standing(case_id)[0].items() if fact[0] == "separate"}
        self.records, self.dated = {}, set()
        self.known = self._known()
        wanted = None if numbers is None else sorted({key for key in map(_written, numbers) if key} - self.known)
        self.pairs = defaultdict(list)
        if wanted != []:
            self._read(wanted)

    def _known(self):
        """Every number the case ties to some account already: a book's own, a card or account a file or the account
        table states, and those it ties to several."""
        case_id = self.case_id
        known = set(self.links.known) | {row["number"] for row in db.q_raw("""
            select distinct self_account number from ledger_key_flows where case_id=?
            union select raw_self_account from ledger_key_flows where case_id=?
            union select unnest([own_card,own_account]) from flow_source_cards where case_id=?
            union select unnest([card,account]) from card_accounts where case_id=?
            union select card from card_account_conflicts where case_id=?
            union select card from mirror_card_aliases where case_id=?""", [case_id] * 6) if row["number"]}
        return {key for key in map(_written, known) if key}

    def _read(self, wanted):
        case_id, tied = self.case_id, self.links.pairs()
        chosen = "m.number in (select unnest(?::varchar[]))" if wanted is not None else (
            f"regexp_full_match(m.number,'[0-9]{{{account_keys.ACCOUNT_DIGITS},}}') and m.number not in (select unnest(?::varchar[]))")
        # A busy book moves one amount thousands of times, so the clocks are joined by the piece they lie in and its
        # neighbours; and of a large case only the rows of the amounts met are held.
        piece = f"cast(floor(epoch({{}})/{int(mirror_pairs.TOLERANCE.total_seconds())}) as bigint)"
        rows = db.q_raw(f"""with {mirror_cards._MOVES},
                copies as materialized (select flow_id from same_side_folds where case_id=? and flow_id<>kept_id),
                tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
                own as materialized (select distinct own from moves),
                named as materialized (select m.id,m.own,m.other named,m.paying,m.amount,m.currency,m.clock from moves m
                        where not m.inside and m.other in (select own from own)
                    union select m.id,m.own,t.account,m.paying,m.amount,m.currency,m.clock from moves m join tied t on t.card=m.number
                        where not m.inside and t.account in (select own from own)),
                writes as materialized (select m.id,m.number,m.own,m.paying,m.amount,m.currency,m.clock,{piece.format("m.clock")} piece
                    from moves m where not m.inside and {chosen} and m.own in (select named from named)),
                met as materialized (select distinct w.number,w.id writer,r.id other,w.own,r.own book,w.amount,w.currency,w.clock,w.paying,
                        r.clock other_clock
                    from (select *,unnest([-1,0,1])+{piece.format("clock")} piece from named) r join writes w on w.own=r.named
                        and w.amount=r.amount and w.currency=r.currency and w.piece=r.piece and w.paying<>r.paying and w.own<>r.own
                        and r.clock between w.clock-{_WITHIN} and w.clock+{_WITHIN}
                    where w.id not in (select flow_id from copies) and r.id not in (select flow_id from copies)),
                lone as materialized (select * from met qualify count(*) over (partition by writer)=1 and count(*) over (partition by other)=1),
                around as materialized (select m.id,m.own,m.paying,m.amount,m.currency,m.clock from moves m
                    join (select own,amount,currency from lone union select book,amount,currency from lone) e
                      on e.own=m.own and e.amount=m.amount and e.currency=m.currency
                    where not m.inside and m.id not in (select flow_id from copies)),
                -- A row that names a book of the case, by its account or by a card of it.
                says as materialized (select id,named from named where id in (select id from around)),
                near as (
                    select m.writer,m.other,s.id from lone m join around s on s.own=m.own and s.amount=m.amount and s.currency=m.currency
                        and s.paying=m.paying and s.id<>m.writer and s.clock between m.other_clock-{_WITHIN} and m.other_clock+{_WITHIN}
                    where not exists (select 1 from says x where x.id=s.id and x.named<>m.book)
                    union all
                    select m.writer,m.other,s.id from lone m join around s on s.own=m.book and s.amount=m.amount and s.currency=m.currency
                        and s.paying<>m.paying and s.id<>m.other and s.clock between m.clock-{_WITHIN} and m.clock+{_WITHIN}
                    where not exists (select 1 from says x where x.id=s.id and x.named<>m.own))
            select m.*,coalesce(k.rivals,0) rivals from met m
                left join (select writer,other,count(distinct id) rivals from near group by all) k using (writer,other)""",
                        [*mirror_cards._moves_of(case_id), case_id, [card for card, _ in tied], [account for _, account in tied],
                         wanted if wanted is not None else sorted(self.known)])
        rows = [row for row in rows if _written(row["number"]) == row["number"] and row["number"] not in self.known]
        if not rows:
            return
        ids = sorted({row[side] for row in rows for side in ("writer", "other")})
        met = self._met(ids)
        whole = mirror_cards._read_open(case_id, {row[side]: (row["number"], None, False) for row in rows for side in ("other", "writer")})
        dated, records = mirror_cards._dated(case_id, whole), {row["id"]: row for row in whole}
        self.records, self.dated = records, dated
        from . import event_resolution
        references, apart = event_resolution.declared_references(case_id, ids), mirror_cards._Names(self.links)
        # The rows that may be one transfer, whatever book: a second possible one leaves both open.
        left, right = Counter(row["writer"] for row in rows), Counter(row["other"] for row in rows)
        for row in rows:
            one, two = records.get(row["writer"]), records.get(row["other"])
            still = met.get(row["writer"], row["other"]) == row["other"] and met.get(row["other"], row["writer"]) == row["writer"]
            free = (still and not row["rivals"] and left[row["writer"]] == right[row["other"]] == 1 and one is not None and two is not None
                    and dated.isdisjoint((row["writer"], row["other"])) and self.marked.isdisjoint((row["writer"], row["other"]))
                    and not (one["event"] or two["event"]) and one["basis"] == two["basis"]
                    and mirror_pairs.posting_order(*((one, two) if row["paying"] else (two, one)), dated) != mirror_pairs.VIOLATES)
            against = frozenset((row["writer"], row["other"])) in self.apart or one is not None and two is not None and (
                mirror_pairs._numbers_contradict(references, row["writer"], row["other"])
                or apart(one["payee_name" if row["paying"] else "payer_name"], two)
                or apart(two["payer_name" if row["paying"] else "payee_name"], one))
            self.pairs[row["number"]].append((Pair(row["writer"], row["other"], row["own"], row["clock"].date(), row["amount"],
                                                   row["book"], row["paying"], still, free), against))

    def _met(self, ids):
        """{record: its counterpart, None where that is not said} of those among ``ids`` that are decided."""
        if self.settled is not None:
            return dict.fromkeys(self.settled.intersection(ids))
        met = {row["flow_id"]: row["peer_id"] for row in db.q_raw(
            "select flow_id,peer_id from mirror_pairs where case_id=? and flow_id in (select unnest(?::bigint[]))", [self.case_id, ids])}
        return met | dict.fromkeys(row["flow_id"] for row in db.q_raw(
            "select flow_id from mirror_fold_groups where case_id=? and flow_id in (select unnest(?::bigint[]))", [self.case_id, ids]))

    def answer(self, number, book, less=frozenset(), *, witness=None, found=None):
        """Whether ``number`` is proved another number of ``book`` (an account as the case's books are named), without the rows
        ``less``. ``witness``, ``found``: as ``prove`` takes them."""
        key = _written(number)
        if key is None:
            return Answer(False, "number_unusable")
        if key in self.known:
            return Answer(False, "number_known")
        if book not in self._own():
            return Answer(False, "book_unknown")
        met = self.pairs.get(key, ())
        if not any(pair.book == book for pair, _ in met):
            return Answer(False, "no_receipt")
        if any(pair.book != book and pair.open for pair, _ in met):
            return Answer(False, "another_book")
        if any(against for pair, against in met if pair.book == book and pair.open):
            return Answer(False, "contradicted")
        pairs = [pair for pair, _ in met if pair.free and less.isdisjoint((pair.writer, pair.other))]
        if not pairs:
            return Answer(False, "no_free_pair")
        for reason, value, least in (("few_books", len({pair.own for pair in pairs}), BOOKS),
                                     ("few_days", len({pair.day for pair in pairs}), DAYS),
                                     ("few_amounts", len({pair.amount for pair in pairs}), AMOUNTS)):
            if value < least:
                if witness is None:
                    return Answer(False, reason)
                if refused := _witnessed(self.case_id, key, book, witness, found):
                    return Answer(False, refused)
                proof = STATED
                break
        else:
            proof = RULE
        return Answer(True, proof, tuple(sorted((pair.writer, pair.other) if pair.paying else (pair.other, pair.writer) for pair in pairs)))

    def _own(self):
        if not hasattr(self, "_books"):
            self._books = set().union(*(self.links.books or mirror_cards._books(self.case_id)).values())
        return self._books

    def survey(self):
        """{number: {book: counts}} of every open number that some book may answer for. Counts only."""
        found = {}
        for number, met in self.pairs.items():
            books = defaultdict(list)
            for pair, _ in met:
                books[pair.book].append(pair)
            found[number] = {book: {
                "pairs": len({pair.writer for pair in pairs}), "free": sum(pair.free for pair in pairs),
                "days": len({pair.day for pair in pairs}), "amounts": len({pair.amount for pair in pairs}),
                "writing_books": len({pair.own for pair in pairs})} for book, pairs in books.items()}
        return found


def prove(case_id, number, book, *, witness=None, found=None):
    """Whether the case proves ``number`` to be another number of ``book``.

    ``witness``: (source id, member path, heading row, column) of a place in the book's original that writes the number, which
    may lift a reason of ``FEW`` and no other. ``found``: the caller's own search of the book's originals for this number, made
    under this revision, so that many places need one reading. Reads only; before anything is written, ``confirm``."""
    return Case(case_id, [number]).answer(number, book, witness=witness, found=found)


def confirm(case_id, number, book, *, witness=None):
    """``prove`` with all that the rule asks of its own pairs: the rows around them, the balances of both books and their
    serials. Inside the caller's write transaction, right before it writes; the originals are searched again. The payments
    are those that pass, and too few of them prove nothing."""
    case = Case(case_id, [number])
    answer = case.answer(number, book, witness=witness)
    if not answer.proved:
        return answer
    classes = mirror_pairs._Classes(case_id)
    case.marked = frozenset().union(*classes.reversals)
    less = {flow_id for pair in answer.payments for flow_id in pair if not case.marked.isdisjoint(pair)}
    serials = mirror_pairs._Serials(case_id, mirror_pairs._mark_reused(
        mirror_pairs._rule_candidates(case_id, classes.books), classes.reused_numbers))
    found, ends = _shown(case, {(number, book): answer.payments})
    held = mirror_cards._held(case_id)
    try:
        less |= _against(case, found, classes, serials, {**held, **ends})
    finally:
        mirror_cards._write(case_id, held)
    # The place was read a moment ago in this same transaction, and lifts the same reasons again.
    return case.answer(number, book, less, witness=witness) if less else answer


def _plain(heading):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", heading or ""))


def _witnessed(case_id, number, book, witness, found=None):
    """Why this place does not state the link, or None: the number stands there now, alone in its cell, in every row this
    book has in that table and in no other row, under a heading that speaks of an account or a card and of nobody else's;
    the import did not read the column as the other party's, nor any other column of the book that writes the number."""
    from .services.decisions import evidence_number
    if found is None:
        own = sorted({value for row in db.q_raw(
            "select distinct self_account,raw_self_account from ledger_key_flows where case_id=? and self_account=?", [case_id, book])
            for value in row.values() if value})
        found = evidence_number.search(case_id, number, own, check=lambda: None)
    places = [place for place in found.places if place.role != "outside"]
    if any(place.role == "other" for place in places):
        return "witness_other_party"
    place = next((place for place in places if (
        place.source_id, place.member_path, place.header_row, place.column) == tuple(witness)), None)
    if place is None:
        return "witness_missing" if found.complete else "witness_incomplete"
    if place.role not in ("own", "read", "unread"):
        return "witness_not_a_column"
    if not _NUMBERED.search(_plain(place.heading)) or _FOREIGN.search(_plain(place.heading)):
        return "witness_heading"
    # Another column that writes the number by itself, as somebody else's or as one of old, contradicts this one.
    if any(one.alone and _FOREIGN.search(_plain(one.heading)) for one in places):
        return "witness_contradicted"
    rows = {row["source_row"]: row["account"] for row in db.q_raw(
        """select r.source_row,f.self_account account from flow_sources s join flows f on f.case_id=s.case_id and f.id=s.flow_id
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where s.case_id=? and s.source_id=? and r.member_path=? and r.disposition<>'removed'""",
        [case_id, place.source_id, place.member_path])}
    mine = {row for row, account in rows.items() if account == book}
    if not mine or not place.alone == place.rows == len(mine) or not mine.issuperset(place.first):
        return "witness_other_rows"
    return None


def folds(case_id, links, classes, settled, apart, serials, withheld=frozenset(), written=None):
    """([(payment, receipt)] the open numbers' proofs show to be one transfer each, {(record, role): (account, basis)} of the
    ends they are read by). Every pair stands on its own receipt; what the pairs of the older rules must pass, these must too.
    ``written``: the ends the case reads already; the caller stores what is returned with them."""
    reversals, paired = classes.reversals
    case = Case(case_id, links=links, settled=frozenset(settled), apart=apart, marked=frozenset({*reversals, *paired, *withheld}))
    proved = {}
    for number, met in case.pairs.items():
        for book in {pair.book for pair, _ in met}:
            if (answer := case.answer(number, book)).proved:
                proved[number, book] = answer.payments
    if not proved:
        return [], {}
    found, ends = _shown(case, proved)
    against = _against(case, found, classes, serials, {**(written or {}), **ends})
    # What speaks against a pair takes it out of the proof as well.
    return _shown(case, {(number, book): case.answer(number, book, against).payments for number, book in proved}) if against else (found, ends)


def _against(case, found, classes, serials, ends):
    """The records of the pairs that the rows around them, a balance or a serial speaks against. The rows around are read with
    the pairs on their own relation, as those of any other pair are: ``ends``, which stay written."""
    case_id = case.case_id
    mirror_cards._write(case_id, ends)
    read = [mirror_cards._Step._read(*({**row, "cls": row["id"]} for row in pair)) for pair in found]
    against = mirror_doubts.doubted(case_id, [[pair] for pair in read], classes)
    broken = mirror_pairs._broken(case_id, read, case.dated, classes.unposted, account_claims=classes.ledger_claims[1], owed=classes.owed)
    return {row["id"] for pair, lacking in zip(read, broken) for row in pair
            if any(lacking) or pair[0]["id"] in against or serials.against(*pair, "120s") is not None}


def _shown(case, proved):
    """The pairs of ``proved`` ({(number, book): pairs of records}) and the ends they are read by, as ``folds`` returns them."""
    found, ends = [], {}
    for (number, book), payments in proved.items():
        books = len({case.records[flow_id]["self_account"] for pair in payments for flow_id in pair} - {book})
        for ids in payments:
            payment, receipt = (case.records[flow_id] for flow_id in ids)
            found.append((payment, receipt))
            writer, role = (receipt, "payer") if payment["self_account"] == book else (payment, "payee")
            other = payment if writer is receipt else receipt
            ends[writer["id"], role] = book, (
                f"{books} 本账与 {number} 的往来，同额、两分钟内一付一收且只有这一对的共 {len(payments)} 笔，"
                f"都落在账号 {other['raw_self_account']} 的账本且互写对方，这一笔读作该账号（规则）")
    return found, ends
