"""Transfers whose one book names the other's card where the other book is of an account (``card``, v50).

A pays B, and A's book writes B's card. The two rows then stand on two relations, and either book counts the
transfer. What ties the card to B's book is a row of that book that prints it, or the account table of the case.
Where a payment and a receipt of one amount within ``mirror_pairs.TOLERANCE`` may be each other's and nobody
else's, they are one transfer. That needs no closed balances: each row names the other book by a number the case ties
to it.

Only records no older rule folds and no user judged one are read, so no older pair is lost. The reading is of that one
record (``mirror_card_ends``, read by effective_flows): the card stays its own node, and nobody else's payment to it
is read. Two rows that may be one transfer but are not certain to be (the table gives the card to another account, the
names are two people's, another row may be either's) wait for judgment (``mirror_card_doubts``), never silently
counted twice. So do two rows of which one names a number, a card's or an account's, nothing in the case explains and the other
names the first one's book (``_unknown``): only the user can say whose that number is, but where the payments of several books
and days leave one book alone (``number_proof``). Both tables are derived with the mirror pairs and never packaged.
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import timedelta
from itertools import product

from . import account_identity, account_keys, balance_chain, counterparty, db, evidence_resolution, mirror_doubts, mirror_pairs, mirror_relations
from .lazy_value import lazy_value

RULE = "card"
# Rows this near a card's row are read with it: the farthest a lone record speaks (mirror_pairs.WHOLE_REACH), and a day
# for a cell that writes no time.
_NEAR = mirror_pairs.WHOLE_REACH + timedelta(days=1)
_DAY = timedelta(days=1)
_AROUND = f"interval {int(mirror_pairs.TOLERANCE.total_seconds()) + 60} second"
_KEY = "regexp_replace({},'[\\s-]','','g')"


def clear(case_id):
    """Drop the case's readings: whatever a rebuild reads must not rest on the last one's."""
    db.x("delete from mirror_card_ends where case_id=?", [case_id])
    db.x("delete from mirror_card_doubts where case_id=?", [case_id])
    db.x("delete from mirror_chances where case_id=?", [case_id])


def _whole(number):
    """A number written whole, as its spelling key, else None."""
    if account_keys.unusable_identifier(number) or counterparty.is_placeholder(number) or account_keys.partial_number(number):
        return None
    key = account_keys.spelling_key(number)
    return key if key and key.isdigit() and len(key) >= account_keys.ACCOUNT_DIGITS else None


def listed_cards(case_id, *, unnamed=False, celled=True):
    """[(account, card)]: the card a row lists beside its own account under a heading that does not say whose card it is
    (卡号, 查询卡号, identity_complement B1), where a record names that card as an end. It folds nothing and names nobody: it is
    only reason to ask. ``unnamed``: also those no record names yet, after the others. ``celled``: also those the identity
    cells say, not only those a package brought without its cells."""
    listed = ("""(select account_value account,card_value raw from import_identity_cells where case_id=? and side='self'
            and coalesce(account_value,'')<>'' and coalesce(card_value,'')<>'' and account_value<>card_value
            and source_id in (select distinct source_id from flow_sources where case_id=?)
        union all """ if celled else "(") + "select account,card raw from restored_own_cards where case_id=?)"
    scope = [case_id] * (3 if celled else 1)
    if not db.q_raw(f"select 1 from {listed} limit 1", scope):
        return []
    key = evidence_resolution.sql_key
    rows = db.q_raw(f"""with listed as (select account,raw,{key("raw")} card from (select distinct account,raw from {listed})),
            named as (select distinct {key("number")} card from (
                select distinct unnest([payer_account,payee_account]) number from flows where case_id=?))
        select account,raw,card in (select card from named) named from listed
        where regexp_full_match(card,'[0-9]{{8,30}}') {"" if unnamed else "and card in (select card from named)"}""", [*scope, case_id])
    found = {(row["account"], card): not row["named"] for row in rows if (card := _whole(row["raw"])) and card != row["account"]}
    return sorted(found, key=lambda pair: (found[pair], pair))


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
        self.case_id, self._held, self._called = case_id, None, None
        self.books, self.keyed, self.own = {}, {}, set()
        self.printed, self.declared = defaultdict(set), defaultdict(set)
        self.names = defaultdict(set)
        listed = listed_cards(case_id)
        self.listed = defaultdict(set)
        # Every number something here says whose it is, with a book here or without: a card of an account, an account of
        # the account table. A card listed as its own account is not among them: that does not say whose it is.
        self.known = {key for key in map(_whole, [row["own_card"] for row in printed]
                                         + [row["card"] for row in stated if _whole(row["card"]) != _whole(row["account"])]
                                         + [row["account"] for row in stated if account_keys.identifier_shape(row["account"]) != "card"]) if key}
        if not printed and not stated and not listed:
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

        for account, card in listed:
            self.listed[card] |= self.books.get(account, set()) - self.of(card)

    def of(self, card):
        """The accounts with a book here that may be the card's."""
        return (self.printed.get(card, set()) | self.declared.get(card, set())) & self.own

    def named(self):
        """[(account, name)] of the holder of every book, as ``holders`` gives them."""
        self.holders("")
        return sorted((account, name.strip()) for account in {*self.names, *self._held} for name in _holders(self.names[account] | self._held[account]))

    def holders(self, account):
        """The names the case gives the holder of an account's book: the account table's, and what the rows of the whole
        book write as their own."""
        if self._held is None:
            self._held, books = defaultdict(set), self.books or _books(self.case_id)
            for row in db.q_raw("""select distinct self_account,trim(self_name) as name from flows
                    where case_id=? and coalesce(self_account,'')<>'' and trim(coalesce(self_name,''))<>''""", [self.case_id]):
                for one in books.get(row["self_account"], ()):
                    self._held[one].add(row["name"])
        return self.names[account] | self._held[account]

    def called(self, account, but):
        """The names the rest of the case gives the holder of a book that names none itself (``holders``): what any row, but for the
        records ``but``, writes beside a number of that book or a card it alone prints, and whom the account table gives such a card to."""
        if self._called is None:
            self._called, numbers = defaultdict(lambda: defaultdict(set)), {}
            self.holders("")
            books = self.books or _books(self.case_id)
            alone = lambda accounts: len(accounts) == 1 and not _holders(self.names[next(iter(accounts))] | self._held[next(iter(accounts))])
            for number, accounts in [*books.items(), *((one, {one}) for held in books.values() for one in held), *self.printed.items()]:
                if alone(accounts) and (key := re.sub(r"[\s-]", "", number)):
                    numbers.setdefault(key, set()).update(accounts)
            for card, accounts in self.printed.items():
                for one in self.declared.get(card, ()) if alone(accounts) else ():
                    for name in self.names[one]:
                        self._called[next(iter(accounts))][name].add(None)
            asked = sorted((number, *accounts) for number, accounts in numbers.items() if len(accounts) == 1)
            written = " union all ".join(f"""select f.id,f.self_account,trim(f.{side}_name) as name,
                    unnest([f.{side}_account,f.raw_{side}_account,e.endpoint_card,e.endpoint_account]) number from ledger_key_flows f
                    left join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='{side}'
                    where f.case_id=? and trim(coalesce(f.{side}_name,''))<>''""" for side in ("payer", "payee"))
            for row in db.q_raw(f"""with asked as (select unnest(?::varchar[]) number,unnest(?::varchar[]) book), written as ({written})
                    select a.book,w.name,list(distinct w.id) ids from written w join asked a on a.number={_KEY.format("w.number")}
                    left join standing_ledger_identities i on i.case_id=? and i.member=w.self_account
                    where coalesce(i.ledger,w.self_account,'')<>a.book group by a.book,w.name""",
                                [*_columns(asked), self.case_id, self.case_id, self.case_id]) if asked else ():
                self._called[row["book"]][row["name"]].update(row["ids"])
        return _holders({name for name, ids in self._called[account].items() if ids - set(but)}) if account in self._called else set()

    def listings(self):
        """[(card, account)] of every card a book only lists (``listed``)."""
        return sorted((card, account) for card, accounts in self.listed.items() for account in accounts)

    def pairs(self):
        """[(card, account)] of every card tied to a book."""
        return sorted((card, account) for card in self.printed.keys() | self.declared.keys() for account in self.of(card))


# Two rows of a card that three or more accounts bear stand at most so far apart, and none of its books holds another row of the
# amount so near them, unless the two stand in one second (_Step._one_second).
_BESIDE, _ALONE = timedelta(seconds=60), timedelta(minutes=10)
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
        from resolved_endpoints where case_id=? and role in ('payer','payee') and coalesce(nullif(endpoint_card,''),endpoint_account,'')<>''),
    left_out as (select unnest(?::bigint[]) flow_id,unnest(?::varchar[]) number,unnest(?::boolean[]) sure),
    moves as materialized (select m.* exclude(role,raw) replace(coalesce(i.ledger,m.own) as own,coalesce(j.ledger,m.other) as other),
            {_KEY.format("coalesce(e.number,nullif(m.raw,''),l.number)")} number,
            l.sure,coalesce(x.own,false) and coalesce(not list_contains(?::varchar[],{_KEY.format("l.number")}),true) inside from (
        select f.id,f.self_account own,case when f.self_account=f.payer_account then f.payee_account else f.payer_account end other,
            f.self_account=f.payer_account paying,f.amount,f.currency,
            coalesce(f.trade_time_utc,f.trade_time) clock,f.trade_time_utc is null bare,
            case when f.self_account=f.payer_account then 'payee' else 'payer' end as role,
            case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end raw
        from ledger_key_flows f where f.case_id=? and f.amount>0 and f.currency in {mirror_pairs._CURRENCIES_SQL}
            and f.trade_time is not null and coalesce(f.self_account,'')<>''
            and f.self_account in (f.payer_account,f.payee_account) and f.payer_account is distinct from f.payee_account) m
        left join typed e on e.flow_id=m.id and e.role=m.role
        left join left_out l on l.flow_id=m.id
        left join own_transfers x on x.case_id=? and x.flow_id=m.id
        left join standing_ledger_identities i on i.case_id=? and i.member=m.own
        left join standing_ledger_identities j on j.case_id=? and j.member=m.other)"""

def _moves_of(case_id, amounts=None):
    """The parameters of _MOVES, or with ``amounts`` (as SQL writes them) those of _SOME_MOVES."""
    chosen = [] if amounts is None else [amounts]
    own = _own_numbers(case_id)
    return [case_id, *own, _shared_cards(case_id) if own[0] else [], case_id, *chosen, case_id, case_id, case_id]


def _shared_cards(case_id):
    """The cards that the books of two accounts or more print beside their own account. A row that names such a card as its
    other end may mean the other account, whoever the holder is: it is not read as a move inside its own."""
    account = _KEY.format("coalesce(i.ledger,c.own_account)")
    found = db.q_raw(f"""select c.own_card from flow_source_cards c
        left join standing_ledger_identities i on i.case_id=? and i.member=c.own_account
        where c.case_id=? and c.own_card<>c.own_account group by c.own_card having min({account})<>max({account})""", [case_id, case_id])
    return sorted({card for row in found if (card := _whole(row["own_card"]))})


# _MOVES of some amounts only: a large case is held once to find them, and then no more.
_SOME_MOVES = _MOVES.replace("f.amount>0", "f.amount>0 and cast(f.amount as varchar) in (select unnest(?::varchar[]))")


def _own_numbers(case_id):
    """(records, numbers, whether the number is read or taken to be the card), side by side: what each record writes as
    its other end where that is its own number or card, which an import leaves out (own_transfers). The card may be
    another account's too. The cells say it; a file of an earlier case package and a bank table read by its own rules have none, and there
    the record's own evidence does, or the row its posting kept, whose other end is that cell as written. A table
    that keeps none says only that the number is the row's own: the card printed beside it may be meant."""
    cell = "coalesce(" + ",".join(f"case when {counterparty.sql_given('c.' + name)} then c.{name} end"
                                  for name in ("card_value", "account_value", "joined_value")) + ")"
    # A large case joins in the order written and holds the right side: the few records stand there, whatever is read of
    # the others streams past (import_records.details_json is a few KB a row).
    wanted = """w as materialized (select o.flow_id,o.direction,s.source_id,s.source_row from flow_sources s
        join (select flow_id,direction from own_transfers where case_id=? and direction<>'unknown') o on o.flow_id=s.flow_id where s.case_id=?)"""
    found = {row["flow_id"]: (row["number"], True) for row in db.q_raw(f"""with {wanted}
        select w.flow_id,min({cell}) number from import_identity_cells c join w on w.source_id=c.source_id and w.source_row=c.record_no
        where c.case_id=? and c.side='counter' group by w.flow_id having count(distinct {cell})=1""", [case_id] * 3)}
    side = "case w.direction when 'out' then 'payee' else 'payer' end"
    far = f"json_extract_string(r.details_json,'$.resolution_evidence')::json->('$.endpoints.' || {side})"
    kept = "json_extract_string(r.details_json,'$.source_ledger_evidence')::json"
    bare = db.q_raw(f"""with {wanted}, celled as materialized (
            select distinct c.source_id,c.record_no from import_identity_cells c join w on w.source_id=c.source_id and w.source_row=c.record_no
            where c.case_id=?
        ), bare as materialized (
            select w.* from w left join celled c on c.source_id=w.source_id and c.record_no=w.source_row where c.source_id is null
        ), said as (
            select w.flow_id,coalesce(nullif({far}->>'$.card',''),nullif({far}->>'$.account',''),
                case when {kept}->>'$.direction'=w.direction then nullif({kept}->>('$.row.' || {side} || '_account'),'') end) said
            from import_records r join bare w on w.source_id=r.source_id and w.source_row=r.record_no where r.case_id=?
        ), printed as (
            select p.flow_id,p.own_card from flow_source_cards p where p.case_id=? and p.flow_id in (select flow_id from bare)
        ) select s.flow_id,list(distinct s.said) said,list(distinct p.own_card) cards from said s left join printed p on p.flow_id=s.flow_id
          group by s.flow_id""", [case_id] * 5)
    for row in bare:
        said, cards = ({one for one in row[name] or () if one} for name in ("said", "cards"))
        if len(said or cards) == 1:
            # A file imported again beside its restored print has the cells: they say it, not what the print lacks them for.
            found.setdefault(row["flow_id"], (next(iter(said or cards)), bool(said)))
    ids = sorted(found)
    return ids, [found[one][0] for one in ids], [found[one][1] for one in ids]


# A row that names a number nothing here explains (``known``: the cards something does) as its other end, and an opposite row
# of the amount within two minutes and their written minute whose book names that row's book, by its account or by a card
# of it (``tied``). Either may be the payment. An account has several numbers, and the cell does not say which it writes:
# any number written whole is asked about, a card's or not (_whole).
def _naming(rows, book, silent="false", nameless="nameless"):
    return f"""select case when p.paying then p.id else r.id end payer,case when p.paying then r.id else p.id end payee,
                p.number,p.paying payer_names,p.own own,r.own peer,p.amount,p.currency,r.clock,{silent} silent from {rows} r join {nameless} p
            on {book} and r.amount=p.amount and r.currency=p.currency and r.paying<>p.paying and r.own<>p.own
            and (p.free or (p.number,r.own) in (select (card,account) from listed))
            and r.clock between p.clock-{_AROUND} and p.clock+{_AROUND}"""


# Three joins, each on the book: one that takes any name of it compares every row of an amount. The last is of rows that name
# nobody at all, in a book that lists the very card. A number that something here explains otherwise (not ``free``) is still
# asked about against the book that lists it: the two say different things of it.
_UNKNOWN = f"""listed as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            nameless as materialized (select * from (select id,own,paying,amount,currency,clock,number,
                    id in (select unnest(?::bigint[])) or {_KEY.format("other")}=number and number not in (select unnest(?::varchar[]))
                        and other not in (select distinct own from moves) as free
                from moves where regexp_full_match(number,'[0-9]{{{account_keys.ACCOUNT_DIGITS},}}') and (not inside or number not in (select card from listed)))
                where free or number in (select card from listed)),
            bearing as (select card,account from tied union select card,account from listed),
            mute as (select id,own,paying,amount,currency,clock from moves where not regexp_matches(coalesce(number,''),'[0-9]')
                and coalesce(other,'') not in (select distinct own from moves)),
            unknown as ({_naming("moves", "r.other=p.own")}
                union {_naming("(select m.*,t.account from moves m join bearing t on t.card=m.number)", "r.account=p.own")}
                union {_naming("mute", "r.own=p.holder", "true", "(select n.*,l.account holder from nameless n join listed l on l.card=n.number)")})"""


def _released(case_id, links, apart):
    """{record: the rows it was told apart from} of the records that name a card only an account list ties to an account, where
    the user told them apart (``apart``: pairs of records) from a row of that account's book. The list explains the card no
    longer for them: it may be wrong or old."""
    cards = links.declared.keys() - links.printed.keys()
    if not apart or not cards:
        return {}
    from . import scoped_flows
    ids = sorted({flow_id for pair in apart for flow_id in pair})
    rows = {row["id"]: row for row in db.q_raw(f"""select f.id,f.self_account,coalesce(nullif(e.endpoint_card,''),nullif(e.endpoint_account,''),
                case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end) number
            from {scoped_flows.among(case_id, ids)} f left join (select * from resolved_endpoints
                where case_id=? and flow_id in (select unnest(?::bigint[]))) e on e.flow_id=f.id
              and e.role=case when f.self_account=f.payer_account then 'payee' else 'payer' end where f.case_id=?""", [case_id, ids, case_id])}
    found = defaultdict(set)
    for pair in apart:
        for one, other in (tuple(pair), tuple(pair)[::-1]):
            if (one in rows and other in rows and (card := _whole(rows[one]["number"])) in cards
                    and rows[other]["self_account"] in links.declared[card]):
                found[one].add(other)
    return dict(found)


def _columns(pairs):
    """[(card, account)] as the two lists a query takes."""
    return [card for card, _ in pairs], [account for _, account in pairs]


def _holders(names):
    """The names that are somebody's: not a placeholder ("-"), nor an account money waits in."""
    return {name for name in names if counterparty.given(name, name=True) and not account_identity._NO_HOLDER.search(name)}


def _unmarked(name):
    return counterparty.unmarked(unicodedata.normalize("NFKC", name))


def _strange(name, holders):
    """account_identity.strangers of a written name and a holder's, whatever mark stands within them."""
    return account_identity.strangers({_unmarked(name)}, set(map(_unmarked, holders)))


def _another_person(one, other):
    """evidence_resolution._two_people, but for the marks (_unmarked) and a name spelled out in Latin letters, which says
    nothing of one in Han."""
    one, other = _unmarked(one), _unmarked(other)
    return bool(account_identity._HAN.search(one)) == bool(account_identity._HAN.search(other)) and evidence_resolution._two_people((one, other))


def _apart(name, holders):
    """Whether a name is certainly that of nobody among the holders, or plainly another person's than one of them."""
    return bool(holders) and (_strange(name, holders) or any(_another_person(name, one) for one in holders))


def _agrees(name, holders):
    """Whether a name is one the holders bear, as far as it is written: one in Latin letters agrees with none in Han."""
    han = lambda one: bool(account_identity._HAN.search(_unmarked(one)))
    return not _apart(name, holders) and any(han(name) == han(one) for one in holders)


class _Names:
    """Whether a name written for the other end is certainly none a record's own book bears, each asked once."""

    def __init__(self, links):
        self.links, self.answers = links, {}

    def __call__(self, name, row):
        key = name, row["self_account"], row["self_name"], row["payer_name" if _paying(row) else "payee_name"]
        if key not in self.answers:
            self.answers[key] = bool(name) and _strange(name, _holders((*key[2:], *self.links.holders(key[1]))))
        return self.answers[key]

    def another(self, name, row):
        """Whether it is plainly another person's than the row's own holder, the account table's, or than every name of the
        book (_Step._another)."""
        said = [_another_person(name, one) for one in _holders((
            row["self_name"], row["payer_name" if _paying(row) else "payee_name"], *self.links.names[row["self_account"]]))]
        book = [_another_person(name, one) for one in _holders(self.links.holders(row["self_account"]))]
        return bool(_holders({name})) and (any(said) or bool(book) and all(book))


def opposed(case_id, ids):
    """The records among ``ids`` that may be one transfer with an opposite row of the amount in the other end's own book:
    the book of the account the case reads that end as, or of any account a source ties its card to. That row names this
    book back likewise, as near as it would wait beside the record; or, where a card names its book, it writes a number
    nobody here is known by, within two minutes (_edges, "weak" and "blank"); or one of the two names a number nothing
    explains (_UNKNOWN). It says only that the record is not known to stand alone, never that the two are one."""
    if not ids:
        return set()
    links = _Links(case_id)
    pairs = links.pairs()
    near = _AROUND
    rows = db.q_raw(f"""with {_MOVES},
            tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            books as (select distinct own from moves),
            named as materialized (
                select id,own,paying,amount,currency,clock,number,other account,false carded from moves where coalesce(other,'')<>''
                union all select m.id,m.own,m.paying,m.amount,m.currency,m.clock,m.number,t.account,true
                    from moves m join tied t on t.card=m.number where t.account is distinct from m.other and not m.inside),
            vague as (select id,own,paying,amount,currency,clock,number from moves
                where coalesce(other,'') not in (select own from books)
                    -- A row that writes its own card says nobody else.
                    and (coalesce(number,'') not in (select card from tied) or sure is not null)),
            asked as (select * from named where id in (select unnest(?::bigint[]))),
            carded as (select * from named where number in (select card from tied)),
            {_UNKNOWN}
        select distinct a.id,null peer,null number from named b join asked a on b.own=a.account and b.account=a.own and b.amount=a.amount
            and b.currency=a.currency and b.paying<>a.paying and a.own<>b.own
            and b.clock between a.clock-interval {mirror_pairs.PENDING_DAYS.days + 1} day and a.clock+interval {mirror_pairs.PENDING_DAYS.days + 1} day
            and (not (a.carded or b.carded)
                 or case when a.paying then b.clock else a.clock end<=case when a.paying then a.clock else b.clock end+interval 1 day
                    and (case when a.paying then b.clock else a.clock end>=case when a.paying then a.clock else b.clock end-{near}
                         -- A receipt that writes its day alone.
                         or case when a.paying then b.clock else a.clock end=date_trunc('day',case when a.paying then a.clock else b.clock end)))
        union all select distinct c.id,v.id,null from vague v join carded c on v.own=c.account and v.amount=c.amount and v.currency=c.currency
            and v.paying<>c.paying and v.own<>c.own and v.clock between c.clock-{near} and c.clock+{near}
        union all select distinct case when payer_names then payee else payer end,case when payer_names then payer else payee end,
                case when (number,peer) in (select (card,account) from listed) then null else number end from unknown""",
        [*_moves_of(case_id), [card for card, _ in pairs], [account for _, account in pairs], sorted(ids), *_columns(links.listings()), [], sorted(links.known)])
    found = {row["id"] for row in rows if row["peer"] is None}
    if unnamed := [(row["id"], row["peer"]) for row in rows if row["peer"] is not None
                   and (row["number"] is None or _whole(row["number"]) and not {row["id"], row["peer"]}.isdisjoint(ids))]:
        from . import scoped_flows
        own = {row["id"]: row for row in db.q_raw(f"""select id,self_account,self_name,payer_account,payer_name,payee_name
            from {scoped_flows.among(case_id, {flow_id for pair in unnamed for flow_id in pair})} where case_id=?""", [case_id])}
        apart = _Names(links)
        for one, other in unnamed:
            row, peer = own.get(one), own.get(other)
            if row and peer and not apart(peer["payee_name" if _paying(peer) else "payer_name"], row):
                found |= {one, other}
    return found & set(ids)


def _rows(case_id, links, settled):
    """Every open row that writes a card of a book here which books the same amount the other way near it, and every
    row of either book that moves that amount near it. A move read as inside one account (``inside``, own_transfers) is
    no payment to anybody, unless another book paid the very card it writes (_kind)."""
    tied = links.pairs()
    if not tied:
        return []
    numbers = {row["id"]: (row["number"], row["sure"], row["inside"]) for row in db.q_raw(f"""with {_MOVES},
            tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            named as materialized (select m.*,t.account from moves m join tied t on t.card=m.number and t.account<>m.own and not m.inside
                where m.id not in (select unnest(?::bigint[]))),
            seeds as (select distinct m.own,m.account,m.amount,m.currency,m.clock from moves o
                join named m on o.own=m.account and o.amount=m.amount and o.currency=m.currency and o.paying<>m.paying
                    and o.clock between m.clock-interval 1 day and m.clock+interval 1 day
                where o.id not in (select unnest(?::bigint[]))),
            ends as (select own,amount,currency,clock from seeds union select account,amount,currency,clock from seeds)
        select distinct m.id,m.number,m.sure,m.inside from moves m join ends s on s.own=m.own and s.amount=m.amount and s.currency=m.currency
            and m.clock between s.clock-interval {_NEAR.days} day and s.clock+interval {_NEAR.days} day
        where not exists (select 1 from own_transfers o where o.case_id=? and o.flow_id=m.id and o.direction='unknown')""",
        [*_moves_of(case_id), *map(list, zip(*tied)), sorted(settled), sorted(settled), case_id])}
    return _read_open(case_id, numbers)


def _read_open(case_id, numbers):
    """The records of ``numbers`` ({record: (the number its other end writes, whether that is read; None where it is not the
    record's own (_own_numbers), whether it is a move inside its account)}) in time order."""
    if not numbers:
        return []
    from . import scoped_flows
    rows = db.q_raw(f"""select {_COLUMNS},coalesce(f.trade_time_utc,f.trade_time) clock,
            case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
            (select list(distinct c.own_card) from flow_source_cards c where c.case_id=f.case_id and c.flow_id=f.id
                and c.own_account=f.raw_self_account) own_cards,
            (select max(m.status) from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                and m.status in ('confirmed','conflict')) event,{counterparty.sql_terminal_kind('f.summary', 'f.channel')} kind
        from {scoped_flows.among(case_id, numbers)} f where f.case_id=? order by clock,f.id""", [case_id])
    return [{**row, **dict(zip(("number", "sure", "inside"), numbers[row["id"]]))} for row in rows]


def _dated(case_id, rows):
    """mirror_pairs._precision, with every midnight written by a row whose fellow stands on another relation, where
    _precision does not look."""
    dated = mirror_pairs._precision(case_id, rows)
    bare = [row for row in rows if row["trade_time_utc"] is None and row["trade_time"].time() == mirror_pairs.time.min]
    midnights = mirror_pairs.time_precision.evidence(case_id, {row["id"] for row in bare}) if bare else {}
    dated |= {row["id"] for row in bare if mirror_pairs.time_precision.of(
        row["trade_time"], midnights.get(row["id"]) or {})[0] in {"date", "date_or_midnight"}}
    return dated


def _unknown(case_id, links, classes, settled, asked, groups, released=()):
    """[(payment, receipt)] of which one names, as its other end, a number, a card's or an account's, nothing in the case
    explains, and the other, in another book within two minutes, names the first one's book, or names nobody in a book that
    lists the card (_Links.listed). They wait: that the two rows met is no proof whose the number is.
    ``settled``: the records decided. ``asked``: those that wait already; such a one is asked about with
    this one too, so that nobody is shown one of several, unless each like it has a row of its own that names its book.
    ``groups``: {record: the group of another rule it waits in}; two that wait together there stay as they are asked."""
    tied = links.pairs()
    key = "own,peer,payer_names,amount,currency,clock"
    # Counted once for each row that names a book, not for each pair: a dense file has many pairs.
    beside = lambda book, named, paying, outright: f"""select k.*,{outright} outright from said s join naming k
        on s.own=k.{book} and s.named=k.{named} and s.amount=k.amount and s.currency=k.currency and s.paying={paying}
        and s.clock between k.clock-{_AROUND} and k.clock+{_AROUND}"""
    found = [row for row in db.q_raw(f"""with {_by_print(_MOVES, case_id)},tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
                {_UNKNOWN}, naming as materialized (select distinct {key} from unknown),
                said as (select * from (select id,own,paying,amount,currency,clock,other named from moves where coalesce(other,'')<>''
                        and amount in (select amount from naming)
                    union select m.id,m.own,m.paying,m.amount,m.currency,m.clock,t.account from moves m join bearing t on t.card=m.number
                        where m.amount in (select amount from naming))
                    where id not in (select unnest(?::bigint[]))),
                counts as (select {key},count(*) filter (where outright) outright,count(*) filter (where not outright) alike from (
                    {beside("own", "peer", "k.payer_names", "true")} union all {beside("peer", "own", "not k.payer_names", "false")}) group by all)
            select distinct u.payer,u.payee,u.number,u.payer_names,u.peer,u.silent,u.silent or coalesce(c.outright,0)<coalesce(c.alike,0) short
            from unknown u left join counts c using ({key})""",
                                     [*_moves_of(case_id), [card for card, _ in tied], [account for _, account in tied], *_columns(links.listings()), sorted(released), sorted(links.known), sorted(settled)])
             if _whole(row["number"]) and settled.isdisjoint((row["payer"], row["payee"]))
             and (asked.isdisjoint((row["payer"], row["payee"])) or row["short"])]
    together = lambda row: row["payer"] in groups and groups[row["payer"]] == groups.get(row["payee"])
    joined = {row[side] for row in found if not together(row) for side in ("payer", "payee")}
    found = [row for row in found if not together(row) or not joined.isdisjoint((row["payer"], row["payee"]))]
    own = {row["flow_id"] for row in db.q_raw(
        """select flow_id from own_transfers where case_id=? and (own or direction='unknown')
            and flow_id in (select unnest(?::bigint[]))""",
        [case_id, sorted({row[side] for row in found for side in ("payer", "payee")})])} if found else set()
    _, paired = classes.reversals
    rows = {row["id"]: row for row in _read_open(case_id, {row[side]: (row["number"], None, False) for row in found for side in ("payee", "payer")})
            if row["id"] not in own and row["id"] not in paired and row["event"] != "confirmed" and classes.rep(row["id"]) == row["id"]}
    if not rows:
        return []
    from . import event_resolution
    dated = _dated(case_id, list(rows.values()))
    references = event_resolution.declared_references(case_id, list(rows))
    pairs, apart = [], _Names(links)
    for one in found:
        payer, payee = rows.get(one["payer"]), rows.get(one["payee"])
        if (payer and payee and dated.isdisjoint((payer["id"], payee["id"])) and payer["basis"] == payee["basis"]
                and mirror_pairs._may_meet(payer, payee, dated)
                and not mirror_pairs._numbers_contradict(references, payer["id"], payee["id"])
                and not (one["payer_names"] or one["silent"]) & apart(payer["payee_name"], payee)
                and not (not one["payer_names"] or one["silent"]) & apart(payee["payer_name"], payer)):
            pairs.append(({**payer, "other": payer["payee_account"]}, {**payee, "other": payee["payer_account"]}))
    return pairs


def _may_be_one(case_id):
    """``{record: a name of its lot}``: records that a question of one ledger holds together. Two that may be one payment leave the
    question whose other half it is as it stands: it is asked with all of them, and read anew after the answer (ruling of 2026-12-30).
    Told apart they are two payments, of which only one is the other half: the question stays."""
    lots = {}
    for row in db.q_raw("""select left_id one,right_id other from same_side_group_pairs where case_id=? and (judged is null or judged='separate')
            union all select m.flow_id,min(m.flow_id) over (partition by m.group_key) from same_side_group_members m
                join same_side_groups g using(case_id,group_key) where case_id=? and g.oversize and not coalesce(g.settled,false)""", [case_id, case_id]):
        one, other = (lots.setdefault(flow_id, {flow_id}) for flow_id in (row["one"], row["other"]))
        if one is not other:
            # The smaller joins the larger: a group of thousands is one record beside each other one.
            if len(one) < len(other):
                one, other = other, one
            one |= other
            lots.update(dict.fromkeys(other, one))
    first = {id(lot): min(lot) for lot in {id(lot): lot for lot in lots.values()}.values()}
    return {flow_id: first[id(lot)] for flow_id, lot in lots.items()}


def _one_number(case_id, links, classes, settled, apart, withheld, lots):
    """([(payment, receipt)] proved one transfer, [(payment, receipt)] that wait) of one bank number, written time and
    amount in two books, where nothing else in the case has all three, but for what may be a copy of either (``lots``:
    those are asked together, and prove nothing), and one row at least names as its other end a number that is no book
    here: a card or account registered to somebody without one, or to several, a number cut or with something behind it. Two books hardly write that by chance, so nobody counts both unasked. It is proved where each end
    is the other's book, or a card that book alone prints on its own rows (_printed), and the number may prove a transfer
    (mirror_same_number). A row that names a third book is that book's, and two rows that both moved one book are no such
    pair (_both_moved)."""
    from . import event_resolution, mirror_same_number
    copies = sorted(flow_id for flow_id, kept in classes.kept.items() if flow_id != kept)
    # Of every record a hash and nothing longer: a large case numbers a million. A fee may bear its payment's number.
    # A receipt whose other end is its own account, or a card of it, has this account at both ends.
    met = [pair for row in db.q_raw("""with numbered as (
                select id,hash(trim(trade_no),amount,epoch_us(coalesce(trade_time_utc,trade_time))) met,
                    self_account=payer_account and id not in (select flow_id from own_transfers where case_id=? and direction='in') paying,
                    self_account own,amount,epoch_us(coalesce(trade_time_utc,trade_time)) clock
                from ledger_key_flows where case_id=? and coalesce(trim(trade_no),'')<>'' and id not in (select unnest(?::bigint[])))
            select list(id order by id) filter (where paying) payers,list(id order by id) filter (where not paying) payees from numbered group by met
            having count(*)<=?+1 and count(*) filter (where paying)>0 and count(*) filter (where not paying)>0 and count(clock)=count(*)
                and min(clock)=max(clock) and min(amount)=max(amount) and min(amount)>0 and min(own)<>max(own)""", [case_id, case_id, copies, _ALIKE])
           if all(len({lots.get(flow_id, flow_id) for flow_id in side}) == 1 for side in (row["payers"], row["payees"]))
           for pair in product(row["payers"], row["payees"])]
    beside = Counter(flow_id for pair in met for flow_id in pair)
    met = [pair for pair in met if settled.isdisjoint(pair) and frozenset(pair) not in apart]
    if not met:
        return [], []
    ids = sorted({flow_id for pair in met for flow_id in pair})
    # A payment within its own account names nobody else: it may ask, and proves nothing.
    own = {row["flow_id"]: row["direction"] for row in db.q_raw("""select flow_id,direction from own_transfers where case_id=?
        and (own or direction='unknown') and flow_id in (select unnest(?::bigint[]))""", [case_id, ids])}
    reversals, paired = classes.reversals
    rows = {row["id"]: row for row in _read_open(case_id, {flow_id: (None, None, False) for flow_id in ids})
            if own.get(row["id"]) != "unknown" and row["id"] not in paired and row["event"] != "confirmed"}
    for flow_id in own.keys() & rows.keys():
        rows[flow_id]["payer_account" if own[flow_id] == "in" else "payee_account"] = ""
    dated = _dated(case_id, list(rows.values()))
    references = event_resolution.declared_references(case_id, list(rows))
    books, names, open_pairs, sure = links.own or set().union(*_books(case_id).values()), _Names(links), [], []
    for payer, payee in ((rows.get(one), rows.get(other)) for one, other in met):
        if not (payer and payee) or not (one := mirror_same_number._number(payer, dated)) or one != mirror_same_number._number(payee, dated):
            continue
        for row in (payer, payee):
            row["other"], row["number"] = ("", None) if row["id"] in own else (
                (row["payee_account"], row["raw_payee_account"]) if _paying(row) else (row["payer_account"], row["raw_payer_account"]))
            row["card"], row["cls"] = _whole(row["number"]), row["id"]
        ends = (payer, payee), (payee, payer)
        if (all(row["other"] == other["self_account"] for row, other in ends)
                or payer["currency"] != payee["currency"] or payer["basis"] != payee["basis"]
                or mirror_pairs._numbers_contradict(references, payer["id"], payee["id"])
                or any(mirror_same_number._only_time(row, dated) for row in (payer, payee))):
            continue
        printed = [_printed(links, names, row, other) for row, other in ends]
        if not any(printed) and own.keys().isdisjoint((payer["id"], payee["id"])) and _both_moved(payer, payee, classes):
            continue
        if any(row["other"] != other["self_account"] and row["other"] in books and not shown for (row, other), shown in zip(ends, printed)):
            continue
        open_pairs.append((payer, payee))
        if (all(printed) and beside[payer["id"]] == beside[payee["id"]] == 1
                and dated.minute.isdisjoint((payer["id"], payee["id"])) and not (payer["event"] or payee["event"])
                and {payer["id"], payee["id"]}.isdisjoint({*reversals, *withheld})):
            sure.append((payer, payee))
    # Read on the relation of the two books, as the rule reads two rows that name each other's account.
    proved = {payer["id"] for payer, _ in mirror_same_number.pairs(
        case_id, [{**row, "written": [(row["self_account"], end)[::1 if _paying(row) else -1] for end in {row["other"], row["number"], row["card"]}],
                   "payer_account": payer["self_account"], "payee_account": payee["self_account"]} for payer, payee in sure for row in (payer, payee)],
        dated, classes, lambda row: True, set(), references)} if sure else set()
    return [pair for pair in sure if pair[0]["id"] in proved], [pair for pair in open_pairs if pair[0]["id"] not in proved]


def _both_moved(payer, payee, classes):
    """Whether the two are rows of one book, whichever of its numbers each stands under, and its balance shows that both moved
    it: money that came in and went out again, no transfer to another book. Not where a row names the book itself."""
    book = lambda number: classes.one_book.get(number, number)
    own = book(payer["self_account"])
    if book(payee["self_account"]) != own or own in (book(payer["other"]), book(payee["other"])) or None in (payer["balance"], payee["balance"]):
        return False
    owed = (payer["self_account"], payer["currency"]) in classes.owed
    return payer["balance"] == payee["balance"] + (payer["amount"] if owed else -payer["amount"])


def _printed(links, names, row, other):
    """Whether the row's other end is the other row's book: its account, or a card that this book prints on its own rows and
    no other book prints or lists, where neither another book is registered with the card, nor the other row prints another one, nor
    a name speaks against it: the row's, or one the account table gives the card."""
    account, card = other["self_account"], row["card"]
    if names(name := row["payee_name" if _paying(row) else "payer_name"], other) or names.another(name, other):
        return False
    if row["other"] == account:
        return True
    shown = {one for one in map(_whole, other["own_cards"] or ()) if one and one != _whole(other["raw_self_account"])}
    stated = links.declared.get(card, set()) - {account}
    return (card is not None and links.printed.get(card) == {account} and links.listed.get(card, set()) <= {account}
            and not (shown and card not in shown)
            and stated.isdisjoint(links.own)
            and not any(names(holder, other) or names.another(holder, other) for one in stated for holder in links.names[one]))


# More rows than this of one amount and day leave none of them alone, whatever their names say.
_ALIKE = 8
_DAY_MOVES = _MOVES.replace("f.trade_time_utc is null bare,", """f.trade_time_utc is null bare,f.trade_time::date on_day,
            trim(case when f.self_account=f.payer_account then f.payee_name else f.payer_name end) said,""")


def _by_print(moves, case_id):
    """``moves`` (_MOVES or _DAY_MOVES), a row that names the book of a print counted in another book's record (same_side_folds) read as
    naming the book of that record: whoever was told that two books print one payment is still asked about its other half, whichever print
    counts. Not where the book named states another such row that day. For questions only: it proves nothing."""
    folded = f"(select flow_id,kept_id from same_side_folds where case_id={int(case_id)} and flow_id<>kept_id)"
    return moves.replace("moves as materialized (", "as_written as materialized (", 1) + f""",
    printed as materialized (select p.own,p.paying,p.amount,p.currency,p.on_day,min(p.kept) kept from (
            select coalesce(i.ledger,g.self_account) own,g.self_account=g.payer_account paying,g.amount,g.currency,g.trade_time::date on_day,
                coalesce(j.ledger,k.self_account) kept
            from {folded} s join flows g on g.case_id={int(case_id)} and g.id=s.flow_id join flows k on k.case_id=g.case_id and k.id=s.kept_id
                left join standing_ledger_identities i on i.case_id=g.case_id and i.member=g.self_account
                left join standing_ledger_identities j on j.case_id=g.case_id and j.member=k.self_account
            where k.trade_time::date=g.trade_time::date) p
        where p.own<>p.kept and not exists (select 1 from as_written w where w.own=p.own and w.paying=p.paying and w.amount=p.amount
            and w.currency=p.currency and w.clock::date=p.on_day and w.id not in (select flow_id from {folded}))
        group by all having min(p.kept)=max(p.kept)),
    moves as materialized (select w.* replace(coalesce(p.kept,w.other) as other) from as_written w left join printed p on p.own=w.other
        and p.paying<>w.paying and p.amount=w.amount and p.currency=w.currency and p.on_day=w.clock::date and p.kept<>w.own)"""


def _same_day(case_id, links, classes, settled, asked, lots, released=()):
    """[(payment, receipt)] of one day, amount and currency in two books, of which one names the other's book, by a number
    of it or by its holder's exact name beside a number nothing explains, and the other says nobody the case explains:
    no number, or one nothing explains. The rules above ask about such rows within two minutes only. Each is the only one
    that may be the other's that day, but for what may be a copy of it (``lots``). They wait: amount and day prove
    nothing. ``settled``: the records decided; ``asked``: those that wait already."""
    tied, holders = links.pairs(), links.named()
    key = "amount,currency,on_day,paying"
    found = db.q_raw(f"""with {_by_print(_DAY_MOVES, case_id)},tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            books as (select distinct own from moves), known as (select unnest(?::varchar[]) number),
            free as materialized (select id,own,coalesce(other,'') other,coalesce(number,'') number,said,{key} from moves
                where not inside and sure is null and id not in (select unnest(?::bigint[]))),
            vague as materialized (select * from free where id in (select unnest(?::bigint[])) or other not in (select own from books)
                and number not in (select number from known) and number not in (select card from tied)
                and {_KEY.format("other")} not in (select number from known)),
            holders as (select unnest(?::varchar[]) own,unnest(?::varchar[]) as name),
            named as materialized (
                select id,own,other book,{key} from free where other in (select own from books) and other<>own
                union select f.id,f.own,t.account,{key} from free f join tied t on t.card=f.number where t.account<>f.own
                union select v.id,v.own,h.own,{key} from vague v join holders h on h.name=v.said and h.own<>v.own
                    where regexp_full_match(v.number,'[0-9]{{{account_keys.ACCOUNT_DIGITS},}}')),
            -- Counted by what they share before any two are put side by side: a dense file has many rows of one amount.
            naming as (select book,{key},count(*) n from named group by all),
            silent as (select own,{key},count(*) n from vague group by all),
            quiet as (select {key},sum(n) n from silent group by all),
            -- Rows that name a book by a number: a holder's name alone may mean any book of that holder.
            back as (select own,other book,{key} from free where other in (select own from books) and other<>own
                union select f.own,t.account,{key} from free f join tied t on t.card=f.number where t.account<>f.own),
            -- A row one of whose books has too many alike is alone with none of them.
            crowded as (select distinct n.id from named n
                join silent s on s.own=n.book and s.amount=n.amount and s.currency=n.currency and s.on_day=n.on_day and s.paying<>n.paying
                join naming a on a.book=n.book and a.amount=n.amount and a.currency=n.currency and a.on_day=n.on_day and a.paying=n.paying
                left join quiet q on q.amount=n.amount and q.currency=n.currency and q.on_day=n.on_day and q.paying=n.paying
                left join silent m on m.own=n.book and m.amount=n.amount and m.currency=n.currency and m.on_day=n.on_day and m.paying=n.paying
                where s.n>{_ALIKE} or a.n>{_ALIKE} or coalesce(q.n,0)-coalesce(m.n,0)>{_ALIKE}),
            pairs as (select n.id one,v.id other,v.own book,{key.replace("amount", "v.amount").replace("currency", "v.currency").replace("on_day", "v.on_day").replace("paying", "v.paying")},
                    coalesce(q.n,0)-coalesce(mine.n,0) beside
                from named n join vague v on v.own=n.book and v.amount=n.amount and v.currency=n.currency and v.on_day=n.on_day and v.paying<>n.paying
                    join naming a on a.book=v.own and a.amount=n.amount and a.currency=n.currency and a.on_day=n.on_day and a.paying=n.paying and a.n<={_ALIKE}
                    join silent s on s.own=v.own and s.amount=v.amount and s.currency=v.currency and s.on_day=v.on_day and s.paying=v.paying and s.n<={_ALIKE}
                    left join quiet q on q.amount=v.amount and q.currency=v.currency and q.on_day=v.on_day and q.paying=n.paying
                    left join silent mine on mine.own=v.own and mine.amount=v.amount and mine.currency=v.currency and mine.on_day=v.on_day and mine.paying=n.paying
                -- A row of that book that names this one back is the likelier other side, and other rules ask about it.
                where n.id not in (select id from crowded) and not exists (select 1 from back b where b.own=n.book and b.book=n.own and b.amount=n.amount and b.currency=n.currency
                    and b.on_day=n.on_day and b.paying=v.paying))
        select one,other,false alone from pairs where beside<={_ALIKE}
        union select u.id,p.other,true from pairs p join vague u on u.amount=p.amount and u.currency=p.currency and u.on_day=p.on_day
            and u.paying<>p.paying and u.own<>p.book where p.beside between 1 and {_ALIKE}""",
                     [*_moves_of(case_id), [card for card, _ in tied], [account for _, account in tied], sorted(links.known), sorted(settled), sorted(released),
                      [account for account, _ in holders], [name for _, name in holders]])
    if not found:
        return []
    ids = {row[side] for row in found for side in ("one", "other")}
    own = {row["flow_id"] for row in db.q_raw("""select flow_id from own_transfers where case_id=? and (own or direction='unknown')
            and flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(ids)])}
    _, paired = classes.reversals
    rows = {row["id"]: row for row in _read_open(case_id, {flow_id: (None, None, False) for flow_id in ids})
            if row["id"] not in own and row["id"] not in paired and row["event"] != "confirmed" and classes.rep(row["id"]) == row["id"]}
    from . import event_resolution
    dated, references = _dated(case_id, list(rows.values())), event_resolution.declared_references(case_id, list(rows))
    apart, beside, named = _Names(links), defaultdict(set), set()
    for one in found:
        row, other = rows.get(one["one"]), rows.get(one["other"])
        if row is None or other is None:
            continue
        payer, payee = (row, other) if _paying(row) else (other, row)
        books = {classes.one_book.get(one_row["self_account"], one_row["self_account"]) for one_row in (row, other)}
        if (len(books) == 2 and mirror_pairs.posting_order(payer, payee, dated) != mirror_pairs.VIOLATES
                and not mirror_pairs._numbers_contradict(references, payer["id"], payee["id"])
                and not apart(payer["payee_name"], payee) and not apart(payee["payer_name"], payer)):
            beside[row["id"]].add(other["id"])
            beside[other["id"]].add(row["id"])
            # A number written in part that fitted the other's book is asked about by its digits (mirror_pairs); else it is another's.
            said = other["raw_payee_account" if _paying(other) else "raw_payer_account"] or ""
            masked = "*" in said or account_keys.partial_number(said)
            if not one["alone"] and not masked:
                named.add((payer["id"], payee["id"]))
    pairs = []
    for one, other in sorted(named):
        payer, payee = rows[one], rows[other]
        if all(len({lots.get(flow_id, flow_id) for flow_id in beside[end]}) == 1 for end in (one, other)) and asked.isdisjoint((one, other)):
            pairs.append(({**payer, "other": payer["payee_account"]}, {**payee, "other": payee["payer_account"]}))
    return pairs


def _paying(row):
    return row["self_account"] == row["payer_account"]


def _relation(row):
    return row["payer_account"], row["payee_account"], row["amount"], row["currency"]


class _Step:
    """The open rows of one case's cards, and which payment may be which receipt."""

    def __init__(self, case_id, links, classes, settled, apart, serials, withheld, numbered=()):
        self.numbered, self.case_id, self.classes, self.apart, self.serials, self.links = numbered, case_id, classes, apart, serials, links
        reversals, paired = classes.reversals
        self.marked = set(reversals) | set(withheld)
        rows = _rows(case_id, self.links, settled)
        self.names, self.apart_names, self.two_people = defaultdict(set), {}, {}
        for row in rows:
            self.names[row["self_account"]].update({row["self_name"], row["payer_name" if _paying(row) else "payee_name"]})
        # A payment judged one within a book is read once, through the record kept for it.
        self.rows = [row for row in rows if classes.rep(row["id"]) == row["id"] and row["id"] not in settled
                     and row["id"] not in paired and row["event"] != "confirmed"]
        if not self.rows:
            return
        self.dated = _dated(case_id, self.rows)
        from . import event_resolution
        self.references = event_resolution.declared_references(case_id, [row["id"] for row in self.rows])
        for row in self.rows:
            row["cls"] = row["id"]
            row["other"] = row["payee_account" if _paying(row) else "payer_account"]
            row["card"] = _whole(row["number"])
            row["own"] = row["sure"] is not None or row["card"] is not None and row["card"] in map(_whole, row["own_cards"] or ())
            row["may"] = set() if row["inside"] else (
                self.links.of(row["card"]) | ({row["other"]} & self.links.own)) - {row["self_account"]}
            row["nobody"] = not row["may"] and row["card"] is None
            # Written by a card, though the case may read it as the account already.
            row["by_card"] = row["card"] is not None and bool(self.links.of(row["card"])) and row["other"] not in self.links.keyed.get(row["card"], ())
        self.extents = mirror_doubts._extents(case_id, {account for row in self.rows for account in
                                                        self.links.declared.get(row["card"], ())})
        self.index = self._index()
        self.edges = list(self._edges())

    def _index(self):
        """The rows by what their other end says: {(own, account it may be, amount, currency, paying): rows}, the account
        None where it says nobody here, or its own card, which need not say another account of that card. Each in order of the clock, those exact on one basis apart from the rest."""
        index = defaultdict(lambda: defaultdict(list))
        for row in self.rows:
            row["exact"] = None if row["id"] in self.dated else row["basis"]
            for account in (*row["may"], None) if row["sure"] is not None else row["may"] or (None,):
                index[row["self_account"], account, row["amount"], row["currency"], _paying(row)][row["exact"]].append(row)
                if account is None:
                    continue
                index["named", account, row["amount"], row["currency"], _paying(row)][row["exact"]].append(row)
        return {key: {basis: ([row["clock"] for row in rows], rows) for basis, rows in kinds.items()} for key, kinds in index.items()}

    def _opposite(self, row, reach):
        """(row, kind) of every row that may be one transfer with this one, within ``reach`` where both clocks are exact
        on one basis and within _NEAR elsewhere. "card": each names the other's book, one of them by a card. "plain":
        both by the account. "weak": one writes a number nobody explains. "blank": one writes none; it only
        competes. "unsaid": likewise, where the other names it by a card that is not its alone; the two wait. "loose": one writes its own card, which another account bears too, or is read as inside its account; it speaks last, and only waits."""
        what = row["amount"], row["currency"], not _paying(row)
        keys = [(account, named, *what) for account in row["may"] for named in (row["self_account"], None)]
        if row["sure"] is not None or not keys:
            keys.append(("named", row["self_account"], *what))
        met = set()
        for key in keys:
            for basis, (clocks, rows) in self.index.get(key, {}).items():
                wide = _NEAR if basis is None or basis != row["exact"] else reach
                for at in range(bisect_left(clocks, mirror_pairs._clamped(row["clock"], -wide)),
                                bisect_right(clocks, mirror_pairs._clamped(row["clock"], wide))):
                    if (rows[at]["self_account"] != row["self_account"] and rows[at]["id"] not in met
                            and (kind := self._kind(row, rows[at]))):
                        met.add(rows[at]["id"])
                        yield rows[at], kind

    def _kind(self, row, other):
        plain = [one["other"] == two["self_account"] and not one["by_card"] for one, two in ((row, other), (other, row))]
        named = [two["self_account"] in one["may"] for one, two in ((row, other), (other, row))]
        if all(named):
            return "plain" if all(plain) else "card"
        names, says = (row, other) if named[0] else (other, row)
        # A move inside an account speaks of this payment only where that is to the very card it writes.
        if says["inside"] and (says["card"] is None or says["card"] != names["card"]):
            return None
        if says["nobody"]:
            # A card the case has not given to that book alone: no other rule asks whether it was the one paid.
            return "unsaid" if names["by_card"] and names["other"] != says["self_account"] and not self._strangers(names, says) else "blank"
        if self._strangers(says, names):
            return None
        by_account = plain[0 if names is row else 1]
        if says["inside"] or says["may"]:
            return None if by_account else "loose"
        return "blank" if by_account else "weak"

    def _edges(self):
        """(payment, receipt, kind) of every two rows that may be one transfer within two minutes."""
        for row in self.rows:
            if _paying(row):
                for other, kind in self._opposite(row, mirror_pairs.TOLERANCE + timedelta(minutes=2)):
                    if mirror_pairs._may_meet(row, other, self.dated):
                        yield row, other, kind

    def _strangers(self, row, other):
        """Whether the name the row gives its other end is certainly not one the other's book bears."""
        key = row["payee_name" if _paying(row) else "payer_name"], other["self_account"]
        if key not in self.apart_names:
            self.apart_names[key] = bool(key[0]) and _strange(key[0], _holders(self.names[key[1]] | self.links.holders(key[1])))
        return self.apart_names[key]

    def _another(self, row, other):
        """Whether the name the row gives its other end is plainly another person's than the name the other's own row, its
        ledger's holder cell or the account table bears, or than every name of its book: one with a character more
        included (张三 and 张三丰). Such a pair waits."""
        name = row["payee_name" if _paying(row) else "payer_name"]
        key = name, other["self_account"], other["self_name"], other["payer_name" if _paying(other) else "payee_name"]
        if key not in self.two_people:
            said = [_another_person(name, one) for one in _holders((*key[2:], *self.links.names[key[1]]))]
            book = [_another_person(name, one) for one in _holders(self.names[key[1]] | self.links.holders(key[1]))]
            self.two_people[key] = bool(_holders({name})) and (any(said) or bool(book) and all(book))
        return self.two_people[key]

    def _tied(self, row, other):
        """How sure it is that the row names the other's book: None where something speaks against it, True where
        nothing else is possible, False where the card has another holder whose book the case lacks at that time."""
        account = other["self_account"]
        if self._strangers(row, other) or self._another(row, other):
            return None
        if row["other"] == account or self._one_card(row, other):
            return True
        stated = self.links.declared.get(row["card"], set())
        shown = {card for card in map(_whole, other["own_cards"] or ()) if card and card != _whole(other["raw_self_account"])}
        if row["other"] in self.links.own:
            return None
        if stated and account not in stated:
            return True if self._printed_here(row, other, stated) else None
        if shown and row["card"] not in shown:
            return None
        if shown:
            return True
        return all(holder in self.extents and self.extents[holder][0] <= row["clock"] <= self.extents[holder][1]
                   for holder in stated - {account, row["self_account"]})

    def _printed_here(self, row, other, stated):
        """Whether a card the account table gives to one other account is shown to be this book's all the same (v70), as _printed
        has it for rows of one bank number: a print of this very record bears it, this book alone prints it, no other lists it,
        and the table's account has no book here. No name may speak against it: the table's holder of the card and the book's
        holder are not two people, nor is either another than the row names. Where nobody knows the book's holder that is missing and
        no contradiction (v73): the card then rests on the record itself, but a name the row writes must be the one the table gives,
        and so must every name the rest of the case calls that holder by (_Links.called): then he is known after all."""
        card, account = row["card"], other["self_account"]
        holders = _holders({name for one in stated for name in self.links.names[one]})
        ours = _holders(self.names[account] | self.links.holders(account))
        written = row["payee_name" if _paying(row) else "payer_name"]
        said = _holders({written})
        called = set() if ours else said | self.links.called(account, {one for record in (row, other) for one in self.classes.of(record["id"])})
        return (card in self._prints[other["id"]] and len(stated) == 1 and stated.isdisjoint(self.links.own) and self.links.printed.get(card) == {account}
                and self.links.listed.get(card, set()) <= {account}
                and not any(_apart(name, ours) or _apart(name, said) or _apart(name, holders - {name}) for name in holders)
                and not any(_apart(name, called - {name}) or holders and not _agrees(name, holders) for name in called)
                and bool(ours or said and holders or not counterparty.given(written, name=True)))

    @lazy_value
    def _prints(self):
        """{record: the cards printed beside its account on any of its prints}: a table may print one payment once with each
        number of its account, and one of them is kept."""
        found, of = defaultdict(set), {one: row["id"] for row in self.rows for one in self.classes.of(row["id"])}
        for row in db.q_raw("""select distinct c.flow_id,c.own_card from flow_source_cards c join flows f on f.id=c.flow_id and f.case_id=c.case_id
                where c.case_id=? and c.own_account=f.self_account and c.own_card<>c.own_account and c.flow_id in (select unnest(?::bigint[]))""",
                            [self.case_id, sorted(of)]):
            found[of[row["flow_id"]]].add(_whole(row["own_card"]))
        return found

    @lazy_value
    def _turned(self):
        """The records that write their own card or account, and beside which their book moves the same amount the other way with such
        a number too: each may be a move inside that account, and no transfer to the card's other one."""
        inside, found = defaultdict(list), set()
        for row in self.rows:
            if row["own"] or row["inside"] or row["other"] == row["self_account"]:
                inside[row["self_account"], row["amount"], row["currency"]].append(row)
        for rows in inside.values():
            for paid in filter(_paying, rows):
                for got in rows:
                    if not _paying(got) and mirror_pairs._may_meet(paid, got, self.dated):
                        found |= {paid["id"], got["id"]}
        return found

    @staticmethod
    def _one_card(row, other):
        """Whether both rows write, as the other end, the card their own books print: one card of two accounts, whomever
        the account table gives it to. The balances must show the two books each moved (_booked)."""
        return row["own"] and other["own"] and row["card"] == other["card"]

    def _bearing(self, card):
        """Every account the case gives the card, by its book, by a list of cards or by the account table."""
        return set().union(*(of.get(card, set()) for of in (self.links.printed, self.links.listed, self.links.declared)))

    @lazy_value
    def _one_second(self):
        """{{payment, receipt}: the books of the card but the two's} of one card that more than two accounts bear, where the two can only be
        each other's: every account of the card has a book here, and none of those holds a second such row either way within TOLERANCE,
        where both stand in the same second (a whole minute may be all that was written), or within _ALONE, where they stand up to
        _BESIDE apart. That the others were read there is asked by _booked."""
        first = self.classes.one_book
        asked = {frozenset((payer["id"], payee["id"])): (payer, payee) for payer, payee, _ in self.edges
                 if self._one_card(payer, payee) and abs(payer["clock"] - payee["clock"]) <= _BESIDE and len(self._bearing(payer["card"])) > 2 and self._bearing(payer["card"]) <= self.links.own}
        if not asked:
            return {}
        bearing = {(card, number) for card in {payer["card"] for payer, _ in asked.values()} for account in self._bearing(card)
                   for number in {account} | {one for one, book in first.items() if book == first.get(account, account)}}
        rows = [(payer["id"], payee["id"], payer["card"], payer["amount"], payer["currency"], min(payer["clock"], payee["clock"]), max(payer["clock"], payee["clock"]),
                 int(self._reach_alone(payer, payee).total_seconds())) for payer, payee in asked.values()]
        met = defaultdict(set)
        for row in db.q_raw(f"""with asked as (select unnest(?::bigint[]) payer,unnest(?::bigint[]) payee,unnest(?::varchar[]) card,
                    unnest(?::decimal(38,8)[]) amount,unnest(?::varchar[]) currency,unnest(?::timestamp[]) low,unnest(?::timestamp[]) high,unnest(?::bigint[]) reach),
                bearing as (select unnest(?::varchar[]) card,unnest(?::varchar[]) own),
                alike as materialized (select id,self_account own,amount,currency,coalesce(trade_time_utc,trade_time) clock from ledger_key_flows
                    where case_id=? and self_account in (select own from bearing) and amount in (select amount from asked))
                select a.payer,a.payee,f.id from asked a join bearing b using(card) join alike f on f.own=b.own and f.amount=a.amount and f.currency=a.currency
                where f.clock between a.low-to_seconds(a.reach) and a.high+to_seconds(a.reach) or f.clock in (date_trunc('day',a.low),date_trunc('day',a.high))
                -- Clocks of two time zones are not laid side by side here.
                union all select a.payer,a.payee,-1 from asked a where a.card in (select b.card from bearing b join ledger_key_flows f on f.self_account=b.own
                    where f.case_id=? and f.trade_time_utc is not null)""",
                            [*map(list, zip(*rows)), *map(list, zip(*sorted(bearing))), self.case_id, self.case_id]):
            met[frozenset((row["payer"], row["payee"]))].add(self.classes.rep(row["id"]))
        return {pair: {first.get(account, account) for account in self._bearing(payer["card"])} - {first.get(row["self_account"], row["self_account"]) for row in (payer, payee)}
                for pair, (payer, payee) in asked.items() if met[pair] <= {self.classes.rep(one) for one in pair}}

    @staticmethod
    def _reach_alone(payer, payee):
        """How far around the two no other row of the amount may stand in any book of their card."""
        at, other = (row["clock"].replace(microsecond=0) for row in (payer, payee))
        return mirror_pairs.TOLERANCE if at == other and at.second else _ALONE

    def _booked(self, found, read):
        """The payer record IDs of the pairs of one card (_one_card) whose books do not both show the move: each chains
        by its balances around it, or from it on where the book begins with it, or up to it where the book ends. Nor those of a card of
        three accounts or more, where another of its books does not chain across that moment, with a row before and after it."""
        asked = [pair for pair, (payer, payee) in zip(read, found) if self._one_card(payer, payee)]
        if not asked:
            return set()
        windows = list(mirror_pairs._ledger_spans(asked, self.dated))
        closed = mirror_pairs._all_read(self.case_id, windows, balance_chain.closed_by_time(
            self.case_id, [(row["self_account"], row["currency"], *span) for row, span in windows],
            account_claims=self.classes.ledger_claims[1], same_side=mirror_pairs.same_side_representatives(self.case_id),
            owed=self.classes.owed))
        # Nor may a row of the book that could not be entered stand before the first one, or after the last.
        rows, least, most = [row for row, _ in windows], mirror_pairs.datetime.min, mirror_pairs.datetime.max
        begins = mirror_pairs._all_read(self.case_id, [(row, (least, high)) for row, (_, high) in windows], self._outermost(rows))
        ends = mirror_pairs._all_read(self.case_id, [(row, (low, most)) for row, (low, _) in windows], self._outermost(rows, last=True))
        shown = [any(side) for side in zip(closed, begins, ends)]
        against = {pair[0]["id"] for number, pair in enumerate(asked) if not (shown[2 * number] and shown[2 * number + 1])}
        # The other books, each under the number of its rows.
        first = self.classes.one_book
        others = [({**payer, "self_account": account, "raw_self_account": account}, payee) for payer, payee in asked
                  for book in sorted(self._one_second.get(frozenset((payer["id"], payee["id"])), ())) for account in sorted(
                      account for account in self._bearing(payer["card"]) if first.get(account, account) == book)]
        windows = [(row, (mirror_pairs._clamped(low, mirror_pairs.TOLERANCE - reach), mirror_pairs._clamped(high, reach - mirror_pairs.TOLERANCE)))
                   for (row, (low, high)), reach in zip(list(mirror_pairs._ledger_spans(others, self.dated))[::2], (self._reach_alone(*pair) for pair in others))]
        closed = mirror_pairs._all_read(self.case_id, windows, balance_chain.closed_by_time(
            self.case_id, [(row["self_account"], row["currency"], *span) for row, span in windows],
            account_claims=self.classes.ledger_claims[1], same_side=mirror_pairs.same_side_representatives(self.case_id), owed=self.classes.owed)) if windows else []
        whole = defaultdict(bool)
        for (row, _), chained in zip(windows, closed):
            whole[row["id"], first.get(row["self_account"], row["self_account"])] |= bool(chained)
        return against | {payer for (payer, _), chained in whole.items() if not chained}

    def _outermost(self, rows, last=False):
        """Whether each of these begins its book, or with ``last`` ends it: the outermost records and those of the moment next
        to them chain by their balances, the first from one that is not below nothing. A book whose balances are a debt is not asked."""
        from . import scoped_flows
        books = defaultdict(list)
        for row in db.q_raw(f"""select * from (select id,self_account,currency,payer_account,payee_account,amount,balance,trade_time,
                    dense_rank() over(partition by self_account,currency order by coalesce(trade_time_utc,trade_time){" desc" if last else ""}) place
                from {scoped_flows.of(self.case_id, sorted({row["self_account"] for row in rows}))} where case_id=?) where place<=2""",
                            [self.case_id]):
            books[row["self_account"], row["currency"]].append(row)

        def outermost(row):
            book = books[key := (row["self_account"], row["currency"])]
            first = [one for one in book if one["place"] == 1]
            if (key in self.classes.owed or row["id"] not in {one["id"] for one in first} or len(first) == len(book)
                    or any(one["balance"] is None or one["trade_time"] is None or (one["self_account"] == one["payer_account"])
                           == (one["self_account"] == one["payee_account"]) for one in book)):
                return False
            moved = [one["amount"] if one["self_account"] == one["payee_account"] else -one["amount"] for one in first]
            opened = {one["balance"] - change for one, change in zip(first, moved)}
            ended = {one["balance"] for one in first}
            return (mirror_pairs._chain_by_time(book)[0]
                    and (last or any(start >= 0 and start + sum(moved) in ended for start in opened)))
        return [outermost(row) for row in rows]

    def _stands(self, payer, payee):
        # Cash, a fee or interest is no transfer by the bank's own column; a card taken to be meant is not read.
        if any(row["sure"] is False or row["own"] and row["kind"] != "other" for row in (payer, payee)):
            return False
        # A third account of that card may be the one meant, unless the two stand alone beside each other.
        if self._one_card(payer, payee) and (len(self._bearing(payer["card"])) > 2 and frozenset((payer["id"], payee["id"])) not in self._one_second
                                             or not self._turned.isdisjoint((payer["id"], payee["id"]))):
            return False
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
        degree = defaultdict(int)
        for payer, payee, kind in self.edges:
            if kind != "loose" and frozenset((payer["id"], payee["id"])) not in self.apart:
                degree[payer["id"]] += 1
                degree[payee["id"]] += 1
        found = [(payer, payee) for payer, payee, kind in self.edges
                 if kind == "card" and degree[payer["id"]] == degree[payee["id"]] == 1
                 and frozenset((payer["id"], payee["id"])) not in self.apart and self._stands(payer, payee)]
        found = self._less_lone(found)
        # The rows around are read with the pairs on their own relation, as those of any other pair are.
        _write(self.case_id, {**self._ends(self.numbered), **self._ends(found), **self.held})
        read = [self._read(*pair) for pair in found]
        against = mirror_doubts.doubted(self.case_id, [[pair] for pair in read], self.classes)
        broken = mirror_pairs._broken(self.case_id, read, self.dated, self.classes.unposted,
                                      account_claims=self.classes.ledger_claims[1], owed=self.classes.owed)
        # A card says less than an account: either book known to lack such a row speaks against the pair.
        against |= {payer["id"] for (payer, _), lacking in zip(found, broken) if any(lacking)}
        against |= self._booked(found, read)
        # A run of one amount at regular intervals may stand one off throughout, as in any rule of two minutes.
        against |= mirror_pairs._shifted(self.case_id, read, self._relations(read), _relation,
                                         {row["id"] for pair in read for row in pair}, self.dated, self.classes)
        found = self._yielding(self._less_lone([pair for pair in found if pair[0]["id"] not in against]))
        taken = {row["id"] for pair in found for row in pair}
        waiting = [(payer, payee) for payer, payee, kind in self.edges
                   if kind in ("card", "weak", "unsaid") and taken.isdisjoint((payer["id"], payee["id"]))]
        waiting += self._late(taken | self.asked(waiting))
        # Two rows that wait though neither names the other's book wait with what else may be theirs.
        done = taken | self.asked([pair for pair in waiting if not self._one_card(*pair)])
        return found, waiting + [(payer, payee) for payer, payee, kind in self.edges
                                 if kind == "loose" and done.isdisjoint((payer["id"], payee["id"]))]

    def _yielding(self, found):
        """The pairs, without those of one card (_one_card) one of whose rows may be another open row's as well: neither
        row names the other's book, and that one names the very card. One let go may leave another so."""
        beside = defaultdict(set)
        for payer, payee, kind in self.edges:
            if kind == "loose" and frozenset((payer["id"], payee["id"])) not in self.apart:
                beside[payer["id"]].add(payee["id"])
                beside[payee["id"]].add(payer["id"])
        while True:
            taken = {row["id"] for pair in found for row in pair}
            kept = [pair for pair in found if not (self._one_card(*pair) and any(beside[row["id"]] - taken for row in pair))]
            if len(kept) == len(found):
                return found
            found = self._less_lone(kept)

    def asked(self, waiting):
        """The records of the pairs that wait and are not told apart: what one told apart may still be is asked anew."""
        return {row["id"] for pair in waiting if frozenset(row["id"] for row in pair) not in self.apart for row in pair}

    def _relations(self, read):
        """{relation of a read pair: the open rows that may stand on it, read on it}."""
        wanted, rows = {_relation(payer) for payer, _ in read}, defaultdict(list)
        for row in self.rows:
            for account in row["may"]:
                ends = (row["self_account"], account) if _paying(row) else (account, row["self_account"])
                if (key := (*ends, row["amount"], row["currency"])) in wanted:
                    rows[key].append({**row, "payer_account": ends[0], "payee_account": ends[1]})
        return rows

    def _late(self, done):
        """[(payment, receipt)] of the rows left that name each other's books and stand further apart than two minutes,
        the receipt at most a day later: each with the nearest one. They wait."""
        found = {}
        for row in self.rows:
            if row["id"] in done:
                continue
            best = None
            for other, kind in self._opposite(row, _DAY):
                payer, payee = (row, other) if _paying(row) else (other, row)
                if (kind != "card" or other["id"] in done
                        or not mirror_pairs._within(payer, payee, self.dated, _DAY)
                        or mirror_pairs.posting_order(payer, payee, self.dated) == mirror_pairs.VIOLATES):
                    continue
                # One told apart from it comes last; it stays listed, so the answer can be changed.
                rank = frozenset((row["id"], other["id"])) in self.apart, abs(row["clock"] - other["clock"]), other["id"]
                if best is None or rank < best[0]:
                    best = rank, payer, payee
            if best:
                found[best[1]["id"], best[2]["id"]] = best[1:]
        return list(found.values())

    def _less_lone(self, found):
        """The pairs no lone row beside them could belong to (mirror_pairs._lone_nearby); one let go leaves two. Every
        lone row is met once with the pairs around it, whatever the order."""
        pair_of = {row["id"]: pair for pair in found for row in pair}
        lone = [row for row in self.rows if row["id"] not in pair_of]
        beside = defaultdict(set)
        while lone:
            row = lone.pop()
            for other, kind in self._opposite(row, _NEAR):
                pair = pair_of.get(other["id"])
                if pair is None or kind in ("blank", "unsaid", "loose"):
                    continue
                payer, payee = pair
                near = any(row["basis"] != one["basis"] or mirror_pairs._within(row, one, self.dated, mirror_pairs.LONE_REACH)
                           for one in pair)
                # A lone payment that may be this receipt's own, and a lone receipt that may be this payment's own.
                order = (row, payee) if _paying(row) else (payer, row)
                if not near and (mirror_pairs._within(*order, self.dated, mirror_pairs.WHOLE_REACH)
                                 and mirror_pairs.posting_order(*order, self.dated) != mirror_pairs.VIOLATES):
                    beside[payer["id"]].add(_paying(row))
                if near or len(beside[payer["id"]]) == 2:
                    del pair_of[payer["id"]], pair_of[payee["id"]]
                    lone += pair
            if not lone:
                # Or all pairs between two lone rows, by one clock that is off by a fixed time.
                standing = [pair for pair in found if pair[0]["id"] in pair_of]
                crossed = standing and mirror_pairs._crossed(
                    standing, [one for one in self.rows if one["id"] not in pair_of and not _paying(one)],
                    lambda receipt: [other for other, kind in self._opposite(receipt, _NEAR) if kind not in ("blank", "unsaid", "loose")], self.dated)
                for pair in standing:
                    if pair[0]["id"] in crossed:
                        del pair_of[pair[0]["id"]], pair_of[pair[1]["id"]]
                        lone += pair
        return [pair for pair in found if pair[0]["id"] in pair_of]

    def _ends(self, found, why="两本账同额、两分钟内一付一收且只有这一对"):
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
                    f"{'账户资料表' if other['self_account'] in self.links.declared.get(row['card'], ()) else '对方账本'}写明卡号 {row['number']} 属于账号 {account}"
                ) + f"，{why}，这一笔读作该账号（规则）"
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


def folds(case_id, classes, settled, apart, serials, withheld=frozenset(), asked=None, peers=None):
    """([(rule, (payer row, payee row))] this rule or that of a number proves one transfer, whether any two wait); stores
    what it read.

    ``settled``: the records a user or an older rule decided; ``apart``: the pairs told apart; ``withheld``: records
    whose balances already speak against their pair; ``asked``: {record: group} of those that wait in one already;
    ``peers``: {record: its counterpart} of the settled ones where that is known."""
    asked = asked or {}
    answered = _held(case_id)
    links = _Links(case_id)
    lots = _may_be_one(case_id)
    alike, unsure = _one_number(case_id, links, classes, settled, apart, withheld, lots)
    settled = settled | {row["id"] for pair in alike for row in pair}
    step = _Step(case_id, links, classes, settled, apart, serials, withheld, alike)
    step.held = answered
    found, waiting = step.pairs() if step.rows else ([], [])
    taken = {row["id"] for pair in found for row in pair} | settled
    from . import number_proof
    # What the user's answers and the rules before this one read stays, whatever is found here.
    written = {**step._ends(found), **step._ends(alike, "两本账流水号、时刻、金额都相同，一付一收"), **answered}
    _write(case_id, written)
    found = alike + found
    peers = {**dict.fromkeys(taken), **(peers or {}), **{one["id"]: other["id"] for pair in found for one, other in (pair, pair[::-1])}}
    numbered, ends, proved, backed = number_proof.folds(case_id, step.links, classes, peers, apart, serials, withheld, written)
    _write(case_id, {**ends, **written})
    taken |= {row["id"] for pair in numbered for row in pair}
    from . import mirror_named
    peers |= {**{one: None for one in taken - peers.keys()}, **{one["id"]: other["id"] for pair in numbered for one, other in (pair, pair[::-1])}}
    named, told = mirror_named.folds(case_id, step.links, classes, peers, apart, serials, withheld, {**ends, **written})
    _write(case_id, {**told, **ends, **written})
    taken |= {row["id"] for pair in named for row in pair}
    from . import mirror_whole_stretch
    peers |= {one["id"]: other["id"] for pair in named for one, other in (pair, pair[::-1])}
    read = {**told, **ends, **written}
    whole, more = mirror_whole_stretch.folds(case_id, step.links, classes, peers, apart, withheld, read, proved, backed)
    if whole:
        _write(case_id, {**more, **read})
        joined = {row["id"] for pair in whole for row in pair}
        taken |= joined
        # What waited for one of these waits for it no longer, and is asked about anew where something else may be its half.
        waiting = [pair for pair in waiting if joined.isdisjoint((pair[0]["id"], pair[1]["id"]))]
        open_again = {asked[flow_id] for flow_id in joined & asked.keys()}
        asked = {flow_id: group for flow_id, group in asked.items() if group not in open_again}
    # With what waits here already, so that a record several may belong to is asked about with all of them.
    released = _released(case_id, step.links, apart)
    waiting += _unknown(case_id, step.links, classes, taken, asked.keys() | step.asked(waiting), asked, released)
    # And what else two books may have between them, so that none of it is counted twice in silence.
    from . import mirror_couples
    more = mirror_couples.read(case_id, step.links, classes, taken, asked.keys() | step.asked(waiting), apart, proved)
    # A record that may belong to several books is open between all of them, so its one partner's book says nothing of it.
    books = defaultdict(set)
    for payer, payee in more:
        books[payer["id"]].add(payee["self_account"])
        books[payee["id"]].add(payer["self_account"])
    # So does a record that another book prints as well: the question shows that print too.
    printed = defaultdict(set)
    for flow_id, kept in classes.kept.items():
        if kept in books and flow_id != kept:
            printed[kept].add(flow_id)
    if printed:
        owners = {row["id"]: row["self_account"] for row in db.q_raw("select id,self_account from flows where case_id=? and id in (select unnest(?::bigint[]))",
                                                                     [case_id, sorted(set().union(*printed.values()))])}
        for pair in more:
            for row, other in (pair, pair[::-1]):
                books[row["id"]] |= {owners[flow_id] for flow_id in printed[other["id"]]}
    classes.coupled = {flow_id for flow_id, found in books.items() if len(found) == 1}
    waiting += more
    together = {frozenset((payer["id"], payee["id"])) for payer, payee in waiting}
    waiting += [pair for pair in unsure for ids in [(pair[0]["id"], pair[1]["id"])] if taken.isdisjoint(ids)
                and frozenset(ids) not in together and not (ids[0] in asked and asked[ids[0]] == asked.get(ids[1]))]
    waiting += _same_day(case_id, step.links, classes, taken, asked.keys() | {
        row["id"] for payer, payee in waiting for row in (payer, payee)
        if payee["id"] not in released.get(payer["id"], ()) and payer["id"] not in released.get(payee["id"], ())}, lots, released)
    if not found and not numbered and not named and not whole and not waiting:
        return [], False
    # A pair told apart may be listed twice: at once, and as what is left to either (_late).
    partners = defaultdict(set)
    for payer, payee in waiting:
        partners[payer["id"]].add(payee["id"])
        partners[payee["id"]].add(payer["id"])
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
    return ([(rule, step._read(*({**row, "cls": row["id"]} for row in pair)))
             for rule, pairs in ((RULE, found), (number_proof.CODE, numbered), (mirror_named.RULE, named), (mirror_whole_stretch.RULE, whole)) for pair in pairs], bool(doubts))


def answer(case_id, same):
    """Read what the user's answers say (_answers)."""
    if same:
        _write(case_id, _answers(case_id, same)[0])


def refused(case_id, same):
    """Whether an answer that one of these pairs is one transfer would be left waiting (_answers)."""
    return bool(_answers(case_id, same)[1])


def _answers(case_id, same):
    """Read the cards of the pairs the user judged one (``same``: (payer, payee) record pairs) as the other's account:
    on that record alone, and on the other prints of that posting that write the number alike: whichever of them is kept
    speaks for it. What the case says of the card may change later; the answer about these two records stands,
    but for an end that names another book here and is no card the other's book lists, or where the case now reads each of the two as a
    move within its own account, which is no transfer to the other book. The answer then waits.

    ({(record, role): (account, basis)} of the ends so read, the pairs that wait)."""
    links = _Links(case_id)
    # The books are here whether or not anything says whose a card is.
    own = links.own or set().union(*_books(case_id).values())
    numbers = mirror_relations.one_book(case_id)
    book = lambda number: numbers.get(number, number)
    from . import scoped_flows
    ids = sorted({flow_id for pair in same for flow_id in pair})
    rows = {row["id"]: row for row in db.q_raw(f"""select f.id,f.payer_account,f.payee_account,f.self_account,f.raw_self_account,
            coalesce(nullif(e.endpoint_card,''),nullif(e.endpoint_account,''),
                case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end) number
        from {scoped_flows.among(case_id, ids)} f left join (select * from resolved_endpoints
            where case_id=? and flow_id in (select unnest(?::bigint[]))) e on e.flow_id=f.id
          and e.role=case when f.self_account=f.payer_account then 'payee' else 'payer' end where f.case_id=?""", [case_id, ids, case_id])}
    inside = {row["flow_id"] for row in db.q_raw(
        "select flow_id from own_transfers where case_id=? and flow_id in (select unnest(?::bigint[]))", [case_id, ids])}
    # A card that only a list ties to an account is no longer that account's for a row the user told apart from its receipt.
    released = _released(case_id, links, [pair for pair, fact in mirror_pairs._standing_facts(case_id)[0].items() if fact[0] == "separate"]
                         ) if links.declared.keys() - links.printed.keys() else {}
    ends, waiting = {}, []
    for payer_id, payee_id in same:
        payer, payee = rows.get(payer_id), rows.get(payee_id)
        if not payer or not payee or payer["self_account"] == payee["self_account"]:
            continue
        # Not where both write one number: a card of the two accounts.
        if (inside >= {payer_id, payee_id}
                and len({account_keys.spelling_key(row["number"]) or row["number"] for row in (payer, payee)}) == 2):
            waiting.append((payer_id, payee_id))
            continue
        off = [(row, other, role) for row, other, role in ((payer, payee, "payee"), (payee, payer, "payer"))
               if row[role + "_account"] != other["self_account"]]
        # The number of a card the other's book lists beside its own account is asked about, whoever else has it (_UNKNOWN).
        tied = [other["self_account"] in links.of(card) | links.listed.get(card, set()) or row["id"] in released
                for row, other, _ in off for card in [_whole(row["number"])]]
        # Nor is another number of the very book the other row stands in another book.
        if any(not known and row[role + "_account"] in own and book(row[role + "_account"]) != book(other["self_account"])
               for known, (row, other, role) in zip(tied, off)):
            waiting.append((payer_id, payee_id))
            continue
        for row, other, role in off:
            ends[row["id"], role] = other["self_account"], (
                f"按用户认定同一笔，{row['number'] or '未写明的对方'} 认定为账号 {other['raw_self_account']}（认定）")
    for flow_id, print_id, own_account in _prints(case_id, {flow_id for flow_id, _ in ends}):
        for role in ("payer", "payee"):
            if (end := ends.get((flow_id, role))) and end[0] != own_account:
                ends.setdefault((print_id, role), end)
    return ends, waiting


def _prints(case_id, ids):
    """[(record, another print of its posting that writes the same number for the other end, that print's own account)] for
    the records ``ids``."""
    prints = [(row["one"], row["other"]) for row in db.q_raw("""select a.flow_id one,b.flow_id other from same_side_folds a
            join same_side_folds b on b.case_id=a.case_id and b.kept_id=a.kept_id and b.flow_id<>a.flow_id
            where a.case_id=? and a.flow_id in (select unnest(?::bigint[])) order by one,other""", [case_id, sorted(ids)])] if ids else []
    if not prints:
        return []
    from . import scoped_flows
    rows = {row["id"]: (account_keys.spelling_key(row["number"]) or row["number"], row["self_account"]) for row in db.q_raw(
        f"""select id,self_account,coalesce(if(self_account=payer_account,raw_payee_account,raw_payer_account),'') number
            from {scoped_flows.among(case_id, {flow_id for pair in prints for flow_id in pair})} where case_id=?""", [case_id])}
    return [(one, other, rows[other][1]) for one, other in prints if one in rows and other in rows and rows[one][0] == rows[other][0]]


def _near(one, other):
    """Whether two clocks may stand within TOLERANCE, a whole minute being read as any second of it."""
    whole = any(not row["clock"].second and not row["clock"].microsecond for row in (one, other))
    return abs(one["clock"] - other["clock"]) <= mirror_pairs.TOLERANCE + timedelta(seconds=59 if whole else 0)


def rivals(case_id, same):
    """{frozenset of the two records: records that contradict the user's answer that they are one}, of ``same`` pairs: a
    row of another book, whose the number one of the two writes may as well be, that books the same payment and names the
    paying book back. A number nothing here explains, a blank included, may be any book's, but for one whose holder the
    written name is not; what a masked one shows must fit. A row that another payment names outright is that payment's.
    More files alone say nothing against an answer."""
    if not same:
        return {}
    from . import scoped_flows
    columns = """f.id,f.self_account own,f.raw_self_account raw_own,f.self_name,f.self_account=f.payer_account paying,f.amount,f.currency,
        coalesce(f.trade_time_utc,f.trade_time) clock,case when f.self_account=f.payer_account then f.payee_account else f.payer_account end other,
        case when f.self_account=f.payer_account then f.payee_name else f.payer_name end other_name,
        case when f.self_account=f.payer_account then f.payer_name else f.payee_name end own_name,
        case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end number"""
    judged = sorted({flow_id for pair in same for flow_id in pair})
    rows = {row["id"]: row for row in db.q_raw(
        f"select {columns} from {scoped_flows.among(case_id, judged)} f where f.case_id=?", [case_id])}
    pairs = [(rows[one], rows[other]) for pair in same for one, other in (pair, pair[::-1])
             if one in rows and other in rows and rows[one]["clock"] is not None]
    if not pairs:
        return {}
    wanted = sorted({(row["amount"], row["currency"], not row["paying"], row["clock"]) for row, _ in pairs})
    beside = defaultdict(list)
    near = db.q_raw(f"""with asked as materialized (select unnest(?::decimal(38,2)[]) amount,unnest(?::varchar[]) currency,
                unnest(?::boolean[]) paying,unnest(?::timestamp[]) clock)
        select distinct f.* from (select {columns} from ledger_key_flows f where f.case_id=? and f.self_account<>'') f join asked a
            on a.amount=f.amount and a.currency=f.currency and a.paying=f.paying and f.clock between a.clock-{_AROUND} and a.clock+{_AROUND}
        where f.id not in (select unnest(?::bigint[]))""", [*map(list, zip(*wanted)), case_id, judged])
    kept = {row["flow_id"]: row["kept_id"] for row in db.q_raw(
        "select flow_id,kept_id from same_side_folds where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, sorted({*judged, *(row["id"] for row in near)})])}
    answered = {kept.get(flow_id, flow_id) for flow_id in judged}
    for row in near:
        if kept.get(row["id"], row["id"]) in answered:
            continue  # Another print of the very payment or receipt.
        beside[row["amount"], row["currency"], row["paying"], row["clock"].replace(second=0, microsecond=0)].append(row)
    if not beside:
        return {}
    links = _Links(case_id)
    books = links.books or _books(case_id)
    keyed = links.keyed or defaultdict(set)
    tied, found = links.pairs(), defaultdict(set)

    def around(row, paying):
        minute = row["clock"].replace(second=0, microsecond=0)
        return [one for step in range(-3, 4) for one in beside.get(
            (row["amount"], row["currency"], paying, minute + timedelta(minutes=step)), ()) if _near(row, one)]

    def names(row, book, raw):
        return row["other"] == book or row["number"] == raw or book in links.of(_whole(row["number"]))

    def may_be(one, row):
        """Whether the number ``one`` writes may be the book of ``row``."""
        number, key = one["number"], _whole(one["number"])
        if held := books.get(number, set()) | keyed.get(key, set()) | links.of(key):
            return row["own"] in held
        if key in links.known:
            return False
        if one["other_name"] and _strange(one["other_name"], _holders(
                (row["self_name"], row["own_name"], *links.holders(row["own"])))):
            return False
        partial = account_keys.partial_number(number)
        return not partial or any(partial[2](shown) for shown in (
            _whole(row["raw_own"]), *(card for card, account in tied if account == row["own"])) if shown)

    for one, other in pairs:
        for row in around(one, not one["paying"]):
            if row["own"] in (one["own"], other["own"]) or not names(row, one["own"], one["raw_own"]) or not may_be(one, row):
                continue
            payments = [near for near in around(row, one["paying"]) if near["own"] == one["own"] and names(near, row["own"], row["raw_own"])]
            receipts = [near for near in around(one, row["paying"]) if near["own"] == row["own"] and names(near, one["own"], one["raw_own"])]
            if len(payments) < len(receipts):
                found[frozenset((one["id"], other["id"]))].add(row["id"])
    return dict(found)
