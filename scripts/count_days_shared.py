"""Numbers only: how many payments two files that disagree in another row of the days they share would newly count twice.

    cd <worktree on claude/count-days-shared>
    FUND_DATA_DIR=<isolated copy of a case database> PYTHONPATH=. .venv/bin/python scripts/count_days_shared.py <case id> [...]
Take a copy: opening it compares its accounts again under this commit. Never prints a name, a number, an amount or a file.

A payment is looked at where two files state it, none of its rows writes a balance or a transaction number, and one file names the
other party and the other file doesn't. It is folded today by second and amount alone. "disagree": one of the two files lacks a
payment (amount, currency, side) that the other has within the days both cover, and nothing excuses it:
  - the file that lacks it holds a row that waits, was not read or was taken out with its reversal (one row excuses one payment);
  - the file that lacks it holds only the other direction;
  - the file that lacks it writes one kind of payment throughout, and the payment is of another kind, or of none.
"""
from collections import Counter, defaultdict
import datetime as dt
import sys


def lists_of(db, case_id):
    """``{(source, member, own account): [(moment, amount, currency, paid, kind)]}`` and the rows of each file that wait."""
    held, waits = defaultdict(list), Counter()
    for row in db.q_raw("""select fs.source_id,r.member_path,f.self_account own,coalesce(f.trade_time_utc,f.trade_time) moment,f.amount,
              coalesce(f.currency,'CNY') currency,f.payer_account=f.self_account paid,trim(coalesce(f.summary,'')) kind
            from flow_sources fs join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
            where fs.case_id=? and r.disposition in ('imported','duplicate') and f.trade_time is not null and f.amount<>0""", [case_id]):
        held[row["source_id"], row["member_path"], row["own"]].append((row["moment"], (row["amount"], row["currency"], row["paid"]), row["kind"]))
    for row in db.q_raw("""select r.source_id,r.member_path,count(*) n from import_records r join import_source_operations op
              on op.case_id=r.case_id and op.source_id=r.source_id and op.active
            where r.case_id=? and r.disposition in ('unresolved','review','cancelled') group by 1,2""", [case_id]):
        waits[row["source_id"], row["member_path"]] = row["n"]
    return held, waits


def lacking(ours, theirs, waiting):
    """How many payments of ``theirs`` within the days both cover ``ours`` lacks, unexcused."""
    low, high = (pick(end(moment for moment, *_ in rows) for rows in (ours, theirs)) for pick, end in ((max, min), (min, max)))
    day = dt.timedelta(days=1)
    mine = Counter(what for moment, what, _ in ours if low - day <= moment <= high + day)
    other = Counter(what for moment, what, _ in theirs if low <= moment <= high)
    sides, kinds = {what[2] for _, what, _ in ours}, {kind for *_, kind in ours}
    said = {}
    for _, what, kind in theirs:
        said.setdefault(what, set()).add(kind)
    missing = 0
    for what, times in other.items():
        if what[2] not in sides or len(ours) > 1 and len(kinds) == 1 and kinds != {""} and not said[what] <= kinds:
            continue
        missing += max(0, times - mine[what])
    return max(0, missing - waiting)


def count(case_id):
    from app import db
    from app.services import import_reprints
    held, waits = lists_of(db, case_id)
    places = defaultdict(set)
    for row in db.q_raw("""select f.flow_id,f.source_id,r.member_path,v.self_account own from flow_sources f
            join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
            join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
            join flows v on v.case_id=f.case_id and v.id=f.flow_id
            where f.case_id=? and r.disposition in ('imported','duplicate')
            qualify count(distinct f.source_id||chr(31)||r.member_path) over (partition by f.flow_id)>1""", [case_id]):
        places[row["flow_id"]].add((row["source_id"], row["member_path"], row["own"]))
    flows, found = sorted(places), Counter()
    couples, one_sided = defaultdict(set), 0
    for at in range(0, len(flows), 20000):
        part = flows[at:at + 20000]
        priors = {row["flow_id"]: row for row in db.q_raw(f"""select id flow_id,{",".join(import_reprints.FIELDS)},trade_time_utc
            from flows where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, part])}
        for flow in import_reprints.still_flows(case_id, part):
            priors[flow][import_reprints.STILL] = True
        members = {(row["source_id"], row["record_no"]): row["member_path"] for row in db.q_raw("""select distinct r.source_id,r.record_no,r.member_path
            from import_records r join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            where f.case_id=? and f.flow_id in (select unnest(?::bigint[]))""", [case_id, part])}
        for flow, rows in import_reprints._stating(case_id, priors, priors, ()).items():
            said = [((source, members[source, record], priors[flow]["self_account"]), import_reprints._written(row, ())) for (source, record), row in rows]
            if any(row["number"] or row["balance"] is not None and not row["still"] for _, row in said):
                continue
            named = {place for place, row in said if row["name"] or row["account"]}
            silent = {place for place, row in said if not (row["name"] or row["account"])} - named
            if named and silent:
                one_sided += 1
                for one in named:
                    for other in silent:
                        if one[:2] != other[:2]:
                            couples[one, other].add(flow)
    twice, parted = set(), 0
    for (one, other), those in couples.items():
        ours, theirs = held[one], held[other]
        if ours and theirs and (lacking(ours, theirs, waits[one[:2]]) or lacking(theirs, ours, waits[other[:2]])):
            twice |= those
            parted += 1
    return {"payments in two files or more": len(flows), "of them told by second and amount, a party in one file only": one_sided,
            "couples of files they stand in": len(couples), "couples that disagree": parted, "payments that would newly count twice": len(twice)}


if __name__ == "__main__":
    for case in sys.argv[1:]:
        print(case, count(int(case)), flush=True)
