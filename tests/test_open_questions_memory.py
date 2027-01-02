"""The questions of a case are found within the memory a desktop leaves, whether nearly no row asks something or every row does."""
import json

import pytest

from app import source_ledger
from app.table_amount_sign import QUESTION
from app.table_question_scope import SCALE

ROWS = 30_000


@pytest.mark.parametrize("whole_table", (False, True), ids=("two rows ask", "every row asks"))
def test_the_notes_of_a_large_table_are_not_carried_through_the_query(database, make_case, whole_table):
    case, notes = make_case(), json.dumps({"synthetic": "x" * 4000, **({SCALE: "1"} if whole_table else {})})
    asking = json.dumps({QUESTION: json.dumps({"field": "direction"})})
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version)
        values ('a',?,'a.csv','0',1,'B','{}','','synthetic')""", [case])
    # 120 MB of notes, no two alike; row 7 waits with a question of its own, row 9 was left out with one.
    database.x("""insert into import_records select ?,'a',i,'a.csv',i+1,'k'||i,
            case i when 9 then 'removed' else 'unresolved' end,'',
            case when i in (7,9) then ? else replace(?,'synthetic','n'||i) end from range(1,?) t(i)""",
               [case, asking, notes, ROWS + 1])
    database.x("insert into flow_sources select ?,'a',i,i,'imported' from range(1,?) t(i)", [case, ROWS + 1])
    con = database.con()
    con.execute("checkpoint")
    before = database._current_limit(con)
    database._set_memory_limit(con, 128 * 1024**2)
    try:
        rows = source_ledger._asking_rows(case, dependencies=True)
        few = source_ledger._asking_rows(case, {7, 8, 9}, dependencies=True)
    finally:
        database._set_memory_limit(con, before)
    asks = [(7, "direction", False), *([(8, None, True)] if whole_table else [])]
    assert [(row["record_no"], row["field"], row["scale_open"]) for row in few] == asks
    assert len(rows) == (ROWS - 1 if whole_table else 1) and [
        (row["record_no"], row["field"], row["scale_open"]) for row in rows if row["record_no"] in (7, 8, 9)] == asks


def test_a_row_another_file_may_take_back_asks_without_a_note_of_its_own(database, make_case):
    case = make_case()
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version)
        values ('a',?,'a.csv','0',1,'B','{}','','synthetic')""", [case])
    database.x("insert into import_records select ?,'a',i,'a.csv',i+1,'k'||i,'unresolved','','{}' from range(1,4) t(i)", [case])
    database.x("insert into case_reversals select ?,'a',i,null,'clock_order',i=3,'b',1 from range(2,4) t(i)", [case])
    assert [(row["record_no"], row["field"], row["state"]) for row in source_ledger._asking_rows(case)] == [(2, "status", "pending")]
