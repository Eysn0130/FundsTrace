"""An import joins as written and may not spill: its queries read the journal through, and do not hold it.

DuckDB keeps the right side of a join in memory. The journal (``import_records``) carries about 2 KB of
details for each record, 3 GB for 1.5 million: on the right side of a join, before anything narrows it,
it exceeds every budget however few records are asked for. Tested here: some reads of a few records in a
small budget, and the plan of every statement the imports below run over the journal."""
import json
import re
import sys
import threading
import time
from datetime import datetime
from decimal import Decimal

import duckdb
import pytest

RECORDS, DETAIL = 24_000, 4_096  # 94 MiB of details


@pytest.fixture
def wide_case(request, database, make_case):
    disposition = "duplicate" if "reprint" in request.node.name else "imported"
    from app import printed_figures
    detail = printed_figures.detail([(5, "fee", "手续费", "2.35"), (6, "rate", "汇率", "7.0123")])
    figures = f'"{printed_figures.FIELD}":{json.dumps(detail)},' if "figures" in request.node.name else ""
    case = make_case("SYN-wide-journal")
    with database.transaction() as c:
        c.execute("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version)
            values ('SYN-wide',?,'SYN-wide.csv','SYN',1,'table','{}','','SYN')""", [case])
        c.execute("insert into import_source_operations(case_id,source_id,active) values (?,'SYN-wide',true)", [case])
        c.execute("insert into import_members values (?,'SYN-wide','table.csv','table','SYN',1,'utf-8',?)", [case, RECORDS])
        c.execute(f"""insert into import_records
            select ?,'SYN-wide',i,'table.csv',i+7,'k'||i,?,'accepted',
                json_object('sheet','SYN-'||(i%3),'direction_basis','explicit_direction','event_reference_evidence','',
                    'table_structure_basis','{{"duplicate_support":{{"also_states":{{"trade_no":"SYN9"}}}}}}',
                    'pad',(select string_agg(md5((i*1000+j)::varchar),'') from range({DETAIL // 32}) p(j)))
            from range(1,{RECORDS + 1}) t(i)""", [case, disposition])
        c.execute("insert into flow_sources select ?,'SYN-wide',i,1000000+i,'imported' from range(1,?) t(i)", [case, RECORDS + 1])
        c.execute("""insert into flows(id,case_id,self_account,payer_account,payee_account,amount,currency,trade_no,trade_time)
            select 1000000+i,?,'SYN-A','SYN-A','SYN-B',1,'CNY','SYN'||i,timestamp '2024-01-01' from range(1,?) t(i)""", [case, RECORDS + 1])
        if figures:
            c.execute("update import_records set details_json='{'||?||details_json[2:]", [figures])
    database.con().execute("checkpoint")
    return case


def _ask(name, case, asked):
    from app import assumed_currency, balance_chain, event_resolution, evidence_resolution, mirror_pairs, mirror_unequal, table_import
    from app.services import import_posting_overlap, import_reprints
    if name == "original rows":
        assert mirror_pairs._pair_sources(case, asked) == {
            i: {"source_file": "SYN-wide.csv", "source_sheet": f"SYN-{(i - 1_000_000) % 3}", "source_row": i - 1_000_000 + 7} for i in asked}
    elif name == "declared references":
        assert event_resolution.declared_references(case, asked) == {}
    elif name == "off the balance chain":
        assert balance_chain.off_chain(case, asked) is False
    elif name == "written ways":
        assert balance_chain._written_ways(case, sorted(asked)) == (asked, set())
    elif name == "stated by a reprint":
        assert import_reprints.also_stated(case, asked) == {i: {"trade_no": {"SYN9"}} for i in asked}
    elif name == "stated by each row":
        priors = {i: {"self_account": "SYN-A", "payer_account": "SYN-A", "payee_account": "SYN-B"} for i in asked}
        assert {i: [place for place, _ in found] for i, found in import_reprints._stating(case, priors, priors, ()).items()} == {
            i: [("SYN-wide", i - 1_000_000)] for i in asked}
    elif name == "figures in columns of their own":
        from types import SimpleNamespace
        rows = {i: SimpleNamespace(fees=set(), rates=set()) for i in asked}
        mirror_unequal._figures(case, rows, SimpleNamespace(of=lambda flow_id: [flow_id]))
        assert rows and all(row.fees == {Decimal("2.35")} and row.rates == {Decimal("7.0123")} for row in rows.values())
    elif name == "currencies nobody states":
        assert {row["flow_id"] for row in assumed_currency._places(case, sorted(asked))} == asked
    elif name == "trial tables":
        plan = {"profile": table_import.TRIAL_MEMBER_ARCHIVE_PROFILE, "rows": [{}], "members": [{"member_path": "table.csv", "sha256": "SYN-other"}]}
        assert evidence_resolution.trial_occurrence_links(case, plan) == {}
    else:
        assert import_posting_overlap.repeated_numbers(case, {"SYN5", "SYN6"}) == set()


@pytest.mark.parametrize("name", ["original rows", "declared references", "off the balance chain", "written ways",
                                  "stated by a reprint", "stated by each row", "trial tables", "repeated numbers",
                                  "figures in columns of their own", "currencies nobody states"])
def test_a_few_records_are_read_in_a_small_budget(database, wide_case, name):
    asked = {1_000_000 + i for i in (*range(1, 40), RECORDS // 2, RECORDS)}
    database.con().execute("set memory_limit='64MiB'")
    with database.import_transaction(single_thread=True):
        _ask(name, wide_case, asked)
    # The budget is a real one: the journal, held as the join did the other way round, does not fit.
    with pytest.raises(duckdb.OutOfMemoryException), database.import_transaction(single_thread=True) as c:
        c.execute("create temp table held as select details_json from import_records")


POLICY = "select current_setting('disabled_optimizers'),current_setting('threads')"


def test_a_file_is_compared_with_a_large_case_in_the_written_order(database, wide_case):
    """Left to the planner, a case of one large file has its whole journal held. The order is the instance's: it is
    in force for one query at a time, and never while a page is open."""
    asked = {1_000_000 + i for i in range(1, 40)}
    beside = database.con().cursor()
    resting = beside.execute(POLICY).fetchone()
    database.con().execute("set memory_limit='64MiB'")
    with pytest.raises(duckdb.OutOfMemoryException), database.transaction():
        _ask("stated by each row", wide_case, asked)
    with database.transaction(), database.as_written(wide_case):
        assert "join_order" in database.con().execute(POLICY).fetchone()[0]
        _ask("stated by each row", wide_case, asked)
        assert beside.execute(POLICY).fetchone() == resting
    # A query that fails aborts the transaction, and still puts the setting back.
    with pytest.raises(duckdb.OutOfMemoryException), database.transaction(), database.as_written(wide_case):
        database.q_raw("select f.flow_id,r.details_json from flow_sources f join import_records r on r.record_no=f.source_row")
    assert database.con().execute(POLICY).fetchone() == resting
    opened, close, read = threading.Event(), threading.Event(), []

    def page():
        with database.read_snapshot():
            opened.set()
            read.append(close.wait(10) and database.q_raw(POLICY)[0])
    reader = threading.Thread(target=page)
    reader.start()
    assert opened.wait(10)
    threading.Timer(.3, close.set).start()
    with database.as_written(wide_case):
        assert "join_order" in database.con().execute(POLICY).fetchone()[0] and close.is_set()
    reader.join()
    assert tuple(read[0].values()) == resting


def test_only_a_case_too_large_for_the_budget_is_read_in_the_written_order(database, wide_case):
    resting = database.con().execute(POLICY).fetchone()
    with database.as_written(wide_case):  # 24,000 records in 1 GiB or more
        assert database.con().execute(POLICY).fetchone() == resting
    database.con().execute("set memory_limit='64MiB'")
    with database.import_transaction(), database.as_written(wide_case):
        # Under an import's settings nothing is set, and no open page is waited for.
        assert type(database.con()) is type(database._con)
    with database.as_written(wide_case):
        with database.as_written(wide_case):
            pass
        with database.import_transaction():
            pass
        assert database._con.execute(POLICY).fetchone() == resting
        assert "join_order" in database.con().execute(POLICY).fetchone()[0]
        with pytest.raises(RuntimeError, match="another statement"), database.raw_rows("select * from range(100000)") as rows:
            next(rows)
            database.q_raw("select 1")
            list(rows)
    assert database.con().execute(POLICY).fetchone() == resting


@pytest.mark.parametrize("name,budget", [("rows to review", 48), ("every row, all marked", 160), ("why a row is reviewed", 48), ("a reversal", 64),
                                         ("a party a copy names", 16), ("parties the copies name apart", 48)])
def test_a_page_reads_a_few_records_in_a_small_budget(database, wide_case, name, budget):
    """A page is read while an import runs, in the import's own budget: it must not make the import fail.
    The journal's own columns are wide here (a long path), as those of a million records are."""
    from app import case_reversals, counterparty_copies, source_ledger
    case, flow, x = wide_case, 1_000_005, database.x
    x("insert into batches(id,case_id) values (77,?)", [case])
    x("update import_source_operations set batch_id=77")
    x("""update import_records set member_path=case when record_no in (5,6,7,9) then 'table.csv' else repeat(md5(record_no::varchar),64) end""")
    x("""update import_records set details_json=replace(details_json,'"sheet"',case when record_no=7 then '"party_account_question":"9","sheet"'
        else '"possible_reversal_pair":"16","reversal_role":"possibly_reversed","sheet"' end) where record_no in (5,6,7)""")
    if name == "every row, all marked":
        x("""update import_records set member_path='table.csv',details_json=replace(details_json,'"sheet"','"possible_reversal_pair":"16","sheet"')
            where record_no not in (5,6,7)""")
    x("""insert into case_reversals(case_id,source_id,record_no,flow_id,role,paired,partner_source,partner_record)
        values (?,'SYN-wide',5,?,'reversal',true,'SYN-wide',9)""", [case, flow])
    x("""insert into counterparty_copies by name select ? case_id,? flow_id,'payee' side,'62' account,'合成' "name",'SYN-wide' source_id,5 record_no""", [case, flow])
    x("""insert into import_identity_cells by name select ? case_id,'SYN-wide' source_id,i record_no,'counter' side,
        case when i=5 then '62' else repeat(md5(i::varchar),20) end account_value,3 account_column from range(1,?) t(i)""", [case, RECORDS + 1])
    if name == "parties the copies name apart":
        x("update import_records set member_path='table.csv'")
        x("update flows set payee_account='62',payee_name='合成' where id=?", [flow])
        x("""update counterparty_copies set account='',name='',held='[["62","合成"],["63","合成"]]'""")
    ask, said = {
        "rows to review": (lambda: source_ledger.reversal_suspects(case, [flow + i for i in range(4)]), {"1000006", "1000007"}),
        "every row, all marked": (lambda: len(source_ledger.reversal_suspects(case, range(1_000_001, 1_000_001 + RECORDS))), RECORDS - 1),
        "why a row is reviewed": (lambda: "第 13 行" in source_ledger.reversal_suspect_note(case, flow + 1), True),
        "a reversal": (lambda: "第 16 行是同一对冲正" in case_reversals.note(case, flow), True),
        "a party a copy names": (lambda: counterparty_copies.note(case, flow), "对方「62 合成」取自这一笔的原件 SYN-wide.csv 第 12 行第 3 列。"),
        "parties the copies name apart": (lambda: "62 合成，见《SYN-wide.csv》第 12 行、63 合成）" in counterparty_copies.note(case, flow), True),
    }[name]
    database.con().execute("checkpoint")
    database.con().execute(f"set memory_limit='{budget}MiB'")
    with database.import_transaction(single_thread=True):
        assert ask() == said


@pytest.mark.parametrize("name,budget", [("numbers written", 128), ("rows that write one", 320)])
def test_the_rows_that_are_not_booked_are_not_held(database, wide_case, name, budget):
    """A number a reversal cites is sought in the details of every row kept out of the totals, however many a case has.
    The second budget is large for one record's fields, each read from its own copy of the details, not for the rows."""
    from app import balance_chain, case_reversals
    database.x("insert into batches(id,case_id) values (77,?)", [wide_case])
    database.x("update import_source_operations set batch_id=77")
    database.x("""update import_records set disposition='unresolved',details_json=replace(details_json,'"sheet"',
        '"source_field_evidence":"[{\\"field\\":\\"trade_no\\",\\"raw\\":\\"'||(record_no+1000000)||'\\"}]","sheet"')""")
    database.con().execute("checkpoint")
    database.con().execute(f"set memory_limit='{budget}MiB'")
    with database.import_transaction(single_thread=True):
        if name == "numbers written":
            assert case_reversals._named(wide_case, {"1000005": {"1000005"}, "77": {"77"}, "99": {"x99"}}, [("99", "1000006")]) == (
                {"1000005", "77"}, {"1000006": {"99": False}})
        else:
            assert list(case_reversals._kept_out(wide_case, ["1000005"])) == [
                ("1000005", balance_chain.account_key("SYN-A"), 1, datetime(2024, 1, 1))]


def test_the_rows_a_file_pairs_off_are_not_held(database, wide_case):
    """What the rows of a pair write is read however many a case has: their details are not held."""
    from app import account_identity, table_amount_sign as sign
    database.x("insert into batches(id,case_id) values (77,?)", [wide_case])
    database.x("update import_source_operations set batch_id=77")
    database.x(f"""update import_records set reason_code='matched_cancellation',details_json=replace(details_json,'"sheet"',
        '"{sign.POSTING_FIELD}":"posting '||record_no||'","{sign.PAIR_ROW_FIELD}":"9","sheet"')""")
    database.con().execute("checkpoint")
    database.con().execute("set memory_limit='96MiB'")
    with database.import_transaction(single_thread=True) as c:
        assert c.execute(f"select count(*),count(distinct posting),min(partner) from ({account_identity._pairs_off()})",
                         [wide_case, wide_case]).fetchall() == [(RECORDS, RECORDS, "9")]


def test_the_numbers_of_a_registered_source_are_read_in_a_small_budget(database, wide_case):
    """Whether a source writes a number beside different postings: the number its original states goes before the one booked,
    and a payment without a record of its own says nothing. Reading a large case again stopped here (1.8 GB of details)."""
    from app.services import import_posting_overlap
    x = database.x
    x("update import_records set details_json=replace(details_json,'also_states','former') where record_no>4")
    x("""update import_records set details_json=replace(details_json,'{\\"former\\"','{\\"own_number\\":\\"SYNown\\",\\"former\\"')
        where record_no in (5,6)""")
    x("update flows set trade_no='SYNboth' where id in (1000010,1000011,1000012,1000013)")
    x("update flows set trade_no='SYNsame' where id in (1000014,1000015)")
    x("update flows set trade_no='SYNgone' where id in (1000016,1000017)")
    x("update flows set trade_no='' where id in (1000018,1000019)")
    x("update flows set amount=2 where id in (1000002,1000006,1000011,1000017,1000019)")
    x("delete from import_records where record_no=17")
    database.con().execute("checkpoint")
    database.con().execute("set memory_limit='96MiB'")
    with database.import_transaction(single_thread=True):
        said = import_posting_overlap._UntellingNumbers(wide_case, [], {}, {}, [])
        assert [said.repeated("SYN-wide", number) for number in ("SYN9", "SYNown", "SYNboth", "SYNsame", "SYNgone", "", "SYN20")] == [
            True, True, True, False, False, False, False]
        assert said._registered == {"SYN-wide": {"SYN9", "SYNown", "SYNboth"}}


def test_the_records_that_outlive_a_withdrawn_file_are_not_held(database, wide_case):
    """A file printed twice leaves as many records as it has rows; whose book each is, its details say a page at a time."""
    from app.services import import_posting_overlap
    x = database.x
    x("insert into batches(id,case_id) values (77,?)", [wide_case])
    x("update import_source_operations set batch_id=77")
    x("insert into import_sources by name select * replace ('SYN-again' as source_id) from import_sources")
    x("insert into import_source_operations by name select * replace ('SYN-again' as source_id,null as batch_id) from import_source_operations")
    x("insert into import_members by name select * replace ('SYN-again' as source_id,'SYN-b' as sha256) from import_members")
    x("insert into import_records by name select * replace ('SYN-again' as source_id,'duplicate' as disposition) from import_records")
    x("insert into flow_sources by name select * replace ('SYN-again' as source_id,'duplicate' as disposition) from flow_sources")
    said = json.dumps({"source_ledger_evidence": json.dumps({"row": {"self_account": "SYN-B", "self_name": "合成"}})}, ensure_ascii=False)
    x("update import_records set details_json=? where source_id='SYN-again' and record_no in (5,?)", [said, RECORDS])
    x("update import_records set details_json='{' where source_id='SYN-again' and record_no=6")
    database.con().execute("checkpoint")
    database.con().execute("set memory_limit='96MiB'")
    with database.import_transaction(single_thread=True):
        found = import_posting_overlap.reattribute_withdrawn_ledgers(wide_case, 77, None)
    assert len(found) == RECORDS and {flow for flow, what in found.items() if what != "kept"} == {1_000_005, 1_000_000 + RECORDS}
    assert {tuple(row.values()) for row in database.q_raw("select self_account,self_name from flows where id in (1000005,1000006)")} == {
        ("SYN-B", "合成"), ("SYN-A", None)}


def _nodes(plan):
    yield plan
    for child in plan.get("children", ()):
        yield from _nodes(child)


def _columns(node):
    """The columns a scan hands on, through the filters and projections above it; None for anything else.
    A projection names a column it passes through, or gives its place among the columns below ("#2")."""
    listed = node.get("extra_info", {}).get("Projections", [])
    listed = [listed] if isinstance(listed, str) else listed
    if "SCAN" in node["name"]:
        return listed
    if node["name"].strip() not in ("FILTER", "PROJECTION") or (below := _columns(node["children"][0])) is None:
        return None
    if node["name"].strip() == "FILTER":
        return below
    return [below[int(name[1:])] if re.fullmatch(r"#\d+", name) and int(name[1:]) < len(below) else name for name in listed]


def _held_journals(plan):
    """The filters of each scan that puts the journal's details, as they stand, on the held side of a join."""
    for node in _nodes(plan):
        if "JOIN" not in node["name"] or len(node["children"]) != 2 or "details_json" not in (_columns(node["children"][1]) or ()):
            continue
        scan = node["children"][1]
        while "SCAN" not in scan["name"]:
            scan = scan["children"][0]
        facts = scan["extra_info"]
        if "import_records" in str(facts.get("Table", "")):
            yield str(facts.get("Filters", ""))


class _Explained:
    """The case's connection; each statement an import runs over the journal is explained first, once for each text."""

    def __init__(self, connection, seen, held):
        self._connection, self._seen, self._held = connection, seen, held

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def execute(self, sql, *parameters):
        run = self._connection.execute
        text, frame = str(sql), sys._getframe(1)
        while frame and (frame.f_code.co_filename.endswith("db.py") or "/app/" not in frame.f_code.co_filename.replace("\\", "/")):
            frame = frame.f_back
        place = frame and f"{frame.f_code.co_name}:{frame.f_lineno}"
        if (place and text not in self._seen and "import_records" in text and "details_json" in text
                and re.match(r"\s*(select|with|insert|create|update|delete)\b", text, re.I)
                and "join_order" in run("select current_setting('disabled_optimizers')").fetchone()[0]):
            self._seen[text] = place
            for plan in json.loads(run("explain (format json) " + text, *parameters).fetchall()[-1][1]):
                # Few rows are cancelled, and a query of one source holds that file alone.
                self._held += [(place, filters) for filters in _held_journals(plan)
                               if "(disposition = 'cancelled')" not in filters and "(source_id = '" not in filters]
        return run(sql, *parameters)


def test_the_guard_sees_a_held_journal(database, wide_case):
    few = "(select * from flow_sources limit 5) f"
    on = "on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row"
    with database.import_transaction() as c:
        def held(tables):
            return [filters for plan in json.loads(c.execute(
                f"explain (format json) select f.flow_id,json_extract_string(r.details_json,'$.sheet') from {tables} {on}").fetchall()[-1][1])
                for filters in _held_journals(plan)]
        assert held(f"{few} join import_records r")
        assert held(f"{few} join (select * from import_records where disposition in ('imported','duplicate')) r")
        assert not held(f"import_records r join {few}")


HEADER = "本方账号,本方户名,交易时间,收付标志,交易金额,余额,对方账号,对方户名,交易流水号,摘要,备注"
PAYER, PAYEE = ("6222000000000000011", "合成甲"), ("6222000000000000022", "合成乙")


def _book(own, other, sign, second, *, crossed=False, note="合成"):
    """40 transfers of two each, 60 seconds apart; ``crossed``: every fourth pair writes the other one's serial."""
    lines, balance = [HEADER], 10**7
    for i in range(40):
        for k in (0, 1):
            balance += (1 if sign == "进" else -1) * (100 + i)
            serial = f"SYN{i:05d}{'AB'[k ^ (crossed and i % 4 == 0)]}"
            lines.append(f"{','.join(own)},2024-{1 + i // 28:02d}-{1 + i % 28:02d} 10:0{k}:{second:02d},{sign},{100 + i}.00,{balance}.00,"
                         f"{','.join(other)},{serial},货款,{note}")
    return "\n".join(lines).encode("utf-8-sig")


def test_no_query_of_these_imports_holds_the_journal(client, database, make_case, monkeypatch):
    from app.services import upgrade_reread
    seen, held, previewed, connect = {}, [], [], database.con
    case = make_case("SYN-plans")
    # As for a large case, whose previews are read as an import reads them too.
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10**9)

    def imported(name, data):
        known = len(seen)
        preview = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (name, data)}).json()
        body = {"mode": preview["mode"], "mapping": preview["mapping"], "mark_accounts": []}
        previewed.append(len(seen) - known)
        if ready := preview.get("ready_evidence") or preview.get("layout_review"):
            body["ready_revision"] = ready["revision"]
        place = f"/api/v1/cases/{case}/imports/{preview['import_id']}"
        again = client.post(place + "/preview", json={k: v for k, v in body.items() if k != "mark_accounts"})
        assert again.status_code == 200, again.text
        if ready := again.json().get("ready_evidence") or again.json().get("layout_review"):
            body["ready_revision"] = ready["revision"]
        assert client.post(place + "/commit", json=body).status_code == 200
        while (job := client.get(place).json())["stage"] not in {"done", "error"}:
            time.sleep(.05)
        assert job["stage"] == "done", job

    # Data frames are looked up by name in the frame that runs the statement: here one further out.
    connect().execute("set python_scan_all_frames=true")
    monkeypatch.setattr(database, "con", lambda: _Explained(connect(), seen, held))
    imported("SYN-payer.csv", _book(PAYER, PAYEE, "出", 0))
    imported("SYN-payee.csv", _book(PAYEE, PAYER, "进", 3, crossed=True))
    imported("SYN-payer-again.csv", _book(PAYER, PAYEE, "出", 0, note=""))
    assert database.q_raw("select count(*) n from mirror_groups where facts_json like '%serial_conflict%'")[0]["n"]
    assert {place.split(":")[0] for place in seen.values()} >= {"_pair_sources", "_reversals", "declared_references"}
    assert any(previewed)
    assert not held


def test_the_files_beside_a_withdrawn_one_are_compared_in_groups(database, wide_case, monkeypatch):
    """What is held of each row is the same however many files one statement reads, and one group fits a small budget."""
    from app.services import upgrade_reread
    files = [f"SYN-wide-{number}" for number in range(6)]
    with database.transaction() as c:
        c.execute("""insert into import_sources by name select * exclude(i) replace('SYN-wide-'||i as source_id,'SYN-wide-'||i as filename,'SYN'||i as sha256)
            from import_sources,range(6) t(i) where source_id='SYN-wide'""")
        c.execute("""insert into import_members by name select * exclude(i) replace('SYN-wide-'||i as source_id)
            from import_members,range(6) t(i) where source_id='SYN-wide'""")
        c.execute("update import_records set source_id='SYN-wide-'||(record_no%6)")
        c.execute("update flow_sources set source_id='SYN-wide-'||(source_row%6)")
        # Two files state one payment, one file has rows without any, and one reads a number cell.
        c.execute("update flow_sources set flow_id=1000002,disposition='duplicate' where source_row in (3,8)")
        c.execute("delete from flow_sources where source_id='SYN-wide-5' and source_row>9000")
        c.execute("""insert into source_number_cells(case_id,source_id,member_path,source_row,header_row,header_width,column_index,heading,literal,kind)
            select case_id,source_id,member_path,source_row,1,9,2,'卡号','SYN-C','card' from import_records where record_no<50""")
        c.execute("update flows set summary=repeat(md5(id::varchar),40)")
    database.con().execute("checkpoint")

    def dropped():
        with database._lock:
            upgrade_reread._drop_temp()

    def captured(rows):
        monkeypatch.setattr(upgrade_reread, "_CAPTURED_RECORDS", rows)
        dropped()
        with database.import_transaction(single_thread=True):
            upgrade_reread._hold(wide_case, {file: file for file in files})
            upgrade_reread._capture("reread_after", wide_case, "new_source", upgrade_reread._PAIR_COLUMNS)
            return database.con().execute("select count(*),count(flow_id) from reread_before").fetchone()

    groups = upgrade_reread._captured_together
    try:
        assert captured(RECORDS) == (RECORDS, RECORDS - (RECORDS - 9000) // 6)
        database.x("create temp table held_at_once as select * from reread_before")
        captured(RECORDS // 6)
        assert groups(wide_case, "old_source") == [[file] for file in files]
        for one, other in (("held_at_once", "reread_before"), ("reread_before", "held_at_once"),
                           ("held_at_once", "reread_after"), ("reread_after", "held_at_once")):
            assert database.q_raw(f"select count(*) n from (from {one} except all from {other})") == [{"n": 0}]
        database.x("drop table held_at_once")
        dropped()
        database.con().execute("set memory_limit='144MiB'")
        captured(RECORDS // 6)
        with pytest.raises(duckdb.OutOfMemoryException):
            captured(RECORDS)
    finally:
        dropped()


def test_the_rows_beside_a_named_pair_are_not_held(database, make_case):
    """Five looks at what else of the case may be either row of a pair: the pairs are held, and the case's rows stream past."""
    from types import SimpleNamespace
    from app import mirror_named
    case, rows = make_case("SYN-named-rows"), 300_000
    with database.transaction() as c:
        c.execute(f"""insert into flows(id,case_id,self_account,payer_account,payee_account,amount,currency,trade_time)
            select 2000000+i,?,own,case when i%2=0 then own else far end,case when i%2=0 then far else own end,(i%90000)/100.0+1,'CNY',timestamp '2041-01-01'+to_seconds(i*60)
            from (select i,'BOOK-'||(i%40) own,'SYN-far-'||md5(i::varchar) far from range({rows}) t(i))""", [case])
        c.executemany("""insert into flows(id,case_id,self_account,payer_account,payee_account,amount,currency,trade_time)
            values (?,?,?,?,?,?,'CNY',timestamp '2041-01-01'+to_seconds(?))""", [
            (1, case, "BOOK-1", "BOOK-1", "BOOK-2", 77777, 1000), (2, case, "BOOK-2", "", "BOOK-2", 77777, 1010),
            (3, case, "BOOK-3", "BOOK-3", "BOOK-2", 88888, 1000), (4, case, "BOOK-2", "", "BOOK-2", 88888, 1010), (5, case, "BOOK-2", "", "BOOK-2", 88888, 90000),
            (6, case, "BOOK-4", "BOOK-4", "BOOK-2", 99999, 1000), (7, case, "BOOK-2", "", "BOOK-2", 99999, 1010), (8, case, "", "BOOK-5", "BOOK-2", 99999, 1005)])
    database.con().execute("checkpoint")
    links = SimpleNamespace(pairs=set, known=set())
    database.con().execute("set memory_limit='416MiB'")
    with database.import_transaction(single_thread=True):
        found = mirror_named._met(case, links, SimpleNamespace(one_book={}, kept={}), {}, {})
    assert {(one["namer"], one["silent"]): set(one["against"] or ()) for one in found} == {(1, 2): set(), (3, 4): {"rival"}, (6, 7): {"listed"}}
