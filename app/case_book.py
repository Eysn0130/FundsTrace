"""A small case's flows, resolved once for a read that asks for them many times.

``effective_flows`` and ``effective_visible_flows`` are views over every rule that decides which records count
and whose they are. Preparing such a statement takes 0.1 to 0.2 seconds whatever the case holds, and the canvas
issues nine: a case of twenty records opened in a second and a half. The case's totals, its lists and an account's
page ask several times too. Inside its private read snapshot the case's
rows are read once into temporary tables of the views' own names, which that connection finds first; the
statements stay as they are. The macros that compute chosen records alone (``scoped_flows``) read the tables too.
The tables hold the snapshot's rows and go with its connection: nothing is written to the case, shared with
another reader or kept for the next one.
"""
import duckdb

from . import db

# Beyond this a copy costs more memory than the preparation costs time.
MOST_RECORDS = 20_000
# A transaction's card asks 170 to 300 times: a second for the copy of so many records saves it eight.
CARD_RECORDS = 100_000

_LEDGER = "source_counter_account,source_counter_name,source_counter_bank,source_own_card,source_counter_id"


def lay_out(case_id, most=None):
    """Resolve the flows of ``case_id`` in the read snapshot just entered; every statement of it must read that case.

    A larger case, or one for which there is no memory now, keeps reading the views."""
    if not db.in_read_snapshot():
        return False
    [held] = db.q_raw("""select (select count(*) from flows where case_id=$1) records,
        exists(select 1 from import_records where case_id=$1 and disposition='cancelled') cancelled""", [case_id])
    if held["records"] > (MOST_RECORDS if most is None else most):
        return False
    if held["records"] > MOST_RECORDS:
        from . import ledger_navigation
        # Three tables of about 630 bytes a record: the room of two copies.
        if 2 * held["records"] > ledger_navigation._copy_room():
            return False
    source = "case_source_effective_flows" if held["cancelled"] else "case_uncancelled_flows"
    try:
        db.snapshot_table("source_effective_flows", f"select * from {source}(?)", [case_id])
        effective = [row["id"] for row in db.q_raw("select id from source_effective_flows")]
        db.snapshot_table("effective_visible_flows", "select * from case_visible_flows(?,?::bigint[])", [case_id, effective])
        db.snapshot_table("effective_flows", f"""select * exclude({_LEDGER}) from effective_visible_flows
            where id in (select id from source_effective_flows)""")
        for view, names in (("effective_flows", ("effective_flows_among",)),
                            ("effective_visible_flows", ("effective_visible_flows_among", "visible_flow_rows"))):
            for name in names:
                db.snapshot_macro(f"{name}(cid,ids)",
                                  f"select * from {view} where case_id=cid and id in (select unnest(ids::bigint[]))")
        db.snapshot_macro("case_source_effective_flows(cid)", "select * from source_effective_flows where case_id=cid")
        db.snapshot_table("effective_main_accounts", "select * from effective_main_accounts where case_id=?", [case_id])
    except duckdb.OutOfMemoryException:
        db.restart_snapshot()
        return False
    return True


def selected(source, params):
    """``(sql, params)`` reading the same records as ``source``, which is computed once where the case is laid out.

    Facts have been read by now, so want of memory here fails the read, as it does in the statements it stands for."""
    kept = db.snapshot_tables()
    if "effective_flows" not in kept:
        return source, params
    name = next((name for name, read in kept.items() if read == (source, list(params))), None)
    if name is None:
        name = f"selected_flows_{len(kept)}"
        db.snapshot_table(name, source, params)
    return f"select * from {name}", []
