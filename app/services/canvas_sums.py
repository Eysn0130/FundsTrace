"""The sums of an answer about the books, as the canvas counts them, over the records an answer is about.

The snapshot says which records those are, who stands on either side and which of them something decides about.
How a payment both ledgers state is counted, which relation it is counted on and how many groups are undecided is
asked of the functions the canvas draws from, in a read of the case at the snapshot's own revision.
"""
from collections import Counter, defaultdict
import contextlib
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
import hashlib
import re
import unicodedata

from .. import account_keys, counterparty, db, funds_projection
from ..evidence_resolution import _whole_number  # 8888 may be anyone's.

TABLES = {
    # The two ends the canvas draws each record between.
    "flow_sides": "create table flow_sides (flow_no bigint not null primary key, payer_key varchar, payee_key varchar, decided boolean not null)",
    # An end as a person knows it: `party` holds together the ends that are one account written alike.
    "parties": """create table parties (key varchar not null primary key, party varchar not null, label varchar not null,
        account varchar, own boolean not null, several boolean not null)""",
    # The names records write for an end, as written and ('' for a placeholder) as read. What one record leaves out
    # they tell (`known`) of a `whole` number, which is one account, and of any other end that has one name only.
    # `other` is a name plainly not the one the account is called by.
    "party_names": """create table party_names (key varchar not null, written varchar not null, name varchar not null, number varchar,
        whole boolean not null, known boolean not null, records bigint not null, own boolean not null, other boolean not null)""",
    # Of an account the asked person's name is written with, whose the records of each other name are (`ask`).
    "asked_names": """create table asked_names (asked varchar not null, key varchar not null, written varchar not null, name varchar not null,
        state varchar not null, label varchar not null)""",
    # The endpoint is the case's key. A display group can contain several of those.
    "party_numbers": "create table party_numbers (party varchar not null, number varchar not null, endpoint varchar not null)",
    "own_cards": "create table own_cards (endpoint varchar not null, number varchar not null)",
    # Ends without an account in records of no one's ledger, by a name that may be the own side's: the account may be its or not.
    "own_alike": "create table own_alike (key varchar not null)",
    # Records whose original states the day alone; filled when hours are first asked for (canvas_flows).
    "clockless": "create table clockless (flow_no bigint not null)",
}

# Whether a side is the ledger's own account, and the name the record gives it: the holder's, where it is.
_OWN = {side: f"(not starts_with(s.{side}_key,'{counterparty.LEAF_PREFIX}') and (l.way='{way}' or s.payer_key=s.payee_key and l.way is not null))"
        for side, way in (("payer", "出"), ("payee", "入"))}
_WRITTEN = {side: f"trim(coalesce(case when {own} then nullif(trim(l.own_name),'') end,l.{side}_name,''))" for side, own in _OWN.items()}

# Both sides of each record as the canvas draws them, whichever account's ledger it was written in. Who a side is
# goes by the case's own reading of the accounts (TABLES), what it is called by the record itself. Written out once:
# every question reads it several times over.
ROWS = f"""create table sided_rows as with named as (
    select l.*, coalesce(nullif(trim(own_name),''),nullif(trim(own_account),''),'本方') own_label,
        coalesce(nullif(trim(peer_name),''),nullif(trim(peer_account),''),'未写对方') peer_label,
        {_WRITTEN['payer']} payer_written, {_WRITTEN['payee']} payee_written,
        s.payer_key, s.payee_key, s.decided, a.party payer_party, b.party payee_party,
        coalesce(a.own,false) payer_own, coalesce(b.own,false) payee_own,
        coalesce(a.several,false) payer_several, coalesce(b.several,false) payee_several,
        case when s.payer_key is null then '未写对方'
            when a.own then case when (s.payer_key,{_WRITTEN['payer']}) in (select key,written from party_names where other) then {_WRITTEN['payer']} else a.label end
            else coalesce(nullif(trim(l.payer_name),''),case when a.several then a.label||'等多个户名' else a.label end) end one_payer,
        case when s.payee_key is null then '未写对方'
            when b.own then case when (s.payee_key,{_WRITTEN['payee']}) in (select key,written from party_names where other) then {_WRITTEN['payee']} else b.label end
            else coalesce(nullif(trim(l.payee_name),''),case when b.several then b.label||'等多个户名' else b.label end) end one_payee
    from ledger_rows l left join flow_sides s on s.flow_no=l.flow_no
        left join parties a on a.key=s.payer_key left join parties b on b.key=s.payee_key)
    select n.*, strftime(n."time",'%Y-%m') "month",
    true match_payee,  -- Turned off by canvas_flows._ending to identify a receipt selection.
    case when payer_own and payee_own then '内' when payer_own then '出' when payee_own then '入'
        when payer_key in (select key from own_alike) or payee_key in (select key from own_alike) then '名'
        when payer_key is not null or payee_key is not null then '外' end kind,
    case when payer_key is not null or payee_key is not null then one_payer end payer_label,
    case when payer_key is not null or payee_key is not null then one_payee end payee_label,
    exists(select 1 from pending_members p where p.flow_no=n.flow_no) pending
from named n order by flow_no"""


@dataclass(frozen=True)
class Edge:
    label: str | None
    payer: str | None
    payee: str | None
    currency: str
    count: int
    amount: Decimal | None  # None where a record's own amount could not be read.
    joined: int = 0  # Of payments written in two currencies, those counted under the other one.
    rest: int | None = None  # The payer's record, where this is only what no receipt of the payment covers: a fee, a part.


def load(connection, insert, registered):
    """Fill the tables of who the ends are from the snapshot's own rows, and the names the case's accounts are `registered` under."""
    import pandas as pd
    sides = " union all ".join(f"""select s.{side}_key key,trim(coalesce(l.{side}_account,'')) number,{_WRITTEN[side]} name,coalesce({_OWN[side]},false) own
            from flow_sides s join ledger_rows l using(flow_no) where s.{side}_key is not null""" for side in _OWN)
    seen = [(key, number, name if counterparty.given(name, name=True) else "", own, count, name) for key, number, name, own, count in
            connection.execute(f"select *,count(*) from ({sides}) group by all order by all").fetchall()]
    parties, names, numbers = _parties(seen, registered)
    nameless = {row[0] for row in connection.execute("""select distinct unnest([payer_key,payee_key]) key from flow_sides join ledger_rows using(flow_no)
        where way is null""").fetchall() if row[0] and row[0].startswith(counterparty.LEAF_PREFIX)}
    held = {name for _, _, name, own, *_ in seen if own and name} if nameless else ()
    alike = sorted({key for key, _, name, *_ in seen if key in nameless and name and any(_same(name, one) for one in held)})
    for table, columns, rows in (("parties", ["key", "party", "label", "account", "own", "several"], parties),
                                 ("party_names", ["key", "written", "name", "number", "whole", "known", "records", "own", "other"], names),
                                 ("party_numbers", ["party", "number", "endpoint"], numbers), ("own_alike", ["key"], alike)):
        for start in range(0, len(rows), 8192):
            insert(connection, table, pd.DataFrame(rows[start:start + 8192], columns=columns, dtype=object))
    connection.execute(ROWS)
    connection.execute("""insert into own_cards
        select distinct case way when '出' then payer_key when '入' then payee_key end endpoint, own_card
        from sided_rows where nullif(own_card,'') is not null and endpoint is not null order by all""")
    # Every way a side is written, once.
    for side in ("payer", "payee"):
        connection.execute(f"create table {side}_names as select distinct {side}_name,{side}_party,way,own_name,own_card from sided_rows order by all")


# The account as written or a posting's own card. Never infer an endpoint from a display name.
ENDPOINTS = "select endpoint from party_numbers where number=? union select endpoint from own_cards where number=?"


def identifiers(connection, value):
    """Up to two distinct endpoints. Two suffice to know the number needs a narrower scope."""
    return connection.execute(ENDPOINTS + " limit 2", [value, value]).fetchall()


class AccountNumber(str):
    """An account or card explicitly identified as such in this question, even if it is short."""


def account_number(value):
    """An explicit role or a whole numeric identifier survives withdrawal of the last supporting original."""
    return isinstance(value, AccountNumber) or value.isdecimal() and _whole_number(value)


# For name searches only: all of it where the case has it, else a part.
LIKE = ("case when exists(select 1 from party_names where lower(name)=lower(?)) then lower(trim(coalesce({0},'')))=lower(?) "
        "else contains(lower(coalesce({0},'')),lower(?)) end")


def _whole(key, numbers):
    """The whole number an end stands for, or None: one account, whoever its records name. An account under another
    (`fte_`) is keyed by no number, and goes by the only whole one its records write."""
    if _whole_number(key):
        return account_keys.spelling_key(key)
    written = {account_keys.spelling_key(number) for number in numbers if _whole_number(number)}
    return written.pop() if key.startswith("fte_") and len(written) == 1 else None


# How a business of so few characters ends that no person's name does.
_TRADE = re.compile("(?:公司|商行|商店|商铺|超市|药店|饭店|酒店)$")


@lru_cache(maxsize=65536)
def _plain(name):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", name)).casefold()


def _same(one, other):
    """Whether two names written for one account may be one person: left blank, starred over, spaced or typed in
    another width, or one short for the other. 张三 is not short for 张三丰."""
    one, other = _plain(one), _plain(other)
    if not one or not other or one == other:
        return True
    if "*" in one and "*" in other:
        ends = [(re.split(r"\*+", name)[0], re.split(r"\*+", name)[-1]) for name in (one, other)]
        (head, tail), (first, last) = ends
        return (head.startswith(first) or first.startswith(head)) and (tail.endswith(last) or last.endswith(tail))
    if "*" in one or "*" in other:
        starred, plain = (one, other) if "*" in one else (other, one)
        # 张* is a person's name with a character hidden, not every firm whose name begins with 张.
        return (len(starred) > 4 or len(plain) <= 4) and bool(
            re.fullmatch(".+".join(map(re.escape, re.split(r"\*+", starred))), plain))
    short, whole = sorted((one, other), key=len)
    return len(short) > 1 and short in whole and (not re.fullmatch("[一-鿿·]{2,4}", whole) or bool(_TRADE.search(whole)))


def ask(connection, person):
    """Sort the other names written for the accounts this person's name is written with (`asked_names`): 'named' as
    asked, 'same' where it may be the same person, 'other' where it is plainly another, and 'unsure' where it may be
    either; 'short' is every other name on a number that is short or masked, and so no one's in particular. An own
    account is its holder's: what fits that name is no one else's. A number the case holds for two accounts stays two:
    what the second has under other names is never the asked person's, and is told of.
    For an identifier return its endpoints instead, even if a name includes the exact text."""
    ends = identifiers(connection, person)
    if ends or account_number(person):
        return ends
    if connection.execute("select 1 from asked_names where asked=? limit 1", [person]).fetchone():
        return
    accounts = defaultdict(lambda: defaultdict(list))
    if _plain(person).strip("*"):
        for whole, number, key, known, *row in connection.execute(f"""select n.whole,coalesce(n.number,n.key),n.key,n.known,n.written,n.name,n.name<>'' and {LIKE.format('n.name')},
                    p.own,p.label,n.records from party_names n join parties p using(key)
                where (n.whole,coalesce(n.number,n.key)) in (select whole,coalesce(number,key) from party_names where name<>'' and {LIKE.format('name')}) order by all""", [person] * 6).fetchall():
            accounts[whole, number][key].append((*row, known))
    rows = [(person, "", "", "", "none", "")]
    for (whole, _), keys in accounts.items():
        asked = {name for written in keys.values() for _, name, named, *_ in written if named}
        for key, written in keys.items():
            if not whole:
                # The one name of such an end stands for the records that write none, not for those that write another.
                only = any(named and known for _, _, named, *_, known in written)
                rows += [(person, key, as_written, name, "named" if named or only and not name else "short", "")
                         for as_written, name, named, *_ in written]
                continue
            mine = [name for _, name, named, *_ in written if named]
            fits = {name: any(_same(name, one) for one in mine or asked) for _, name, named, *_ in written if not named}
            # Two full names that both fit 钱* are not both that person.
            full = [name for name, fit in fits.items() if fit and name and "*" not in _plain(name)]
            others = {name for name, fit in fits.items() if not fit} | {name for name in full if not all(_same(name, one) for one in full)}
            _, _, _, own, called, *_ = written[0]
            found = any(_same(called, one) for one in mine)
            states, counts = {}, Counter()
            for _, name, named, _, _, records, _ in written:
                if named:
                    states[name] = "named"
                elif not fits[name]:
                    states[name] = "other"
                elif own and found and _same(name, called) or mine and name not in others and not any(_same(name, one) for one in others):
                    states[name] = "same"
                else:
                    states[name] = "unsure"
                if name and states[name] in ("named", "same"):
                    counts[name] += records
            plain = Counter({name: counts[name] for name in mine if "*" not in _plain(name)})
            label = _called(plain or counts, called if found else None) if mine else ""
            rows += [(person, key, as_written, name, states[name], label) for as_written, name, *_ in written]
    connection.execute("insert into asked_names select " + ",".join(["unnest(?::varchar[])"] * 6), [list(column) for column in zip(*rows)])


def _called(names, registered):
    """What one account is called: the name written out rather than starred; of several, or none, the one it is
    registered under, else the one most records write."""
    out = [name for name in names if not re.search("[*＊]", name)]
    if len(out) != 1 and registered and not re.search("[*＊]", registered):
        return registered
    return min(out or names, key=lambda name: (-names[name], name))


def _parties(seen, registered):
    """Ends that are one party: one account as the case resolved it, and one number written with one name, or with
    one name and none where the number is a whole one.

    A number the banks were not named for is resolved apart in each ledger, so that the two ends of one transfer
    between the case's own accounts would seem to be four."""
    parent = {}

    def top(key):
        while parent.setdefault(key, key) != key:
            parent[key] = key = parent[parent[key]]
        return key

    def join(keys):
        first, *rest = map(top, keys)
        for one in rest:
            low, high = sorted((top(first), top(one)))
            parent[high] = low

    written = defaultdict(lambda: defaultdict(set))
    for key, number, name, *_ in seen:
        if key.startswith(counterparty.LEAF_PREFIX):
            # Known by name alone, under whichever own account.
            join((key, f"{counterparty.LEAF_PREFIX}\x1f{name}"))
        else:
            top(key)
            if re.fullmatch(r"[0-9A-Za-z-]+", number):
                written[number][name].add(key)
    for number, names in written.items():
        if len(names.keys() - {""}) < 2 and _whole_number(number):
            join(set().union(*names.values()))
        else:
            for name, keys in names.items():
                if name:
                    join(keys)
    groups = defaultdict(lambda: {"names": Counter(), "own_names": Counter(), "numbers": set(), "own_numbers": set(), "keys": set(), "own": False})
    alone, numbered = defaultdict(Counter), defaultdict(set)
    for key, number, name, own, count, as_written in seen:
        group = groups[top(key)]
        alone[key][as_written, name] += count
        numbered[key].add(number)
        group["keys"].add(key)
        group["own"] |= own
        if name:
            group["names"][name] += count
            if own:
                group["own_names"][name] += count
        if number and not key.startswith(counterparty.LEAF_PREFIX):
            group["numbers"].add(number)
            if own:
                group["own_numbers"].add(number)
    parties, known, numbers = [], [], []
    for party, group in groups.items():
        names, accounts = group["own_names"] or group["names"], group["own_numbers"] or group["numbers"]
        account = min(accounts, default=None)
        whole = {key: number for key in sorted(group["keys"]) if (number := _whole(key, numbered[key]))}
        if whole and names:
            label = _called(names, next((registered[key] for key in whole if key in registered), None))
            if re.search("[*＊]", label):
                # The own ledger stars its holder, and another ledger writes the name out.
                label = _called(Counter({name: n for name, n in group["names"].items() if _same(label, name)}), None)
        else:
            label = "、".join(sorted(names)[:2]) if group["own"] and names else min(names, default=account or "未写对方")
        several = len(names) > 1 and not (group["own"] and not whole) and not all(_same(label, name) for name in names)
        for key in sorted(group["keys"]):
            parties.append((key, party, label, account, group["own"], several))
            only = len(names) == 1
            # The one name of an end that has only one stands for it wherever it is written.
            pairs = dict.fromkeys([*alone[key], *((name, name) for name in names if only and key not in whole)])
            number = whole.get(key) or (None if key.startswith(counterparty.LEAF_PREFIX) else min(numbered[key] - {""}, default=None))
            known += [(key, *pair, number, key in whole, key in whole or only and pair[1] in ("", *names), alone[key][pair], pair[1] in group["own_names"],
                       key in whole and bool(names) and not _same(pair[1], label)) for pair in sorted(pairs)]
            if not key.startswith(counterparty.LEAF_PREFIX):
                numbers += [(party, number, key) for number in sorted(numbered[key] - {""})]
    return parties, known, numbers


class Moved(Exception):
    """The case has changed since the snapshot."""


def _at(snap):
    from .. import analysis_snapshot
    if analysis_snapshot.revision(snap.case_id) != snap.revision:
        raise Moved


def edges(snap, where="true", params=(), label=None):
    """What the canvas counts for the records `where` chooses, by relation and currency, and by the column `label` too.

    A record nothing decides about is a payment of its own, as written, whatever is chosen with it (`totals` of
    funds_projection.cte, which also says which those are). A large case holds little else, and they are added up
    where they lie. The rest are folded by the canvas's own query, with the ends the snapshot of this very revision
    has for them; a payment then stands under the label of the record the canvas shows for it."""
    from .. import analysis_snapshot
    from . import case_database
    by = f'"{label}"' if label else "null::varchar"
    with analysis_snapshot.case_read_snapshot(snap.case_id):
        case_database.give_way(snap.case_id)
        _at(snap)
        rows = snap.connection.execute(f"""select {by} label,payer_key,payee_key,coalesce(currency,'') currency,count(*),count(amount),sum(amount),0 joined,null::bigint rest
            from sided_rows base where ({where}) and not decided group by all order by all""", params).fetchall()
        shared = snap.connection.execute(f"""select flow_no,payer_key,payee_key,amount::varchar,currency,{by}
            from sided_rows base where ({where}) and decided order by flow_no""", params).fetchall()
        if shared:
            flows, payers, payees, amounts, currencies, labels = map(list, zip(*shared))
            source = """select ?::bigint case_id,unnest(?::bigint[]) id,unnest(?::varchar[]) payer_account,unnest(?::varchar[]) payee_account,
                unnest(?::varchar[])::decimal(18,2) amount,unnest(?::varchar[]) currency,null::decimal(18,2) balance"""
            rows += [tuple(row.values()) for row in db.q_raw(funds_projection.totals_cte(source) + """
                select l.label,payer_account,payee_account,coalesce(currency,'') currency,count(*) filter(where not fact_joined) cnt,count(amount) filter(where not fact_joined) known,sum(amount) amount,
                    count(*) filter(where fact_joined and not fact_rest) joined,case when fact_rest then id end rest
                from ordinary_facts f join (select unnest(?::bigint[]) flow,unnest(?::varchar[]) label) l on l.flow=f.id
                group by all order by all""", [snap.case_id, flows, payers, payees, amounts, currencies, flows, labels])]
    sums = {}
    for *key, count, known, amount, joined, rest in rows:
        before = sums.get((*key, rest), (0, Decimal(0), 0))
        sums[*key, rest] = before[0] + count, None if before[1] is None or known < count else before[1] + amount, before[2] + joined
    return [Edge(*key, *found, rest) for (*key, rest), found in sums.items()]


def drawn(snap, canvas_id):
    """The records the canvas holds now. What a canvas holds is no part of the case's revision."""
    from . import case_database
    with case_database.committed(snap.case_id):
        return {row["flow_id"] for row in db.q_raw(
            "select flow_id from tracked_flows where case_id=? and canvas_id=?", [snap.case_id, canvas_id])}


def undecided(snap, payments):
    """How many groups are undecided among these payments, each given as its records: the canvas's own reading."""
    from .. import analysis_snapshot
    from . import case_database
    with analysis_snapshot.case_read_snapshot(snap.case_id):
        case_database.give_way(snap.case_id)
        _at(snap)
        key = hashlib.sha256(repr(payments).encode()).digest()
        if key not in snap.kept:
            snap.kept[key] = funds_projection.undecided_among(snap.case_id, [payments])[0]
        return snap.kept[key]


@contextlib.contextmanager
def _questions(snap):
    """The case's open questions (``confirmed_totals.Reading``) at the revision of the snapshot, waiting for no writer."""
    from .. import analysis_snapshot, confirmed_totals
    from . import case_database
    with analysis_snapshot.case_read_snapshot(snap.case_id):
        case_database.give_way(snap.case_id)
        _at(snap)
        yield confirmed_totals.Reading(snap.case_id)


def open_part(snap, flows, back, ending, account):
    """``confirmed_totals.state``, and what may fall away of the sum of these records: ``{currency: (payments, amount)}``.
    Each picks among the records of payments in question. ``flows``: those the answer counts. ``back``: those that went the
    other way between the same ends. ``ending``: of the first, those counted only as far as they reached the payee; of a
    payment two books write in two amounts the payer's row then falls away. ``account``: the sum is of one party's own, so
    a record whose direction or party is asked is open too."""
    from .. import confirmed_totals
    with _questions(snap) as read:
        if read.state != "settled" or not read.questions.fact_of:
            return read.state, {}
        known = sorted(read.questions.fact_of)
        chosen = flows(known)
        facts, turned, reached = (confirmed_totals.among(read, some) for some in (chosen, back(known), ending(chosen)))
        return read.state, read.questions.open_part(facts, facts | turned, account, reached)


def open_parts(snap, chosen, beside, reached=False, *, ending=None):
    """``open_part`` of several sums that stand beside each other, each one party's own: ``(state, {sum: its part}, asked)``.
    ``chosen`` names of the records of payments in question those of each sum: ``{sum: records}``, and ``beside`` those that
    count in none of them and may yet be one payment with one that does. ``reached``: the sums are
    of what somebody was paid. Otherwise ``ending`` picks just the records selected by destination.
    ``asked``: ``{record: (payment, field)}`` of the counted records with a question of their own,
    whose answer may take them to another of the sums."""
    from .. import confirmed_totals, source_ledger
    with _questions(snap) as read:
        if read.state != "settled" or not read.questions.fact_of:
            return read.state, {}, {}
        known = sorted(read.questions.fact_of)
        selected = chosen(known)
        sums = {name: confirmed_totals.among(read, flows) for name, flows in selected.items()}
        received = (confirmed_totals.among(read, ending([flow for rows in selected.values() for flow in rows]))
                    if ending and not reached else frozenset())
        every = confirmed_totals.among(read, beside(known)).union(*sums.values())
        parts = {name: read.questions.open_part(facts, every, True, facts if reached else facts & received) for name, facts in sums.items()}
        if "asked" not in snap.kept:
            questions = source_ledger.open_questions(snap.case_id)
            fields = dict.fromkeys(source_ledger.directions_asked_elsewhere(snap.case_id, questions), "direction")
            snap.kept["asked"] = {**fields, **{int(one["flow_id"]): one["field"] for one in questions if one["state"] == "counted"}}
        return read.state, parts, {flow: (read.questions.fact_of[flow], name) for flow, name in snap.kept["asked"].items() if flow in read.questions.fact_of}


def waiting(snap):
    """The original rows that count nowhere because their direction is open, as the case's page lists them."""
    from .. import source_ledger
    with _questions(snap):
        return source_ledger.open_rows(snap.case_id)
