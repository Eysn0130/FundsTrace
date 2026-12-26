"""An import joins as written and may not spill: no query for a few rows holds a whole table of the case."""
import duckdb
import pytest

RECORDS, DETAIL = 24_000, 4_096  # 94 MiB of details, incompressible


@pytest.fixture
def wide_case(database, make_case):
    case = make_case("SYN-wide-journal")
    with database.transaction() as c:
        c.execute("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version)
            values ('SYN-wide',?,'SYN-wide.csv','SYN',1,'table','{}','','SYN')""", [case])
        c.execute(f"""insert into import_records
            select ?,'SYN-wide',i,'table.csv',i+7,'k'||i,'imported','accepted',
                json_object('sheet','SYN-'||(i%3),'pad',(select string_agg(md5((i*1000+j)::varchar),'') from range({DETAIL // 32}) p(j)))
            from range(1,{RECORDS + 1}) t(i)""", [case])
        c.execute("insert into flow_sources select ?,'SYN-wide',i,1000000+i,'imported' from range(1,?) t(i)", [case, RECORDS + 1])
    database.con().execute("checkpoint")
    return case


def test_the_original_rows_of_a_few_records_are_found_in_a_small_budget(database, wide_case):
    from app import mirror_pairs
    asked = {1_000_000 + i for i in (*range(1, 40), RECORDS // 2, RECORDS)}
    expected = {i: {"source_file": "SYN-wide.csv", "source_sheet": f"SYN-{(i - 1_000_000) % 3}", "source_row": i - 1_000_000 + 7}
                for i in asked}
    database.con().execute("set memory_limit='64MiB'")
    with database.import_transaction(single_thread=True):
        assert mirror_pairs._pair_sources(wide_case, asked) == expected
    # The budget is a real one: the journal, held as the join did the other way round, does not fit.
    with pytest.raises(duckdb.OutOfMemoryException), database.import_transaction(single_thread=True) as c:
        c.execute("create temp table held as select details_json from import_records")
