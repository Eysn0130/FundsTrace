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
does not know, or nobody), whatever its cell leaves open of its time. One whose writing book may hold the other half in a sum
(``mirror_sums``) is no evidence, though it stands where the others prove the number. The book is proved (``RULE``) where no
open pair stands in another book and its free pairs without such a sign lie on at least ``DAYS`` days, with at least
``AMOUNTS`` amounts, from at least ``BOOKS`` books that write the number. The limits
were fixed before they were tried on a case they were not found on; do not tune them.

A row of the number with no counterpart says nothing against a book: that is common for numbers known to be right. Nothing
here is stored but by the caller of ``folds``, and nothing is read as proved because a model said so.

What is proved is that these payments and receipts are one transfer each, no more: the number may be a card of several
accounts, or one money is collected under. No other payment to the number is read, and the number is never tied to the account.

Two books may name each other by such numbers on both rows. Where each of the two numbers is proved by other rows, whose other
side names the writing book by what the case knows, the pair is one transfer as well (``_joined``). It is evidence for nothing.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import re
from typing import NamedTuple
import unicodedata

from . import account_keys, counterparty, db, mirror_cards, mirror_doubts, mirror_pairs, mirror_sums

# The reason of a proof by payments alone, and the rule code of the pairs folded by it.
RULE, CODE = "one_book_only", "number"
DAYS, AMOUNTS, BOOKS = 3, 3, 2
# The reason of a proof a place in the original made up for, and the reasons it may make up for: every other one stands.
STATED, FEW = "stated_link", ("few_books", "few_days", "few_amounts")
# A witness's heading speaks of an account's or a card's number, and has no word for another party, for a number that is
# no longer the account's, or for a number of another kind. What none of these words tells is not told here.
_NUMBERED = re.compile("[账帐卡折]|户号|(?i:card|account|acct|a/c)")
_FOREIGN = re.compile(
    "对方|对手|交易方|收款|付款|收方|付方|转入|转出|汇入|汇出|来源|去向|受益|担保|到期|过期|收费|扣费|代扣|缴费|保证人|社保|医保|加油|会员|积分|购物|储值|校园|学生|饭卡|门禁|交通卡|公交|电话卡|手机卡|礼品|子女|配偶|亲属|家属|监护|附属|代办|代理|经办|委托|受托|上级|归集|母|他行|他人|第三方|关联|绑定|"
    "借方|贷方|联名|共管|清算|原|旧|前|曾|销|注销|作废|挂失|换|历史|失效|停用|停止|冻结|"
    "商户|凭证|流水|单号|订单|批次|序号|柜员|网点|机构|终端|设备|手机|电话|证件|身份|合同|协议|支票|票据|摘要|备注|说明|附言|用途|类型|种类|名称|户名|余额|"
    "(?i:other|counter|payee|payer|beneficiary|opposite|merchant|former|old|previous|closed|linked|sender|recipient|voucher|serial|type|name|balance)")
# A free text, which may write any number in passing.
_TEXT = re.compile("摘要|备注|说明|附言|用途|(?i:remark|memo|note)")
# The three lists by their content, for the version of the question they stand before.
WORDS = "proof-words-" + hashlib.sha256("\0".join(words.pattern for words in (_NUMBERED, _FOREIGN, _TEXT)).encode()).hexdigest()[:16]
_WITHIN = f"interval {int(mirror_pairs.TOLERANCE.total_seconds())} second"
# Where a place makes up for too few payments, no second row stands this near either.
_LONE = "interval 10 minute"


def _meets(clock, bare, other_clock, other_bare, within):
    """SQL: whether two rows may stand within ``within`` of each other, as mirror_pairs._may_meet reads their cells. Every
    bare midnight is read as a day without a time, and every whole minute as one without seconds: here that only adds rivals."""
    def reach(clock, bare, other):
        apart = f"case when {bare} and not {other} then interval {{}} hour else interval 0 hour end"
        ahead, behind = (int(value.total_seconds() // 3600) for value in (mirror_pairs._BARE_AHEAD, mirror_pairs._BARE_BEHIND))
        width = (f"case when {bare} and cast({clock} as time)=time '00:00:00' then interval 86399999999 microsecond "
                 f"when second({clock})=0 then interval 59999999 microsecond else interval 999999 microsecond end")
        return f"{clock}-{apart.format(ahead)}", f"{clock}+{width}+{apart.format(behind)}"
    (low, high), (other_low, other_high) = reach(clock, bare, other_bare), reach(other_clock, other_bare, bare)
    return f"({low}<={other_high}+{within} and {other_low}<={high}+{within})"


class Answer(NamedTuple):
    proved: bool
    # RULE, or why nothing is proved.
    reason: str
    # ((payment, receipt), ...): the records shown to be one transfer. Empty unless proved.
    payments: tuple = ()
    # ((payment, receipt), ...): every open pair of the number and the book, proved or not. Who writes the answer keeps them:
    # when one is told apart, the answer has lost its ground.
    ground: tuple = ()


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
    # Free, and no second row may stand within _LONE of it either.
    alone: bool
    # One of the rows is decided, but not with which: by count, by a model, or by an answer a later row now speaks against.
    unsaid: bool
    # Decided otherwise, and by a model alone: that clears no objection.
    by_model: bool
    # The writing book may hold the other half in a sum: no evidence of whose the number is.
    in_sum: bool = False


def _written(number):
    """The number as its key, or None where it identifies nobody."""
    if account_keys.unusable_identifier(number) or counterparty.is_placeholder(number) or account_keys.partial_number(number):
        return None
    key = account_keys.spelling_key(number)
    return key if key and key.isdigit() and len(key) >= account_keys.ACCOUNT_DIGITS else None


class Case:
    """One case's open numbers and the rows that may answer for them, read once."""

    def __init__(self, case_id, numbers=None, *, links=None, settled=None, apart=frozenset(), marked=frozenset(), classes=None):
        """``settled``: {record: its counterpart, None where that is not said} of the records already decided, in place of
        the stored pairs, which a rebuild is about to replace;
        ``apart``: the pairs told apart; ``marked``: records that are no transfer, or whose balances speak against theirs."""
        self.case_id, self.links = case_id, links or mirror_cards._Links(case_id)
        self.settled, self.marked = settled, marked
        # Of a stored case the user's own answers say it; a rebuild has them at hand.
        # What is said of one record is said of every record of the same payment.
        facts, _, decisions = mirror_pairs._standing(case_id)
        said = [] if settled is not None else [pair for pair, fact in facts.items() if fact[0] == "separate"]
        same = [pair for pair, fact in facts.items() if fact[0] == "same"]
        modelled = [pair for pair in same if decisions[facts[pair][1]]["actor"] == "model"]
        classes = classes or (mirror_pairs._Classes(case_id) if said or same else None)
        self.apart = apart | classes.expand(said) if said else apart
        # The records a model decided. A rebuild leaves out whom with (``settled``).
        self.modelled = {one for pair in modelled for flow_id in pair for one in classes.of(flow_id)}
        self.records, self.dated = {}, set()
        self.known = self._known()
        # {number known only by rows that give it an account beside it, an answered one too: these accounts}.
        self.stated = defaultdict(set)
        wanted = None if numbers is None else sorted({key for key in map(_written, numbers) if key} - self.known)
        self.pairs = defaultdict(list)
        if wanted != []:
            self._read(wanted)
            self._sums(classes)
        self.whose = self._whose([[classes.rep(one) for one in pair] for pair in same])

    def _whose(self, same):
        """{number: the books that hold the decided other side of a row writing it}. ``same``: the pairs answered to be one
        transfer; whoever gave the answer, here it only speaks against every other book."""
        if not self.pairs:
            return {}
        numbers = sorted(self.pairs)
        rows = db.q_raw(f"""select id,number from (
                select f.id,{mirror_cards._KEY.format("case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end")} number
                from ledger_key_flows f where f.case_id=?
                union select flow_id,{mirror_cards._KEY.format("coalesce(nullif(endpoint_card,''),endpoint_account)")}
                from resolved_endpoints where case_id=? and role in ('payer','payee'))
            where number in (select unnest(?::varchar[]))""", [self.case_id, self.case_id, numbers])
        # What is decided stands under the record kept of a payment, whichever of its records writes the number.
        kept = mirror_pairs.same_side_representatives(self.case_id)
        payments = {row["id"]: kept.get(row["id"], row["id"]) for row in rows}
        peers = defaultdict(set)
        for one, other in (pair for two in same for pair in (two, two[::-1])):
            peers[one].add(other)
        for one, other in self._met(sorted(set(payments.values()))).items():
            peers[one].add(other)
        of = {row["id"]: row["book"] for row in db.q_raw("""select f.id,coalesce(i.ledger,f.self_account) book from ledger_key_flows f
                left join standing_ledger_identities i on i.case_id=f.case_id and i.member=f.self_account
            where f.case_id=? and f.id in (select unnest(?::bigint[]))""",
            [self.case_id, sorted({*payments.values(), *(other for one in payments.values() for other in peers.get(one, ()) if other is not None)})])}
        whose, twins = defaultdict(set), self._twins({row["id"] for row in rows})
        for row in rows:
            payment = payments[row["id"]]
            # A book delivered under two names meets its own rows again: what stands in the payment's own book is nobody else's.
            whose[row["number"]] |= ({of[other] for other in peers.get(payment, ()) if other in of and other != payment}
                                     | set(twins.get(row["id"], {}).values()) - {of.get(payment)})
        return whose

    def _twins(self, ids):
        """{record: {the row on the other side of another book with its bank number, second and amount: that book}}, unless told
        apart. Two books hardly write that by chance, so the two are one transfer or a question, and never two others' halves."""
        found = defaultdict(dict)
        for row in db.q_raw("""with a as (select id,trim(trade_no) number,amount,self_account,self_account=payer_account paying,
                    coalesce(trade_time_utc,trade_time) clock,trade_time from ledger_key_flows
                where case_id=? and id in (select unnest(?::bigint[])) and coalesce(trim(trade_no),'')<>'')
            select a.id,b.id twin,coalesce(i.ledger,b.self_account) book,a.number trade_no,a.clock,a.trade_time from ledger_key_flows b join a
                on trim(b.trade_no)=a.number and b.amount=a.amount and coalesce(b.trade_time_utc,b.trade_time)=a.clock
                    and (b.self_account=b.payer_account)<>a.paying and b.self_account<>a.self_account
                left join standing_ledger_identities i on i.case_id=b.case_id and i.member=b.self_account
            where b.case_id=? and coalesce(b.self_account,'')<>'' and b.id not in (
                select flow_id from same_side_folds where case_id=? and flow_id<>kept_id)""",
                            [self.case_id, sorted(ids), self.case_id, self.case_id]) if ids else ():
            if mirror_pairs._plain_serial(row) is not None and frozenset((row["id"], row["twin"])) not in self.apart:
                found[row["id"]][row["twin"]] = row["book"]
        return found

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
        cards = [card for card, _ in tied], [account for _, account in tied], wanted if wanted is not None else sorted(self.known)
        base = lambda moves, books: f"""with {moves},
                copies as materialized (select flow_id from same_side_folds where case_id=? and flow_id<>kept_id),
                tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
                own as materialized ({books}),
                named as materialized (select m.id,m.own,m.other named,m.paying,m.amount,m.currency,m.clock,m.bare from moves m
                        where not m.inside and m.other in (select own from own)
                    union select m.id,m.own,t.account,m.paying,m.amount,m.currency,m.clock,m.bare from moves m join tied t on t.card=m.number
                        where not m.inside and t.account in (select own from own)),
                writes as materialized (select m.id,m.number,m.own,m.paying,m.amount,m.currency,m.clock,m.bare,{piece.format("m.clock")} piece
                    from moves m where not m.inside and {chosen}
                        and exists (select 1 from named r where r.named=m.own and r.amount=m.amount and r.currency=m.currency)),
                met as materialized (select distinct w.number,w.id writer,r.id other,w.own,r.own book,w.amount,w.currency,w.clock,w.bare,w.paying,
                        r.clock other_clock,r.bare other_bare
                    from (select *,unnest([-1,0,1])+{piece.format("clock")} piece from named) r join writes w on w.own=r.named
                        and w.amount=r.amount and w.currency=r.currency and w.piece=r.piece and w.paying<>r.paying and w.own<>r.own
                        and r.clock between w.clock-{_WITHIN} and w.clock+{_WITHIN}
                    where w.id not in (select flow_id from copies) and r.id not in (select flow_id from copies))"""
        # First the amounts met and every book; then the rows of these amounts alone, with all that stands beside them.
        amounts, own = [], []
        for row in db.q_raw(f"""{base(mirror_cards._MOVES, "select distinct own from moves")},
                -- A number some row gives an account beside it is that account's, whoever holds it.
                stated as (select distinct number,other from moves where not inside and number in (select number from met)
                    and {mirror_cards._KEY.format("other")} not in ('',number)
                    and id not in (select flow_id from mirror_card_ends where case_id=?))
            select distinct 'amount' kind,cast(amount as varchar) said,'' account from met union all select 'own',own,'' from own
                union all select 'stated',number,other from stated""", [*mirror_cards._moves_of(case_id), case_id, *cards, case_id]):
            if row["kind"] == "stated":
                self.known.add(row["said"])
                self.stated[row["said"]].add(row["account"])
            else:
                (amounts if row["kind"] == "amount" else own).append(row["said"])
        if not amounts:
            return
        rows = db.q_raw(f"""{base(mirror_cards._SOME_MOVES, "select unnest(?::varchar[]) own")},
                lone as materialized (select * from met qualify count(*) over (partition by writer)=1 and count(*) over (partition by other)=1),
                -- The books beside the two that the receiving row's number may mean as well.
                meant as materialized (select distinct m.writer,m.other,n.named own from lone m join named n on n.id=m.other
                    where n.named not in (m.own,m.book)),
                around as materialized (select m.id,m.own,m.paying,m.amount,m.currency,m.clock,m.bare from moves m
                    join (select own,amount,currency from lone union select book,amount,currency from lone
                          union select t.own,m.amount,m.currency from lone m join meant t using (writer,other)) e
                      on e.own=m.own and e.amount=m.amount and e.currency=m.currency
                    where m.id not in (select flow_id from copies)),
                -- Each with every book of the case it names, by its account or by a card of it; '' where it names none, or its own.
                says as materialized (select s.*,coalesce(n.named,'') named from around s
                    left join (select id,own,named from named where id in (select id from around)) n on n.id=s.id and n.named<>n.own),
                near as (
                    select m.writer,m.other,{_meets("s.clock", "s.bare", "m.other_clock", "m.other_bare", _WITHIN)} close
                    from (select *,unnest(['',book]) named from lone) m join says s on s.own=m.own and s.named=m.named and s.amount=m.amount
                        and s.currency=m.currency and s.paying=m.paying and s.id<>m.writer
                        and {_meets("s.clock", "s.bare", "m.other_clock", "m.other_bare", _LONE)}
                    union all
                    select m.writer,m.other,{_meets("s.clock", "s.bare", "m.clock", "m.bare", _WITHIN)}
                    from (select *,unnest(['',own]) named from lone) m join says s on s.own=m.book and s.named=m.named and s.amount=m.amount
                        and s.currency=m.currency and s.paying<>m.paying and s.id<>m.other
                        and {_meets("s.clock", "s.bare", "m.clock", "m.bare", _LONE)}
                    union all
                    -- A third book that names the writing one, and so may hold the other side as well.
                    select m.writer,m.other,{_meets("s.clock", "s.bare", "m.clock", "m.bare", _WITHIN)}
                    from lone m join named s on s.named=m.own and s.amount=m.amount and s.currency=m.currency and s.paying<>m.paying
                        and s.own<>m.own and s.own<>m.book and {_meets("s.clock", "s.bare", "m.clock", "m.bare", _LONE)}
                    where s.id not in (select flow_id from copies)
                    union all
                    -- A row of a book the other side may mean instead of the writing one.
                    select m.writer,m.other,{_meets("s.clock", "s.bare", "m.other_clock", "m.other_bare", _WITHIN)}
                    from (select l.*,t.own meant,unnest(['',l.book]) named from lone l join meant t using (writer,other)) m
                        join says s on s.own=m.meant and s.named=m.named and s.amount=m.amount and s.currency=m.currency and s.paying=m.paying
                        and {_meets("s.clock", "s.bare", "m.other_clock", "m.other_bare", _LONE)})
            select m.*,coalesce(k.close,false) rivals,k.writer is not null crowded from met m
                left join (select writer,other,bool_or(close) close from near group by all) k using (writer,other)""",
                       [*mirror_cards._moves_of(case_id, amounts), case_id, *cards[:2], own, cards[2]])
        rows = [row for row in rows if _written(row["number"]) == row["number"] and (
            row["number"] not in self.known or wanted is not None and row["number"] in self.stated)]
        if not rows:
            return
        ids = sorted({row[side] for row in rows for side in ("writer", "other")})
        met, twins = self._met(ids), self._twins(ids)
        whole = mirror_cards._read_open(case_id, {row[side]: (row["number"], None, False) for row in rows for side in ("other", "writer")})
        dated, records = mirror_cards._dated(case_id, whole), {row["id"]: row for row in whole}
        self.records, self.dated = records, dated
        from . import event_resolution
        references, apart = event_resolution.declared_references(case_id, ids), mirror_cards._Names(self.links)
        # The rows that may be one transfer, whatever book: a second possible one leaves both open.
        left, right = Counter(row["writer"] for row in rows), Counter(row["other"] for row in rows)
        for row in rows:
            one, two = records.get(row["writer"]), records.get(row["other"])
            peers = met.get(row["writer"], row["other"]), met.get(row["other"], row["writer"])
            still = peers == (row["other"], row["writer"])
            unsaid = None in peers and all(peer in (None, own) for peer, own in zip(peers, (row["other"], row["writer"])))
            by_model = not still and all(peer == own or one in self.modelled for one, peer, own in (
                (row["writer"], peers[0], row["other"]), (row["other"], peers[1], row["writer"])))
            shared = {twin for one, own in ((row["writer"], row["other"]), (row["other"], row["writer"])) for twin in twins.get(one, ()) if twin != own}
            free = (still and not shared and not row["rivals"] and left[row["writer"]] == right[row["other"]] == 1 and one is not None and two is not None
                    and dated.isdisjoint((row["writer"], row["other"])) and self.marked.isdisjoint((row["writer"], row["other"]))
                    and not (self._another(one["payee_name" if row["paying"] else "payer_name"], two)
                             or self._another(two["payer_name" if row["paying"] else "payee_name"], one))
                    and not (one["event"] or two["event"]) and one["basis"] == two["basis"]
                    and mirror_pairs.posting_order(*((one, two) if row["paying"] else (two, one)), dated) != mirror_pairs.VIOLATES)
            against = "apart" if frozenset((row["writer"], row["other"])) in self.apart else one is not None and two is not None and (
                mirror_pairs._numbers_contradict(references, row["writer"], row["other"])
                or apart(one["payee_name" if row["paying"] else "payer_name"], two)
                or apart(two["payer_name" if row["paying"] else "payee_name"], one))
            self.pairs[row["number"]].append((Pair(row["writer"], row["other"], row["own"], row["clock"].date(), row["amount"],
                                                   row["book"], row["paying"], still, free, free and not row["crowded"], unsaid, by_model), against))

    def _sums(self, classes):
        """Mark the pairs whose writing row may be a payment to a third party while its book paid the other one in a sum."""
        writers = {pair.writer: pair.book for met in self.pairs.values() for pair, _ in met if pair.free}
        if not writers:
            return
        decided = ({one for one, other in self.settled.items() if other is not None} if self.settled is not None else
                   {row["flow_id"] for row in db.q_raw("select flow_id from mirror_pairs where case_id=? and flow_id<>peer_id", [self.case_id])})
        signs = mirror_sums.signs(self.case_id, writers, classes or mirror_pairs._Classes(self.case_id), decided - writers.keys())
        for number, met in self.pairs.items():
            self.pairs[number] = [(pair._replace(in_sum=pair.writer in signs), against) for pair, against in met]

    def _somebody_else(self, number, book):
        """Whether a row of the case writes the number with the name of plainly another person than any the book has."""
        holders = mirror_cards._holders(self.links.holders(book))
        written = db.q_raw(f"""select distinct case when f.self_account=f.payer_account then f.payee_name else f.payer_name end as name
            from ledger_key_flows f where f.case_id=? and f.id not in (select flow_id from own_transfers where case_id=?)
                and {mirror_cards._KEY.format("case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end")}=?""",
                           [self.case_id, self.case_id, number])
        return bool(holders) and any(mirror_cards._strange(name, holders) or all(mirror_cards._another_person(name, one) for one in holders)
                                     for name in mirror_cards._holders({row["name"] for row in written if row["name"]}))

    def _another(self, name, row):
        """mirror_cards._Step._another: the name written for the other end is plainly another person's (张三 and 张三丰)."""
        if not mirror_cards._holders({name}):
            return False
        said = mirror_cards._holders((row["self_name"], row["payer_name" if mirror_cards._paying(row) else "payee_name"],
                                      *self.links.names[row["self_account"]]))
        book = [mirror_cards._another_person(name, one) for one in mirror_cards._holders(self.links.holders(row["self_account"]))]
        return any(mirror_cards._another_person(name, one) for one in said) or bool(book) and all(book)

    def _met(self, ids):
        """{record: its counterpart, None where that is not said} of those among ``ids`` that are decided."""
        if self.settled is not None:
            return {one: self.settled[one] for one in ids if one in self.settled}
        met = {row["flow_id"]: row["peer_id"] for row in db.q_raw(
            "select flow_id,peer_id from mirror_pairs where case_id=? and flow_id in (select unnest(?::bigint[]))", [self.case_id, ids])}
        return met | dict.fromkeys(row["flow_id"] for row in db.q_raw(
            "select flow_id from mirror_fold_groups where case_id=? and flow_id in (select unnest(?::bigint[]))", [self.case_id, ids]))

    def answer(self, number, book, less=frozenset(), *, witness=None, found=None, unasked=False):
        """Whether ``number`` is proved another number of ``book`` (an account as the case's books are named), without the rows
        ``less``. ``witness``, ``found``: as ``prove`` takes them. ``unasked``: for a fold nobody is asked about, only pairs
        count that no second row may stand within _LONE of, and another book is also heard where its pair is ``unsaid``. A
        pair the user told apart speaks against the book whatever became of its records, and so does one of which only a
        model gave a record to another."""
        def heard(pair):
            return pair.open or pair.by_model or unasked and pair.unsaid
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
        if self.whose.get(key, set()) - {book} or any(pair.book != book and heard(pair) for pair, _ in met):
            return Answer(False, "another_book")
        if any(against and heard(pair) or against == "apart" for pair, against in met if pair.book == book):
            return Answer(False, "contradicted")
        pairs = [pair for pair, _ in met if (pair.alone if unasked else pair.free) and less.isdisjoint((pair.writer, pair.other))]
        if not pairs:
            return Answer(False, "no_free_pair")
        evidence = [pair for pair in pairs if not pair.in_sum]
        for reason, value, least in (("few_books", len({pair.own for pair in evidence}), BOOKS),
                                     ("few_days", len({pair.day for pair in evidence}), DAYS),
                                     ("few_amounts", len({pair.amount for pair in evidence}), AMOUNTS)):
            if value < least:
                if witness is None:
                    return Answer(False, reason)
                if self._somebody_else(key, book):
                    return Answer(False, "witness_other_name")
                if refused := _witnessed(self.case_id, key, book, witness, found):
                    return Answer(False, refused)
                # The book's own statement gives the number as its own, so the writing row names this book: no sum hides its half.
                pairs = [pair for pair in pairs if pair.alone]
                if not pairs:
                    return Answer(False, "no_free_pair")
                proof = STATED
                break
        else:
            proof = RULE
        def ordered(pairs):
            return tuple(sorted((pair.writer, pair.other) if pair.paying else (pair.other, pair.writer) for pair in pairs))
        return Answer(True, proof, ordered(pairs), ordered(pair for pair, _ in met if pair.open))

    def backed(self):
        """{number: the books that as many pairs speak for as prove one}, whatever speaks against them: no proof of a book, but
        enough to keep a row that writes the number from being read as another's."""
        found = defaultdict(set)
        for number, met in self.pairs.items():
            for book in {pair.book for pair, _ in met}:
                pairs = [pair for pair, _ in met if pair.book == book and pair.free and not pair.in_sum]
                if (len({pair.own for pair in pairs}) >= BOOKS and len({pair.day for pair in pairs}) >= DAYS
                        and len({pair.amount for pair in pairs}) >= AMOUNTS):
                    found[number].add(book)
        return found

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
    # The originals are read once, at the first need: this is one transaction.
    read = []
    def once():
        if not read:
            read.append(_search(case_id, _written(number), book))
        return read[0]

    def asked(less=frozenset()):
        return case.answer(number, book, less, witness=witness, found=once)
    answer = asked()
    if not answer.proved:
        return answer
    classes = mirror_pairs._Classes(case_id)
    case.marked = frozenset().union(*classes.reversals)
    less = {flow_id for pair in answer.payments for flow_id in pair if not case.marked.isdisjoint(pair)}
    if less and not (answer := asked(less)).proved:
        return answer
    serials = mirror_pairs._Serials(case_id, mirror_pairs._mark_reused(
        mirror_pairs._rule_candidates(case_id, classes.books), classes.reused_numbers))
    held = mirror_cards._held(case_id)
    # An end only a model's answer gave a row explains nothing here, but for the number's own pairs (``ends``).
    sure = {end: read for end, read in held.items() if end[0] not in case.modelled}
    try:
        # Without a pair that fails, the rows around the others may read otherwise: until none fails.
        while answer.proved:
            found, ends = _shown(case, {(number, book): answer.payments})
            against = _against(case, found, classes, serials, {**sure, **ends})
            if not against:
                break
            less |= against
            answer = asked(less)
    finally:
        mirror_cards._write(case_id, held)
    return answer


def folds(case_id, links, classes, settled, apart, serials, withheld=frozenset(), written=None):
    """([(payment, receipt)] the open numbers' proofs by payments show to be one transfer each, {(record, role): (account,
    basis)} of the ends they are read by, {number: the book it is proved for}, ``Case.backed``). What the pairs of the older rules must pass,
    these must too. ``written``: the ends the case reads already; the caller stores what is returned with them. ``settled``: as ``Case`` takes it. A payment decided
    already counts for its book, and against another one, but is not returned; one a model decided comes without its
    counterpart (``mirror_pairs.rebuild``), so it does not count, and another book's receipt of it is still heard."""
    reversals, paired = classes.reversals
    case = Case(case_id, links=links, settled=settled, apart=apart, marked=frozenset({*reversals, *paired, *withheld}), classes=classes)
    written = _unmodelled(written or {}, settled, classes)
    less, asked = frozenset(), [(number, book) for number, met in case.pairs.items() for book in {pair.book for pair, _ in met}]
    while proved := {key: answer.payments for key in asked if (answer := case.answer(*key, less, unasked=True)).proved}:
        # What speaks against a pair takes it out of its proof as well; without it the rows around the others may read
        # otherwise: until none fails.
        found, ends = _shown(case, proved)
        against = _against(case, found, classes, serials, {**written, **ends})
        if not against:
            break
        less |= against
    else:
        return [], {}, {}, case.backed()
    proved = dict(proved.keys())
    joined, more = _joined(case, proved, settled.keys() | {row["id"] for pair in found for row in pair}, classes, serials, {**written, **ends})
    return found + joined, {**ends, **more}, proved, case.backed()


def _joined(case, proved, settled, classes, serials, ends):
    """([(payment, receipt)], their ends) of two books that each write a number ``proved`` ({number: book}) the other's. Each row
    is the only one the other may be: no second row of its book within _LONE names the other book, nobody, or an end that cannot
    be told, and no third book's row fits it. A row that writes another whole number, which nothing ties to the other book, is no
    second one. A number that answers for a third book here, where that book's row has no other to belong to, joins nothing."""
    if len(set(proved.values())) < 2:
        return [], {}
    case_id, tied = case.case_id, case.links.pairs()
    numbers, near = [list(proved), list(proved.values())], int(mirror_pairs.TOLERANCE.total_seconds())
    piece = f"cast(floor(epoch({{}})/{near}) as bigint)"
    told = f"""copies as materialized (select flow_id from same_side_folds where case_id=? and flow_id<>kept_id),
        proof as (select unnest(?::varchar[]) number,unnest(?::varchar[]) book),
        ours as materialized (select m.*,p.book toward from moves m join proof p using (number)
            where not m.inside and m.id not in (select flow_id from copies) and p.book<>m.own)"""
    met = db.q_raw(f"""with {mirror_cards._MOVES},{told}
        select p.id payer,r.id payee,p.own paid,r.own got,p.number to_number,r.number from_number,cast(p.amount as varchar) amount,
            p.toward=r.own to_it,r.toward=p.own from_it
        from (select *,unnest([-1,0,1])+{piece.format("clock")} piece from ours where paying) p join (select *,{piece.format("clock")} piece from ours where not paying) r
            using (piece,amount,currency)
        where p.own<>r.own and (p.toward=r.own or r.toward=p.own) and r.clock between p.clock-{_WITHIN} and p.clock+{_WITHIN}""",
                   [*mirror_cards._moves_of(case_id), case_id, *numbers])
    # Only one of two rows names the other's book: the number of the other one seems to be that book's as well.
    strays = [row for row in met if not (row["to_it"] and row["from_it"]) and settled.isdisjoint((row["payer"], row["payee"]))]
    met = [row for row in met if row["to_it"] and row["from_it"]]
    if not met:
        return [], {}
    # Every row beside a pair that may take a place in it: of its two books, or of a third one that names one of them.
    cards = [card for card, _ in tied], [account for _, account in tied]
    beside = db.q_raw(f"""with {mirror_cards._SOME_MOVES},{told},
            pairs as (select unnest(?::bigint[]) payer,unnest(?::bigint[]) payee),
            places as materialized (select p.id partner,x.* from (select payer id,payee other from pairs union select payee,payer from pairs) p join moves x on x.id=p.other),
            tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            names as materialized (select id,other book from moves where not inside union select m.id,t.account from moves m join tied t on t.card=m.number where not m.inside
                union select id,toward from ours)
        select distinct t.partner,t.id place,s.id,s.own,s.number,s.inside,abs(epoch(s.clock)-epoch(x.clock))<=60 as same_minute,
            trim(case when s.paying then f.payee_name else f.payer_name end) as name,list(distinct n.book) filter (n.book is not null) names
        from places t join moves x on x.id=t.partner join moves s on s.amount=t.amount and s.currency=t.currency and s.paying=t.paying and s.id<>t.id
                and {_meets("s.clock", "s.bare", "x.clock", "x.bare", _LONE)}
            left join names n on n.id=s.id left join flows f on f.id=s.id
        where s.id not in (select flow_id from copies) group by all""",
                      [*mirror_cards._moves_of(case_id, sorted({row["amount"] for row in met})), case_id, *numbers,
                       [row["payer"] for row in met], [row["payee"] for row in met], *cards])
    wrote = {row[side]: row[number] for row in met for side, number in (("payer", "to_number"), ("payee", "from_number"))}
    one_book = lambda number: classes.one_book.get(number, number)
    books = {row[side]: one_book(row[own]) for row in met for side, own in (("payer", "paid"), ("payee", "got"))}
    partners = defaultdict(set)
    for row in met:
        partners[row["payer"]].add(row["payee"])
        partners[row["payee"]].add(row["payer"])
    account, holders = {row[side]: row[own] for row in met for side, own in (("payer", "paid"), ("payee", "got"))}, {}

    def holds(name, partner):
        """Whether this is the name of the holder of the partner's book."""
        book = account[partner]
        if book not in holders:
            holders[book] = {mirror_cards._unmarked(one) for one in mirror_cards._holders(case.links.holders(book))}
        return bool(name) and mirror_cards._unmarked(name) in holders[book]
    # {(a row's place, its partner)} another row may take.
    taken = set()
    for row in beside:
        mine, other = books[row["place"]], books[row["partner"]]
        named, own = {one_book(name) for name in row["names"] or () if name}, one_book(row["own"])
        if own == mine:
            # A whole number that is neither the other book's nor one the case cannot place names somebody else.
            number = _written(row["number"])
            elsewhere = not row["inside"] and other not in named and number is not None and (
                bool(named & case._own()) or bool(case.links.declared.get(number)) if number in case.known else
                all(one_book(pair.book) != other for pair, _ in case.pairs.get(number, ()))) and not holds(row["name"], row["partner"])
            if not elsewhere:
                taken.add((row["place"], row["partner"]))
        elif own == other or row["id"] in settled:
            continue
        elif not named and not row["inside"] and not re.search("[0-9]", row["number"] or "") and row["same_minute"]:
            # A third book's row that names nobody, in the same minute.
            taken.add((row["place"], row["partner"]))
        elif other in named:
            taken.add((row["place"], row["partner"]))
    # Where the user told two such rows apart, one of their numbers is not what it was taken for.
    spoilt = {wrote[one] for row in met if frozenset((row["payer"], row["payee"])) in case.apart for one in (row["payer"], row["payee"])}
    if strays:
        # A row that names a book where a row writing a proved number fits it shows that number to be its own book's too, unless
        # the named book has another row for it, which writes another whole number.
        # (the row that names, the one whose number would be the first one's book's, that number).
        asked = [(row["payee"], row["payer"], row["to_number"]) if row["from_it"] else (row["payer"], row["payee"], row["from_number"]) for row in strays]
        other = {row["id"] for row in db.q_raw(f"""with {mirror_cards._SOME_MOVES}
                select distinct t.id from (select unnest(?::bigint[]) id,unnest(?::bigint[]) partner) a join moves t on t.id=a.id
                    join moves p on p.id=a.partner join moves s on s.own=p.own and s.amount=t.amount and s.currency=t.currency and s.paying<>t.paying
                        and {_meets("s.clock", "s.bare", "t.clock", "t.bare", _WITHIN)}
                where not s.inside and s.number<>p.number and regexp_full_match(s.number,'[0-9]{{{account_keys.ACCOUNT_DIGITS},}}')""",
            [*mirror_cards._moves_of(case_id, sorted({row["amount"] for row in strays})), *map(list, zip(*(one[:2] for one in asked)))])}
        spoilt |= {number for one, _, number in asked if one not in other}
    evidence = {one for number in proved for pair, _ in case.pairs.get(number, ()) for one in (pair.writer, pair.other)}
    ids = sorted(partners)
    records = {row["id"]: row for row in mirror_cards._read_open(case_id, {one: (wrote[one], None, False) for one in ids})}
    dated, twins = mirror_cards._dated(case_id, list(records.values())), case._twins(ids)
    from . import event_resolution
    references, apart, found = event_resolution.declared_references(case_id, ids), mirror_cards._Names(case.links), []
    for row in met:
        pair = row["payer"], row["payee"]
        payer, payee = map(records.get, pair)
        if (payer is None or payee is None or any(
                one in settled or one in evidence or one in dated or one in case.marked or wrote[one] in spoilt or len(partners[one]) > 1
                or twins.get(one, {}).keys() - set(pair) for one in pair)
                or pair in taken or pair[::-1] in taken
                or payer["event"] or payee["event"] or payer["basis"] != payee["basis"]
                or any(case._another(name, other) or apart(name, other) for name, other in ((payer["payee_name"], payee), (payee["payer_name"], payer)))
                or mirror_pairs._numbers_contradict(references, *pair) or mirror_pairs.posting_order(payer, payee, dated) == mirror_pairs.VIOLATES):
            continue
        found.append((payer, payee))
    more = {}
    for payer, payee in found:
        one, two = wrote[payer["id"]], wrote[payee["id"]]
        for row, role, other in ((payer, "payee", payee), (payee, "payer", payer)):
            more[row["id"], role] = account[other["id"]], (
                f"付款一行写 {one}，收款一行写 {two}，两个号码各由别的往来证明属于对方账本，同额、两分钟内一付一收且只有这一对，"
                f"这一笔读作账号 {other['raw_self_account']}（规则）")
    # What the rows around, a balance or a serial speaks against is left open; without it the others may read otherwise.
    while found and (against := _against(case, found, classes, serials, {**ends, **more})):
        found = [pair for pair in found if against.isdisjoint((pair[0]["id"], pair[1]["id"]))]
        left = {row["id"] for pair in found for row in pair}
        more = {end: read for end, read in more.items() if end[0] in left}
    return found, more


def _plain(heading):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", heading or ""))


def _search(case_id, number, book):
    """The book's originals read for the number. Numbers proved one ledger are one book, and each of its files writes its own."""
    from .services.decisions import evidence_number
    own = sorted({value for row in db.q_raw("""select distinct f.self_account,f.raw_self_account from ledger_key_flows f
            left join standing_ledger_identities i on i.case_id=f.case_id and i.member=f.self_account
            where f.case_id=? and coalesce(i.ledger,f.self_account)=?""", [case_id, book]) for value in row.values() if value})
    return evidence_number.search(case_id, number, own, check=lambda: None)


def _witnessed(case_id, number, book, witness, found=None):
    """Why this place does not state the link, or None: the number stands there now, alone in its cell, in every row the
    table has, all of them this book's and with two other ends at least, under a heading that speaks of an account or a card
    and of nobody else's; and neither a column of the book nor a payment of its own names the number as another party's."""
    ledger = """from ledger_key_flows f left join standing_ledger_identities i on i.case_id=f.case_id and i.member=f.self_account"""
    other = "case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end"
    if any(_written(row["number"]) == number for row in db.q_raw(f"""select distinct {other} number {ledger}
            where f.case_id=? and coalesce(i.ledger,f.self_account)=? and f.id not in (select flow_id from own_transfers where case_id=?)""",
            [case_id, book, case_id])):
        return "witness_other_party"
    found = _search(case_id, _written(number), book) if found is None else found() if callable(found) else found
    # What was not read may speak against it.
    if not found.complete:
        return "witness_incomplete"
    places = [place for place in found.places if place.role != "outside"]
    if any(place.role == "other" for place in places):
        return "witness_other_party"
    place = next((place for place in places if (
        place.source_id, place.member_path, place.header_row, place.column) == tuple(witness)), None)
    if place is None:
        return "witness_missing"
    from .services.decisions import evidence_number, heading_meaning
    # The import's own reading of the column comes first: one it reads as something else, or holds undecided, states nothing.
    if place.role not in evidence_number.SETTLED_OWN:
        return "witness_not_a_column"
    way = heading_meaning.route(heading_meaning.OWN_NUMBER, place.heading, settled=evidence_number.SETTLED_OWN[place.role])
    if way.step == "shut" or not _NUMBERED.search(_plain(place.heading)) or _FOREIGN.search(_plain(place.heading)):
        return "witness_heading"
    if not (way.ask or way.meaning == heading_meaning.OWN_NUMBER.yes):
        return "witness_not_asked"  # Nobody can be asked what it names.
    # Another column that writes the number as somebody else's or as one of old contradicts this one, whatever else its
    # cells hold; a free text only where the number stands by itself.
    if any(_FOREIGN.search(_plain(one.heading)) and (one.alone or _NUMBERED.search(_plain(one.heading)) or not _TEXT.search(_plain(one.heading)))
           for one in places):
        return "witness_contradicted"
    rows = db.q_raw(
        f"""select r.source_row,coalesce(i.ledger,f.self_account) account,{other} other
            from flow_sources s join ledger_key_flows f on f.case_id=s.case_id and f.id=s.flow_id
            left join standing_ledger_identities i on i.case_id=f.case_id and i.member=f.self_account
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where s.case_id=? and s.source_id=? and r.member_path=? and r.disposition<>'removed'""",
        [case_id, place.source_id, place.member_path])
    mine = {row["source_row"] for row in rows}
    if (any(row["account"] != book for row in rows) or not place.alone == place.rows == place.of == len(mine)
            or not mine.issuperset(place.first)):
        return "witness_other_rows"
    # Beside one other end alone, a number in every row may as well be that end's.
    if len({row["other"] for row in rows if counterparty.given(row["other"])}) < 2:
        return "witness_one_party"
    return None


def _unmodelled(ends, settled, classes):
    """The ends that may explain a row around a pair: none that only a model's answer gave a record, whichever print of the
    posting it is read on (``settled`` names the kept one alone)."""
    return {end: read for end, read in ends.items() if settled.get(classes.rep(end[0]), end[0]) is not None}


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
    """The pairs of ``proved`` ({(number, book): pairs of records}) not decided yet and {(record, role): (account, basis)} of the
    ends they are read by."""
    found, ends = [], {}
    for (number, book), payments in proved.items():
        books = len({case.records[flow_id]["self_account"] for pair in payments for flow_id in pair} - {book})
        for ids in payments:
            if case.settled is not None and ids[0] in case.settled:
                continue
            payment, receipt = (case.records[flow_id] for flow_id in ids)
            found.append((payment, receipt))
            writer, role = (receipt, "payer") if payment["self_account"] == book else (payment, "payee")
            other = payment if writer is receipt else receipt
            ends[writer["id"], role] = book, (
                f"{books} 本账与 {number} 的往来，同额、两分钟内一付一收且只有这一对的共 {len(payments)} 笔，"
                f"都落在账号 {other['raw_self_account']} 的账本且互写对方，这一笔读作该账号（规则）")
    return found, ends
