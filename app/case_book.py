"""A small case's flows, resolved once for a read that asks for them many times.

``effective_flows`` and ``effective_visible_flows`` are views over every rule that decides which records count
and whose they are. Preparing such a statement takes 0.1 to 0.2 seconds whatever the case holds, and the canvas
issues nine: a case of twenty records opened in a second and a half. Inside its private read snapshot the case's
rows are read once into temporary tables of the views' own names, which that connection finds first; the
statements stay as they are. The tables hold the snapshot's rows and go with its connection: nothing is written
to the case, shared with another reader or kept for the next one.
For a large case, only the complete set of marks on a small canvas may
be materialized. Account, source and other case-wide lookups keep reading
the full views.
"""
import duckdb

from . import db, native

# Beyond this a copy costs more memory than the preparation costs time.
MOST_RECORDS = 20_000

_LEDGER = "source_counter_account,source_counter_name,source_counter_bank,source_own_card,source_counter_id"


def lay_out(case_id):
    """Resolve the flows of ``case_id`` in the read snapshot just entered; every statement of it must read that case.

    A larger case, or one for which there is no memory now, keeps reading the views."""
    if not db.in_read_snapshot():
        return False
    [held] = db.q_raw("""select (select count(*) from flows where case_id=$1) records,
        exists(select 1 from import_records where case_id=$1 and disposition='cancelled') cancelled""", [case_id])
    if held["records"] > MOST_RECORDS:
        return False
    source = "case_source_effective_flows" if held["cancelled"] else "case_uncancelled_flows"
    try:
        db.snapshot_table("source_effective_flows", f"select * from {source}(?)", [case_id])
        effective = [row["id"] for row in db.q_raw("select id from source_effective_flows")]
        db.snapshot_table("effective_visible_flows", "select * from case_visible_flows(?,?::bigint[])", [case_id, effective])
        db.snapshot_table("effective_flows", f"""select * exclude({_LEDGER}) from effective_visible_flows
            where id in (select id from source_effective_flows)""")
        db.snapshot_table("effective_main_accounts", "select * from effective_main_accounts where case_id=?", [case_id])
    except duckdb.OutOfMemoryException:
        db.restart_snapshot()
        return False
    return True


def _tracked(case_id, canvas_id):
    """All marks of one canvas, only if the complete list is small."""
    if (not native.core or not db.in_read_snapshot() or "effective_flows" in db.snapshot_tables()
            or db.memory_bytes(db._limit_text(db._read_state.connection)) < 768 * 1024**2):
        return
    if db.q_raw("select count(*) n from flows where case_id=?", [case_id])[0]["n"] <= MOST_RECORDS:
        return
    rows = db.q_raw(f"""select flow_id from tracked_flows where case_id=? and canvas_id=?
        order by flow_id limit {MOST_RECORDS + 1}""", [case_id, canvas_id])
    if len(rows) <= MOST_RECORDS:
        return [row["flow_id"] for row in rows]


def canvas(case_id, canvas_id):
    """Materialize the selected records once, within this snapshot only.

    Keep visible rows (including uncounted observations) separate. Neither
    selection shadows the full case used by identity and card lookups.
    """
    from . import canvas_totals
    ids = _tracked(case_id, canvas_id)
    source, params = canvas_totals.records(case_id, canvas_id, ids=ids)
    visible = (("effective_visible_flows", []) if ids is None else
               ("effective_visible_flows_among(?,?::bigint[])", [case_id, ids]))
    return *selected(source, params, bounded=ids is not None), *visible


def selected(source, params, *, bounded=False):
    """Reuse a complete small case or a bounded canvas within its snapshot.

    Facts have been read by now, so want of memory here fails the read,
    as it does in the statements it stands for.
    """
    kept = db.snapshot_tables()
    if "effective_flows" not in kept and not (bounded and db.in_read_snapshot()):
        return source, params
    name = next((name for name, read in kept.items() if read == (source, list(params))), None)
    if name is None:
        name = f"selected_flows_{len(kept)}"
        db.snapshot_table(name, source, params)
    return f"select * from {name}", []
