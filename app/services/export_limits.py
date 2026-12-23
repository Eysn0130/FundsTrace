"""Tables that may have been cut where a platform's export limit stops them. A clue, never a decision.

An account, or a whole member, whose ledger rows number an exact multiple of
STEP (at least LEAST) may have been exported up to a limit, with the rest left
out. Nothing here changes a row, a total or a question: the import's receipt
states it (`table_summary.export_limit_suspects`), and a reader of the case
(`open_ends`) takes care not to conclude anything past the last row.

An export stops at its last row. Listed from early to late, what is missing
lies after that row's time; listed from late to early, before it. Where the
order cannot be told, either side may be missing.

Everything is computed from the stored journal and flows, so a case restored
from a package or imported by an earlier version answers alike, and importing
the rest of a table, or withdrawing it, changes the answer at once.
"""
import json

from app import db, table_structure_reading as structure, table_tiered_headers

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
    """The receipt's entries for one source just written, in the caller's transaction."""
    return [{key: value for key, value in entry.items() if key != "source_id"}
            for entry, _flow in _found(case_id, [source_id], _headings(source_id, documents))]


_SPELLED = "regexp_replace({}, '[\\s''\\-]', '', 'g')"
_MOVED = """case when f.self_account=f.payee_account and f.self_account is distinct from f.payer_account then f.amount
                 when f.self_account=f.payer_account and f.self_account is distinct from f.payee_account then -f.amount end"""


def _goes_on(case_id, entry, flow, sources):
    """Whether another member or source holds the posting next to the last row, its balance closing with it.

    Standing next in time proves nothing: only the two balances show that no row between them is missing."""
    if flow is None or entry["listed"] is None or entry["scope"] != "account":
        return False
    [last] = db.q_raw(f"select f.trade_time, f.balance, f.currency, {_MOVED} as moved from flows f where f.case_id=? and f.id=?",
                      [int(case_id), flow])
    if last["trade_time"] is None or last["balance"] is None or last["moved"] is None:
        return False
    after = entry["listed"] == "forward"
    side, nearest = (">", "min") if after else ("<", "max")
    elsewhere = db.q_raw(f"""with other as (
            select distinct f.id, f.trade_time, f.balance, {_MOVED} as moved
            from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where f.case_id=? and s.source_id in (select unnest(?::varchar[]))
              and (s.source_id<>? or r.member_path<>?) and f.id<>?
              and {_SPELLED.format("f.self_account")}={_SPELLED.format("?::varchar")}
              and f.currency is not distinct from ? and f.trade_time {side}= ?)
        select balance, moved from other where trade_time=? or trade_time=(
            select {nearest}(trade_time) from other where trade_time {side} ?)""",
        [int(case_id), sources, entry["source_id"], entry["member_path"], flow, entry["self_account"], last["currency"],
         *[last["trade_time"]] * 3])
    return any(row["balance"] is not None and row["moved"] is not None and (
        row["balance"] - row["moved"] == last["balance"] if after
        else row["balance"] == last["balance"] - last["moved"]) for row in elsewhere)


def open_ends(case_id):
    """The suspected cuts of the case's sources in force that nothing else in the case goes on from.

    Each is a receipt entry with its ``source_id`` and ``missing``: "after" or
    "before" the last row's time, or "either". A member's own cut says nothing
    about which of its accounts lost rows, so it is never taken as continued.
    """
    sources = [row["source_id"] for row in db.q_raw("""select s.source_id from import_sources s where s.case_id=?
            and not exists (select 1 from import_source_operations o
                            where o.case_id=s.case_id and o.source_id=s.source_id and not o.active)
            order by s.source_id""", [int(case_id)])]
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
    return [{**entry, "missing": {"forward": "after", "reverse": "before"}.get(entry["listed"], "either")}
            for entry, flow in found if not _goes_on(case_id, entry, flow, sources)]
