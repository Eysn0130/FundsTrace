"""An independent count of a canvas, worked from its rows one at a time.

Nothing here calls the product's aggregation (``funds_projection``, the graph, the
workbook). The inputs are the rows that count (``effective_flows``), the canvas's
members, and which records were identified as one payment; everything the canvas
shows is then added up in Python, in whole cents and one currency at a time.
``drawn`` reads a product graph into the same shape, so the two can be compared.

When the two disagree the product is wrong, or this file states a rule that has
since changed: never adjust it to what the product shows.
"""
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, time, timedelta


def cents(text):
    """Whole cents of a decimal string with exactly two places; None stays unknown."""
    if text is None:
        return None
    sign, digits = (-1, text[1:]) if text.startswith("-") else (1, text)
    whole, dot, places = digits.partition(".")
    assert dot and len(places) == 2 and whole.isdigit() and places.isdigit(), text
    return sign * (int(whole) * 100 + int(places))


@contextmanager
def _plain_reads(database):
    """DuckDB 2.0.1 can lose rows and limits through statistics_propagation: the reference reads without it."""
    with database._lock:
        connection = database.con()
        [before] = connection.execute("select current_setting('disabled_optimizers')").fetchone()
        connection.execute("set disabled_optimizers=?", [",".join(filter(None, [before, "statistics_propagation"]))])
        try:
            yield
        finally:
            connection.execute("set disabled_optimizers=?", [before])


def rows(database, case_id, canvas_id=0, *, whole_case=False):
    """The canvas's (or the whole case's) counted records, each with the payment (fact) it was identified as."""
    with _plain_reads(database):
        found = database.q_raw("""select f.id,coalesce(f.payer_account,'') payer,coalesce(f.payee_account,'') payee,
                coalesce(trim(f.payer_name),'') payer_name,coalesce(trim(f.payee_name),'') payee_name,
                cast(f.amount as varchar) amount,coalesce(f.currency,'') currency,f.trade_time,f.own_transfer,f.self_account
            from effective_flows f where f.case_id=? order by f.id""", [case_id])
        members = {row["flow_id"] for row in database.q_raw(
            "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])}
        event = {row["flow_id"]: row["event_id"] for row in database.q_raw(
            "select flow_id,event_id from event_members where case_id=? and status='confirmed'", [case_id])}
        kept = {row["flow_id"]: row["kept_id"] for row in database.q_raw(
            "select flow_id,kept_id from fact_fold_members where case_id=?", [case_id])}
    found = [row for row in found if whole_case or row["id"] in members]
    for row in found:
        row["cents"] = cents(row["amount"])
        row["fact"] = ("event", event[row["id"]]) if row["id"] in event else ("record", kept.get(row["id"], row["id"]))
        # A side known by name only ends at a leaf of the own account it stands under. A move inside one account has
        # no other side, whatever name is written there; one that states no way stands on its account alone.
        row["inside"] = row["self_account"] if row["own_transfer"] == "unknown" else None
        for side, other in (("payer", "payee"), ("payee", "payer")):
            row[side + "_end"] = (row[side] or (("leaf", row[other], row[side + "_name"])
                                                if row[other] and row[side + "_name"] and not row["own_transfer"] else None))
    return found


def within(row, start=None, end=None, undated=True, until=None):
    """Whether a window on the source's own clock holds a record. Both bounds belong to it, a date to its last instant."""
    if row["trade_time"] is None:
        return undated
    first = datetime.fromisoformat(start) if start else datetime.min
    last = datetime.fromisoformat(end) if end else datetime.max
    if end and len(end) == 10:
        last = datetime.combine(last.date(), time.max)
    return first <= row["trade_time"] <= min(last, datetime.fromisoformat(until) if until else last)


class Sum:
    """A number of payments and their money, one total per currency."""

    def __init__(self):
        self.count, self.money = 0, {}

    def add(self, row):
        self.count += 1
        before = self.money.get(row["currency"], 0)
        self.money[row["currency"]] = None if before is None or row["cents"] is None else before + row["cents"]

    @property
    def value(self):
        return self.count, dict(sorted(self.money.items()))


def standing(fact, records):
    """The record that stands for a payment: the one kept for it, or without it the lowest number."""
    kind, key = fact
    return next((row for row in records if kind == "record" and row["id"] == key), min(records, key=lambda row: row["id"]))


def expected(selected):
    """What a canvas holding exactly these records must show."""
    payments = defaultdict(list)
    for row in selected:
        payments[row["fact"]].append(row)
    edges, incoming, outgoing, subtotals, relations = (defaultdict(Sum) for _ in range(5))
    total, undrawn, accounts, elsewhere = Sum(), Sum(), set(), defaultdict(int)
    for fact, records in payments.items():
        shown = standing(fact, records)
        payer, payee = shown["payer_end"], shown["payee_end"]
        for row in records:
            accounts |= {end for end in (row["payer_end"], row["payee_end"], row["inside"]) if end}
            if row["payer_end"] and row["payee_end"]:
                edges[row["payer_end"], row["payee_end"]]  # a relation of a record counted elsewhere is still drawn
                if (row["payer_end"], row["payee_end"]) != (payer, payee):
                    elsewhere[row["payer_end"], row["payee_end"]] += 1
        total.add(shown)
        relations[payer, payee].add(shown)
        if payer and payee:
            edges[payer, payee].add(shown)
        elif payer or payee:
            subtotals[payer or payee, "out" if payer else "in"].add(shown)
        elif shown["inside"]:
            subtotals[shown["inside"], "unknown"].add(shown)
        else:
            undrawn.add(shown)
        if payer:
            outgoing[payer].add(shown)
        if payee:
            incoming[payee].add(shown)
    return {
        "nodes": {account: {"in": incoming[account].value, "out": outgoing[account].value,
                            "alone": {way: subtotals[account, way].value for way in ("in", "out", "unknown")
                                      if subtotals[account, way].count}} for account in accounts},
        "edges": {ends: value.value for ends, value in edges.items()},
        "relations": {ends: value.value for ends, value in relations.items()},
        "elsewhere": dict(elsewhere), "total": total.value, "undrawn": undrawn.value}


def money(totals):
    """The amounts of a product's per-currency list; each currency is listed once."""
    values = [(item["currency"] or "", cents(item["amount"])) for item in totals]
    assert len({currency for currency, _ in values}) == len(values), f"a currency is listed twice: {totals}"
    return dict(sorted(values))


def names(graph):
    """Each node's key on the wire and the end it stands for here."""
    found = {node["account"]: ("leaf", node["name_leaf"]["own_account"], node["name"]) if node.get("name_leaf")
             else node["account"] for node in graph["nodes"]}
    assert len(found) == len(graph["nodes"]) and len(set(found.values())) == len(found), "a node is drawn twice"
    return found


def drawn(graph):
    """The numbers a product graph draws, in the shape of ``expected``."""
    ends = names(graph)
    nodes, edges, elsewhere = {}, {}, {}
    for node in graph["nodes"]:
        alone = {}
        for line in node.get("terminal_subtotals") or []:
            count, amounts = alone.get(line["direction"], (0, {}))
            for currency, amount in money(line["amount_totals"]).items():
                before = amounts.get(currency, 0)
                amounts[currency] = None if amount is None or before is None else before + amount
            alone[line["direction"]] = count + line["cnt"], dict(sorted(amounts.items()))
        nodes[ends[node["account"]]] = {**directions(node), "alone": alone}
    for edge in graph["edges"]:
        if edge.get("kind") == "source_ledger":
            assert (edge["cnt"], edge["amount_totals"]) == (0, [])
            continue
        key = ends[edge["source"]], ends[edge["target"]]
        assert key not in edges, "a relation is drawn twice"
        assert key[0] != key[1], "a relation joins an account to itself"
        edges[key] = edge["cnt"], money(edge["amount_totals"])
        _single(edge["total"], edge["amount_totals"])
        if edge.get("counted_elsewhere"):
            elsewhere[key] = edge["counted_elsewhere"]
    undrawn = graph["undrawn"]
    return {"nodes": nodes, "edges": edges, "elsewhere": elsewhere,
            "undrawn": (undrawn["count"], money(undrawn["amount_totals"]))}


def directions(item):
    """An account's payments in and out as the product states them."""
    for way in ("in", "out"):
        _single(item[way + "_amt"], item[way + "_totals"])
    return {way: (item[way + "_cnt"], money(item[way + "_totals"])) for way in ("in", "out")}


def _single(total, totals):
    """The one figure beside the per-currency list: a single stated currency's own total, never a mixture."""
    if not totals:
        assert total == "0.00"
    elif len(totals) == 1 and totals[0]["currency"]:
        assert total == totals[0]["amount"]
    else:
        assert total is None


def differences(want, got):
    """What the product shows otherwise: (part, key, expected, shown)."""
    found = []
    for part, value in got.items():
        if not isinstance(value, dict):
            found += [(part, None, want[part], value)] if want[part] != value else []
            continue
        for key in sorted(set(want[part]) | set(value), key=str):
            if want[part].get(key) != value.get(key):
                found.append((part, key, want[part].get(key), value.get(key)))
    return found


def moments(selected):
    """Where a window may be cut: on a record, a second beside it, and on the days themselves."""
    times = sorted({row["trade_time"] for row in selected if row["trade_time"] is not None})
    return sorted({(moment + timedelta(seconds=shift)).isoformat(sep=" ") for moment in times for shift in (-1, 0, 1)}
                  | {moment.date().isoformat() for moment in times})
