# -*- coding: utf-8 -*-
"""智能分析算法集：资金追踪第一梯队（图结构）+ 第二梯队（统计模式）

所有算法基于当前案件的已确认事件和未决观察，输出 JSON 可序列化的结构化结果。
设计原则：可解释优先——每个结果都附带可用于办案的量化依据。
"""
import re
from bisect import insort
from collections import defaultdict, deque
from datetime import datetime as _dt
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from itertools import groupby

from .money import money_decimal
from . import counterparty, db, funds_projection, time_precision, transaction_time

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
ALGORITHMS = ("cycles", "fast_flows", "outliers", "paths")
MONEY_CONTRACT = {
    "version": "funds-money.v1",
    "amounts": "exact decimal strings with two fractional digits",
    "currency": "independent groups; no implicit conversion or cross-currency pairing",
    "totals": "sum of distinct transactions as currently decided; undecided_groups counts the possible same payments still counted apart; funds keeps the range confirmed events establish; not conserved principal",
    "temporal_basis": "explicit UTC and unqualified wall clocks are separate domains; consecutive legs compare the shared account's own credit and debit entries, or a fact's single record with its ledger named in time_source; equal instants and a date-only entry within its day require a shared own-ledger posting order; date-only entries otherwise order only against other days; rule candidates, not real-world attribution",
    "avg_amount": "decimal mean rounded to cents using ROUND_HALF_EVEN",
    "approximate_metrics": ["z", "sigma", "span_days", "span_days_min", "span_days_max", "max_delay_min", "tolerance",
                            "return_ratio"],
}

# A whole case is read by stretches of this many records: a large case's wide rows, sorted and
# joined at once, take more memory than the engine's budget.
_READ_ROWS = 131_072


def _pt(s):
    return s if isinstance(s, _dt) else _dt.fromisoformat(s)


def _load_posting_orders(case_id, flows):
    """Read source order for entries one ledger cannot order by time alone.

    That is equal recorded times, and a day holding a date-only entry. A fact
    joining both ledgers' records is ordered by the shared account's own entry,
    whichever record represents it.
    """
    occurrences, dated = defaultdict(int), set()

    def keys(row):
        for account in (row["payer_account"], row["payee_account"]):
            clock = _ledger_clock(row, account) if account else None
            if clock:
                yield (account, row["currency"], clock[1], clock[0]), (account, row["currency"], clock[1], clock[0].date()), clock[2]

    for row in flows:
        for instant, day, day_only in keys(row):
            occurrences[instant] += 1
            occurrences[day] += 1
            if day_only:
                dated.add(day)
    tied = [row for row in flows if any(occurrences[instant] > 1 or day in dated and occurrences[day] > 1
                                        for instant, day, _ in keys(row))]
    if not tied:
        return
    for start in range(0, len(tied), _READ_ROWS):
        _read_posting_orders(case_id, tied[start:start + _READ_ROWS])


def _read_posting_orders(case_id, tied):
    ids = [row["id"] for row in tied]
    events = list({row["fact_event_id"] for row in tied if row.get("fact_event_id")})
    entries = db.q_raw("""select cast(f.id as varchar) id,f.self_account,m.event_id
        from effective_flows f left join event_members m
          on m.case_id=f.case_id and m.flow_id=f.id and m.status='confirmed'
        where f.case_id=? and (f.id in (select unnest(?::bigint[]))
            or m.event_id in (select unnest(?::varchar[])))""", [case_id, ids, events])
    joined = [entry["id"] for row in tied for entry in row.get("_entries", ())]
    from . import event_resolution
    metadata = event_resolution.ledger_metadata(case_id, list({*(row["id"] for row in entries), *joined}))

    def note(key):
        """What source_order reads of an entry; one that states no order keeps only its ID."""
        stated = metadata.get(key, {})
        return ({"id": key, "order_scopes": stated["order_scopes"], "posting_order": stated["posting_order"]}
                if stated.get("order_scopes") and stated.get("posting_order") else {"id": key})

    by_fact = defaultdict(lambda: defaultdict(list))
    for row in entries:
        if row["self_account"]:
            key = ("event", row["event_id"]) if row["event_id"] else ("flow", row["id"])
            by_fact[key][row["self_account"]].append(row["id"])
    for row in tied:
        if "_ledger_entries" in row:
            row["_ledger_orders"] = {account: note(entry["id"])
                                     for account, entry in row["_ledger_entries"].items() if entry is not None}
            continue
        key = ("event", row["fact_event_id"]) if row.get("fact_event_id") else ("flow", str(row["id"]))
        row["_ledger_orders"] = {account: note(found[0]) for account, found in by_fact[key].items()
                                  if len(found) == 1}


def ledger_clocks(case_id, flows, *, orders=True):
    """Prepare a selection's facts for time_relation and hop_checks.

    The selection may hold only some records of a fact, as a canvas or a time
    window can. A confirmed event or a two-ledger pair still reads every record
    the case joins into it, so the transit account's own entry is compared
    wherever it falls. The rows keep their own time; ``orders`` also reads the
    posting orders that equal or date-only times need. These reads use ``db``
    directly: the canvas needs them even when the analysis routes do not load.
    """
    _load_ledger_clocks(case_id, flows, _fact_members(case_id, flows, partial=True), show_payer_time=False)
    if orders:
        _load_posting_orders(case_id, flows)


def _fact_members(case_id, flows, *, partial=False):
    """IDs of every observation joined into each multi-record fact of the case.

    A whole-case selection counts each fact's records; a ``partial`` one does
    not, so it looks up every confirmed event and every row with a pair.
    """
    members = defaultdict(list)
    events = {row["fact_event_id"]: str(row["id"]) for row in flows
              if row.get("fact_event_id") and (row.get("fact_status") == "confirmed" if partial
                                               else row.get("observation_count", 1) > 1)}
    names = sorted(events)
    for offset in range(0, len(names), funds_projection.CHUNK):
        for entry in db.q_raw("""select event_id,cast(flow_id as varchar) flow_id from event_members
                where case_id=? and status='confirmed' and event_id in (select unnest(?::varchar[]))""",
                [case_id, names[offset:offset + funds_projection.CHUNK]]):
            members[events[entry["event_id"]]].append(entry["flow_id"])
    # A fold keeps one record: a two-ledger mirror's peer is the other ledger's
    # entry, and a same-side payment judged one adds its other records.
    kept = [int(row["id"]) for row in flows if (str(row["id"]) not in members if partial
                                                else row.get("fact_rep_id") is not None)]
    for offset in range(0, len(kept), funds_projection.CHUNK):
        members.update((row["flow_id"], [row["flow_id"], *(peer for peer in row["members"] if peer != row["flow_id"])])
                       for row in db.q_raw(
            """select cast(m.flow_id as varchar) flow_id,list(cast(o.flow_id as varchar) order by o.flow_id) members
            from fact_fold_members m join fact_fold_members o on o.case_id=m.case_id and o.kept_id=m.kept_id
            where m.case_id=? and m.flow_id in (select unnest(?::bigint[])) group by m.flow_id""",
            [case_id, kept[offset:offset + funds_projection.CHUNK]]))
    return members


def _load_ledger_clocks(case_id, flows, members=None, *, show_payer_time=True):
    """Give each fact the time its own ledgers recorded, at the precision they wrote.

    A fact joining several observations shows its payer-side time whichever
    record was imported first, unless ``show_payer_time`` is false or the fact
    is one of a group folded by count, which keeps its own; comparisons
    on an account read that account's own entry. A midnight whose source does
    not prove a time of day is a date.
    """
    if members is None:
        members = _fact_members(case_id, flows)
    joined = [row for row in flows if str(row["id"]) in members]
    entries = {}
    ids = sorted({int(key) for values in members.values() for key in values})
    # The view costs the same for a few thousand records as for a whole stretch.
    for offset in range(0, len(ids), _READ_ROWS):
        entries.update((row["id"], row) for row in db.q_raw(
            """select cast(id as varchar) id,self_account,payer_account,trade_time,trade_time_utc,trade_time_original,trade_time_offset
            from effective_flows where case_id=? and id in (select unnest(?::bigint[]))""",
            [case_id, ids[offset:offset + _READ_ROWS]]))
    # Of a group folded by count, the other ledger's entry of one fact is any of several: it names no time.
    grouped = {row["id"] for row in db.q_raw("""select cast(flow_id as varchar) id from mirror_fold_groups
        where case_id=? and flow_id in (select unnest(?::bigint[]))""", [case_id, ids])} if ids else set()
    for row in joined:
        recorded = [entries[key] for key in members[str(row["id"])] if key in entries]
        if len(recorded) < 2:
            continue
        by_account = defaultdict(list)
        for entry in recorded:
            by_account[entry["self_account"]].append(entry)
        # Two entries of one fact on the same ledger name no single time there.
        row["_ledger_entries"] = {account: values[0] if len(values) == 1 else None
                                  for account, values in by_account.items() if account}
        row["_entries"] = recorded
        if not grouped.isdisjoint(entry["id"] for entry in recorded):
            row["_ledger_entries"] = {account: entry if account == entries[str(row["id"])]["self_account"] else None
                                      for account, entry in row["_ledger_entries"].items()}
        elif show_payer_time:
            shown = transaction_time.display_record(recorded)
            row.update({field: shown[field] for field in ("trade_time", *transaction_time.FIELDS)})
            row["_shown_entry"] = shown
    bare = {str(row["id"]): row["trade_time"] for row in flows if row.get("trade_time_utc") is None}
    bare.update((key, entry["trade_time"]) for key, entry in entries.items() if entry["trade_time_utc"] is None)
    dated = time_precision.day_only(case_id, bare)
    for entry in entries.values():
        entry["_day_only"] = entry["id"] in dated
    for row in flows:
        shown = row.get("_shown_entry")
        row["_day_only"] = (shown["id"] if shown else str(row["id"])) in dated


def _clock(row):
    if "_clock" not in row:
        stamp = transaction_time.clock(row) if row.get("trade_time_utc") or row.get("trade_time") else None
        row["_clock"] = (stamp, transaction_time.basis(row), bool(row.get("_day_only"))) if stamp is not None else None
    return row["_clock"]


def _ledger_clock(row, account):
    """(time, basis, date only) used for this fact on the account's ledger.

    The account's own entry is read when the fact has one. Among several
    entries, another ledger's time can be a different clock role, such as
    payment initiation against credit posting, so it stands in only when every
    entry agrees. A fact known from a single record keeps that record's time,
    whichever ledger wrote it; _clock_source names which. None means no time
    is established for this ledger.
    """
    entries = row.get("_ledger_entries")
    if entries is None:
        return _clock(row)
    if entries.get(account) is not None:
        return _clock(entries[account])
    clocks = {_clock(entry) for entry in row["_entries"]}
    return next(iter(clocks)) if len(clocks) == 1 and account not in entries else None


def _time_text(row):
    return transaction_time.public(row)["trade_time_utc"] or transaction_time.text(row["trade_time"]) or ""


def _ledger_time_text(row, account):
    """The time shown for a fact where a result is stated on one account's ledger."""
    entry = (row.get("_ledger_entries") or {}).get(account)
    return _time_text(entry if entry is not None else row)


def _clock_source(row, account):
    """Whose record supplies the time _ledger_clock returns for this account."""
    entries = row.get("_ledger_entries")
    if entries is not None:
        # Records naming no own account cannot be called the counterparty's.
        return ("own_ledger" if entries.get(account) is not None else
                "counterparty_ledger" if any(entry["self_account"] for entry in row["_entries"]) else "unattributed")
    own = row.get("self_account")
    return "own_ledger" if own == account else "counterparty_ledger" if own else "unattributed"


def _clock_entry_id(row, account):
    """The original record whose time _ledger_clock returns; None when several agree or none is set."""
    entries = row.get("_ledger_entries")
    if entries is None:
        return str(row["id"])
    return entries[account]["id"] if entries.get(account) is not None else None


def _clock_fields(row, account, prefix):
    """The time actually compared on this account, with its precision and source."""
    clock = _ledger_clock(row, account)
    if clock is None:
        return {prefix + "_time": None, prefix + "_time_precision": None, prefix + "_time_source": None,
                prefix + "_entry_id": None}
    text = _ledger_time_text(row, account)
    return {prefix + "_time": text[:10] if clock[2] else text, prefix + "_time_precision": "date" if clock[2] else "time",
            prefix + "_time_source": _clock_source(row, account), prefix + "_entry_id": _clock_entry_id(row, account)}


def _time_relation(left, right, account):
    """-1 means proved earlier, 1 later; unproved order stays None.

    Both facts are read on ``account``'s ledger. A date-only entry orders
    against another day by date; within its day, as for equal times, only a
    shared source posting order on that ledger decides.
    """
    first, second = _ledger_clock(left, account), _ledger_clock(right, account)
    if first is None or second is None or first[1] != second[1]:
        return None
    a, b = first[0], second[0]
    if first[2] or second[2]:
        if a.date() != b.date():
            return -1 if a.date() < b.date() else 1
    elif a != b:
        return -1 if a < b else 1
    first, second = (row.get("_ledger_orders", {}).get(account) for row in (left, right))
    if not first or not second or first["id"] == second["id"]:
        return None
    from . import principal_ledger
    ordered = principal_ledger.source_order([first, second], {item["id"]: item for item in (first, second)})
    return (-1 if ordered[0]["id"] == first["id"] else 1) if ordered else None


def _sequence_timing(flows, accounts=None):
    """Order each consecutive pair on the account between them, and say what was compared.

    ``accounts`` names the node a path passes between each pair. A fact may
    reach it through another record's relation (a same-side payment judged
    one across an evidence entity and a raw account): its records on another
    node prove the amount, never the order at this one (recheck of 99d0198,
    item 8). Without it, the first fact's payee."""
    relations, checks = [], []
    for index, (left, right) in enumerate(zip(flows, flows[1:])):
        account = left["payee_account"] if accounts is None else accounts[index]
        relation = _time_relation(left, right, account)
        relations.append(relation)
        checks.append({"account": account, "credit_id": left["id"], "debit_id": right["id"],
                       **_clock_fields(left, account, "credit"), **_clock_fields(right, account, "debit"),
                       "order": {-1: "credit_first", 1: "debit_first", None: "unknown"}[relation]})
    status = ("reversed" if 1 in relations else "unknown" if None in relations
              or any(not row.get("trade_time") for row in flows) else "continuous")
    return {"continuous": None if status == "unknown" else status == "continuous", "temporal_status": status,
            "hop_checks": checks}


time_relation = _time_relation


def hop_checks(flows, accounts=None):
    """The compared times of consecutive facts prepared by ledger_clocks, on the nodes between them."""
    return _sequence_timing(flows, accounts)["hop_checks"]


# What the algorithms, their results and the ledger clocks read of a record. An account's other
# spellings (raw, display) are kept only where they differ from its key.
_ROW_COLUMNS = ("id", "case_id", "payer_account", "payee_account", "self_account", "payer_name", "payee_name",
                "raw_payer_account", "raw_payee_account", "payer_display_account", "payee_display_account",
                "amount", "currency", "trade_no", "trade_time", "trade_time_utc", "trade_time_original", "trade_time_offset",
                "own_transfer")


@db.read_lock()
def _read_facts(case_id):
    """The case's selected facts, one per payment, in time order: ``selected_facts`` read piece by piece.

    Most records of a large case are facts of their own. What decides the others (an event, a fold,
    a pending link) is read first, without texts; the records then come by ID stretches. A field that
    says nothing (no zone, no event, no alias) is left out of its row: the readers use ``get``.
    """
    source, decided = "select * from effective_flows where case_id=?", {}
    with db.raw_rows(funds_projection.totals_cte(source) + """
            select id,_funds_rank,fact_status,fact_event_id,observation_count,fact_time_pending,fact_pair_pending,
                coalesce(fact_rep_id,case when fact_status='unresolved' then id end) fact_rep_id,fact_amount,fact_currency,fact_joined,fact_rest from _funds_ranked
            where _funds_rank>1 or fact_status='confirmed' or observation_count>1 or fact_time_pending or fact_pair_pending
                or fact_joined or fact_amount is distinct from amount""",
            [case_id]) as facts:
        for fact in facts:
            decided[fact.pop("id")] = fact if fact["_funds_rank"] == 1 else None
    entities = {row["entity_id"]: row for row in db.q_raw(
        """select entity_id,account_number,json_extract_string(details_json,'$.cards[*]') cards
        from resolution_entities where case_id=?""", [case_id])}
    texts, rows = {}, []
    for stretch in db.q_raw("""select min(id) first_id,max(id) last_id from (
            select id,row_number() over (order by id) place from flows where case_id=?)
            group by (place-1)//? order by first_id""", [case_id, _READ_ROWS]):
        with db.raw_rows(f"select {','.join(_ROW_COLUMNS)} from ({source}) where id between ? and ?",
                         [case_id, stretch["first_id"], stretch["last_id"]]) as records:
            for record in records:
                fact = decided.get(record["id"], False)
                if fact is None:
                    continue
                rows.append(_fact_row(record, fact, entities, texts))
    rows.sort(key=lambda row: (row["trade_time"] is None, row["trade_time"] or _dt.min, row["id"]))
    return rows


def _fact_row(record, fact, entities, texts):
    def shared(value):
        return texts.setdefault(value, value) if value is not None else None

    row = {"id": record["id"], "case_id": record["case_id"],
           "payer_account": shared(record["payer_account"]), "payee_account": shared(record["payee_account"]),
           "payer_name": shared(record["payer_name"]), "payee_name": shared(record["payee_name"]),
           "self_account": shared(record["self_account"]),
           "amount": fact["fact_amount"] if fact else record["amount"],
           "currency": shared(fact["fact_currency"] if fact else record["currency"]),
           "trade_no": record["trade_no"], "trade_time": record["trade_time"],
           "fact_status": shared(fact["fact_status"]) if fact else "unresolved",
           "observation_count": fact["observation_count"] if fact else 1}
    if fact:
        row["observation_amount"] = record["amount"]
        for field in ("fact_event_id", "fact_time_pending", "fact_pair_pending", "fact_joined", "fact_rest"):
            if fact[field]:
                row[field] = fact[field]
        if fact["fact_rest"]:
            # What a payment's receipts leave uncovered did not reach the account its row names.
            record = {**record, "payee_account": None, "payee_name": None, "raw_payee_account": None, "payee_display_account": None}
            row["payee_account"] = row["payee_name"] = None
        if fact["observation_count"] >= 2 and fact["fact_rep_id"] is not None:
            row["fact_rep_id"] = fact["fact_rep_id"]
    for field in (*transaction_time.FIELDS, "own_transfer"):
        if record[field] is not None:
            row[field] = record[field]
    for side in ("payer", "payee"):
        account = record[side + "_account"]
        for field in ("raw_" + side + "_account", side + "_display_account"):
            if record[field] is not None and record[field] != account:
                row[field] = shared(record[field])
        entity = entities.get(account)
        if entity is not None:
            row[side + "_aliases"], row[side + "_account_number"] = entity["cards"], entity["account_number"]
    return row


def load_flows(case_id):
    rows = _read_facts(case_id)
    _load_ledger_clocks(case_id, rows)
    for row in rows:
        _clock(row)
        wall = row["trade_time"]
        if wall is None or row.get("trade_time_utc") is not None:
            # Otherwise ``trade_time`` itself is the wall clock.
            row["trade_time_wall"] = wall
        if row.get("trade_time_utc") is not None:
            row["trade_time"] = transaction_time.public(row)["trade_time_utc"]
        row["amount"] = money_decimal(row["amount"]) if row["amount"] is not None else None
        if isinstance(row["trade_time"], _dt):
            row["trade_time"] = row["trade_time"].isoformat(sep=" ")
        elif row["trade_time"] is None:
            row["trade_time"] = ""
    _load_posting_orders(case_id, rows)
    # The other relations a fact's records stand on (a same-side payment judged
    # one across an evidence record and a table row): real connections for
    # path search, never a second count (ruling on 4e3a1a2).
    observed = defaultdict(set)
    for item in funds_projection.observation_edges(case_id, "select * from effective_flows where case_id = ?", [case_id]):
        observed[item["fact_id"]].add((item["payer_account"], item["payee_account"]))
    for row in rows:
        if row["id"] in observed:
            row["observed_edges"] = sorted(observed[row["id"]])
    return rows


def _project_results(rows, result_key, group):
    """State each finding's count and money as currently decided (``transaction_fields``), as the case page does.

    ``funds`` beside them keeps what confirmed events alone establish; it is evidence, not the amount shown.
    """
    if rows and any("fact_status" not in row for row in rows):
        return
    by_id = {str(row["id"]): row for row in rows}
    counted, stated = [], []

    def project(item, selected, prefix=""):
        item[prefix + "funds"] = funds_projection.summarize_rows(selected)
        item[prefix + "transactions"] = funds_projection.transaction_fields(selected)

    def total(fields):
        # One currency per group; a blank one still has its own sum.
        value = fields["amount_totals"][0]["amount"] if fields["amount_totals"] else "0.00"
        return money_decimal(value) if value is not None else None

    def finding(item, selected):
        project(item, selected)
        item["metric_basis"] = "confirmed_events" if item["funds"]["status"] == "exact" else "observation_clue"
        counted.append((item, selected))

    def leg(value, account=None):
        selected = by_id.get(str(value.get("id")))
        if selected is None:
            return
        clock = (selected.get("_ledger_entries") or {}).get(account) or selected
        value.update({key: value for key, value in transaction_time.public(clock).items() if key != "trade_time"})
        stated.append((value, clock if clock is not selected else selected.get("_shown_entry") or selected))
        value["funds"] = funds_projection.summarize_rows([selected])
        value["granularity"] = "confirmed_event" if selected["fact_status"] == "confirmed" else "unresolved_observation"
        value["observation_count"] = selected["observation_count"]
        value["observation_amount"] = selected.get("observation_amount", selected["amount"])
        value["amount"] = selected["amount"]

    project(group, rows)
    group["statistics_policy"] = funds_projection.SELECTION_POLICY
    for item in group[result_key] + group.get(_SET_APART.get(result_key), []):
        if result_key in {"paths", "cycles"}:
            legs = item["path" if result_key == "paths" else "edges"]
            finding(item, [by_id[key] for key in dict.fromkeys(str(value["id"]) for value in legs)])
            item["total"] = total(item["transactions"])
            for value in legs:
                leg(value)
            if result_key == "cycles":
                item["first_outflow"] = legs[0]["amount"]
                item["last_inflow"] = legs[-1]["amount"]
        elif result_key == "pairs":
            incoming, outgoing = item["in_flow"], item["out_flows"]
            project(item, [by_id[str(incoming["id"])]], "in_")
            project(item, [by_id[str(value["id"])] for value in outgoing], "out_")
            finding(item, [by_id[str(value["id"])] for value in [incoming, *outgoing]])
            item["out_total"] = total(item["out_transactions"])
            leg(incoming, item["account"])
            for value in outgoing:
                leg(value, item["account"])
        elif result_key == "outliers":
            finding(item, [row for row in rows if item["account"] in (row["payer_account"], row["payee_account"])])
            if item["dim"] == "total":
                item["value"] = total(item["transactions"])
            elif item["dim"] == "cnt":
                item["value"] = item["transactions"]["cnt"]
            elif item["dim"] == "avg_amount" and total(item["transactions"]) is None:
                # The mean of the known amounts alone is not the account's mean.
                item["value"] = None
    for (item, _), undecided in zip(counted, _undecided([selected for _, selected in counted])):
        item["undecided_groups"] = undecided
    # A finding may stand on a payment whose possible twin is not part of it: it says so too.
    if counted and rows:
        from . import confirmed_totals
        for (item, _), waiting in zip(counted, confirmed_totals.waiting(rows[0]["case_id"], [
                [flow_id for row in selected for flow_id in (row["id"], *(entry["id"] for entry in row.get("_entries", ())))]
                for _, selected in counted])):
            if waiting:
                item["undecided_payments"] = waiting
    case_id = rows[0].get("case_id") if rows else None
    if case_id is None:  # Rows of no stored case have no originals to read.
        return
    sequences = {"paths": "path", "cycles": "edges"}
    _show_midnights(case_id, stated, [(item, item[sequences[result_key]]) for item, _ in counted] if result_key in sequences else [])
    show_check_midnights(case_id, [check for item, _ in counted for check in item.get("hop_checks") or ()], rows)


def show_check_midnights(case_id, checks, flows):
    """Name each side of ``checks`` whose compared day is a midnight the original writes out, for screens and the
    report to state it so. The day alone was compared: precision and order stay as they are."""
    rows, sides = {str(row["id"]): row for row in flows}, []
    for check in checks:
        for side in ("credit", "debit"):
            if check[side + "_time_precision"] == "date":
                row = rows[str(check[side + "_id"])]
                entries = row.get("_ledger_entries")
                # The records _ledger_clock read: the fact itself, the account's own entry, or all that agree.
                sides.append((check, side, [row] if entries is None else
                              [entries[check["account"]]] if entries.get(check["account"]) is not None else row["_entries"]))
    shown = time_precision.written_midnights(case_id, {
        int(record["id"]): record["trade_time"] for *_, records in sides for record in records}) if sides else set()
    for check, side, records in sides:
        if all(int(record["id"]) in shown for record in records):
            check[side + "_written_midnight"] = True


def _show_midnights(case_id, stated, sequences):
    """Name on each payment a finding states, and on a finding for its first and last, the day whose midnight the
    record its time is read from writes out (time_precision.written_midnights). Shown alone: nothing here was
    compared by it."""
    bare = {int(record["id"]): record["trade_time"] for _value, record in stated
            if record.get("_day_only") and record.get("trade_time")}
    shown = time_precision.written_midnights(case_id, bare)
    if not shown:
        return
    unread = set()
    for value, record in stated:
        if int(record["id"]) in shown:
            value["written_midnights"] = [transaction_time.text(record["trade_time"])[:10]]
        elif record.get("_day_only") and record.get("trade_time"):
            unread.add((id(value), transaction_time.text(record["trade_time"])[:10]))
    for item, legs in sequences:
        days = {day for leg in legs for day in leg.get("written_midnights", ())}
        if days := sorted(days - {day for leg in legs for key, day in unread if key == id(leg)}):
            item["written_midnights"] = days


def _undecided(selections):
    case_id = next((row["case_id"] for selected in selections for row in selected), None)
    return [0] * len(selections) if case_id is None else funds_projection.undecided_among(case_id, [
        [[row["id"], *(entry["id"] for entry in row.get("_entries", ()))] for row in selected] for selected in selections])


# Results listed apart from the counted ones: cycles that only possibly fit the window.
_SET_APART = {"cycles": "possible_cycles"}


def _grouped(flows, algorithm, result_key, **options):
    """Maintain legacy arrays, with currency-tagged rows and independent groups.

    Limits and statistical baselines apply within each currency. There is no
    ranking of amounts from different currencies and no conversion to CNY.
    """
    groups = defaultdict(list)
    for flow in flows:
        groups[(flow.get("currency") or "", transaction_time.basis(flow) if result_key in {"cycles", "pairs"} else "all")].append(flow)
    by_currency = []
    combined = []
    apart, combined_apart = _SET_APART.get(result_key), []
    # DECIMAL(18,2) rows can produce larger totals; do not inherit a small
    # process-wide Decimal precision when summing or calculating means.
    with localcontext() as context:
        context.prec = 50
        for (currency, time_basis), rows in sorted(groups.items()):
            candidates = [row for row in rows if row["amount"] is not None and row["amount"] >= 0
                          and (result_key not in {"cycles", "pairs"} or row.get("trade_time"))]
            group = algorithm(candidates, **options)
            candidate_ids = {row["id"] for row in candidates} - group.pop("_untimed", set())
            date_only = group.pop("_date_only", set())
            group["unassessed_observations"] = sum(row.get("observation_count", 1) for row in rows
                                                   if row["id"] not in candidate_ids)
            # The part of them left out only because no time of day is known.
            group["date_only_observations"] = sum(row.get("observation_count", 1) for row in rows if row["id"] in date_only)
            _project_results(rows, result_key, group)
            for result in group[result_key] + group.get(apart, []):
                result["currency"] = currency
            group["currency"] = currency
            group["time_basis"] = time_basis
            by_currency.append(group)
            combined.extend(group[result_key])
            combined_apart.extend(group.get(apart, []))
    base = dict(next((group for group in by_currency if group[result_key]),
                     by_currency[0] if by_currency else algorithm([], **options)))
    base.pop("currency", None)
    base.pop("_untimed", None)
    base.pop("_date_only", None)
    if by_currency and "search" in base:
        searches = [group["search"] for group in by_currency]
        base["search"] = {key: all(search[key] for search in searches) if key == "complete"
                          else any(search[key] for search in searches) if isinstance(searches[0][key], bool)
                          else sum(search[key] for search in searches)
                          for key in searches[0]}
        base["truncated"] = any(group["truncated"] for group in by_currency)
    result = {**base, result_key: combined, "count": len(combined),
              **({apart: combined_apart, "possible_count": len(combined_apart)} if apart else {}),
              "by_currency": by_currency, "money_contract": MONEY_CONTRACT,
              "unassessed_observations": sum(group.get("unassessed_observations", 0) for group in by_currency),
              "date_only_observations": sum(group.get("date_only_observations", 0) for group in by_currency)}
    if not flows or all("fact_status" in row for row in flows):
        # One group holds every row: its own summary is the whole one.
        whole = by_currency[0] if len(by_currency) == 1 and "funds" in by_currency[0] else None
        result["funds"] = whole["funds"] if whole else funds_projection.summarize_rows(flows)
        result["transactions"] = whole["transactions"] if whole else funds_projection.transaction_fields(flows)
    result.update(time_ordering="unknown" if len(transaction_time.domains(flows)) > 1 else "within_basis")
    return result


def _name_leaf(flow):
    """(payer, payee) with a name-only counterparty keyed by its leaf under the own account (F37)."""
    payer, payee = flow["payer_account"], flow["payee_account"]
    if flow.get("own_transfer"):
        return None  # A move inside one account (own_transfers).
    if not payer and payee and counterparty.given(flow.get("payer_name"), name=True):
        return counterparty.leaf_key(payee, flow["payer_name"]), payee
    if not payee and payer and counterparty.given(flow.get("payee_name"), name=True):
        return payer, counterparty.leaf_key(payer, flow["payee_name"])
    return None


def build_adjacency(flows, observed=False, terminals=False):
    """正向邻接：account -> [(dst, amount, flow)]；同时返回户名表与反向邻接

    observed=True 时，同一笔事实的其他记录所在关系（同侧认定为一笔、端点解析不同）
    也作为这笔事实的连接，金额仍只是这一笔。
    terminals=True 时，只有户名的对手按画布同一户名叶子（本方账户＋户名）作为终点。"""
    adj = defaultdict(list)
    radj = defaultdict(list)
    names = {}
    for f in flows:
        amt = f["amount"] or ZERO
        relations = [(f["payer_account"], f["payee_account"])]
        if terminals and (leaf := _name_leaf(f)):
            relations = [leaf]
            names.setdefault(leaf[0] if not f["payer_account"] else leaf[1],
                             counterparty.leaf_name(f["payer_name"] if not f["payer_account"] else f["payee_name"]))
        if observed:
            relations += [tuple(edge) for edge in f.get("observed_edges", ())]
        for p, q2 in relations:
            if not p or not q2:
                continue
            adj[p].append((q2, amt, f))
            radj[q2].append((p, amt, f))
            if not names.get(p):
                names[p] = f["payer_name"] or ""
            if not names.get(q2):
                names[q2] = f["payee_name"] or ""
    return adj, radj, names


# ================= 1. 多跳资金路径追踪 =================

PATH_ORDERS = ("amount", "time")
PATH_SEARCH_BUDGET = 100_000


def resolve_endpoints(token, flows, observed=False, terminals=False):
    """起点／终点输入解析：账号精确匹配优先，其次按户名精确匹配全部账号。

    户名可能对应多个账号（同名账户）；调用方按集合处理，不丢成员。
    observed=True 时，事实的其他记录所在关系的账号也可作端点。
    terminals=True 时，户名也匹配只有户名的对手叶子（每个本方账户各一个）。
    """
    token = str(token or "").strip()
    if not token:
        return set()
    accounts = {flow[key] for flow in flows for key in ("payer_account", "payee_account") if flow[key]}
    if observed:
        accounts |= {account for flow in flows for edge in flow.get("observed_edges", ()) for account in edge if account}
    leaves = {}
    if terminals:
        for flow in flows:
            if leaf := _name_leaf(flow):
                key = leaf[0] if not flow["payer_account"] else leaf[1]
                leaves[key] = counterparty.leaf_name(flow["payer_name"] if not flow["payer_account"] else flow["payee_name"])
    if token in accounts or token in leaves:
        return {token}
    aliases = {flow[side + "_account"] for flow in flows for side in ("payer", "payee")
               if flow.get(side + "_account") and token in {flow.get(side + "_display_account"), flow.get("raw_" + side + "_account"), flow.get(side + "_account_number"), *(flow.get(side + "_aliases") or [])}}
    if aliases:
        return aliases
    return {flow[account] for flow in flows
            for account, name in (("payer_account", "payer_name"), ("payee_account", "payee_name"))
            if flow[account] and (flow[name] or "").strip() == token} | {key for key, name in leaves.items() if name == token}


def _path_options(flows, src, dst, order):
    """一次解析两个端点，供 trace_paths 与 run_all 共用（各币种共用同一集合）。"""
    order = order if order in PATH_ORDERS else "amount"
    _adj, _radj, names = build_adjacency(flows, observed=True, terminals=True)
    src_token, dst_token = str(src or "").strip(), str(dst or "").strip()
    return {"order": order,
            "src_accounts": sorted(resolve_endpoints(src_token, flows, observed=True, terminals=True)),
            "dst_accounts": sorted(resolve_endpoints(dst_token, flows, observed=True, terminals=True)),
            "src_name": names.get(src_token, ""), "dst_name": names.get(dst_token, "")}


def trace_paths(case_id, src, dst, max_hops=4, max_paths=50, neighbor_limit=20, order="amount"):
    """枚举同币种 src 到 dst 的资金路径；两端均可写账号或户名。

    order="amount" 保持既有金额降序；order="time" 按首跳时间升序，时序连续的
    路径排在前面。两端解析在整个案件上完成一次，避免各币种分组解析出不同集合。
    """
    flows = load_flows(case_id)
    options = _path_options(flows, src, dst, order)
    return _grouped(flows, _trace_paths, "paths", src=src, dst=dst, max_hops=max_hops,
                    max_paths=max_paths, neighbor_limit=neighbor_limit, **options)


def _trace_paths(flows, src, dst, max_hops, max_paths, neighbor_limit, order="amount",
                 src_accounts=None, dst_accounts=None, src_name="", dst_name=""):
    adj, radj, names = build_adjacency(flows, observed=True, terminals=True)
    by_id = {row["id"]: row for row in flows}
    srcs = set(src_accounts) if src_accounts is not None else resolve_endpoints(src, flows, observed=True, terminals=True)
    dsts = set(dst_accounts) if dst_accounts is not None else resolve_endpoints(dst, flows, observed=True, terminals=True)
    search = {"budget": PATH_SEARCH_BUDGET, "steps": 0, "budget_exhausted": False,
              "neighbor_pruned": False, "start_pruned": False, "complete": True,
              "matches_considered": 0, "result_limited": False}
    result = {"src": src, "dst": dst, "src_name": src_name, "dst_name": dst_name,
              "src_accounts": sorted(srcs), "dst_accounts": sorted(dsts), "order": order,
              "max_hops": max_hops, "paths": [], "count": 0, "search": search, "truncated": False}
    if not srcs:
        return {**result, "note": "起点账号或户名在当前案件中没有匹配到账户"}
    if not dsts:
        return {**result, "note": "终点账号或户名在当前案件中没有匹配到账户"}
    # 多终点反向可达集剪枝：只扩展能到达任一终点的节点
    reach = set(dsts)
    q = deque(dsts)
    while q:
        u = q.popleft()
        for v, _a, _f in radj.get(u, []):
            if v not in reach:
                reach.add(v)
                q.append(v)
    reached = [s for s in sorted(srcs) if s in reach]
    if not reached:
        return {**result, "note": "起点无法到达终点"}

    # Keep only the best display rows, while continuing the bounded search.
    results = []
    outgoing = {}

    def outs(node):
        if node not in outgoing:
            choices = [item for item in adj.get(node, []) if item[0] in reach]
            direct = [item for item in choices if item[0] in dsts]
            others = [item for item in choices if item[0] not in dsts]
            key = (lambda item: (item[2]["trade_time"], -item[1])) if order == "time" else (lambda item: -item[1])
            others.sort(key=key)
            if len(others) > neighbor_limit:
                search["neighbor_pruned"] = True
            outgoing[node] = direct + others[:neighbor_limit]
            if order == "time":
                outgoing[node].sort(key=key)
        return outgoing[node]

    def dfs(node, path, total, visited):
        if path and node in dsts:
            steps = list(path)
            times = [step["time"] or "" for step in steps]
            item = {
                "path": steps, "total": round(total, 2), "hops": len(steps),
                "start_time": times[0], "end_time": times[-1],
                **_sequence_timing([by_id[step["id"]] for step in steps], [step["to"] for step in steps[:-1]])}
            search["matches_considered"] += 1
            rank = ((0 if item["continuous"] else 1, item["start_time"] or "~", -total)
                    if order == "time" else (-total,))
            insort(results, (rank, search["matches_considered"], item))
            if len(results) > max_paths:
                results.pop()
                search["result_limited"] = True
            return
        if len(path) >= max_hops:
            return
        for nxt, amt, f in outs(node):
            if search["steps"] >= search["budget"]:
                search["budget_exhausted"] = True
                return
            search["steps"] += 1
            if nxt in visited:
                continue
            visited.add(nxt)
            path.append({"id": f["id"], "from": node, "from_name": names.get(node, ""), "to": nxt,
                         "to_name": names.get(nxt, ""), "amount": amt,
                         "time": f["trade_time"], "no": f["trade_no"] or "",
                         "currency": f["currency"]})
            dfs(nxt, path, total + amt, visited)
            path.pop()
            visited.discard(nxt)
            if search["budget_exhausted"]:
                return

    if order == "time":
        reached.sort(key=lambda start: min((item[2]["trade_time"] for item in adj.get(start, [])
                                           if item[0] in reach), default="~"))
    for start in reached:
        dfs(start, [], ZERO, {start})
        if search["budget_exhausted"]:
            break
    search["complete"] = not (search["budget_exhausted"] or search["neighbor_pruned"])
    return {**result, "count": len(results), "paths": [item for _rank, _serial, item in results],
            "truncated": not search["complete"] or search["result_limited"]}


# ================= 2. 环路检测（资金回流） =================

def find_cycles(case_id, max_len=4, max_cycles=30, min_total=0, window_days=7,
                budget=1_500_000, start_top=300, subjects=None, *, _flows=None):
    """检测资金闭环（对敲/回流特征）。只考虑进出均有的账户，环规范化去重。
    时间约束：环上记录须落在 window_days 天内，排除已证实的逆序；同刻缺序的
    候选明确标为未知，不据此认定真实资金链。刻意对敲通常
    短窗完成，跨月才凑成的闭环更可能是正常经营往来。结果按"回转比例"（最后一笔
    回流 / 第一笔转出）接近 1 的程度排序，其次按金额合计降序。
    subjects：自定义分析对象（账号或户名列表）。给定后保留包含这些账户的环路，
    展示起点仍为真实时序起点。无 subjects 时只从金额最大的前 start_top 个账户
    发起。预算限制检查的交易边数，search 标明未完整搜索及显示限额。"""
    min_total = money_decimal(min_total)
    flows = load_flows(case_id) if _flows is None else _flows
    subject_accounts = (set().union(*(resolve_endpoints(subject, flows) for subject in subjects))
                        if subjects else None)
    return _grouped(flows, _find_cycles, "cycles", max_len=max_len,
                    max_cycles=max_cycles, min_total=min_total, window_days=window_days,
                    budget=budget, start_top=start_top, subjects=subjects, subject_accounts=subject_accounts)


def _find_cycles(flows, max_len, max_cycles, min_total, window_days, budget, start_top, subjects,
                 subject_accounts=None):
    adj, radj, names = build_adjacency(flows)
    by_id = {row["id"]: row for row in flows}
    indeg = defaultdict(int)
    for s, edges in adj.items():
        for d, _a, _f in edges:
            indeg[d] += 1
    node_out = {x: sum((a for (_, a, _f) in adj[x]), ZERO) for x in adj}
    candidates = [x for x in adj if indeg.get(x, 0) >= 1 and node_out[x] > 0]
    candidates.sort(key=lambda x: -node_out[x])
    eligible = set(candidates)
    search = {"budget": budget, "steps": 0, "budget_exhausted": False,
              "neighbor_pruned": False, "start_pruned": False, "complete": True,
              "matches_considered": 0, "result_limited": False}
    selected = None
    to_subject = {}
    if subjects:
        selected = (set(subject_accounts) if subject_accounts is not None
                    else set().union(*(resolve_endpoints(subject, flows) for subject in subjects))) & eligible

        def distances(graph):
            found = dict.fromkeys(selected, 0)
            queue = deque(selected)
            while queue:
                node = queue.popleft()
                if found[node] >= max_len - 1:
                    continue
                for neighbor, _amount, _flow in graph.get(node, []):
                    if neighbor in eligible and neighbor not in found:
                        found[neighbor] = found[node] + 1
                        queue.append(neighbor)
            return found

        # A chronological origin can precede the selected account. Search only
        # nodes structurally able to share a short cycle with a selected node.
        to_subject = distances(radj)
        eligible &= distances(adj).keys() & to_subject.keys()
        candidates = [account for account in candidates if account in eligible]
        candidates.sort(key=lambda account: min((flow["trade_time"] for target, _amount, flow in adj[account]
                                                 if target in eligible), default="~"))
    else:
        search["start_pruned"] = len(candidates) > start_top
        candidates = candidates[:start_top]
    outgoing = {account: [edge for edge in adj[account] if edge[0] in eligible] for account in eligible}

    # Bound retained memory by the display limit. A later transaction sequence
    # can replace an earlier representative of the same account cycle. A cycle
    # whose span may exceed the window only because a record proves no time of
    # day is kept apart and never counted as one (ruling of 2026-12-04).
    best, ranks = {}, {}
    possible, possible_ranks = {}, {}
    # Account cycles with a definite instance, kept even when the display limit
    # drops that instance: such a cycle is never also listed as only possible.
    definite_keys = set()
    window = timedelta(days=window_days)
    intervals = {}

    def interval(flow):
        """When the record lies: its instant, or its day when the source proves only the date (time_precision.day_only)."""
        if flow["id"] not in intervals:
            start = _pt(flow["trade_time"])
            intervals[flow["id"]] = start, start + timedelta(days=1) if flow.get("_day_only") else start
        return intervals[flow["id"]]

    def widen(bounds, flow):
        """Add a record to (latest start, earliest end, earliest start, latest end) of a sequence."""
        start, end = interval(flow)
        if bounds is None:
            return start, end, start, end
        return max(bounds[0], start), min(bounds[1], end), min(bounds[2], start), max(bounds[3], end)

    def keep(store, store_ranks, key, cycle, rank):
        if key in store:
            if rank < store_ranks[key]:
                store[key], store_ranks[key] = cycle, rank
        elif max_cycles > 0:
            if len(store) >= max_cycles:
                search["result_limited"] = True
                worst = max(store_ranks, key=store_ranks.get)
                if rank >= store_ranks[worst]:
                    return
                del store[worst], store_ranks[worst]
            store[key], store_ranks[key] = cycle, rank
        else:
            search["result_limited"] = True

    def canon(nodes_seq):
        """环规范化：以最小账户名为起点的旋转"""
        k = nodes_seq.index(min(nodes_seq))
        return tuple(nodes_seq[k:] + nodes_seq[:k])

    def closeness(cycle):
        first, last = cycle["first_outflow"], cycle["last_inflow"]
        with localcontext() as context:
            context.prec = 50
            distance = abs(first - last) / first if first else ZERO
        return (0 if first else 1, distance, -cycle["total"],
                tuple(edge["id"] for edge in cycle["edges"]))

    def dfs(start, node, nodes_seq, edges_seq, depth, total, bounds=None):
        if selected is not None and not selected.intersection(nodes_seq) and to_subject[node] > max_len - depth:
            return
        for nxt, amt, f in outgoing.get(node, []):
            if search["steps"] >= budget:
                search["budget_exhausted"] = True
                return
            search["steps"] += 1
            # 时间顺序在遍历时就剪枝：早于上一跳的流水不可能出现在同一条
            # 按时间走完的资金链上，直接跳过（比事后拒绝整个环快得多）。
            if edges_seq and _time_relation(by_id[edges_seq[-1]["id"]], f, node) == 1:
                continue
            # 记录跨度至少超出 window_days 时剪枝；只写日期或零点的记录可在当日任何时刻。
            joined = widen(bounds, f)
            if joined[0] - joined[1] > window:
                continue
            if nxt == start and depth >= 2:
                if selected is not None and not selected.intersection(nodes_seq):
                    continue
                if _time_relation(by_id[edges_seq[0]["id"]], f, start) == 1:
                    continue
                total_c = total + amt
                if total_c < min_total:
                    continue
                # 跨度上界不超过 window_days 才确定成环；上下界跨过窗口的单列为可能成环。
                shortest, longest = max(joined[0] - joined[1], timedelta(0)), joined[3] - joined[2]
                within = longest <= window
                key = canon(nodes_seq)
                # accounts follows the chronological traversal (the accepted start),
                # so the displayed path matches start_time → end_time. canon() is
                # only the rotation-invariant dedupe key.
                first_out = edges_seq[0]["amount"]
                cycle = {"accounts": list(nodes_seq), "edges": edges_seq + [
                    {"id": f["id"], "from": node, "to": nxt, "amount": amt, "time": f["trade_time"], "currency": f["currency"]}],
                    "total": total_c, "len": len(edges_seq) + 1,
                    "start_time": edges_seq[0]["time"], "end_time": f["trade_time"],
                    "span_days": round(longest / timedelta(days=1), 1) if shortest == longest else None,
                    "span_days_min": round(shortest / timedelta(days=1), 1),
                    "span_days_max": round(longest / timedelta(days=1), 1),
                    "window_fit": "within" if within else "possible",
                    # 回转比例 = 最后一笔回流 / 第一笔转出（近似值，见 money_contract）。
                    # 1.0 表示原样回流，最像对敲；首笔为 0 时无从比较，返回 None。
                    "first_outflow": first_out, "last_inflow": amt,
                    "return_ratio": round(float(amt / first_out), 4) if first_out else None,
                    **_sequence_timing([by_id[edge["id"]] for edge in edges_seq] + [f])}
                search["matches_considered"] += 1
                if within:
                    definite_keys.add(key)
                    possible.pop(key, None)
                    possible_ranks.pop(key, None)
                    keep(best, ranks, key, cycle, closeness(cycle))
                elif key not in definite_keys:
                    keep(possible, possible_ranks, key, cycle, closeness(cycle))
                continue
            if nxt in nodes_seq or nxt not in eligible or depth + 1 > max_len:
                continue
            dfs(start, nxt, nodes_seq + [nxt], edges_seq + [
                {"id": f["id"], "from": node, "to": nxt, "amount": amt, "time": f["trade_time"], "currency": f["currency"]}],
                depth + 1, total + amt, joined)
            if search["budget_exhausted"]:
                return

    for s in candidates:
        dfs(s, s, [s], [], 1, ZERO)
        if search["budget_exhausted"]:
            break
    cycles = sorted(best.values(), key=closeness)
    maybe = sorted(possible.values(), key=closeness)
    for c in cycles + maybe:
        c["accounts_names"] = [names.get(a) or a for a in c["accounts"]]
        # 闭环展示：末尾重复起点，读起来才是"出去又回来"。
        c["loop_names"] = c["accounts_names"] + c["accounts_names"][:1]
    search["complete"] = not (search["budget_exhausted"] or search["start_pruned"])
    return {"count": len(cycles), "max_len": max_len, "window_days": window_days, "cycles": cycles,
            "possible_count": len(maybe), "possible_cycles": maybe,
            "search": search, "truncated": not search["complete"] or search["result_limited"]}


# ================= 5. 快进快出配对（金额守恒匹配） =================

def match_fast_flows(case_id, window_minutes=30, tolerance=0.25, min_amount=1000,
                     max_pairs=100, subjects=None, *, _flows=None):
    """账户收到大额资金后短时间内按金额守恒转出 → 贪心配对建立证据链。
    转出按时间排序 + 二分定位窗口，避免大账户的全表扫描。
    subjects：自定义分析对象（账号或户名列表）。给定后只分析这些账户的过账配对。"""
    min_amount = money_decimal(min_amount)
    tolerance = Decimal(str(tolerance))
    if not tolerance.is_finite() or not ZERO <= tolerance <= 1:
        raise ValueError("ff_tolerance must be finite and between 0 and 1")
    if min_amount < ZERO:
        raise ValueError("ff_min_amount must be nonnegative")
    flows = load_flows(case_id) if _flows is None else _flows
    selected = set().union(*(resolve_endpoints(subject, flows) for subject in subjects)) if subjects else None
    return _grouped(flows, _match_fast_flows, "pairs",
                    window_minutes=window_minutes, tolerance=tolerance,
                    min_amount=min_amount, max_pairs=max_pairs, subjects=selected)


def _match_fast_flows(flows, window_minutes, tolerance, min_amount, max_pairs, subjects):
    import bisect

    def source_order(group, account):
        if len(group) <= 1:
            return group
        notes = [row.get("_ledger_orders", {}).get(account) for row in group]
        if not all(notes) or len({note["id"] for note in notes}) != len(group):
            return None
        from . import principal_ledger
        ordered = principal_ledger.source_order(notes, {note["id"]: note for note in notes})
        by_id = {note["id"]: row for note, row in zip(notes, group)}
        return [by_id[note["id"]] for note in ordered] if ordered is not None else None

    by_acct = defaultdict(lambda: {"in": [], "out": []})
    for f in flows:
        a = f["amount"] or ZERO
        if not f["payer_account"] or not f["payee_account"] or a <= 0:
            continue
        by_acct[f["payee_account"]]["in"].append(f)
        by_acct[f["payer_account"]]["out"].append(f)
    if subjects is not None:
        by_acct = {account: values for account, values in by_acct.items() if account in subjects}
    pairs = []
    used = set()
    # A minute window needs a time of day for the entry on the account being
    # examined: its own entry when the fact has one, else the fact's single
    # record, marked by time_source. A fact stays unassessed only when no
    # examined side of it has such a time.
    untimed, timed, dated = set(), set(), set()
    for acct, d in sorted(by_acct.items(), key=lambda kv: -sum((f["amount"] or ZERO for f in kv[1]["in"]), ZERO)):
        clocks = {}
        for f in (*d["in"], *d["out"]):
            clock = _ledger_clock(f, acct)
            if clock is None or clock[2]:
                untimed.add(f["id"])
                if clock is not None:
                    dated.add(f["id"])
            else:
                clocks[f["id"]] = clock
                timed.add(f["id"])
        for basis in sorted({clock[1] for clock in clocks.values()}):
            def at(row):
                return clocks[row["id"]][0]
            credits, debits = (sorted((f for f in d[side] if f["id"] in clocks and clocks[f["id"]][1] == basis), key=at)
                               for side in ("in", "out"))
            incoming = []
            for _, group in groupby(credits, key=at):
                ordered = source_order(list(group), acct)
                # Otherwise reusing an outflow would pick one same-time source
                # by import ID. Keep the unresolved group out of greedy pairing.
                if ordered is not None:
                    incoming.extend(ordered)
            out_groups = []
            for stamp, group in groupby(debits, key=at):
                group = list(group)
                ordered = source_order(group, acct)
                out_groups.append((stamp, ordered if ordered is not None else group, ordered is not None))
            out_times = [stamp for stamp, _, _ in out_groups]
            for fin in incoming:
                if len(pairs) >= max_pairs:
                    break
                fid = fin["id"]
                amt = fin["amount"] or ZERO
                if amt < min_amount or fid in used:
                    continue
                t0 = at(fin)
                t_end = t0 + timedelta(minutes=window_minutes)
                lo = bisect.bisect_left(out_times, t0)
                hi = bisect.bisect_right(out_times, t_end)
                acc, chosen = ZERO, []
                for k in range(lo, hi):   # 只扫窗口内的转出
                    if acc >= amt * (1 + tolerance):
                        break
                    _, group, proved = out_groups[k]
                    eligible = [fo for fo in group if fo["id"] != fid and fo["id"] not in used
                                and _time_relation(fin, fo, acct) == -1]
                    for fo in eligible:
                        # Unknown same-time outgoing order permits the whole
                        # eligible group, never an arbitrary matching prefix.
                        chosen.append(fo)
                        acc += fo["amount"] or ZERO
                        if proved and acc >= amt * (1 - tolerance):
                            break
                    if acc >= amt * (1 - tolerance):
                        break
                if chosen and abs(acc - amt) <= amt * tolerance:
                    pairs.append({
                        "account": acct, "in_flow": {"id": fid, "time": _ledger_time_text(fin, acct), "time_source": _clock_source(fin, acct),
                                                     "amount": amt, "from": fin["payer_name"],
                                                     "from_acct": fin["payer_account"], "currency": fin["currency"]},
                        "out_flows": [{"id": fo["id"], "time": _ledger_time_text(fo, acct), "time_source": _clock_source(fo, acct), "amount": fo["amount"],
                                       "to": fo["payee_name"], "to_acct": fo["payee_account"], "currency": fo["currency"]} for fo in chosen],
                        "out_total": acc, "diff": acc - amt,
                        "max_delay_min": round((at(chosen[-1]) - t0).total_seconds() / 60, 1),
                    })
                    used.add(fid)
                    for fo in chosen:
                        used.add(fo["id"])
    pairs.sort(key=lambda p: -p["in_flow"]["amount"])
    return {"count": len(pairs), "window_minutes": window_minutes, "tolerance": float(tolerance),
            "min_amount": min_amount, "pairs": pairs[:max_pairs], "_untimed": untimed - timed, "_date_only": dated - timed}


# ================= 7. 交易行为画像与离群检测 =================

def account_outliers(case_id, sigma=2.5, top=30, subjects=None, *, _flows=None):
    """账户行为特征与基准对比，Z-score 离群 → 疑似异常账户。
    subjects：自定义分析对象（账号或户名列表）。给定后只对这些账户做画像，
    基准分布也取自这些账户之间的对比。"""
    if not 0 < float(sigma) < float("inf"):
        raise ValueError("out_sigma must be positive and finite")
    flows = load_flows(case_id) if _flows is None else _flows
    selected = None
    if subjects:
        selected = set().union(*(resolve_endpoints(subject, flows) for subject in subjects))
    return _grouped(flows, _account_outliers, "outliers", sigma=float(sigma),
                    top=top, subjects=selected)


def _account_outliers(flows, sigma, top, subjects):
    # None means all accounts; an empty resolved set means no matching subject.
    sub = subjects
    feats = defaultdict(lambda: {"cnt": 0, "total": ZERO, "night": 0, "round": 0,
                                 "counter": set(), "amts": []})
    for f in flows:
        a = f["amount"] or ZERO
        parties = tuple(dict.fromkeys((f["payer_account"], f["payee_account"])))
        if sub is not None:
            parties = tuple(x for x in parties if x in sub)
        for acct in parties:
            if not acct:
                continue
            x = feats[acct]
            x["total"] += a
            if f.get("fact_joined") and f.get("fact_rest"):
                continue  # A fee inside a payment is money of the account, no payment more.
            x["cnt"] += 1
            x["amts"].append(a)
            hour = str(f.get("trade_time_wall", f.get("trade_time")) or "")[11:13]
            # A date-only record has no hour; its stored midnight is not a night trade.
            hh = int(hour) if hour.isdigit() and not f.get("_day_only") else None
            if hh is not None and (hh >= 22 or hh < 6):
                x["night"] += 1
            if a > 0 and (a % 10000) == 0:
                x["round"] += 1
        if f["payer_account"] and f["payee_account"]:
            if f["payer_account"] in feats:
                feats[f["payer_account"]]["counter"].add(f["payee_account"])
            if f["payee_account"] in feats:
                feats[f["payee_account"]]["counter"].add(f["payer_account"])
    if len(feats) < 5:
        return {"count": 0, "sigma": sigma, "outliers": []}

    import statistics
    dims = ["cnt", "total", "night", "round", "counter_size", "avg_amount"]
    data = []
    for acct, x in feats.items():
        data.append({"account": acct, "name": "", "cnt": x["cnt"], "total": round(x["total"], 2),
                     "night": x["night"], "round": x["round"],
                     "counter_size": len(x["counter"]),
                     "avg_amount": (x["total"] / x["cnt"]).quantize(CENT, rounding=ROUND_HALF_EVEN) if x["cnt"] else ZERO})
    # 补户名
    nm = {}
    for f in flows:
        nm.setdefault(f["payer_account"], f["payer_name"] or "")
        nm.setdefault(f["payee_account"], f["payee_name"] or "")
    for r in data:
        r["name"] = nm.get(r["account"], "")

    outliers = []
    for dim in dims:
        # Keep cent differences even at large magnitudes when establishing the
        # statistical baseline. Only the dimensionless final Z score is float.
        vals = [Decimal(r[dim]) for r in data]
        mean = statistics.mean(vals)
        std = statistics.pstdev(vals)
        if std <= 0:
            continue
        for r in data:
            z = float((Decimal(r[dim]) - mean) / std)
            r.setdefault("_z", {})[dim] = round(z, 2)
            if z >= sigma:
                outliers.append((z, r, dim))
    # 每账户取最高 z 维度
    best = {}
    for z, r, dim in outliers:
        if r["account"] not in best or z > best[r["account"]]["z"]:
            best[r["account"]] = {"account": r["account"], "name": r["name"], "z": round(z, 2),
                                  "dim": dim, "value": r[dim],
                                  "explain": {"cnt": "交易笔数异常多", "total": "交易总额异常大",
                                              "night": "深夜交易占比异常", "round": "整数金额交易异常多",
                                              "counter_size": "交易对手数量异常", "avg_amount": "单笔均额异常"}[dim]}
    result = sorted(best.values(), key=lambda x: -x["z"])[:top]
    return {"count": len(result), "sigma": sigma, "dims": dims, "outliers": result}


# ================= 汇总 =================

def run_all(case_id, params=None):
    p = params or {}
    algorithms = p.get("algorithms")
    if algorithms is None:
        algorithms = list(ALGORITHMS[:3])
        if p.get("path_src") and p.get("path_dst"):
            algorithms.append("paths")
    subjects = p.get("subjects") or []
    if isinstance(subjects, str):
        subjects = [x.strip() for x in re.split(r"[,，;；\n\r\s]+", subjects) if x.strip()]
    # One database read establishes the source snapshot for all algorithms and
    # report overview counts. The pure helpers only read these row dictionaries.
    from . import db
    from .import_coverage import import_coverage
    from . import confirmed_totals
    from .services.cases import undecided_groups
    with db._lock:
        flows = load_flows(case_id)
        coverage = import_coverage(case_id)
        undecided = undecided_groups(case_id)
        # The case page's own count and money; what confirmed events establish stays in ``funds``.
        fields = funds_projection.transaction_fields(flows)
        certainty = confirmed_totals.whole_case(case_id, fields)
    accounts = {flow[key] for flow in flows for key in ("payer_account", "payee_account") if flow[key]}
    funds = funds_projection.summarize_rows(flows)
    out = {"case_id": case_id, "funds": funds, "statistics_policy": funds_projection.SELECTION_POLICY, "subjects": subjects, "algorithms": list(algorithms), "money_contract": MONEY_CONTRACT,
           "source_snapshot": {"flows": fields["cnt"], "accounts": len(accounts), "import_coverage": coverage,
               "funds": funds, "amount_total": fields["total"], "amount_totals": fields["amount_totals"],
               "undecided_groups": undecided, "certainty": certainty, "statistics_policy": funds_projection.SELECTION_POLICY}}
    if "cycles" in algorithms:
        out["cycles"] = find_cycles(case_id, max_len=p.get("cycle_max_len", 4), max_cycles=p.get("cycle_max", 30),
                                    window_days=p.get("cycle_window_days", 7), min_total=p.get("cycle_min_total", 0),
                                    subjects=subjects, _flows=flows)
    if "fast_flows" in algorithms:
        out["fast_flows"] = match_fast_flows(
            case_id, window_minutes=p.get("ff_window_minutes", 30),
            tolerance=p.get("ff_tolerance", 0.25), min_amount=p.get("ff_min_amount", 1000),
            max_pairs=p.get("ff_max_pairs", 60), subjects=subjects, _flows=flows)
    if "outliers" in algorithms:
        out["outliers"] = account_outliers(case_id, sigma=p.get("out_sigma", 2.5), subjects=subjects, _flows=flows)
    if "paths" in algorithms:
        out["paths"] = _grouped(flows, _trace_paths, "paths", src=p["path_src"], dst=p["path_dst"],
                                max_hops=p.get("path_max_hops", 4), max_paths=p.get("path_max_paths", 50),
                                neighbor_limit=20,
                                **_path_options(flows, p["path_src"], p["path_dst"], p.get("path_order", "amount")))
    return out
