"""Transfers of which one row names the other's book, and that book, being whole, holds only one row they can be (``named``, v71).

B's book writes "from A, 300"; A's book paid 300 at that moment and writes nothing of the other end, or a number nothing in the
case explains. If A's book lacks no row there, A's payment to B stands in it. If one row alone can be that payment, it is that
row, whatever number it writes: a card of B's the case has not been told of. The same the other way round, where A received.

What must hold, each by the records and never by a remark:

- The row names A's book by its account, written whole, and no two books here bear that number (``_names``); or by a card that
  A's book alone prints and that nothing gives, or lists for, anybody else (``_cards``).
- A's book, which is named, follows its own balances from the record before to the one after the time in which the other half may
  stand: ``mirror_pairs.WHOLE_REACH`` on the side it can be booked on, TOLERANCE on the other (``_whole_books``). Where the
  balances agree but a row could not be entered, has no time, stands twice, or took its way from those very balances, they prove
  nothing. Nor does a statement that prints only some of the cards known to be A's (``_part``).
- Nothing shows that A's book holds several transfers in one row (``mirror_sums``): whole balances lack no money, but the true
  payment may lie in a sum, and the row that fits may have gone to a third party.
- For REACH either side no other row of A's book may be the payment (``rival``): one counts that no proof has given its own
  counterpart and that does not name another book here, whatever it writes; but not one more than BESIDE away whose number the case knows
  as somebody else's (v74). So does one near it that may hold the amount with its fee (``fee``), and one that brings the amount
  back, from A or from anyone who has no book here (``back``). Nor did what B's book paid come back to it soon after, where the one that
  names is the payer (``returned``, v74): the row that fits may be a stranger's. No other row claims it, in any book (``claim``).
- The number the row writes belongs to nobody the case knows, meets no other book (``number_proof``), and comes to one book by this rule.
- No name, reference, bank number, balance or other row speaks against the two. The name of a bank, of a payment or card service or of a
  kind of transfer (``mirror_sums.service``), where the unnamed row writes one, is nobody's and speaks against nothing (v74), unless the case knows it
  as the holder of another account; but no larger row under such a name may stand near it (``mirror_sums.beside_a_service``), joined or not:
  such a house settles in sums. Where nobody knows
  the holder of B's book, the name A's row writes for it is missing knowledge and no contradiction (v74), and it teaches nothing else. But
  it speaks against the two where the case knows it as the holder of another account or of A's own book, where other rows call that
  account otherwise, or where the rows this rule looks at call that book by two names (``_named_twice``).

What the balances cannot show: a payment and an equal sum the other way that are both missing. Such a hole is seen only through
what else speaks of it: a row of another book that names A, a list of payers and payees, the amount coming back.

It runs after every other rule, on records none decided. The end is read on that one record (``mirror_card_ends``) and derived
anew with each rebuild: a file that explains the number, or brings a second row, takes the reading back, in any order of import.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from . import account_identity, account_keys, balance_chain, counterparty, db, mirror_blank_end, mirror_cards, mirror_doubts, mirror_mutual, mirror_pairs, mirror_relations, mirror_same_number, mirror_sums, number_proof

RULE = "named"
REACH = mirror_mutual.REACH
# A row further from the payment than this is no rival where its number is known to be somebody else's.
BESIDE = timedelta(minutes=15)
# An amount booked with its fee stands this near, and is at most this much more: a hundredth and a fixed part, no more than MOST_FEE.
_FEE_REACH, _FIXED_FEE, _MOST_FEE = timedelta(days=1), 16, 200


def folds(case_id, links, classes, peers, apart, serials, withheld=frozenset(), written=None, census=None):
    """([(payment, receipt)] this rule proves one transfer each, {(record, role): (account, basis)} of the ends they are read by).
    ``peers``: {record decided: its counterpart, None where that is not said}; ``written``: the ends the case reads already, the
    caller stores what is returned with them; ``census``: a Counter that takes why each pair looked at is not folded."""
    census = Counter() if census is None else census
    cards = _cards(links)
    met = _met(case_id, links, classes, peers, cards)
    pairs = _records(case_id, links, classes, met, apart, withheld, census, cards)
    pairs = _numbers(case_id, links, classes, peers, apart, withheld, pairs, census)
    if not pairs:
        return [], {}
    # An end only a model's answer gave a row explains nothing here.
    base = number_proof._unmodelled(written or {}, peers, classes)
    excused = _possible(met)
    # Without a pair that fails, the rows around the others may read otherwise: until none fails.
    while pairs:
        ends = _ends(pairs)
        mirror_cards._write(case_id, {**ends, **base})
        kept = _standing(case_id, classes, pairs, serials, withheld, excused, census)
        if len(kept) == len(pairs):
            census["folded"] += len(kept)
            return [pair["rows"] for pair in pairs], ends
        pairs = kept
    return [], {}


def _cards(links):
    """{card: account} of the cards one book alone prints beside its account, which no other book lists or has for its own number,
    and which the account table gives to nobody else."""
    return {card: account for card, accounts in links.printed.items() if len(accounts) == 1 and card not in links.keyed
            and links.listed.get(card, set()) | links.declared.get(card, set()) <= accounts for account in accounts}


def _met(case_id, links, classes, peers, cards):
    """[{namer, silent, number, against}]: a row that names a book here by its account, or by one of ``cards``, and a row of that book, the other way
    within two minutes, that names nobody the case knows. ``against``: what else of the two books or of others may be either."""
    tied, reach = links.pairs(), f"interval {REACH.days} day"
    first, third = classes.one_book, "far in (select book from books) and r.far<>r.book"
    done = sorted(flow_id for flow_id, peer in peers.items() if peer is not None)
    near = f"cast(floor(epoch({{}})/{int(_FEE_REACH.total_seconds())}) as bigint)"
    return db.q_raw(f"""with {mirror_cards._MOVES},
            tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            head as (select unnest(?::varchar[]) number,unnest(?::varchar[]) book),
            copies as (select unnest(?::bigint[]) copy,unnest(?::bigint[]) kept),
            known as materialized (select unnest(?::varchar[]) number),
            -- Every number that may be a book's own: tied to it, or only listed there.
            whose as materialized (select distinct t.card number,coalesce(h.book,t.account) book from
                (select card,account from tied union select unnest(?::varchar[]),unnest(?::varchar[])) t left join head h on h.number=t.account),
            carded as (select unnest(?::varchar[]) card,unnest(?::varchar[]) book),
            placed as materialized (select m.id,coalesce(c.kept,m.id) posting,coalesce(h.book,m.own) book,coalesce(g.book,k.book,m.other,'') far,
                    coalesce(m.number,'') number,m.inside,m.sure,m.paying,m.amount,m.currency,m.clock
                from moves m left join copies c on c.copy=m.id left join head h on h.number=m.own left join head g on g.number=m.other
                    left join carded k on k.card=m.number and m.other not in (select own from moves)),
            books as (select distinct book from placed),
            loose as materialized (select * from placed where posting=id and not inside and sure is null and id not in (select unnest(?::bigint[]))),
            met as materialized (select n.id namer,s.id silent,s.number,n.book,s.book named,s.amount,s.currency,s.clock,s.paying
                from loose n join loose s on s.book=n.far and s.book<>n.book and s.amount=n.amount and s.currency=n.currency and s.paying<>n.paying
                    and s.clock between n.clock-{mirror_cards._AROUND} and n.clock+{mirror_cards._AROUND}
                where s.far not in (select book from books) and (not regexp_matches(s.number,'[0-9]') or regexp_full_match(s.number,'[0-9]{{{account_keys.ACCOUNT_DIGITS},}}')
                    and s.number not in (select unnest(?::varchar[])))),
            open as (select * from placed where posting not in (select unnest(?::bigint[]))),
            around as (
                select m.namer,m.silent,'rival' kind from met m join open r on r.book=m.named and r.amount=m.amount and r.currency=m.currency
                    and r.paying=m.paying and r.posting<>m.silent and r.clock between m.clock-{reach} and m.clock+{reach}
                    where not coalesce({third.replace("far", "r.far", 1)} and r.far<>m.book and not r.inside,false)
                        and not (abs(epoch(r.clock)-epoch(m.clock))>{BESIDE.total_seconds()} and not r.inside and r.far not in (select book from books)
                            and r.number in (select number from known) and (r.number,m.book) not in (select number,book from whose))
                union select m.namer,m.silent,'returned' from met m join open r on not m.paying and r.book=m.book and r.amount=m.amount and r.currency=m.currency
                    and not r.paying and r.posting<>m.namer and r.clock between m.clock-{mirror_cards._AROUND} and m.clock+interval {mirror_pairs.WHOLE_REACH.days} day
                    where not r.inside and r.far not in (select book from books)
                union select m.namer,m.silent,'back' from met m join open r on r.book=m.named and r.amount=m.amount and r.currency=m.currency
                    and r.paying<>m.paying and r.clock between m.clock-{reach} and m.clock+{reach}
                    where not r.inside and not coalesce({third.replace("far", "r.far", 1)} and r.far<>m.book,false)
                union select m.namer,m.silent,'claim' from met m join (
                        select posting,book,far,amount,currency,paying,clock from open where not inside
                        union select o.posting,o.book,coalesce(h.book,t.account),o.amount,o.currency,o.paying,o.clock from open o join tied t on t.card=o.number
                            left join head h on h.number=t.account where not o.inside) r
                    on r.far=m.named and r.book<>m.named and r.amount=m.amount and r.currency=m.currency and r.paying<>m.paying and r.posting<>m.namer
                    and r.clock between m.clock-{reach} and m.clock+{reach}
                union select m.namer,m.silent,'fee' from (select *,unnest([-1,0,1])+{near.format("clock")} piece from met) m
                    join (select *,{near.format("clock")} piece from open) r on r.book=m.named and r.piece=m.piece and r.currency=m.currency and r.paying=m.paying
                    and case when m.paying then r.amount-m.amount else m.amount-r.amount end between 0.01 and least({_MOST_FEE},m.amount/100+{_FIXED_FEE})
                    and abs(epoch(r.clock)-epoch(m.clock))<={_FEE_REACH.total_seconds()}
                    where not coalesce({third.replace("far", "r.far", 1)} and r.far<>m.book and not r.inside,false)
                -- A list of payers and payees that has no book of its own and says of this payment whose it was.
                union select m.namer,m.silent,'listed' from met m join ledger_key_flows l on l.case_id=? and l.amount=m.amount and l.currency=m.currency
                    and coalesce(l.self_account,'')='' and m.named=case when m.paying then l.payer_account else l.payee_account end
                    and coalesce(l.trade_time_utc,l.trade_time) between m.clock-{mirror_cards._AROUND} and m.clock+{mirror_cards._AROUND}
                    where coalesce(case when m.paying then l.payee_account else l.payer_account end,'') not in ('',m.number,m.book))
        select m.namer,m.silent,m.number,m.named,m.amount,m.currency,m.paying,list(distinct a.kind) filter (where a.kind is not null) against
        from met m left join around a using (namer,silent) group by all order by all""",
                    [*mirror_cards._moves_of(case_id), [card for card, _ in tied], [account for _, account in tied], list(first), list(first.values()),
                     list(classes.kept), list(classes.kept.values()), sorted(links.known), *mirror_cards._columns(links.listings()), list(cards), [first.get(book, book) for book in cards.values()],
                     sorted(peers), sorted(links.known), done, case_id])


def _possible(met):
    """The rows that name a book which holds a row of its own for each of them: whichever is whose, they do not show that the
    book lacks one. Where they outnumber its rows, none is excused."""
    asked = defaultdict(lambda: defaultdict(set))
    for one in met:
        asked[one["named"], one["amount"], one["currency"], one["paying"]][one["namer"]].add(one["silent"])
    return {namer for graph in asked.values() if len(mirror_pairs._kuhn(graph, graph)) == len(graph) for namer in graph}


def _records(case_id, links, classes, met, apart, withheld, census, cards):
    """The pairs, read whole, that nothing written on their own rows and nothing beside them speaks against."""
    pairs = []
    for one in met:
        if one["against"]:
            census[min(one["against"], key=("rival", "claim", "back", "returned", "fee", "listed").index)] += 1
        else:
            pairs.append(one)
    if not pairs:
        return []
    from . import event_resolution
    ids = {one[side] for one in pairs for side in ("namer", "silent")}
    rows, closed, left_out = mirror_blank_end._read(case_id, classes, ids)
    # A payment may be read by another of its prints than the one that met.
    rows = {row["cls"]: row for row in rows}
    every = [print_ for row in rows.values() for print_ in row["prints"]]
    dated = mirror_cards._dated(case_id, every)
    references = event_resolution.declared_references(case_id, [row["id"] for row in rows.values()])
    marked = {classes.rep(flow_id) for flow_id in {*withheld, *set().union(*classes.reversals)}}
    keyed = defaultdict(set)
    for raw, accounts in mirror_cards._books(case_id).items():
        keyed[raw] |= accounts
        if key := mirror_cards._whole(raw):
            keyed[key] |= accounts
    case, found = _Case(links, classes, mirror_cards._Names(links), keyed, left_out, cards), []
    for one in pairs:
        namer, silent = rows.get(one["namer"]), rows.get(one["silent"])
        payer, payee = (silent, namer) if one["paying"] else (namer, silent)
        both = {one["namer"], one["silent"]}
        if not (namer and silent) or not both.isdisjoint(closed | marked):
            why = "marked"
        elif (payer["basis"] != payee["basis"] or not dated.isdisjoint({row["id"] for row in (payer, payee)})
              or not mirror_pairs._may_meet(payer, payee, dated)):
            why = "clock"
        elif mirror_pairs.posting_order(payer, payee, dated) == mirror_pairs.VIOLATES:
            why = "order"
        elif frozenset((namer["id"], silent["id"])) in apart or mirror_pairs._numbers_contradict(references, namer["id"], silent["id"]):
            why = "told apart"
        elif mirror_same_number.sent_back(payer, payee, classes.owed):
            why = "sent back"
        else:
            why = case.against(namer, silent, one["number"])
        if why:
            census[why] += 1
            continue
        found.append({**one, "number": one["number"] if any(map(str.isdigit, one["number"])) else None, "dated": dated, "references": references, "card": case.card(namer),
                      "rows": tuple({**row, "cls": row["cls"]} for row in (payer, payee)), "at": 0 if one["paying"] else 1, "learned": case.learned(namer, silent),
                      "service": any(name for name in {one[silent["far"] + "_name"] for one in silent["prints"]} if counterparty.given(name, name=True) and mirror_sums.service(name))})
    return _named_twice(found, case, census)


def _named_twice(pairs, case, census):
    """The pairs less those of a book whose holder nobody knows and that two of them call by the names of two holders: one book has one
    holder, so all of them wait, whatever else holds one back later. A name in part or with marks is no second one."""
    names = defaultdict(set)
    for pair in pairs:
        names[case.book(pair["rows"][1 - pair["at"]]["self_account"])] |= pair["learned"]
    twice = {book for book, called in names.items() if any(mirror_cards._apart(one, {other}) for one in called for other in called)}
    kept = [pair for pair in pairs if not pair["learned"] or case.book(pair["rows"][1 - pair["at"]]["self_account"]) not in twice]
    if len(kept) < len(pairs):
        census["book named twice"] += len(pairs) - len(kept)
    return kept


class _Case:
    """What the case says of the names, numbers and banks two rows write of each other."""

    def __init__(self, links, classes, names, keyed, left_out, cards):
        self.links, self.classes, self.names, self.keyed, self.left_out, self.cards = links, classes, names, keyed, left_out, cards
        self.holders, self.read, self.houses = defaultdict(set), {}, None
        for account, name in links.named():
            self.holders[name].add(self.book(account))

    def _unheld(self, row, name, other):
        """Whether nobody knows the holder of the other's book, whom this row calls so."""
        return not mirror_cards._holders((other["self_name"], other[row["far"] + "_name"], *self.links.holders(other["self_account"])))

    def learned(self, namer, silent):
        """The names the unnamed row's prints give the other book's holder where nobody knows him."""
        side = silent["far"]
        return {name for name in {one[side + "_name"] for one in silent["prints"]} if counterparty.given(name, name=True) and self._unheld(silent, name, namer)}

    def _elsewhere(self, name, book):
        """Whether the case knows this name, as far as it is written, as the holder of an account of another book."""
        if name not in self.read:
            han = lambda one: set(one) if all(map(account_identity._HAN.search, one)) else None
            ours = han(name)
            # Two names in Han without one character in common are two people's: most need no closer look.
            self.read[name] = set().union(*(books for holder, books in self.holders.items() if not (ours and (theirs := han(holder)) and ours.isdisjoint(theirs))
                                            and not mirror_cards._apart(name, {holder})))
        return bool(self.read[name] - {book})

    def _houses_own(self, name, book):
        """Whether the case knows an account of the bank or service of this name, in another book: it may be the one that was paid."""
        if self.houses is None:
            self.houses = [(mirror_cards._unmarked(one), self.book(account)) for account, one in self.links.titled() if mirror_sums.service(one)]
        name = mirror_cards._unmarked(name)
        return any(held != book and (name in one or one in name) for one, held in self.houses)

    def _somebody(self, row, name, other):
        """Whether the case knows this name as the holder of another account, or its rows call the other's holder otherwise
        (``mirror_cards._Links.called``): then he is known after all, and the name must be his."""
        book = self.book(other["self_account"])
        called = self.links.called(other["self_account"], {flow_id for one in (row, other) for flow_id in self.classes.of(one["id"])})
        return (self._elsewhere(name, book)
                or bool(called) and not mirror_cards._agrees(name, called))

    def book(self, number):
        return self.classes.one_book.get(number, number)

    def card(self, row):
        """The card by which the row names a book, None where it writes its account."""
        written = mirror_cards._whole(mirror_blank_end._other(row)[1])
        return written if written in self.cards else None

    def against(self, namer, silent, number):
        """Why these two rows are not certain to be each other's, or None."""
        if not all(self._names(print_, silent) for print_ in namer["prints"]):
            return "not named by its account"
        if silent["cls"] in self.left_out and not any(map(str.isdigit, number)):
            return "blank made by the import"
        if not all(self._writes(print_, number) for print_ in silent["prints"]):
            return "prints differ"
        if self._part(silent["self_account"]):
            return "part of the cards"
        for row, other in ((namer, silent), (silent, namer)):
            side = row["far"]
            if any(mirror_blank_end._two_banks(one[side + "_bank"], two[side + "_bank"]) for one in row["prints"] for two in other["prints"]):
                return "two banks"
            for name in {one[side + "_name"] for one in row["prints"] if counterparty.given(one[side + "_name"], name=True)}:
                if self.names(name, other) or self.names.another(name, other) or not mirror_cards._holders({name}):
                    if row is not silent or not mirror_sums.service(name):
                        return "another name"
                    if self._houses_own(name, self.book(other["self_account"])):
                        return "holder of another"
                    continue
                if row is silent and self._unheld(row, name, other) and self._somebody(row, name, other):
                    return "holder of another"
        return None

    def _names(self, row, other):
        """Whether what the row writes of its other end is the other's account, borne by no second book, or a card of its own."""
        _, written, _ = mirror_blank_end._other(row)
        if not written:
            return row["cls"] != row["id"]  # A print beside the one read may leave it blank.
        if card := self.card(row):
            return self.book(self.cards[card]) == self.book(other["self_account"])
        books = self.keyed.get(mirror_cards._whole(written)) or self.keyed.get(written, set())
        return {self.book(one) for one in books} == {self.book(other["self_account"])}

    def _writes(self, row, number):
        """Whether the row writes this number of its other end, or nothing."""
        account, written, _ = mirror_blank_end._other(row)
        if not written or counterparty.is_placeholder(written):
            return not account
        return mirror_cards._whole(written) == number

    def _part(self, account):
        """Whether the statement prints some of the account's cards and the case knows of others."""
        printed = {card for card, accounts in self.links.printed.items() if account in accounts}
        return bool(printed) and any(account in accounts for card, accounts in self.links.declared.items() if card not in printed)


def _numbers(case_id, links, classes, peers, apart, withheld, pairs, census):
    """The pairs whose number may be the other book's, and whose bank number, second and amount stand on no third row."""
    if not pairs:
        return []
    marked = frozenset(set().union(*classes.reversals) | withheld)
    case = number_proof.Case(case_id, sorted({pair["number"] for pair in pairs if pair["number"]}), links=links, settled=peers,
                             apart=apart, marked=marked, classes=classes)
    book = lambda account: classes.one_book.get(account, account)
    twins = case._twins({row["id"] for pair in pairs for row in pair["rows"]})
    # Whose the number is may be told by the pair looked at itself: it speaks for its own book alone.
    whose = defaultdict(set)
    for pair in pairs:
        if pair["number"]:
            whose[pair["number"]].add(book(pair["rows"][1 - pair["at"]]["self_account"]))
    kept = []
    for pair in pairs:
        number, other = pair["number"], pair["rows"][1 - pair["at"]]["self_account"]
        ids = {row["id"] for row in pair["rows"]}
        listed = {book(one) for one in links.listed.get(number, ())}
        if any(twin not in ids for row in pair["rows"] for twin in twins.get(row["id"], ())):
            why = "bank number of a third row"
        elif number and (number in case.known or listed - {book(other)}):
            why = "number known"
        elif number and (len(whose[number]) > 1 or {book(one) for one in case.whose.get(number, ())} - {book(other)} or any(
                book(met.book) != book(other) and (met.open or met.by_model or met.unsaid) or against == "apart"
                for met, against in case.pairs.get(number, ()))):
            why = "number meets another book"
        elif number and case._somebody_else(number, other):
            why = "number of another name"
        else:
            kept.append(pair)
            continue
        census[why] += 1
    # The unnamed row's book must list its transfers one by one: else the true one may lie in a sum of it.
    decided = {one for one, other in peers.items() if other is not None}
    signs = mirror_sums.signs(case_id, {pair["silent"]: book(pair["rows"][1 - pair["at"]]["self_account"]) for pair in kept}, classes, decided,
                              mirror_sums.private_cards(links))
    summed = mirror_sums.beside_a_service(case_id, {pair["silent"] for pair in kept if pair["service"]} - signs.keys(), classes)
    signs = {**dict.fromkeys(summed, "service"), **signs}
    for pair in kept:
        if sign := signs.get(pair["silent"]):
            census[{"sum": "a sum beside it", "service": "a sum of the service"}.get(sign, "book not singly listed")] += 1
    return [pair for pair in kept if pair["silent"] not in signs]


def _standing(case_id, classes, pairs, serials, withheld, excused, census):
    """The pairs that the balances of both books and the rows around leave standing, read on their own relation."""
    read = [mirror_cards._Step._read(*pair["rows"]) for pair in pairs]
    first = lambda number: classes.one_book.get(number, number)
    joined = [tuple({**row, **{end: first(row[end]) for end in ("self_account", "payer_account", "payee_account")}} for row in pair) for pair in read]
    dated, references = pairs[0]["dated"], pairs[0]["references"]
    doubted = mirror_doubts.doubted(case_id, [[pair] for pair in joined], classes, classes.one_book)
    doubted |= mirror_pairs._reciprocal_gaps(case_id, read, references, classes)
    claims = {"account_claims": classes.ledger_claims[1], "numbers": classes.one_book}
    broken = mirror_pairs._broken(case_id, read, dated, classes.unposted, owed=classes.owed, strict=True, **claims)
    whole = _whole_books(case_id, read, [pair["at"] for pair in pairs], dated, classes, withheld, excused, claims)
    kept = []
    for pair, rows, lacking, sound in zip(pairs, read, broken, whole):
        why = ("rows around" if rows[0]["id"] in doubted else "a book lacks a row" if any(lacking) else "named book not whole" if not sound
               else "serial" if serials.against(*rows, "120s") is not None else None)
        if why:
            census[why] += 1
        else:
            kept.append(pair)
    return kept


def _whole_books(case_id, read, sides, dated, classes, withheld, excused, claims):
    """For each pair, whether the book its other row names (``sides``: 0 the payer's, 1 the payee's) is whole where the other half
    may stand (``mirror_pairs._swap_windows``). Rows whose way its own balances told prove nothing, as in ``mirror_pairs._one_whole``."""
    windows, (*index, untold, reach) = mirror_pairs._swap_windows(case_id, read, dated, claims["account_claims"], claims["numbers"])
    index = *index, untold | withheld | balance_chain.read_from_balances(case_id), reach
    asked = [windows[2 * number + side] for number, side in enumerate(sides)]
    closed = balance_chain.closed_by_time(case_id, [(row["self_account"], row["currency"], *span) for row, span in asked],
                                          index=index, wide=True, owed=classes.owed, excused=frozenset(excused))
    spans = defaultdict(list)
    for _, scope, period, _ in classes.unposted:
        spans[scope].append(period)
    return mirror_pairs._all_read(case_id, asked, closed, mirror_pairs._movement_counts(spans))


def _ends(pairs):
    """{(record, role): (account, basis)} of the ends these pairs read."""
    ends = {}
    for pair in pairs:
        silent, namer = pair["rows"][pair["at"]], pair["rows"][1 - pair["at"]]
        said = f"写的号码 {pair['number']} 本案没有别的资料说明" if pair["number"] else "没写对方账号"
        named = f"账号 {silent['raw_self_account']}"
        if pair["card"]:
            named = f"卡号 {pair['card']} "
            ends[namer["id"], "payer" if pair["at"] == 0 else "payee"] = silent["self_account"], (
                f"只有账号 {silent['raw_self_account']} 的账本印有卡号 {pair['card']}，没有资料把它写给别的账号，这一笔读作该账号（规则）")
        ends[silent["id"], "payee" if pair["at"] == 0 else "payer"] = namer["self_account"], (
            f"账号 {namer['raw_self_account']} 的账本写明这笔与{named}往来；账号 {silent['raw_self_account']} 的账本余额前后连续、没有缺行，"
            f"前后 {REACH.days} 天同额同向只有这一行可能是它；这一行{said}，这一笔读作账号 {namer['raw_self_account']}（规则）")
    return ends
