"""Transfers whose one book names the other's card where the other book is of an account (``card``, v40).

A pays B, and A's book writes B's card. The two rows then stand on two relations, and either book counts the
transfer. What ties the card to B's book is a row of that book that prints it, or the account table of the case.
Where a payment and a receipt of one amount within ``mirror_pairs.TOLERANCE`` may be each other's and nobody
else's, they are one transfer. That needs no closed balances: each row names the other book by a number the case ties
to it.

Only records no older rule folds and no user judged one are read, so no older pair is lost. The reading is of that one
record (``mirror_card_ends``, read by effective_flows): the card stays its own node, and nobody else's payment to it
is read. Two rows that may be one transfer but are not certain to be (the table gives the card to another account, the
names are two people's, another row may be either's) wait for judgment (``mirror_card_doubts``), never silently
counted twice. Both tables are derived with the mirror pairs and never packaged.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import timedelta

from . import account_identity, account_keys, counterparty, db, mirror_doubts, mirror_pairs

RULE = "card"
# Rows this near a card's row are read with it: the farthest a lone record speaks (mirror_pairs.WHOLE_REACH), and a day
# for a cell that writes no time.
_NEAR = mirror_pairs.WHOLE_REACH + timedelta(days=1)
_KEY = "regexp_replace({},'[\\s-]','','g')"


def clear(case_id):
    """Drop the case's readings: whatever a rebuild reads must not rest on the last one's."""
    db.x("delete from mirror_card_ends where case_id=?", [case_id])
    db.x("delete from mirror_card_doubts where case_id=?", [case_id])


def _whole(number):
    """A number written whole, as its spelling key, else None."""
    if account_keys.unusable_identifier(number) or counterparty.is_placeholder(number) or account_keys.partial_number(number):
        return None
    key = account_keys.spelling_key(number)
    return key if key and key.isdigit() and len(key) >= account_keys.ACCOUNT_DIGITS else None


class _Links:
    """What the case says of whose each card is."""

    def __init__(self, case_id):
        printed = db.q_raw("select distinct own_card,own_account from flow_source_cards where case_id=? and own_card<>own_account",
                           [case_id])
        stated = db.q_raw("""select distinct said->>'$.card' card,said->>'$.account' account,trim(said->>'$.name') as name
            from (select json_extract_string(f.details_json,'$.resolution_evidence')::json said from import_records f
                  join evidence_sources b on b.case_id=f.case_id and b.source_id=f.source_id and b.active
                  where f.case_id=? and f.disposition='auxiliary' and contains(f.details_json,'"resolution_evidence"'))
            where said->>'$.role'='account' and coalesce(said->>'$.account','')<>''""", [case_id])
        self.books, self.keyed, self.own = {}, {}, set()
        self.printed, self.declared = defaultdict(set), defaultdict(set)
        self.names = defaultdict(set)
        if not printed and not any(row["card"] for row in stated):
            return
        self.books = _books(case_id)
        self.own = set().union(*self.books.values())
        self.keyed = defaultdict(set)
        for raw, accounts in self.books.items():
            if key := _whole(raw):
                self.keyed[key] |= accounts
        for row in printed:
            if card := _whole(row["own_card"]):
                self.printed[card] |= self.books.get(row["own_account"], set())
        for row in stated:
            # An account with no book here keeps its number: it is a holder all the same.
            accounts = self.books.get(row["account"]) or self.keyed.get(_whole(row["account"])) or {row["account"]}
            for account in accounts if row["name"] else ():
                self.names[account].add(row["name"])
            if (card := _whole(row["card"])) and card != _whole(row["account"]):
                self.declared[card] |= accounts

    def of(self, card):
        """The accounts with a book here that may be the card's."""
        return (self.printed.get(card, set()) | self.declared.get(card, set())) & self.own

    def pairs(self):
        """[(card, account)] of every card tied to a book."""
        return sorted((card, account) for card in self.printed.keys() | self.declared.keys() for account in self.of(card))


_COLUMNS = """f.id,f.payer_account,f.payee_account,f.self_account,f.payer_name,f.payee_name,f.self_name,f.amount,f.currency,
    f.trade_time,f.trade_time_utc,f.trade_no,f.balance,f.raw_payer_account,f.raw_payee_account,f.raw_self_account"""


def _books(case_id):
    """{number as a book writes its own: the accounts of the books that write it}: two banks may give one number.
    Numbers proved one ledger are that ledger, as in effective_flows."""
    books = defaultdict(set)
    for row in db.q_raw("""select own.raw,coalesce(i.ledger,own.account) account from (
            select distinct f.raw_self_account raw,f.self_account account from ledger_key_flows f
            where f.case_id=? and coalesce(f.self_account,'')<>'') own
        left join standing_ledger_identities i on i.case_id=? and i.member=own.account""", [case_id, case_id]):
        books[row["raw"]].add(row["account"])
    return dict(books)


# Every movement of a book, with the number its other end writes: typed evidence keeps that beside the key. The accounts
# of a large case are slow to read (large reads), so a statement reads them once; and it holds no temp table, whose
# memory a transaction keeps after the drop.
_MOVES = f"""typed as (select flow_id,role,coalesce(nullif(endpoint_card,''),nullif(endpoint_account,'')) number
        from resolved_endpoints where case_id=? and role in ('payer','payee')),
    moves as materialized (select m.* exclude(role,raw) replace(coalesce(i.ledger,m.own) as own,coalesce(j.ledger,m.other) as other),
            {_KEY.format("coalesce(e.number,m.raw)")} number from (
        select f.id,f.self_account own,case when f.self_account=f.payer_account then f.payee_account else f.payer_account end other,
            f.self_account=f.payer_account paying,f.amount,f.currency,
            coalesce(f.trade_time_utc,f.trade_time) clock,
            case when f.self_account=f.payer_account then 'payee' else 'payer' end as role,
            case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end raw
        from ledger_key_flows f where f.case_id=? and f.amount>0 and f.currency in {mirror_pairs._CURRENCIES_SQL}
            and f.trade_time is not null and coalesce(f.self_account,'')<>''
            and f.self_account in (f.payer_account,f.payee_account) and f.payer_account is distinct from f.payee_account) m
        left join typed e on e.flow_id=m.id and e.role=m.role
        left join standing_ledger_identities i on i.case_id=? and i.member=m.own
        left join standing_ledger_identities j on j.case_id=? and j.member=m.other)"""


def opposed(case_id, ids):
    """The records among ``ids`` whose other end's own book may hold the same transfer: an opposite row of the amount
    in the book of the account the case reads that end as, or of any account a source ties its card to, that names this
    book back likewise. As near as such a row would wait beside it. It says only that the record is not known to stand
    alone, never that the two are one."""
    if not ids:
        return set()
    pairs = _Links(case_id).pairs()
    return {row["id"] for row in db.q_raw(f"""with {_MOVES},
            tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            named as materialized (
                select id,own,paying,amount,currency,clock,other account,interval {mirror_pairs.PENDING_DAYS.days + 1} day reach
                    from moves where coalesce(other,'')<>''
                union all select m.id,m.own,m.paying,m.amount,m.currency,m.clock,t.account,interval 1 day
                    from moves m join tied t on t.card=m.number where t.account is distinct from m.other)
        select distinct a.id from named a join named b on b.own=a.account and b.account=a.own and b.amount=a.amount
            and b.currency=a.currency and b.paying<>a.paying and a.own<>b.own
            and b.clock between a.clock-least(a.reach,b.reach) and a.clock+least(a.reach,b.reach)
        where a.id in (select unnest(?::bigint[]))""",
        [*[case_id] * 4, [card for card, _ in pairs], [account for _, account in pairs], sorted(ids)])}


def _rows(case_id, links, settled):
    """Every open row that writes a card of a book here which books the same amount the other way near it, and every
    row of either book that moves that amount near it. A move inside one account is no payment to anybody."""
    tied = links.pairs()
    if not tied:
        return []
    numbers = {row["id"]: row["number"] for row in db.q_raw(f"""with {_MOVES},
            tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            seeds as (select distinct m.own,t.account,m.amount,m.currency,m.clock from moves m
                join tied t on t.card=m.number and t.account<>m.own
                join moves o on o.own=t.account and o.amount=m.amount and o.currency=m.currency and o.paying<>m.paying
                    and o.clock between m.clock-interval 1 day and m.clock+interval 1 day
                where m.id not in (select unnest(?::bigint[])) and o.id not in (select unnest(?::bigint[]))),
            ends as (select own,amount,currency,clock from seeds union select account,amount,currency,clock from seeds)
        select distinct m.id,m.number from moves m join ends s on s.own=m.own and s.amount=m.amount and s.currency=m.currency
            and m.clock between s.clock-interval {_NEAR.days} day and s.clock+interval {_NEAR.days} day
        where not exists (select 1 from own_transfers o where o.case_id=? and o.flow_id=m.id)""",
        [*[case_id] * 4, *map(list, zip(*tied)), sorted(settled), sorted(settled), case_id])}
    if not numbers:
        return []
    from . import scoped_flows
    rows = db.q_raw(f"""select {_COLUMNS},coalesce(f.trade_time_utc,f.trade_time) clock,
            case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
            (select list(distinct c.own_card) from flow_source_cards c where c.case_id=f.case_id and c.flow_id=f.id
                and c.own_account=f.raw_self_account) own_cards,
            (select max(m.status) from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                and m.status in ('confirmed','conflict')) event
        from {scoped_flows.among(case_id, numbers)} f where f.case_id=? order by clock,f.id""", [case_id])
    return [{**row, "number": numbers[row["id"]]} for row in rows]


def _paying(row):
    return row["self_account"] == row["payer_account"]


class _Step:
    """The open rows of one case's cards, and which payment may be which receipt."""

    def __init__(self, case_id, classes, settled, apart, serials, withheld):
        self.case_id, self.classes, self.apart, self.serials = case_id, classes, apart, serials
        self.links = _Links(case_id)
        reversals, paired = classes.reversals
        self.marked = set(reversals) | set(withheld)
        rows = _rows(case_id, self.links, settled)
        self.names = defaultdict(set)
        for row in rows:
            self.names[row["self_account"]].update({row["self_name"], row["payer_name" if _paying(row) else "payee_name"]})
        # A payment judged one within a book is read once, through the record kept for it.
        self.rows = [row for row in rows if classes.rep(row["id"]) == row["id"] and row["id"] not in settled
                     and row["id"] not in paired and row["event"] != "confirmed"]
        if not self.rows:
            return
        self.dated = mirror_pairs._precision(case_id, self.rows)
        self.dated |= {row["id"] for row in self.rows if self._bare(row)}
        from . import event_resolution
        self.references = event_resolution.declared_references(case_id, [row["id"] for row in self.rows])
        for row in self.rows:
            row["cls"] = row["id"]
            row["other"] = row["payee_account" if _paying(row) else "payer_account"]
            row["card"] = _whole(row["number"])
            row["may"] = (self.links.of(row["card"]) | ({row["other"]} & self.links.own)) - {row["self_account"]}
            row["nobody"] = not row["may"] and row["card"] is None
            # Written by a card, though the case may read it as the account already.
            row["by_card"] = row["card"] is not None and bool(self.links.of(row["card"])) and row["other"] not in self.links.keyed.get(row["card"], ())
        self.extents = mirror_doubts._extents(case_id, {account for row in self.rows for account in
                                                        self.links.declared.get(row["card"], ())})
        self.edges = list(self._edges())

    def _bare(self, row):
        """A midnight written by a row whose fellow stands on another relation, where _precision does not look."""
        stamp = row["trade_time"]
        if row["trade_time_utc"] is not None or stamp.hour or stamp.minute or stamp.second or stamp.microsecond:
            return False
        kind, _ = mirror_pairs.time_precision.of(stamp, self._midnights.get(row["id"]) or {})
        return kind in {"date", "date_or_midnight"}

    @property
    def _midnights(self):
        if not hasattr(self, "_evidence"):
            self._evidence = mirror_pairs.time_precision.evidence(self.case_id, {
                row["id"] for row in self.rows if row["trade_time"].time() == mirror_pairs.time.min})
        return self._evidence

    def _edges(self):
        """(payment, receipt, kind) of every two rows near each other that may be one transfer. "card": each names the
        other's book, one of them by a card. "plain": both by the account. "weak": one writes a number nobody
        explains. "blank": one writes none; such a row only competes."""
        books = defaultdict(lambda: ([], []))
        for row in self.rows:
            books[row["self_account"], row["amount"], row["currency"]][0 if _paying(row) else 1].append(row)
        seen = set()
        for row in self.rows:
            for account in row["may"]:
                others = books.get((account, row["amount"], row["currency"]), ((), ()))[1 if _paying(row) else 0]
                low = bisect_left(others, mirror_pairs._clamped(row["clock"], -_NEAR), key=lambda item: item["clock"])
                high = bisect_right(others, mirror_pairs._clamped(row["clock"], _NEAR), key=lambda item: item["clock"])
                for other in others[low:high]:
                    payer, payee = (row, other) if _paying(row) else (other, row)
                    if (payer["id"], payee["id"]) in seen:
                        continue
                    plain = row["other"] == account and not row["by_card"]
                    if row["self_account"] in other["may"]:
                        kind = "plain" if plain and other["other"] == row["self_account"] and not other["by_card"] else "card"
                    elif other["nobody"]:
                        kind = "blank"
                    elif not other["may"] and not self._strangers(other, row):
                        kind = "blank" if plain else "weak"
                    else:
                        continue
                    seen.add((payer["id"], payee["id"]))
                    yield payer, payee, kind

    def _strangers(self, row, other):
        """Whether the name the row gives its other end is certainly not one the other's book bears."""
        stated = row["payee_name" if _paying(row) else "payer_name"]
        return bool(stated) and account_identity.strangers(
            {stated}, {name for name in self.names[other["self_account"]] | self.links.names[other["self_account"]] if name})

    def _tied(self, row, other):
        """How sure it is that the row names the other's book: None where something speaks against it, True where
        nothing else is possible, False where the card has another holder whose book the case lacks at that time."""
        account = other["self_account"]
        if self._strangers(row, other):
            return None
        if row["other"] == account:
            return True
        stated = self.links.declared.get(row["card"], set())
        shown = {card for card in map(_whole, other["own_cards"] or ()) if card and card != _whole(other["raw_self_account"])}
        if stated and account not in stated or row["other"] in self.links.own or shown and row["card"] not in shown:
            return None
        if shown:
            return True
        return all(holder in self.extents and self.extents[holder][0] <= row["clock"] <= self.extents[holder][1]
                   for holder in stated - {account, row["self_account"]})

    def _stands(self, payer, payee):
        ids = payer["id"], payee["id"]
        tied = self._tied(payer, payee), self._tied(payee, payer)
        return (None not in tied and any(tied) and payer["basis"] == payee["basis"] and self.dated.isdisjoint(ids)
                and self.marked.isdisjoint(ids) and not (payer["event"] or payee["event"])
                and mirror_pairs.posting_order(payer, payee, self.dated) != mirror_pairs.VIOLATES
                and not mirror_pairs._numbers_contradict(self.references, *ids)
                and self.serials.against(*self._read(payer, payee), "120s") is None)

    @staticmethod
    def _read(payer, payee):
        """The two rows on the relation they are read on."""
        ends = {"payer_account": payer["self_account"], "payee_account": payee["self_account"]}
        return {**payer, **ends}, {**payee, **ends}

    def pairs(self):
        """([(payment, receipt)] that are one transfer, [(payment, receipt)] that wait)."""
        close = [edge for edge in self.edges if mirror_pairs._may_meet(*edge[:2], self.dated)]
        degree, near = defaultdict(int), defaultdict(list)
        for payer, payee, kind in close:
            if frozenset((payer["id"], payee["id"])) not in self.apart:
                degree[payer["id"]] += 1
                degree[payee["id"]] += 1
        for payer, payee, kind in self.edges:
            if kind != "blank":
                near[payer["id"]].append(payee)
                near[payee["id"]].append(payer)
        found = [(payer, payee) for payer, payee, kind in close
                 if kind == "card" and degree[payer["id"]] == degree[payee["id"]] == 1
                 and frozenset((payer["id"], payee["id"])) not in self.apart and self._stands(payer, payee)]
        found = self._less_lone(found, near)
        # The rows around are read with the pairs on their own relation, as those of any other pair are.
        _write(self.case_id, self._ends(found))
        read = [self._read(*pair) for pair in found]
        against = mirror_doubts.doubted(self.case_id, read, self.classes)
        broken = mirror_pairs._broken(self.case_id, read, self.dated, self.classes.unposted,
                                      account_claims=self.classes.ledger_claims[1])
        # Where the case reads both cards as the accounts already, the older rules met the pair and let it wait: it
        # stands here only where neither book is known to lack a row.
        against |= {payer["id"] for (payer, payee), lacking in zip(found, broken) if (any if (
            payer["other"], payee["other"]) == (payee["self_account"], payer["self_account"]) else all)(lacking)}
        found = self._less_lone([pair for pair in found if pair[0]["id"] not in against], near)
        taken = {row["id"] for pair in found for row in pair}
        return found, [(payer, payee) for payer, payee, kind in close
                       if kind in ("card", "weak") and taken.isdisjoint((payer["id"], payee["id"]))]

    def _less_lone(self, found, near):
        """The pairs no lone row beside them could belong to (mirror_pairs._lone_nearby); one let go leaves two."""
        while True:
            taken = {row["id"] for pair in found for row in pair}
            kept = []
            for payer, payee in found:
                lone = [row for row in (*near[payer["id"]], *near[payee["id"]]) if row["id"] not in taken]
                if not (any(row["basis"] != payer["basis"] or mirror_pairs._within(row, other, self.dated, mirror_pairs.LONE_REACH)
                            for row in lone for other in (payer, payee)) or mirror_pairs._swaps(payer, payee, lone, self.dated)):
                    kept.append((payer, payee))
            if len(kept) == len(found):
                return found
            found = kept

    def _ends(self, found):
        """{(record, role): (account, basis)} of the ends these pairs read by a card."""
        ends = {}
        for payer, payee in found:
            for row, other in ((payer, payee), (payee, payer)):
                if row["other"] == other["self_account"]:
                    continue
                account = other["raw_self_account"]
                shown = row["card"] in map(_whole, other["own_cards"] or ())
                ends[row["id"], "payee" if _paying(row) else "payer"] = other["self_account"], (
                    f"对方账本这一行写明账号 {account}、卡号 {row['number']}" if shown else
                    f"{'账户资料表' if row['card'] in self.links.declared else '对方账本'}写明卡号 {row['number']} 属于账号 {account}"
                ) + "，两本账同额、两分钟内一付一收且只有这一对，这一笔读作该账号（规则）"
        return ends


def _write(case_id, ends):
    db.x("delete from mirror_card_ends where case_id=?", [case_id])
    if ends:
        keys = sorted(ends)
        db.x("""insert into mirror_card_ends(case_id,flow_id,role,account,basis)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::varchar[])""",
             [case_id, *map(list, zip(*keys)), [ends[key][0] for key in keys], [ends[key][1] for key in keys]])


def _held(case_id):
    return {(row["flow_id"], row["role"]): (row["account"], row["basis"]) for row in db.q_raw(
        "select flow_id,role,account,basis from mirror_card_ends where case_id=?", [case_id])}


def folds(case_id, classes, settled, apart, serials, withheld=frozenset()):
    """([(payer row, payee row)] this rule proves one transfer, whether any two wait); stores what it read.

    ``settled``: the records a user or an older rule decided; ``apart``: the pairs told apart; ``withheld``: records
    whose balances already speak against their pair."""
    answered = _held(case_id)
    step = _Step(case_id, classes, settled, apart, serials, withheld)
    if not step.rows:
        return [], False
    found, waiting = step.pairs()
    _write(case_id, {**step._ends(found), **answered})
    partners = defaultdict(list)
    for payer, payee in waiting:
        partners[payer["id"]].append(payee)
        partners[payee["id"]].append(payer)
    doubts = {}
    for payer, payee in waiting:
        alone = len(partners[payer["id"]]) == len(partners[payee["id"]]) == 1
        for row, other in ((payer, payee), (payee, payer)):
            if row["other"] != other["self_account"]:
                # A card read as another book's account keeps its place among that book's rows.
                doubts[row["id"], other["id"]] = other["self_account"], alone and row["other"] not in step.links.own
    if doubts:
        keys = sorted(doubts)
        db.x("""insert into mirror_card_doubts(case_id,flow_id,peer_id,account,alone)
                select ?,unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::boolean[])""",
             [case_id, *map(list, zip(*keys)), [doubts[key][0] for key in keys], [doubts[key][1] for key in keys]])
    return [step._read(*pair) for pair in found], bool(doubts)


def answer(case_id, same):
    """Read the cards of the pairs the user judged one (``same``: (payer, payee) record pairs) as the other's account:
    a card the case ties to that account, on that record alone."""
    if not same:
        return
    links = _Links(case_id)
    if not links.pairs():
        return
    from . import scoped_flows
    ids = sorted({flow_id for pair in same for flow_id in pair})
    rows = {row["id"]: row for row in db.q_raw(f"""select f.id,f.payer_account,f.payee_account,f.self_account,f.raw_self_account,
            coalesce(nullif(e.endpoint_card,''),nullif(e.endpoint_account,''),
                case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end) number
        from {scoped_flows.among(case_id, ids)} f left join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id
          and e.role=case when f.self_account=f.payer_account then 'payee' else 'payer' end where f.case_id=?""", [case_id])}
    ends = {}
    for payer_id, payee_id in same:
        payer, payee = rows.get(payer_id), rows.get(payee_id)
        if not payer or not payee or payer["self_account"] == payee["self_account"]:
            continue
        for row, other, role in ((payer, payee, "payee"), (payee, payer, "payer")):
            if row[role + "_account"] != other["self_account"] and other["self_account"] in links.of(_whole(row["number"])):
                ends[row["id"], role] = other["self_account"], (
                    f"按用户认定同一笔，{row['number']} 认定为账号 {other['raw_self_account']}（认定）")
    _write(case_id, ends)
