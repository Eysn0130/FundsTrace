"""The sums of an answer about the books: the canvas's own (`canvas_totals`), over the records an answer is about.

The snapshot only says which records those are and who stands on either side. How a payment both ledgers state is
counted, which relation it is counted on and how many groups are undecided is asked of the functions the canvas
draws from, in a read of the case at the snapshot's own revision.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
import re
import unicodedata

from .. import account_keys, canvas_totals, counterparty, db, funds_projection

FULL = "[0-9]{10,}"  # A whole number, as account_keys reads one. 8888 may be anyone's.
_SOURCE = "select f.* from effective_flows f where f.case_id=?"
TABLES = {
    # The two ends the canvas draws each record between.
    "flow_sides": "create table flow_sides (flow_no bigint not null primary key, payer_key varchar, payee_key varchar)",
    # An end as a person knows it: `party` holds together the ends that are one account written alike.
    "parties": """create table parties (key varchar not null primary key, party varchar not null, label varchar not null,
        account varchar, own boolean not null, several boolean not null)""",
    # The names records write for an end, as written and ('' for a placeholder) as read. What one record leaves out
    # they tell (`known`) of a whole number, which is one account, and of any other end that has one name only.
    "party_names": """create table party_names (key varchar not null, written varchar not null, name varchar not null, whole boolean not null,
        known boolean not null, records bigint not null, own boolean not null)""",
    # Of an account the asked person's name is written with, whose the records of each other name are (`ask`).
    "asked_names": """create table asked_names (asked varchar not null, key varchar not null, written varchar not null, name varchar not null,
        state varchar not null, label varchar not null)""",
    "party_numbers": "create table party_numbers (party varchar not null, number varchar not null)",
}


@dataclass(frozen=True)
class Edge:
    label: str | None
    payer: str | None
    payee: str | None
    currency: str
    count: int
    amount: Decimal | None  # None where a record's own amount could not be read.


def load(connection, case_id, insert):
    """Fill the snapshot's tables of sides, within the same committed read as its records."""
    import pandas as pd
    for table in TABLES.values():
        connection.execute(table)
    drawn = counterparty.leaf_source(_SOURCE)

    def fill(table, columns, rows):
        if rows:
            insert(connection, table, pd.DataFrame(rows, columns=columns, dtype=object))

    with db.raw_rows(f"""select f.id::varchar flow_no,nullif(f.payer_account,'') payer_key,nullif(f.payee_account,'') payee_key
                         from ({drawn}) f""", [case_id]) as rows:
        batch = []
        for row in rows:
            batch.append(tuple(row.values()))
            if len(batch) == 8192:
                fill("flow_sides", list(row), batch)
                batch = []
        fill("flow_sides", ["flow_no", "payer_key", "payee_key"], batch)
    sides = " union all ".join(f"""select f.{side}_account key,trim(coalesce(f.raw_{side}_account,'')) number,
            trim(coalesce(case when f.self_account=f.{side}_account then nullif(trim(f.self_name),'') end,f.{side}_name,'')) name,
            coalesce(f.self_account=f.{side}_account,false) own from drawn f where coalesce(f.{side}_account,'')<>''"""
                              for side in ("payer", "payee"))
    rows = db.q_raw(f"with drawn as ({drawn}) select *,count(*) n from ({sides}) group by all order by all", [case_id])
    seen = [(row["key"], row["number"], row["name"] if counterparty.given(row["name"], name=True) else "", row["own"], row["n"], row["name"])
            for row in rows]
    registered = {row["account"]: row["name"].strip() for row in db.q_raw(
        "select account,name from effective_main_accounts where case_id=? and trim(coalesce(name,''))<>''", [case_id])}
    parties, names, numbers = _parties(seen, registered)
    fill("parties", ["key", "party", "label", "account", "own", "several"], parties)
    fill("party_names", ["key", "written", "name", "whole", "known", "records", "own"], names)
    fill("party_numbers", ["party", "number"], numbers)


# Whether a name as written is the one asked for: all of it where the case has it, else a part.
LIKE = ("case when exists(select 1 from party_names where known and lower(name)=lower(?)) then lower(trim(coalesce({0},'')))=lower(?) "
        "else contains(lower(coalesce({0},'')),lower(?)) end")


def _whole(key):
    """Whether a key of the case is a whole number: one account, whoever its records name."""
    return bool(re.fullmatch(FULL, account_keys.spelling_key(key) or ""))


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
    return len(short) > 1 and short in whole and not re.fullmatch("[一-鿿·]{2,4}", whole)


def ask(connection, person):
    """Sort the other names written for the accounts this person's name is written with (`asked_names`): 'named' as
    asked, 'same' where it may be the same person, 'other' where it is plainly another, and 'unsure' where it may be
    either. An own account is its holder's: what fits that name is no one else's."""
    if connection.execute("select 1 from asked_names where asked=? limit 1", [person]).fetchone():
        return
    accounts = defaultdict(list)
    for key, written, name, named, own, called, records in connection.execute(f"""select n.key,n.written,n.name,n.name<>'' and {LIKE.format('n.name')},
                p.own,p.label,n.records from party_names n join parties p using(key)
            where n.whole and n.key in (select key from party_names where name<>'' and {LIKE.format('name')}) order by all""",
                                                                [person] * 6).fetchall():
        accounts[key].append((written, name, named, own, called, records))
    rows = [(person, "", "", "", "none", "")]
    for key, written in accounts.items():
        mine = [name for _, name, named, *_ in written if named]
        fits = {name: any(_same(name, one) for one in mine) for _, name, named, *_ in written if not named}
        # Two full names that both fit 钱* are not both that person.
        full = [name for name, fit in fits.items() if fit and name and "*" not in _plain(name)]
        others = [name for name, fit in fits.items() if not fit] + [name for name in full if not all(_same(name, one) for one in full)]
        _, _, _, own, called, _ = written[0]
        found = any(_same(called, one) for one in mine)
        states, counts = {}, Counter()
        for _, name, named, _, _, records in written:
            if named:
                states[name] = "named"
            elif not fits[name]:
                states[name] = "other"
            else:
                states[name] = "same" if own and found and _same(name, called) or not any(
                    _same(name, one) for one in others if one != name) and name not in others else "unsure"
            if name and states[name] in ("named", "same"):
                counts[name] += records
        plain = Counter({name: counts[name] for name in mine if not re.search("[*＊]", name)})
        label = _called(plain or counts, called if found else None)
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
        if len(names.keys() - {""}) < 2 and re.fullmatch(FULL, number):
            join(set().union(*names.values()))
        else:
            for name, keys in names.items():
                if name:
                    join(keys)
    groups = defaultdict(lambda: {"names": Counter(), "own_names": Counter(), "numbers": set(), "own_numbers": set(), "keys": set(), "own": False})
    alone = defaultdict(Counter)
    for key, number, name, own, count, as_written in seen:
        group = groups[top(key)]
        alone[key][as_written, name] += count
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
        whole = sorted(filter(_whole, group["keys"]))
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
            known += [(key, *pair, key in whole, True, count, pair[1] in group["own_names"]) for pair, count in sorted(alone[key].items())] if key in whole else [
                (key, name, name, False, len(names) == 1, 0, group["own"]) for name in (names if len(names) == 1 else sorted({name for _, name in alone[key]} - {""}))]
        numbers += [(party, number) for number in sorted(group["numbers"])]
    return parties, known, numbers


class Moved(Exception):
    """The case has changed since the snapshot."""


def _at(snap):
    from .. import analysis_snapshot
    if analysis_snapshot.revision(snap.case_id) != snap.revision:
        raise Moved


def edges(snap, flows=None, labels=None):
    """What the canvas counts for these records (None: all of the case), by relation and currency.

    With `labels`, one for each record, a payment stands under the label of the record the canvas shows for it.
    Those, and only those, come from the query under the canvas's sums: it is not divided any further there."""
    from .. import analysis_snapshot
    with analysis_snapshot.case_read_snapshot(snap.case_id):
        _at(snap)
        if labels is not None:
            return _labelled(snap.case_id, flows, labels)
        whole = canvas_totals.all_relation_totals(snap.case_id, flow_ids=flows)
        currencies = sorted({item["currency"] for row in whole for item in row["amount_totals"]})
        # One count is given for each relation. Of several currencies each is asked for by itself.
        parts = [(currency, canvas_totals.all_relation_totals(snap.case_id, flow_ids=flows, currency=currency))
                 for currency in currencies] if len(currencies) > 1 else [(currency, whole) for currency in currencies]
        return [Edge(None, row["payer"], row["payee"], currency, row["cnt"], None if item["amount"] is None else Decimal(item["amount"]))
                for currency, rows in parts for row in rows for item in row["amount_totals"]]


def _labelled(case_id, flows, labels):
    source = f"""select f.*,l.canvas_label from ({counterparty.leaf_source(_SOURCE)}) f join (select unnest(?::bigint[]) canvas_flow,
        unnest(?::varchar[]) canvas_label) l on l.canvas_flow=f.id"""
    rows = db.q_raw(funds_projection.source_summary_query(source, ("canvas_label", "payer_account", "payee_account"), canonical=True),
                    [case_id, flows, labels])
    return [Edge(row["canvas_label"], row["payer_account"] or None, row["payee_account"] or None, row["source_currency"],
                 int(row["source_count"]), row["source_amount"] if row["known_amounts"] == row["source_count"] else None)
            for row in rows if not row["is_total"]]


def drawn(snap, canvas_id):
    """The records the canvas holds now. What a canvas holds is no part of the case's revision."""
    return {row["flow_id"] for row in db.q_raw(
        "select flow_id from tracked_flows where case_id=? and canvas_id=?", [snap.case_id, canvas_id])}


def undecided(snap, payments):
    """How many groups are undecided among these payments, each given as its records: the canvas's own reading."""
    from .. import analysis_snapshot
    with analysis_snapshot.case_read_snapshot(snap.case_id):
        _at(snap)
        return funds_projection.undecided_among(snap.case_id, [payments])[0]
