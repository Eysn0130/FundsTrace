"""An unread column judged to hold the other party's account: one record for its table, read by every step that stands on it.

The amounts of a step are proved by the balances. Where only the party is open and a column of the table, under a heading
no rule knows, may write it, whether that column holds the other party's account is judged once for the table. From then
on a step reads the column as if it were headed so, row by row, under the checks every party read from a text passes
(``trace_route._may_be_party``). Nothing is entered again: the ledger, its receipts and every amount stay.

A record names its place by content: the file's own digest, the sheet, the heading row, the column and its heading. So it
holds for the same file imported again and for no other. The user takes it back at any step that stands on it, for the
whole table; the refusal stays, and neither a question nor a rule reads the column after that."""
from hashlib import sha256
import json

from ... import db, ledger_navigation

READ, REFUSED = "read", "refused"
# What the column is read as once it is judged.
HEADING = "对方账号"


def place(locator, column, heading):
    """The column's place in its original (``column`` counted from one), or None where the file's content is not known."""
    if not locator.get("member_sha256") or not locator.get("header_scope"):
        return None
    named = [locator["member_sha256"], locator.get("sheet") or "", int(locator["header_scope"]), int(column), heading]
    return sha256(json.dumps(named, ensure_ascii=False).encode()).hexdigest()


def states(case_id):
    """{place: READ or REFUSED} of the case's columns; empty where none was ever judged."""
    return ledger_navigation._once(("party columns", case_id), lambda: {
        row["place"]: row["state"] for row in db.q_raw("select place,state from trace_party_columns where case_id=?", [case_id])})


def of_header(case_id, locator, header):
    """{index: (place, state)} of the judged columns of this table."""
    known = states(case_id)
    if not known:
        return {}
    places = {index: place(locator, index + 1, cell["value"]) for index, cell in enumerate(header) if cell["present"]}
    return {index: (key, known[key]) for index, key in places.items() if key in known}


def standing(case_id, places):
    """Whether every one of these columns is still read as the party's account."""
    known = states(case_id)
    return all(known.get(key) == READ for key in places)


def waiting_steps(case_id, member_sha256):
    """The undecided destination steps with a record of this file, as (canvas, anchor, direction), and their accounts."""
    from . import trace_route
    rows = db.q_raw("""with steps as (select canvas_id,anchor_id,unnest(list_append(json_extract(candidate_ids,'$[*]')::bigint[],anchor_id)) flow_id
                from trace_pending where case_id=? and direction='target' and reason in (select unnest(?::varchar[])))
        select distinct s.canvas_id,s.anchor_id,a.payee_account account from steps s
            join flow_sources f on f.case_id=? and f.flow_id=s.flow_id
            join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            join effective_flows a on a.case_id=? and a.id=s.anchor_id
        where m.sha256=?""", [case_id, sorted(trace_route._PENDING), case_id, case_id, member_sha256])
    return {(row["canvas_id"], row["anchor_id"], "target") for row in rows}, {row["account"] for row in rows}


def adopt(case_id, locator, column, heading):
    """Keep that this column writes the other party's account and decide the waiting steps of its file again, within the
    caller's transaction. False where the user took it back before. Never a step's amount: the balances alone prove it."""
    from .. import tracing
    key = place(locator, column, heading)
    if not key or states(case_id).get(key) == REFUSED:
        return False
    db.x("insert or ignore into trace_party_columns(case_id,place,state) values (?,?,?)", [case_id, key, READ])
    steps, accounts = waiting_steps(case_id, locator["member_sha256"])
    if steps:
        tracing.rederive(case_id, accounts, only=steps)
    return True


def refuse(case_id, places):
    for key in places:
        db.x("insert or replace into trace_party_columns(case_id,place,state) values (?,?,?)", [case_id, key, REFUSED])


def packaged(case_id):
    return db.q("select place,state from trace_party_columns where case_id=? order by place", [case_id])


def restore(con, case_id, path):
    for key, state in con.execute("select place,state from read_parquet(?)", [str(path)]).fetchall():
        db.x("insert or ignore into trace_party_columns(case_id,place,state) values (?,?,?)", [case_id, key, state])
