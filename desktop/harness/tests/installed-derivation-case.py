"""The stored case of a closed synthetic profile: make its version marks old, and state what its tables hold.

    python installed-derivation-case.py age|marks|digest <fund.duckdb> <case id>
    python installed-derivation-case.py count <fund.duckdb> <case id> <transfers.json>

Only for the disposable profile of installed-derivation.mjs, with the DuckDB version of the application.
"""
import json
import sys

import duckdb

# What an earlier version leaves, as in tests/test_case_waits.py; the accounts and the number cells as well, so that every
# step of the derivation runs (case_derivation._steps).
MARKS = (("resolution_projection_versions", "card_version"), ("same_side_state", "policy"),
         ("same_side_state", "numbers_version"), ("mirror_state", "policy"))
# They differ between any two derivations (test_case_waits._VARYING).
VARYING = ("revision", "generation", "basis", "source_generation", "index_generation")


def marks(connection, case_id):
    return {f"{table}.{column}": (connection.execute(f"select {column} from {table} where case_id=?", [case_id]).fetchone() or [None])[0]
            for table, column in MARKS}


def age(connection, case_id):
    if None in marks(connection, case_id).values():
        raise SystemExit("a mark is missing: the case was not derived yet")
    connection.execute("begin")
    for table, column in MARKS:
        connection.execute(f"update {table} set {column}='earlier' where case_id=?", [case_id])
    # What an earlier version did not find yet: its figures differ, so that they can be told from the new ones.
    gone = connection.execute("""delete from mirror_pairs where case_id=? and flow_id in
        (select flow_id from mirror_pairs where case_id=? order by flow_id desc limit 5)""", [case_id, case_id]).fetchone()[0]
    if gone != 5:
        raise SystemExit("no five pairs to take away")
    connection.execute("commit")
    return marks(connection, case_id)


def digest(connection, case_id):
    """{table: [rows, a sum over the rows that no order changes]}, without when they were written."""
    found = {}
    for table, in connection.execute("""select t.table_name from information_schema.tables t
            join information_schema.columns c on c.table_name=t.table_name and c.column_name='case_id'
            where t.table_type='BASE TABLE' order by 1""").fetchall():
        columns = [name for name, in connection.execute("""select column_name from information_schema.columns
            where table_name=? and data_type not like 'TIMESTAMP%' order by ordinal_position""", [table]).fetchall() if name not in VARYING]
        listed = ",".join(f'"{name}"' for name in columns)
        rows, total = connection.execute(f'select count(*),coalesce(sum(hash({listed})::hugeint),0)::varchar from "{table}" where case_id=?',
                                         [case_id]).fetchone()
        if rows:
            found[table] = [rows, total]
    return found


def count(connection, case_id, transfers):
    """Every payment against the rows that stand for it. ``transfers``: the numbers of the two postings of each transfer
    between own accounts; any other number is a payment of its own, whether or not its book was exported twice.

    shown: the rows counted. missing: payments without one. twice: rows beyond the one of their payment. open: those of them
    whose payment is asked about, all its rows in one question. unasked: payments counted twice without that. asked:
    payments counted once and still asked about."""
    payment = {number: pair[0] for pair in transfers for number in pair}
    folded = {flow for flow, in connection.execute(
        "select flow_id from fact_fold_members where case_id=? and kept_id<>flow_id", [case_id]).fetchall()}
    asked = {}
    for table in ("mirror_group_members", "same_side_group_members"):
        for flow, group in connection.execute(f"select flow_id,group_key from {table} where case_id=?", [case_id]).fetchall():
            asked.setdefault(flow, set()).add((table, group))
    kept, every = {}, set()
    for flow, number in connection.execute("select id,trade_no from flows where case_id=?", [case_id]).fetchall():
        every.add(payment.get(number, number))
        if flow not in folded:
            kept.setdefault(payment.get(number, number), []).append(flow)
    twice = {one: flows for one, flows in kept.items() if len(flows) > 1}
    together = {one for one, flows in twice.items() if set.intersection(*(asked.get(flow, set()) for flow in flows))}
    return {"payments": len(every), "shown": sum(map(len, kept.values())), "missing": len(every - set(kept)),
            "twice": sum(len(flows) - 1 for flows in twice.values()), "open": sum(len(twice[one]) - 1 for one in together),
            "unasked": len(set(twice) - together), "asked": sum(len(flows) == 1 and flows[0] in asked for flows in kept.values()),
            "below_zero": connection.execute("select count(*) from flows where case_id=? and balance<0", [case_id]).fetchone()[0],
            "without_balance": connection.execute("select count(*) from flows where case_id=? and balance is null", [case_id]).fetchone()[0]}


if __name__ == "__main__":
    task, path, case_id, *more = sys.argv[1:]
    with duckdb.connect(path, read_only=task != "age") as opened:
        given = [json.load(open(name, encoding="utf-8")) for name in more]
        print(json.dumps({"age": age, "marks": marks, "digest": digest, "count": count}[task](opened, int(case_id), *given)))
