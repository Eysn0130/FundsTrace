"""Two-ledger mirrors: one transfer booked in the payer's and the payee's ledger.

A pair is a display and statistics fold, never an event confirmation. Both
original records stay untouched; withdrawing either source dissolves the pair
on the next rebuild. Rules (ticket P0-1, restoring the v0.1.14 graph rule):

1. Same payer, payee, positive amount, ISO currency and time basis; one record
   from each endpoint's own ledger (self_account is exactly that endpoint).
   Records within one ledger never pair. Each record pairs at most once.
2. Timed records pair FIFO in (clock, id) order within 120 seconds (seconds
   truncated). The earlier record is kept, the later one folded.
3. Remaining records pair on the same source date when at least one side has
   date precision only, in record order, unless that date is the first or last
   day of either ledger's coverage. The timed record (else the lower ID) is kept.

Confirmed and conflicting event members never enter: reference proof wins.
Records already registered in a pending pair group (bank posting-pair or trial
pair adjudication) stay with that registry; P0-2 judges them as pending groups.
"""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import timedelta

from . import db, time_precision
from .table_import import _ISO_CURRENCIES

POLICY = "ledger-mirror-pairs-v1"
TOLERANCE = timedelta(seconds=120)
_CURRENCIES_SQL = "(" + ",".join("'" + value + "'" for value in sorted(_ISO_CURRENCIES)) + ")"


def _candidates(case_id):
    """Only keys with records from at least two different own ledgers."""
    return db.q_raw(f"""with base as (
            select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
                f.trade_time,f.trade_time_utc,
                case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
            from effective_flows f
            where f.case_id=? and f.amount>0 and f.currency in {_CURRENCIES_SQL}
              and coalesce(f.payer_account,'')<>'' and coalesce(f.payee_account,'')<>''
              and f.payer_account<>f.payee_account
              and f.self_account in (f.payer_account,f.payee_account)
              and coalesce(f.trade_time_utc,f.trade_time) is not null
              and not exists (select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                              and (m.status in ('confirmed','conflict') or m.pending_group is not null))
        ), keys as (
            select payer_account,payee_account,amount,currency,basis from base
            group by all having count(distinct self_account)>1
        ) select b.* from base b join keys k using (payer_account,payee_account,amount,currency,basis)
        order by coalesce(b.trade_time_utc,b.trade_time),b.id""", [case_id])


def _clock(row):
    return row["trade_time_utc"] if row["trade_time_utc"] is not None else row["trade_time"]


def _precision(case_id, rows):
    """Date-only records among midnight candidates, judged like trace review."""
    midnight = [row["id"] for row in rows if row["trade_time"] is not None
                and row["trade_time"].hour == row["trade_time"].minute == row["trade_time"].second == 0
                and row["trade_time"].microsecond == 0]
    if not midnight:
        return set()
    evidence = {row["flow_id"]: row for row in db.q_raw("""
        select fs.flow_id,
            json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
            json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited,
            json_extract_string(r.details_json,'$.sheet') sheet
        from flow_sources fs
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
        where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
        qualify row_number() over (partition by fs.flow_id order by
            (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1""",
        [case_id, midnight])}
    dated = set()
    for row in rows:
        if row["id"] in midnight:
            kind, _ = time_precision.of(row["trade_time"], evidence.get(row["id"]) or {})
            if kind in {"date", "date_or_midnight"}:
                dated.add(row["id"])
    return dated


def _coverage(case_id, accounts):
    if not accounts:
        return {}
    return {row["self_account"]: (row["first_day"], row["last_day"]) for row in db.q_raw("""
        select self_account,min(cast(trade_time as date)) first_day,max(cast(trade_time as date)) last_day
        from effective_flows where case_id=? and self_account in (select unnest(?::varchar[]))
          and trade_time is not null group by self_account""", [case_id, sorted(accounts)])}


def pairs(case_id):
    """Return [(kept_id, folded_id, rule)] for the current effective case."""
    rows = _candidates(case_id)
    if not rows:
        return []
    dated = _precision(case_id, rows)
    result, used = [], set()
    queues = defaultdict(deque)
    for row in rows:
        if row["id"] in dated:
            continue
        key = (row["payer_account"], row["payee_account"], row["amount"], row["currency"], row["basis"])
        stamp = _clock(row).replace(microsecond=0)
        queue = queues[key]
        while queue and stamp - queue[0][0] > TOLERANCE:
            queue.popleft()
        if queue and queue[0][1] != row["self_account"]:
            _, _, kept = queue.popleft()
            result.append((kept, row["id"], "120s"))
            used.update((kept, row["id"]))
        else:
            queue.append((stamp, row["self_account"], row["id"]))
    if dated:
        rest = [row for row in rows if row["id"] not in used]
        coverage = _coverage(case_id, {row["self_account"] for row in rest})
        days = defaultdict(list)
        for row in rest:
            day = row["trade_time"].date() if row["trade_time"] is not None else None
            if day is not None:
                days[(row["payer_account"], row["payee_account"], row["amount"], row["currency"],
                      row["basis"], day)].append(row)
        for (*_, day), members in days.items():
            if not any(row["id"] in dated for row in members):
                continue
            waiting = deque()
            for row in sorted(members, key=lambda item: item["id"]):
                partner = next((item for item in waiting if item["self_account"] != row["self_account"]
                                and (item["id"] in dated or row["id"] in dated)), None)
                if partner is None:
                    waiting.append(row)
                    continue
                if any(day in coverage.get(item["self_account"], ()) for item in (partner, row)):
                    # Boundary day of either ledger: left for user judgment (P0-2).
                    waiting.remove(partner)
                    continue
                waiting.remove(partner)
                timed = [item for item in (partner, row) if item["id"] not in dated]
                kept = timed[0] if timed else min(partner, row, key=lambda item: item["id"])
                folded = row if kept is partner else partner
                result.append((kept["id"], folded["id"], "same_day"))
    return result


def rebuild(case_id):
    """Replace this case's pairs inside the caller's transaction.

    Returns True when the stored pairs changed.
    """
    found = pairs(case_id)
    before = {(row["flow_id"], row["kept_id"], row["peer_id"], row["rule"]) for row in db.q_raw(
        "select flow_id,kept_id,peer_id,rule from mirror_pairs where case_id=?", [case_id])}
    after = {(folded, kept, kept, rule) for kept, folded, rule in found} | {
        (kept, kept, folded, rule) for kept, folded, rule in found}
    db.x("delete from mirror_pairs where case_id=?", [case_id])
    if found:
        values = [(case_id, folded, kept, kept, rule) for kept, folded, rule in found]
        values += [(case_id, kept, kept, folded, rule) for kept, folded, rule in found]
        db.executemany("insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,?)", values)
    db.x("insert into mirror_state(case_id,policy) values (?,?) on conflict(case_id) do update set policy=excluded.policy",
         [case_id, POLICY])
    return before != after


def ensure():
    """Startup: compute pairs for cases written before this policy existed."""
    from . import analysis_snapshot
    stale = db.q_raw("""select c.id case_id from cases c left join mirror_state m on m.case_id=c.id
        where coalesce(m.policy,'')<>? and exists(select 1 from flows f where f.case_id=c.id)""", [POLICY])
    if stale:
        with db.transaction():
            for row in stale:
                # Only a case whose counts actually change gets a new revision.
                if rebuild(row["case_id"]):
                    analysis_snapshot.invalidate(row["case_id"])
        db.con().execute("checkpoint")
