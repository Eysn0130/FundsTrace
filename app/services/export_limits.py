"""Tables that may have been cut where a platform's export limit stops them. A clue, never a decision.

An account, or a whole member, whose ledger rows number an exact multiple of
STEP (at least LEAST) may have been exported up to a limit, with the rest left
out. Nothing here changes a row, a total or a question: the import's receipt
states it (`table_summary.export_limit_suspects`), and a reader of the case
(`open_ends`) takes care not to conclude anything past the last row.

An export stops at its last row. Listed from early to late, what is missing
lies after that row's time; listed from late to early, before it. Where the
order cannot be told, either side may be missing.

What the bank itself states (查询反馈结果原因：查询时间范围超限) is certain and
kept apart: `stated`, and `table_summary.query_limits` in the receipt.

Everything is computed from the stored journal and flows, so a case restored
from a package or imported by an earlier version answers alike, and importing
the rest of a table, or withdrawing it, changes the answer at once.
"""
import json

from app import account_keys, db, feedback_limits, table_structure_reading as structure, table_tiered_headers

STEP, LEAST = 1000, 2000
# Of the times that change from row to row, how many may run against the order of the list.
_AGAINST = 0.01
# Rows that are no posting of a ledger: headings, notes, totals.
_NOT_LEDGER = ("blank_record", "repeated_header", "preamble", "auxiliary_table", "feedback_only",
               table_tiered_headers.PARENT_REASON, structure.UPPER_HEADER_REASON, structure.ROW_GROUP_REASON,
               structure.SUMMARY_ROW_REASON, structure.FOOTER_REASON, structure.TOTAL_REASON)

# A held row has no flow: its own account and time are what the row itself was read to state.
_ROWS = """
    kept as (
        select r.source_id, r.member_path, r.source_row, r.record_no, f.id as flow_id, f.self_account, f.trade_time,
               case when f.id is null then json_extract_string(r.details_json, '$.source_ledger_evidence') end as held
        from import_records r
        left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        left join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where r.case_id=? and r.source_id in (select unnest(?::varchar[]))
          and r.disposition not in ('auxiliary','attachment') and r.reason_code not in (select unnest(?::varchar[]))
    ), ledger_rows as (
        select k.source_id, k.member_path, k.source_row, k.flow_id,
               nullif(trim(coalesce(k.self_account, json_extract_string(k.held, '$.row.self_account'),
                                    i.account_value, i.card_value, '')), '') as account,
               coalesce(k.trade_time, try_cast(json_extract_string(k.held, '$.row.trade_time') as timestamp)) as stamp
        from kept k
        left join import_identity_cells i on k.flow_id is null and i.case_id=? and i.source_id=k.source_id
             and i.record_no=k.record_no and i.side='self'
    )"""


def _counted(case_id, sources, by_account):
    group = "source_id, member_path" + (", account" if by_account else "")
    return db.q_raw(f"""with {_ROWS}, steps as (
            select *, lag(stamp) over (partition by {group} order by source_row) as previous from ledger_rows
            {"where account is not null" if by_account else ""}
        )
        select {group}, count(*) as n, count(distinct account) as accounts,
               min(source_row) as first_row, max(source_row) as last_row,
               arg_min_null(stamp, source_row) as first_time, arg_max_null(stamp, source_row) as last_time,
               arg_max_null(flow_id, source_row) as last_flow,
               count(*) filter (where stamp > previous) as later, count(*) filter (where stamp < previous) as earlier
        from steps group by {group} having count(*) >= ? and count(*) % ? = 0 order by {group}""",
        [int(case_id), list(sources), list(_NOT_LEDGER), int(case_id), LEAST, STEP])


def _listed(row):
    changes = row["later"] + row["earlier"]
    first, last = row["first_time"], row["last_time"]
    if not changes or first is None or last is None:
        return None
    if first < last and row["earlier"] <= changes * _AGAINST:
        return "forward"
    return "reverse" if first > last and row["later"] <= changes * _AGAINST else None


def _found(case_id, sources, documents):
    """[(suspect, the flow of its last row or None)]; ``documents`` maps (source, member) to its heading rows."""
    accounts = _counted(case_id, sources, True)
    whole = [row for row in _counted(case_id, sources, False)
             # A member of one account is that account's.
             if not any((row["source_id"], row["member_path"], row["n"]) == (each["source_id"], each["member_path"], each["n"])
                        for each in accounts)]
    found = []
    for scope, rows in (("account", accounts), ("member", whole)):
        for row in rows:
            headers = [at for at in documents.get((row["source_id"], row["member_path"]), ()) if at < row["first_row"]]
            found.append(({
                "source_id": row["source_id"], "scope": scope, "member_path": row["member_path"],
                "header_row": max(headers, default=None),
                "self_account": row["account"] if scope == "account" else None, "rows": row["n"],
                "first_row": row["first_row"], "last_row": row["last_row"],
                "first_time": row["first_time"] and row["first_time"].isoformat(sep=" "),
                "last_time": row["last_time"] and row["last_time"].isoformat(sep=" "), "listed": _listed(row)},
                row["last_flow"]))
    return found


def _headings(source_id, documents):
    return {(source_id, document["member_path"]): document.get("header_rows") or () for document in documents or ()}


def suspects(case_id, source_id, documents):
    """The receipt's entries for one source just written, in the caller's transaction.

    One that another member of the same source goes on from, or whose balance another member's meets, is not listed."""
    return [{key: value for key, value in entry.items() if key != "source_id"}
            for entry, flow in _found(case_id, [source_id], _headings(source_id, documents))
            if not any(_continued(case_id, entry, flow, [source_id]))]


def stated(case_id, sources=None):
    """The accounts whose query the bank says went past its limit, once each per member. Certain, not a clue."""
    found = {}
    for row in db.q_raw(f"""select r.source_id, r.member_path, r.source_row,
                json_extract_string(r.details_json, '$.{feedback_limits.DETAIL_FIELD}') as stated
            from import_records r where r.case_id=? and r.source_id in (select unnest(?::varchar[]))
              and r.disposition='non_transaction' and r.reason_code in (select unnest(?::varchar[]))
              and contains(r.details_json, ?) order by r.source_id, r.record_no""",
            [int(case_id), _active(case_id) if sources is None else list(sources),
             list(feedback_limits.REASONS), feedback_limits.DETAIL_FIELD]):
        if (limit := feedback_limits.read(row["stated"])) is None:
            continue
        found.setdefault((row["source_id"], row["member_path"], limit["account"], limit["card"]), {
            "source_id": row["source_id"], "member_path": row["member_path"], "source_row": row["source_row"],
            "self_account": limit["account"] or None, "self_card": limit["card"] or None, "reason": limit["reason"]})
    return list(found.values())


def query_limits(case_id, source_id):
    """The receipt's entries of ``stated`` for one source."""
    return [{key: value for key, value in entry.items() if key != "source_id"} for entry in stated(case_id, [source_id])]


_SPELLED = "regexp_replace({}, '[\\s''\\-]', '', 'g')"
_MOVED = """case when f.self_account=f.payee_account and f.self_account is distinct from f.payer_account then f.amount
                 when f.self_account=f.payer_account and f.self_account is distinct from f.payee_account then -f.amount end"""


def _one_account(left, right):
    """One number written alike, or split into groups on one side only; split elsewhere it is another."""
    places, other = account_keys._splits(left), account_keys._splits(right)
    return places == other or not places or not other


def _last(case_id, entry, flow):
    if flow is None or entry["listed"] is None or entry["scope"] != "account":
        return None
    [last] = db.q_raw(f"select f.trade_time, f.balance, f.currency, {_MOVED} as moved from flows f where f.case_id=? and f.id=?",
                      [int(case_id), flow])
    return None if last["trade_time"] is None or last["balance"] is None or last["moved"] is None else last


def _closes(row, last, after):
    return row["balance"] is not None and row["moved"] is not None and (
        row["balance"] - row["moved"] == last["balance"] if after
        else row["balance"] == last["balance"] - last["moved"])


def _goes_on(case_id, entry, flow, last, sources):
    """Whether another member holds the last row itself and, standing next to it, the posting that follows.

    The cut member's own rows prove nothing, wherever else they are listed: a
    second copy, or a shorter earlier export, ends where this one does or before."""
    after = entry["listed"] == "forward"
    holders = db.q_raw("""select distinct r.source_id, r.member_path, r.source_row from flow_sources s
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where s.case_id=? and s.flow_id=? and s.source_id in (select unnest(?::varchar[]))
              and (s.source_id<>? or r.member_path<>?)""",
        [int(case_id), flow, sources, entry["source_id"], entry["member_path"]])
    for held in holders:
        for side, nearest in ((">", "min"), ("<", "max")):
            # The nearest ledger row of this account, or of none it states, on each side of the last row.
            beside = db.q_raw(f"""with {_ROWS}, near as (
                    select * from ledger_rows where member_path=? and source_row {side} ?
                      and (account is null or {_SPELLED.format("account")}={_SPELLED.format("?::varchar")}))
                select f.trade_time, f.balance, f.currency, f.self_account, {_MOVED} as moved,
                       exists (select 1 from flow_sources s join import_records r on r.case_id=s.case_id
                               and r.source_id=s.source_id and r.record_no=s.source_row
                               where s.case_id=f.case_id and s.flow_id=f.id and s.source_id=? and r.member_path=?) as known
                from near left join flows f on f.case_id=? and f.id=near.flow_id
                where near.source_row=(select {nearest}(source_row) from near)""",
                [int(case_id), [held["source_id"]], list(_NOT_LEDGER), int(case_id), held["member_path"], held["source_row"],
                 entry["self_account"], entry["source_id"], entry["member_path"], int(case_id)])
            if len(beside) == 1 and not beside[0]["known"] and beside[0]["trade_time"] is not None:
                [row] = beside
                if (row["currency"] == last["currency"] and _one_account(row["self_account"], entry["self_account"])
                        and (row["trade_time"] >= last["trade_time"] if after else row["trade_time"] <= last["trade_time"])
                        and _closes(row, last, after)):
                    return True
    return False


def _balance_meets(case_id, entry, flow, last, sources):
    """Whether the nearest posting elsewhere has a balance that meets the last row's.

    It shows that whatever is missing between them nets to zero, not that nothing is."""
    after = entry["listed"] == "forward"
    side, nearest = (">", "min") if after else ("<", "max")
    elsewhere = db.q_raw(f"""with own as (
            select s.flow_id from flow_sources s
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where s.case_id=? and s.source_id=? and r.member_path=?
        ), other as (
            select distinct f.id, f.trade_time, f.balance, f.self_account, {_MOVED} as moved
            from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            where f.case_id=? and s.source_id in (select unnest(?::varchar[]))
              and f.id not in (select flow_id from own where flow_id is not null)
              and {_SPELLED.format("f.self_account")}={_SPELLED.format("?::varchar")}
              and f.currency is not distinct from ? and f.trade_time {side}= ?)
        select balance, moved, self_account from other where trade_time=? or trade_time=(
            select {nearest}(trade_time) from other where trade_time {side} ?)""",
        [int(case_id), entry["source_id"], entry["member_path"], int(case_id), sources, entry["self_account"],
         last["currency"], *[last["trade_time"]] * 3])
    return any(_closes(row, last, after) and _one_account(row["self_account"], entry["self_account"]) for row in elsewhere)


def _continued(case_id, entry, flow, sources):
    """(whether another member goes on from the last row, whether the nearest posting elsewhere meets its balance)."""
    last = _last(case_id, entry, flow)
    if last is None:
        return False, False
    if _goes_on(case_id, entry, flow, last, sources):
        return True, True
    return False, _balance_meets(case_id, entry, flow, last, sources)


def _active(case_id):
    """The case's sources in force."""
    return [row["source_id"] for row in db.q_raw("""select s.source_id from import_sources s where s.case_id=?
            and not exists (select 1 from import_source_operations o
                            where o.case_id=s.case_id and o.source_id=s.source_id and not o.active)
            order by s.source_id""", [int(case_id)])]


def _ledger_key(case_id, flow):
    """The account the canvas shows for the own side of a flow."""
    if flow is None:
        return None
    [row] = db.q_raw("""select coalesce(e.entity_id,f.self_account) as account from flows f
            left join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='self'
            where f.case_id=? and f.id=?""", [int(case_id), flow])
    return row["account"] or None


def open_ends(case_id):
    """The suspected cuts of the case's sources in force that nothing else in the case goes on from.

    Each is a receipt entry with its ``source_id``, ``last_account`` (the
    canvas's account of the last row) and ``missing``: "after" or "before" the
    last row's time, or "either". Only a member that lists the
    last row and the posting next to it closes a cut. A table beginning after
    the last row leaves it open, with ``balance_meets`` true where the two
    balances meet: rows that net to zero may still be missing between them. A
    member's own cut says nothing about which of its accounts lost rows, so
    it is never taken as continued.
    """
    sources = _active(case_id)
    if not sources:
        return []
    found = _found(case_id, sources, {})
    if found:
        named = sorted({entry["source_id"] for entry, _flow in found})
        documents = {}
        for row in db.q_raw("""select import_id, json_extract(result_json, '$.table_summary.documents') as documents
                from import_sessions where case_id=? and import_id in (select unnest(?::varchar[]))""", [int(case_id), named]):
            documents.update(_headings(row["import_id"], json.loads(row["documents"] or "[]")))
        for entry, _flow in found:
            headers = documents.get((entry["source_id"], entry["member_path"]), ())
            entry["header_row"] = max((at for at in headers if at < entry["first_row"]), default=None)
    opened = []
    for entry, flow in found:
        goes_on, balance_meets = _continued(case_id, entry, flow, sources)
        if not goes_on:
            opened.append({**entry, "missing": {"forward": "after", "reverse": "before"}.get(entry["listed"], "either"),
                           "balance_meets": balance_meets, "last_account": _ledger_key(case_id, flow)})
    return opened


def _when(entry):
    if entry["missing"] == "after":
        return f"{entry['last_time']} 之后"
    return f"{entry['last_time']} 之前" if entry["missing"] == "before" else "前后"


def incomplete_ledgers(case_id):
    """{ledger account: notes} for the accounts to ask for again: a stated limit, or a suspected cut nothing meets.

    The key is the account the canvas uses. A stated account without a posting in the case has no entry."""
    notes = {}
    for entry in open_ends(case_id):
        # Of a member of several accounts only the one its last row belongs to can be told to stop there.
        if not entry["balance_meets"] and entry["last_account"]:
            notes.setdefault(entry["last_account"], []).append(
                f"本人流水疑似截断：一份原件恰为 {entry['rows']} 行，{_when(entry)}可能有缺")
    limits = stated(case_id)
    if limits:
        numbers = {number: entry["reason"] for entry in limits for number in (entry["self_account"], entry["self_card"]) if number}
        for row in db.q_raw("""select distinct coalesce(e.entity_id,f.self_account) as account, f.self_account as number
                from flows f left join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='self'
                where f.case_id=? and f.self_account in (select unnest(?::varchar[]))""", [int(case_id), list(numbers)]):
            note = f"银行反馈：{numbers[row['number']]}，本人流水不全"
            if note not in notes.setdefault(row["account"], []):
                notes[row["account"]].insert(0, note)
    return notes
