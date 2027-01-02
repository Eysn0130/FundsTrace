"""The rows that ask something are found within the memory a desktop leaves, however many rows ask nothing."""
import json

from app import source_ledger
from app.table_amount_sign import QUESTION

ROWS = 30_000


def test_rows_that_ask_nothing_are_not_carried_through_the_query(database, make_case):
    case, notes = make_case(), json.dumps({"synthetic": "x" * 4000})
    asking = json.dumps({QUESTION: json.dumps({"field": "direction"})})
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version)
        values ('a',?,'a.csv','0',1,'B','{}','','synthetic')""", [case])
    # 120 MB of notes, no two alike, and one row that waits with a question, one left out with one.
    database.x("""insert into import_records select ?,'a',i,'a.csv',i+1,'k'||i,
            case i when 7 then 'unresolved' when 9 then 'removed' else 'imported' end,'',
            case when i in (7,9) then ? else replace(?,'synthetic','n'||i) end from range(1,?) t(i)""",
               [case, asking, notes, ROWS + 1])
    con = database.con()
    con.execute("checkpoint")
    before = database._current_limit(con)
    database._set_memory_limit(con, 96 * 1024**2)
    try:
        rows = source_ledger._asking_rows(case, dependencies=True)
    finally:
        database._set_memory_limit(con, before)
    assert [(row["record_no"], row["field"], row["state"]) for row in rows] == [(7, "direction", "pending")]
