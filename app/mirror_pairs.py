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
import hashlib
import json

from . import db, time_precision
from .table_import import _ISO_CURRENCIES

POLICY = "ledger-mirror-pairs-v2"
TOLERANCE = timedelta(seconds=120)
PENDING_WINDOW = timedelta(hours=24)
GROUP_LIMIT = 64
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


def _pending_candidates(case_id, used):
    """Opposite own-ledger records of one key left unfolded by the rules."""
    rows = db.q_raw(f"""with base as (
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
                              and m.status in ('confirmed','conflict'))
        ), keys as (
            select payer_account,payee_account,amount,currency from base
            group by all having count(distinct self_account)>1
        ) select b.* from base b join keys k using (payer_account,payee_account,amount,currency)
        order by b.trade_time,b.id""", [case_id])
    return [row for row in rows if row["id"] not in used]


def _comparable(left, right, dated):
    """Within 24 hours on one comparable clock, else same or adjacent wall date."""
    if left["basis"] == right["basis"] and left["id"] not in dated and right["id"] not in dated:
        return abs(_clock(left) - _clock(right)) <= PENDING_WINDOW, True
    if left["trade_time"] is None or right["trade_time"] is None:
        return False, False
    return abs((left["trade_time"].date() - right["trade_time"].date()).days) <= 1, False


def _max_matching(payers, payees, edges):
    """Augmenting-path maximum matching, deterministic in (wall time, id) order."""
    match = {}

    def attempt(left, seen):
        for right in edges.get(left, ()):
            if right in seen:
                continue
            seen.add(right)
            if right not in match or attempt(match[right], seen):
                match[right] = left
                return True
        return False

    for left in payers:
        attempt(left, set())
    return {left: right for right, left in match.items()}


def _sources(case_id, flow_ids):
    found = defaultdict(set)
    if flow_ids:
        for row in db.q_raw("""select fs.flow_id,fs.source_id,fs.source_row,s.sha256,s.parser_version
                from flow_sources fs join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
                where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)]):
            found[row["flow_id"]].add((row["source_id"], int(row["source_row"]), row["sha256"] or "",
                                       row["parser_version"] or ""))
    return found


def group_key(member_ids):
    text = ",".join(str(value) for value in sorted(int(item) for item in member_ids))
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _score(sides, matched, dated):
    """Rule score for "one transfer" (P0 initial values; ticket 6 calibrates)."""
    payers, payees = sides
    timed = [pair for pair in matched if pair[2] is not None]
    single = len(payers) == 1 and len(payees) == 1
    if matched and len(timed) == len(matched):
        widest = max(pair[2] for pair in timed)
        if single:
            return 85 if widest <= 600 else 60
        return 60 if widest <= 600 else 30
    if single and matched and all(pair[3] == 0 for pair in matched):
        return 60
    return 30


def _pending(case_id, used, dated_hint):
    """Register pending judgment groups; return (pairs, groups)."""
    rows = _pending_candidates(case_id, used)
    if not rows:
        return [], []
    dated = dated_hint | _precision(case_id, rows)
    by_key = defaultdict(lambda: ([], []))
    for row in rows:
        by_key[(row["payer_account"], row["payee_account"], row["amount"], row["currency"])][
            0 if row["self_account"] == row["payer_account"] else 1].append(row)
    found_pairs, groups = [], []
    for payers, payees in by_key.values():
        if not payers or not payees:
            continue
        parent = {row["id"]: row["id"] for row in (*payers, *payees)}

        def root(value):
            while parent[value] != value:
                parent[value] = parent[parent[value]]
                value = parent[value]
            return value

        edges, meta = defaultdict(list), {}
        for left in payers:
            for right in payees:
                ok, timed = _comparable(left, right, dated)
                if ok:
                    edges[left["id"]].append(right["id"])
                    meta[(left["id"], right["id"])] = timed
                    parent[root(left["id"])] = root(right["id"])
        rows_by_id = {row["id"]: row for row in (*payers, *payees)}
        components = defaultdict(lambda: ([], []))
        for row in payers:
            if edges.get(row["id"]):
                components[root(row["id"])][0].append(row)
        for row in payees:
            if any(row["id"] in targets for targets in edges.values()):
                components[root(row["id"])][1].append(row)
        order = lambda row: (row["trade_time"], row["id"])
        for left_rows, right_rows in components.values():
            left_rows.sort(key=order)
            right_rows.sort(key=order)
            members = [row["id"] for row in (*left_rows, *right_rows)]
            local = {row["id"]: sorted(edges.get(row["id"], ()), key=lambda key: order(rows_by_id[key]))
                     for row in left_rows}
            matching = _max_matching([row["id"] for row in left_rows], right_rows, local)
            matched = []
            for left_id, right_id in sorted(matching.items(), key=lambda item: order(rows_by_id[item[0]])):
                left, right = rows_by_id[left_id], rows_by_id[right_id]
                timed = meta[(left_id, right_id)]
                gap = int(abs((_clock(left) - _clock(right)).total_seconds())) if timed else None
                days = abs((left["trade_time"].date() - right["trade_time"].date()).days)
                candidates = [row for row in (left, right) if row["id"] not in dated]
                kept = (candidates[0] if len(candidates) == 1
                        else min(left, right, key=lambda row: (row["trade_time"], row["id"])))
                folded = right if kept is left else left
                matched.append((kept["id"], folded["id"], gap, days))
            oversize = len(members) > GROUP_LIMIT
            score = _score(([row["id"] for row in left_rows], [row["id"] for row in right_rows]), matched, dated)
            facts = {"payer_count": len(left_rows), "payee_count": len(right_rows),
                     "amount": format(left_rows[0]["amount"], ".2f"), "currency": left_rows[0]["currency"],
                     "pairs": [{"kept": str(kept), "folded": str(folded), "gap_seconds": gap,
                                "dates": sorted({rows_by_id[kept]["trade_time"].date().isoformat(),
                                                 rows_by_id[folded]["trade_time"].date().isoformat()})}
                               for kept, folded, gap, _ in matched],
                     "least_count": len(members) - len(matched), "separate_count": len(members)}
            groups.append({"key": group_key(members), "members": members,
                           "sides": {row["id"]: "payer" for row in left_rows} | {row["id"]: "payee" for row in right_rows},
                           "oversize": oversize, "score": score, "facts": facts,
                           "pairs": [(kept, folded) for kept, folded, _, _ in matched]})
    return found_pairs, groups


def _decisions(case_id):
    """Current decision per member set: user > model > rule, then latest seq."""
    rows = db.q_raw("""select d.decision_id,d.seq,d.verdict,d.actor,m.flow_id,m.source_id,m.source_row,m.sha256,m.parser_version
        from mirror_decisions d join mirror_decision_members m on m.case_id=d.case_id and m.decision_id=d.decision_id
        where d.case_id=?""", [case_id])
    grouped = {}
    for row in rows:
        item = grouped.setdefault(row["decision_id"], {"seq": row["seq"], "verdict": row["verdict"], "actor": row["actor"],
                                                       "members": set(), "sources": defaultdict(set)})
        item["members"].add(int(row["flow_id"]))
        if row["source_id"]:  # '' marks a member recorded without any source
            item["sources"][int(row["flow_id"])].add((row["source_id"], int(row["source_row"]), row["sha256"], row["parser_version"]))
    return grouped


_PRIORITY = {"user": 3, "model": 2, "rule": 1}


def effective_decision(group_members, sources, decisions):
    """The decision that still binds these exact members and sources, if any."""
    members = set(group_members)
    valid = [item for item in decisions.values() if item["members"] == members
             and all(item["sources"].get(flow_id, set()) == sources.get(flow_id, set()) for flow_id in members)]
    if not valid:
        return None
    return max(valid, key=lambda item: (_PRIORITY.get(item["actor"], 0), item["seq"]))


def rebuild(case_id):
    """Replace this case's pairs and pending groups inside the caller's transaction.

    Returns True when the stored pairs or group verdicts changed.
    """
    found = pairs(case_id)
    used = {flow_id for kept, folded, _ in found for flow_id in (kept, folded)}
    _, groups = _pending(case_id, used, set())
    decisions = _decisions(case_id)
    sources = _sources(case_id, {member for group in groups for member in group["members"]})
    for group in groups:
        decision = effective_decision(group["members"], sources, decisions)
        group["verdict"] = decision["verdict"] if decision else None
        if group["verdict"] != "separate":
            rule = "decided_same" if group["verdict"] == "same" else "pending"
            found.extend((kept, folded, rule) for kept, folded in group["pairs"])
    stored_groups = {(row["group_key"], row["verdict"]) for row in db.q_raw(
        "select group_key,verdict from mirror_groups where case_id=?", [case_id])}
    db.x("delete from mirror_groups where case_id=?", [case_id])
    db.x("delete from mirror_group_members where case_id=?", [case_id])
    if groups:
        db.executemany("""insert into mirror_groups(case_id,group_key,stage,question,candidates,candidates_complete,
                location_json,source_revision,oversize,score_same,facts_json,policy,verdict)
                values (?,?,'same_pair','same_transfer','["same","separate"]',true,?,?,?,?,?,?,?)""",
            [(case_id, group["key"], json.dumps([str(value) for value in sorted(group["members"])]),
              hashlib.sha256(json.dumps(sorted((flow_id, *source) for flow_id in group["members"]
                                               for source in sorted(sources.get(flow_id, ()))),
                                        default=str).encode()).hexdigest()[:32],
              group["oversize"], group["score"], json.dumps(group["facts"], ensure_ascii=False),
              POLICY, group["verdict"]) for group in groups])
        db.executemany("insert into mirror_group_members(case_id,flow_id,group_key,side) values (?,?,?,?)",
                       [(case_id, flow_id, group["key"], group["sides"][flow_id])
                        for group in groups for flow_id in group["members"]])
    changed_groups = stored_groups != {(group["key"], group["verdict"]) for group in groups}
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
    return before != after or changed_groups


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


def decide(case_id, group, member_ids, verdict, expected_revision, *, actor="user"):
    """Record one same-pair decision (append-only) and refresh the folds.

    Only the user writes in P0-2; the caller never chooses the actor. A stale
    analysis revision, a changed group or an oversized group is refused (409),
    so a repeated click applies once.
    """
    from datetime import datetime, timezone
    from uuid import uuid4
    from fastapi import HTTPException
    from . import analysis_snapshot
    if verdict not in {"same", "separate"}:
        raise HTTPException(422, "认定只能是同一笔或两笔")
    with db._lock, db.transaction():
        analysis_snapshot.revision(case_id, expected_revision)
        rows = db.q_raw("select oversize,score_same,facts_json from mirror_groups where case_id=? and group_key=?",
                        [case_id, group])
        members = {int(row["flow_id"]): row["side"] for row in db.q_raw(
            "select flow_id,side from mirror_group_members where case_id=? and group_key=?", [case_id, group])}
        if not rows or set(members) != {int(value) for value in member_ids}:
            raise HTTPException(409, "同笔分组已变化，请重新打开追踪核对")
        if rows[0]["oversize"]:
            raise HTTPException(409, "该组记录过多，暂不能在此认定")
        sources = _sources(case_id, set(members))
        current = effective_decision(set(members), sources, _decisions(case_id))
        previous = None
        if current is not None:
            previous = next(row["decision_id"] for row in db.q_raw(
                "select decision_id from mirror_decisions where case_id=? and seq=?", [case_id, current["seq"]]))
        seq = db.q_raw("select coalesce(max(seq),0)+1 n from mirror_decisions where case_id=?", [case_id])[0]["n"]
        decision_id = uuid4().hex
        basis = {"facts": json.loads(rows[0]["facts_json"]), "score_same": rows[0]["score_same"]}
        db.x("""insert into mirror_decisions(case_id,decision_id,seq,verdict,actor,score_same,basis_json,policy,
                created_at_utc,supersedes) values (?,?,?,?,?,?,?,?,?,?)""",
             [case_id, decision_id, seq, verdict, actor, rows[0]["score_same"], json.dumps(basis, ensure_ascii=False),
              POLICY, datetime.now(timezone.utc).replace(tzinfo=None), previous])
        db.executemany("""insert into mirror_decision_members(case_id,decision_id,flow_id,side,source_id,source_row,
                sha256,parser_version) values (?,?,?,?,?,?,?,?)""",
            [(case_id, decision_id, flow_id, side, *source)
             for flow_id, side in members.items() for source in (sorted(sources.get(flow_id, ())) or [("", 0, "", "")])])
        rebuild(case_id)
        analysis_snapshot.invalidate(case_id, refresh_source_index=False)
        revision = analysis_snapshot.revision(case_id)
    return {"decision_id": decision_id, "group_key": group, "verdict": verdict, "analysis_revision": revision}


def pending_on_canvas(case_id, canvas_id):
    """Undecided, in-limit groups with tracked members on both sides of this canvas."""
    rows = db.q_raw("""select g.group_key,g.score_same,g.facts_json,m.flow_id,m.side,
            exists(select 1 from tracked_flows t where t.case_id=m.case_id and t.canvas_id=? and t.flow_id=m.flow_id) tracked
        from mirror_groups g join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        where g.case_id=? and g.verdict is null and not g.oversize
          and g.group_key in (select m2.group_key from mirror_group_members m2 join tracked_flows t
              on t.case_id=m2.case_id and t.flow_id=m2.flow_id and t.canvas_id=? where m2.case_id=?)
        order by g.group_key,m.flow_id""", [canvas_id, case_id, canvas_id, case_id])
    groups = {}
    for row in rows:
        item = groups.setdefault(row["group_key"], {"group_key": row["group_key"], "score_same": row["score_same"],
                                                    "facts": json.loads(row["facts_json"]), "payer_ids": [], "payee_ids": [],
                                                    "tracked_sides": set()})
        item[row["side"] + "_ids"].append(str(row["flow_id"]))
        if row["tracked"]:
            item["tracked_sides"].add(row["side"])
    return [{**{key: value for key, value in item.items() if key != "tracked_sides"},
             "member_ids": sorted(item["payer_ids"] + item["payee_ids"], key=int)}
            for item in groups.values() if item["tracked_sides"] == {"payer", "payee"}]


def groups_for_rows(case_id, flow_ids):
    """Groups touching these records, with their current verdict (context modal)."""
    if not flow_ids:
        return []
    keys = [row["group_key"] for row in db.q_raw(
        "select distinct group_key from mirror_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, sorted({int(value) for value in flow_ids})])]
    if not keys:
        return []
    rows = db.q_raw("""select g.group_key,g.score_same,g.facts_json,g.verdict,g.oversize,m.flow_id,m.side
        from mirror_groups g join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        where g.case_id=? and g.group_key in (select unnest(?::varchar[])) order by g.group_key,m.flow_id""",
        [case_id, keys])
    groups = {}
    for row in rows:
        item = groups.setdefault(row["group_key"], {"group_key": row["group_key"], "score_same": row["score_same"],
                                                    "facts": json.loads(row["facts_json"]), "verdict": row["verdict"],
                                                    "oversize": row["oversize"], "payer_ids": [], "payee_ids": []})
        item[row["side"] + "_ids"].append(str(row["flow_id"]))
    return [{**item, "member_ids": sorted(item["payer_ids"] + item["payee_ids"], key=int)} for item in groups.values()]


def undecided_count(case_id, canvas_id=None):
    """Undecided groups (case-wide, or with both sides on a canvas) for export notes."""
    if canvas_id is not None:
        return len(pending_on_canvas(case_id, canvas_id))
    return db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [case_id])[0]["n"]


def least_count_note(count):
    return f"{count} 组可能为同一笔的两侧记录尚未认定，按最少笔数计" if count else ""
