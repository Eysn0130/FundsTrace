"""Counts only: what the correction for files without a currency changes in a case. No number, name, amount or file is printed.

    cd <worktree on claude/unstated-currency>
    FUND_DATA_DIR=<isolated copy> PYTHONPATH=. .venv/bin/python scripts/count_unstated_currency.py <case id>

Take a copy: the groups of the case are derived twice, first without the correction, then with it.
"""
import sys, time


def counted(case_id):
    from app import db, funds_projection, same_side_pairs
    rows = db.q_raw(f"""{funds_projection.cte(f"select f.* from flows f join {db.case_source_flows(case_id)} e on e.case_id=f.case_id and e.id=f.id",
        unique=True)} select currency,count(*) n from selected_facts group by all order by n desc""")
    [open_pairs] = db.q_raw("select count(*) n from same_side_group_pairs where case_id=? and judged is null", [case_id])
    return {row["currency"] or "(none)": row["n"] for row in rows}, same_side_pairs.undecided_count(case_id), open_pairs["n"]


def derive(case_id):
    from app import db, same_side_pairs
    start = time.monotonic()
    with db.memory_headroom("mirror_rebuild"), db.import_transaction(single_thread=True):
        same_side_pairs.rebuild(case_id)
    return time.monotonic() - start


def main(case_id):
    from app import assumed_currency, db, same_side_pairs
    db.con()
    plain = assumed_currency.read, assumed_currency.lend
    assumed_currency.read, assumed_currency.lend = lambda *args: assumed_currency.NOTHING, lambda case: {}
    took = derive(case_id)
    before = counted(case_id)
    assumed_currency.read, assumed_currency.lend = plain
    print(f"before: payments by currency {before[0]}  questions {before[1]}  open pairs {before[2]}  ({took:.0f} s)", flush=True)
    took = derive(case_id)
    after = counted(case_id)
    print(f"after:  payments by currency {after[0]}  questions {after[1]}  open pairs {after[2]}  ({took:.0f} s)", flush=True)
    start = time.monotonic()
    found, _ = same_side_pairs._in_assumed_currency(case_id)
    print(f"looking for them alone: {time.monotonic() - start:.1f} s")
    print("pairs counted once:", len(found.once), " pairs asked:", len(found.asked), " couples of files asked about:", len(set(found.asked.values())))
    lent = {row["joined"]: row["n"] for row in db.q_raw("select joined,count(*) n from lent_currencies where case_id=? group by 1", [case_id])}
    print("rows read in the currency of the other party's book: joined", lent.get(True, 0), " asked", lent.get(False, 0))
    [doubted] = db.q_raw("select count(*) n,count(distinct file) files from assumed_currencies where case_id=? and file is not null", [case_id])
    print("rows a refuted file lists alone, still in CNY:", doubted["n"], " questions for them, one a file:", doubted["files"])


if __name__ == "__main__":
    try:
        main(int(sys.argv[1]))
    except Exception as error:  # A message of the database may quote a row.
        sys.exit(f"stopped: {type(error).__name__}")
