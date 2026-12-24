"""The sums of an answer about the books, as the canvas counts them, over the records an answer is about.

The snapshot says which records those are, who stands on either side and which of them something decides about.
How a payment both ledgers state is counted, which relation it is counted on and how many groups are undecided is
asked of the functions the canvas draws from, in a read of the case at the snapshot's own revision.
"""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import re

from .. import counterparty, db, funds_projection

FULL = "[0-9]{10,}"  # A whole number, as account_keys reads one. 8888 may be anyone's.
TABLES = {
    # The two ends the canvas draws each record between.
    "flow_sides": "create table flow_sides (flow_no bigint not null primary key, payer_key varchar, payee_key varchar, decided boolean not null)",
    # An end as a person knows it: `party` holds together the ends that are one account written alike.
    "parties": """create table parties (key varchar not null primary key, party varchar not null, label varchar not null,
        name varchar, account varchar, own boolean not null)""",
    "party_numbers": "create table party_numbers (party varchar not null, number varchar not null)",
}

# Both sides of each record as the canvas draws them, whichever account's ledger it was written in. Who a side is
# goes by the case's own reading of the accounts (TABLES), what it is called by the record itself. Written out once:
# every question reads it several times over.
ROWS = """create table sided_rows as with named as (
    select l.*, coalesce(nullif(trim(own_name),''),nullif(trim(own_account),''),'本方') own_label,
        coalesce(nullif(trim(peer_name),''),nullif(trim(peer_account),''),'未写对方') peer_label,
        s.payer_key, s.payee_key, s.decided, a.party payer_party, b.party payee_party,
        coalesce(a.own,false) payer_own, coalesce(b.own,false) payee_own,
        case when s.payer_key is null then '未写对方' when a.own then a.label else coalesce(nullif(trim(l.payer_name),''),a.label) end one_payer,
        case when s.payee_key is null then '未写对方' when b.own then b.label else coalesce(nullif(trim(l.payee_name),''),b.label) end one_payee
    from ledger_rows l left join flow_sides s on s.flow_no=l.flow_no
        left join parties a on a.key=s.payer_key left join parties b on b.key=s.payee_key)
    select n.*, strftime(n."time",'%Y-%m') "month",
    case when payer_own and payee_own then '内' when payer_own then '出' when payee_own then '入'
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


def load(connection, insert):
    """Fill the tables of who the ends are from the snapshot's own rows."""
    import pandas as pd
    sides = " union all ".join(f"""select s.{side}_key key,trim(coalesce(l.{side}_account,'')) number,l.{side}_name written,l.own_name,
            not starts_with(s.{side}_key,'{counterparty.LEAF_PREFIX}') and (l.way='{way}' or s.payer_key=s.payee_key and l.way is not null) own
            from flow_sides s join ledger_rows l using(flow_no) where s.{side}_key is not null"""
                              for side, way in (("payer", "出"), ("payee", "入")))
    seen = [(key, number, name if counterparty.given(name, name=True) else "", own) for key, number, name, own in connection.execute(
        f"""select distinct key,number,trim(coalesce(case when own then nullif(trim(own_name),'') end,written,'')) name,coalesce(own,false) own
            from ({sides}) order by all""").fetchall()]
    parties, numbers = _parties(seen)
    for table, columns, rows in (("parties", ["key", "party", "label", "name", "account", "own"], parties),
                                 ("party_numbers", ["party", "number"], numbers)):
        for start in range(0, len(rows), 8192):
            insert(connection, table, pd.DataFrame(rows[start:start + 8192], columns=columns, dtype=object))
    connection.execute(ROWS)
    # Every way a side is written, once.
    for side in ("payer", "payee"):
        connection.execute(f"create table {side}_names as select distinct {side}_name,{side}_party,way,own_name,own_card from sided_rows order by all")


def _parties(seen):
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
    for key, number, name, _ in seen:
        if key.startswith(counterparty.LEAF_PREFIX):
            # Known by name alone, under whichever own account.
            join((key, f"{counterparty.LEAF_PREFIX}\x1f{name}"))
        else:
            top(key)
            if re.fullmatch(r"[0-9A-Za-z-]+", number):
                written[number][name].add(key)
    for number, names in written.items():
        if len(names.keys() - {""}) < 2 and re.fullmatch(FULL, number):
            join(set().union(*names.values()))
        else:
            for name, keys in names.items():
                if name:
                    join(keys)
    groups = defaultdict(lambda: {"names": set(), "own_names": set(), "numbers": set(), "own_numbers": set(), "keys": set(), "own": False})
    for key, number, name, own in seen:
        group = groups[top(key)]
        group["keys"].add(key)
        group["own"] |= own
        for kind, value in (("names", name), ("numbers", "" if key.startswith(counterparty.LEAF_PREFIX) else number)):
            if value:
                group[kind].add(value)
                if own:
                    group["own_" + kind].add(value)
    parties, numbers = [], []
    for party, group in groups.items():
        names, accounts = group["own_names"] or group["names"], group["own_numbers"] or group["numbers"]
        account = min(accounts, default=None)
        label = "、".join(sorted(names)[:2]) if group["own"] and names else min(names, default=account or "未写对方")
        parties += [(key, party, label, next(iter(names)) if len(names) == 1 else None, account, group["own"]) for key in sorted(group["keys"])]
        numbers += [(party, number) for number in sorted(group["numbers"])]
    return parties, numbers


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
    by = f'"{label}"' if label else "null::varchar"
    with analysis_snapshot.case_read_snapshot(snap.case_id):
        _at(snap)
        rows = snap.connection.execute(f"""select {by} label,payer_key,payee_key,coalesce(currency,'') currency,count(*),count(amount),sum(amount)
            from sided_rows base where ({where}) and not decided group by all order by all""", params).fetchall()
        shared = snap.connection.execute(f"""select flow_no,payer_key,payee_key,amount::varchar,currency,{by}
            from sided_rows base where ({where}) and decided order by flow_no""", params).fetchall()
        if shared:
            flows, payers, payees, amounts, currencies, labels = map(list, zip(*shared))
            source = """select ?::bigint case_id,unnest(?::bigint[]) id,unnest(?::varchar[]) payer_account,unnest(?::varchar[]) payee_account,
                unnest(?::varchar[])::decimal(18,2) amount,unnest(?::varchar[]) currency,null::decimal(18,2) balance"""
            rows += [tuple(row.values()) for row in db.q_raw(funds_projection.totals_cte(source) + """
                select l.label,payer_account,payee_account,coalesce(currency,'') currency,count(*) cnt,count(amount) known,sum(amount) amount
                from ordinary_facts f join (select unnest(?::bigint[]) flow,unnest(?::varchar[]) label) l on l.flow=f.id
                group by all order by all""", [snap.case_id, flows, payers, payees, amounts, currencies, flows, labels])]
    sums = {}
    for *key, count, known, amount in rows:
        before = sums.get(tuple(key), (0, Decimal(0)))
        sums[tuple(key)] = before[0] + count, None if before[1] is None or known < count else before[1] + amount
    return [Edge(*key, count, amount) for key, (count, amount) in sums.items()]


def drawn(snap, canvas_id):
    """The records the canvas holds now. What a canvas holds is no part of the case's revision."""
    return {row["flow_id"] for row in db.q_raw(
        "select flow_id from tracked_flows where case_id=? and canvas_id=?", [snap.case_id, canvas_id])}


def undecided(snap, payments):
    """How many groups are undecided among these payments, each given as its records: the canvas's own reading."""
    from .. import analysis_snapshot
    with analysis_snapshot.case_read_snapshot(snap.case_id):
        _at(snap)
        key = hashlib.sha256(repr(payments).encode()).digest()
        if key not in snap.kept:
            snap.kept[key] = funds_projection.undecided_among(snap.case_id, [payments])[0]
        return snap.kept[key]
