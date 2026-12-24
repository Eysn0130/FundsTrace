"""The sums of an answer about the books: the canvas's own (`canvas_totals`), over the records an answer is about.

The snapshot only says which records those are and who stands on either side. How a payment both ledgers state is
counted, which relation it is counted on and how many groups are undecided is asked of the functions the canvas
draws from, in a read of the case at the snapshot's own revision.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
import re

from .. import account_keys, canvas_totals, counterparty, db, funds_projection

FULL = "[0-9]{10,}"  # A whole number, as account_keys reads one. 8888 may be anyone's.
_SOURCE = "select f.* from effective_flows f where f.case_id=?"
TABLES = {
    # The two ends the canvas draws each record between.
    "flow_sides": "create table flow_sides (flow_no bigint not null primary key, payer_key varchar, payee_key varchar)",
    # An end as a person knows it: `party` holds together the ends that are one account written alike.
    "parties": """create table parties (key varchar not null primary key, party varchar not null, label varchar not null,
        account varchar, own boolean not null)""",
    # The names an end is known by, whatever a single record writes: every one written with a whole number, which is
    # one account; of a short or masked one, and of a name without a number, the only one there is.
    "party_names": "create table party_names (key varchar not null, name varchar not null)",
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
    seen = [(row["key"], row["number"], row["name"] if counterparty.given(row["name"], name=True) else "", row["own"], row["n"])
            for row in rows]
    registered = {row["account"]: row["name"].strip() for row in db.q_raw(
        "select account,name from effective_main_accounts where case_id=? and trim(coalesce(name,''))<>''", [case_id])}
    parties, names, numbers = _parties(seen, registered)
    fill("parties", ["key", "party", "label", "account", "own"], parties)
    fill("party_names", ["key", "name"], names)
    fill("party_numbers", ["party", "number"], numbers)


def _whole(key):
    """Whether a key of the case is a whole number: one account, whoever its records name."""
    return bool(re.fullmatch(FULL, account_keys.spelling_key(key) or ""))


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
    alone = defaultdict(set)
    for key, number, name, own, count in seen:
        group = groups[top(key)]
        alone[key].add(name)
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
        else:
            label = "、".join(sorted(names)[:2]) if group["own"] and names else min(names, default=account or "未写对方")
        for key in sorted(group["keys"]):
            parties.append((key, party, label, account, group["own"]))
            known += [(key, name) for name in sorted({*((label, *alone[key]) if key in whole and names else ()), *(names if len(names) == 1 else ())} - {""})]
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
