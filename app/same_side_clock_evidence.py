"""Printed hours can rule out a common time for opposite marks on a stored day."""
from datetime import time

from . import db, time_precision
from .table_cancellation_links import active_support_sql


def hours(case_id, candidates, book):
    """Only a unanimous hour from every active print of the posting, including duplicates.

    A single locator chosen for display could hide a date-only or conflicting statement. Keep the
    journal on the streaming side of the join. A link without its evidence also leaves the hour open.
    """
    stamps = {key: row["trade_time"] for key, row in candidates.items()
              if row["trade_time_utc"] is None and row["trade_time"].time() == time.min}
    if not stamps:
        return {}
    copies = {}
    if book != "flows":
        # The book can retain one of several prints when another one names its currency.
        from .source_ledger import open_currency_twins_sql
        copies = {row["flow_id"]: row["kept_id"] for row in db.q_raw(f"""
            select flow_id,kept_id from ({open_currency_twins_sql(int(case_id))})
            where flow_id<>kept_id and kept_id in (select unnest(?::bigint[]))""", [sorted(stamps)])}
    seen = {}
    with db.raw_rows(f"""
            with links as materialized (
                select s.case_id,s.source_id,s.source_row,s.flow_id from flow_sources s
                where s.case_id=? and s.flow_id in (select unnest(?::bigint[])) and {active_support_sql('s')})
            select l.flow_id,json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited
            from import_records r right join links l
              on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
                and r.disposition in ('imported','duplicate')""", [case_id, sorted(stamps.keys() | copies.keys())]) as rows:
        for row in rows:
            flow = copies.get(row["flow_id"], row["flow_id"])
            hour = time_precision.bounded_hour(stamps[flow], row)
            seen[flow] = hour if seen.get(flow, hour) == hour else None
    return {flow: hour for flow, hour in seen.items() if hour is not None}
