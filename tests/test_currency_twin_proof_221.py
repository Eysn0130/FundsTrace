"""B26. Expected postings, currencies and time windows come from the synthetic originals."""
from decimal import Decimal
import json

import pytest

from app import account_identity, db, source_ledger
from app.services import case_database
from test_cross_source_support import cold_reopen, register, withdraw
from test_disjoint_hours_138 import DAY, HEAD, lines, row
from test_mirror_pending_groups import export_import


HEADER = [*HEAD, "余额", "币种"]


def _twins(case):
    return {(r["flow_id"], r["kept_id"], r["currency"]) for r in db.q_raw(
        f"select * from ({source_ledger.open_currency_twins_sql(case)})")}


def _reopen(database):
    assert account_identity.wait_idle(45)
    cold_reopen(database)
    account_identity.ensure_all()
    assert account_identity.wait_idle(45)


def _amounts(items):
    return [(item["currency"], item["amount"]) for item in items]


def _check(client, case, count, amounts):
    base = f"/api/v1/cases/{case}"
    stats = client.get(base + "/stats").raise_for_status().json()
    page = client.get(base + "/flows").raise_for_status().json()
    assert (stats["flows"], _amounts(stats["amount_totals"])) == (count, amounts)
    assert (page["cnt"], _amounts(page["amount_totals"])) == (count, amounts)
    assert page["total"] == len(page["items"]) == count
    return page["items"]


@pytest.mark.parametrize("reverse", [False, True])
def test_lookup_reopen_restore_and_withdraw_either_print(client, database, make_case, reverse):
    case = make_case("SYN currency and clock")
    # The first payment differs only by hour, the second explicitly rules out CNY.
    # Only the last row in each file is a copy. The USD payment is one cent.
    named = lines(HEADER, [*row("上午9时", "出"), "87.66", "CNY"],
                  [*row("11:08:00", "出", "8.07", "SYN-2327145"), "79.59", "CNY"],
                  [*row("12:08:00", "出", "0.01", "SYN-3784912"), "50.01", "USD"])
    other = lines(HEADER, [*row("下午3时", "出"), "87.66", "SYN-UNREAD"],
                  [*row("11:08:00", "出", "8.07", "SYN-2327145"), "79.59", "非人民币"],
                  [*row("12:08:00", "出", "0.01", "SYN-3784912"), "50.01", "SYN-UNREAD"])
    files = [("named.csv", named), ("other.csv", other)]
    sources = []
    for name, raw in files[::-1] if reverse else files:
        source = register(client, case, (name, raw))
        url = f"/api/v1/cases/{case}/sources/{source['source_id']}/file"
        assert client.get(url).raise_for_status().content == raw
        sources.append(source)
    first, second = (int(s["rows"][4]["flow_id"]) for s in sources)
    _reopen(database)
    assert _twins(case) == {(first, first, "USD"), (second, first, "USD")}

    def check(cid):
        items = _check(client, cid, 5, [("CNY", "20.41"), ("SYN-UNREAD", "12.34"), ("USD", "0.01"), ("非人民币", "8.07")])
        asked = {q["flow_id"] for q in source_ledger.open_questions(cid) if q["field"] == "currency"}
        assert {r["id"] for r in items if r["currency"] in ("SYN-UNREAD", "非人民币")} <= asked
        assert not any(r["id"] in asked for r in items if r["currency"] == "CNY")
        [kept] = [r for r in items if r["currency"] == "USD"]
        assert kept["amount"] == "0.01"
        if cid == case:
            assert int(kept["id"]) == first
        url = f"/api/v1/cases/{cid}/flows"
        for hour, currency in ((9, "CNY"), (15, "SYN-UNREAD")):
            start = f"{DAY} {hour:02d}:"
            found = client.get(url, params={"time_from": start + "00:00", "time_to": start + "59:59.999999"})
            page = found.raise_for_status().json()
            assert (page["cnt"], _amounts(page["amount_totals"])) == (1, [(currency, "12.34")])
            [item] = page["items"]
            assert (item["currency"], item["amount"], item["trade_no"]) == (currency, "12.34", "SYN-8401742")
            assert client.get(url, params={"time_from": start + "10", "time_to": start + "20"}).status_code == 422
        snap = case_database.snapshot(cid)
        try:
            # Range projection allows direct reads. Compare by flow, without ordering on a missing instant.
            with pytest.raises(case_database.QueryError) as refused:
                case_database.query(snap, "select flow_no from source_records order by source_time")
            assert refused.value.code == "time_precision"
            clocks = case_database.query(snap, """select flow_no,time_precision,hour(source_time)
                from source_records where time_precision='hour' order by flow_no""").rows
            ledger = case_database.query(snap, """select flow_no,currency,amount,hour("time") from ledger_rows
                where trade_no='SYN-8401742' order by currency""").rows
            assert len(clocks) == len(ledger) == 2
            assert [(code, amount, h, precision, original) for flow, code, amount, h in ledger
                    for fid, precision, original in clocks if flow == fid] == [
                ("CNY", Decimal("12.34"), 9, "hour", 9), ("SYN-UNREAD", Decimal("12.34"), 15, "hour", 15)]
        finally:
            case_database.release(cid)

    check(case)
    _, restored = export_import(client, case)
    _reopen(database)
    check(restored)
    assert withdraw(client, case, sources[0]) == 200
    _reopen(database)
    assert _twins(case) == set()
    remaining = ([("CNY", "20.41"), ("USD", "0.01")] if reverse else
                 [("SYN-UNREAD", "12.35"), ("非人民币", "8.07")])
    _check(client, case, 3, remaining)
    for hour, currency in ((9, "CNY"), (15, "SYN-UNREAD")):
        start = f"{DAY} {hour:02d}:"
        page = client.get(f"/api/v1/cases/{case}/flows", params={
            "time_from": start + "00", "time_to": start + "59:59.999999"}).raise_for_status().json()
        assert _amounts(page["amount_totals"]) == ([(currency, "12.34")] if (hour == 9) == reverse else [])


def test_selected_time_evidence():
    """Only selected transaction cells in intact, registered evidence can supply an hour."""
    from app import currency_twin_proof, duckdb_engine, time_precision
    from test_exported_codes import _read

    def evidence(head, cells):
        return _read(head, cells)["records"][0]["details"]["source_time_evidence"]

    nine = evidence(HEAD, row("上午9时", "出"))
    day, clock = json.loads(nine)["values"]
    posting = {**clock, "column_index": 12, "column": "记账时间", "role": "posting",
               "raw": "下午3时", "wall_clock": "下午3时"}

    def changed(*cells):
        return json.dumps({**json.loads(nine), "values": cells})

    # The whole day is a legitimate less precise original. An incomplete link or a
    # contradictory declaration cannot grant the authority to remove a payment.
    checks = [
        (nine, 9), (evidence(HEAD, row("下午3时", "出")), 15), (evidence(HEAD, row("0时", "出")), 0),
        (evidence(["交易时间", *HEAD[2:]], [DAY + " 15時", *row("", "出")[2:]]), 15),
        (changed(clock, day, posting), 9), (changed(day, posting), None),
        (changed(day, {**clock, "column_index": day["column_index"]}), None),
        (changed(day, {**clock, "wall_clock": "10:00:00"}), None),
        (changed(day, {**clock, "raw": "**时", "wall_clock": "**时"}), None),
        (changed(day, {k: v for k, v in clock.items() if k != "column"}), None),
        (changed({**day, "raw": "2026-01-01", "wall_clock": "2026-01-01"}, clock), None),
        (evidence(HEAD, row("", "出")), -1), ("{", None), ("", None),
    ]
    readings = [{"source_time_evidence": raw} for raw, _ in checks]
    readings += [{}, {"source_time_evidence": nine, "source_time_evidence_limited": "true"}]
    expected = [h for _, h in checks] + [None, None]
    for details, h in zip(readings, expected, strict=True):
        locator = {"time_evidence": details.get("source_time_evidence"),
                   "time_evidence_limited": details.get("source_time_evidence_limited")}
        assert time_precision.bounded_hour(DAY, locator) == (None if h == -1 else h)
    with duckdb_engine.connect(config={"threads": "1"}) as conn:
        found = conn.execute(f"""with journal as (
                select 1 case_id,'public' source_id,ordinality record_no,'table.csv' member_path,
                       'imported' disposition,details_json
                from unnest(?::varchar[]) with ordinality as t(details_json,ordinality)),
            print_links as (select case_id,record_no flow_id,source_id,record_no source_row,timestamp '{DAY}' marker
                            from journal)
            select earliest,latest,intact from ({currency_twin_proof.print_evidence_sql("journal")}) order by flow_id""",
            [[json.dumps(r) for r in readings]]).fetchall()
    assert found == [(None if h == -1 else h, h, h is not None) for h in expected]


def test_an_open_code_is_not_an_explicit_currency_declaration(database):
    from app.currency_twin_proof import open_spelling_sql

    ordinary = ["01", "02", "A1", "XX", "XYZ", "未知", "本外币", "SYN-UNREAD", "UNKNOWN"]
    stated = ["非人民币", "除人民币外", "外币", "非美元", "外汇", "日圆", "韩元", "美元(现钞)", "012",
              "398", "840", "KZT", "NON-CNY", "EX-USD", "USD/CNY", "HK$", "美元-840", "XAU"]
    names = database.q_raw(f"""select cell from unnest(?::varchar[]) t(cell)
        where {open_spelling_sql('cell')}""", [ordinary + stated])
    assert sorted(r["cell"] for r in names) == sorted(ordinary)


def test_no_clock_work_for_a_large_unambiguous_case(database, make_case):
    """Measure the real twin query's wide read and ranking, including when one code has no possible copy."""
    from duckdb_plan import measured_plan

    def operators(tree):
        for child in tree.get("children", ()):
            yield child
            yield from operators(child)

    case, size = make_case("SYN currency plan"), 16384
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version)
        values ('named',?,'named.csv',repeat('0',64),1,'B','{}','','funds-trace-table-v19')""", [case])
    database.x(f"""insert into flows(id,case_id,trade_time,trade_no,payer_account,payee_account,self_account,amount,currency,balance)
        select i,?,timestamp '{DAY}','SYN-'||i,'SYN-A','SYN-B','SYN-A',i::decimal(18,2),'CNY',12.34
        from range(1,?) t(i)""", [case, size + 1])
    database.x("insert into flow_sources select case_id,'named',id,id,'imported' from flows where case_id=?", [case])
    database.x("""insert into import_records select case_id,'named',id,'table.csv',id,'key-'||id,'imported','',
        json_object('memo',repeat('x',512)) from flows where case_id=?""", [case])
    assert source_ledger.settled_flows_sql(case) == "flows"
    for has_open in (False, True):
        if has_open:
            database.x("update flows set currency='SYN-UNREAD' where case_id=? and id=1", [case])
        selected = f"""select f.id,t.kept_id from flows f left join ({source_ledger.open_currency_twins_sql(case)}) t
          on f.case_id=t.case_id and f.id=t.flow_id where f.case_id={case}"""
        plan = database.con().execute("EXPLAIN (ANALYZE, FORMAT JSON) " + selected)
        nodes = list(operators(measured_plan(json.loads(plan.fetchone()[1]))))
        scans = [n for n in nodes if n["operator_type"] == "TABLE_SCAN"]
        ranked = [n["operator_cardinality"] for n in nodes if n["operator_type"] == "WINDOW"]
        wide = [n for n in scans if "details_json" in str(n["extra_info"].get("Projections"))]
        scanned = [n["rows_scanned"] if "rows_scanned" in n else n["operator_rows_scanned"] for n in wide]
        print("B26 plan", size, "unmatched", has_open, "journal rows scanned", scanned, "ranked", ranked)
        assert max(n["operator_cardinality"] for n in scans) == size
        assert ranked and max(ranked) == 0
        assert wide and max(n["operator_cardinality"] for n in wide) == max(scanned) == 0
        assert _twins(case) == set()


def test_disjoint_print_and_unresolved_claim_each_veto_the_event(client, database, make_case):
    from test_event_import import csv_rows
    from test_incremental_ledger_113 import book, payment, withdraw as remove

    case = make_case("SYN scoped reference")
    payer, recipient = payment(1, payer="6200000000000001", payee="6200000000000002")
    for entry in (payer, recipient):
        entry["交易时间"] = "2026-02-01 09时"
    book(client, case, ("ledgers.csv", csv_rows([payer, recipient])))

    def check(count, amounts, unresolved=0):
        rows = _check(client, case, count, amounts)
        stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["event_summary"]
        assert stats["unresolved_reference_observations"] == unresolved
        assert stats["confirmed_events"] == int(count == 1)
        assert stats["conflict_entries"] == (0 if count == 1 else count)
        assert _twins(case) == set()
        if count == 1:
            assert rows[0]["event_state"] == "confirmed" and rows[0]["event_id"]
            return rows[0]["event_id"]
        assert all(r["event_state"] == "conflict" and not r["event_id"] for r in rows)

    event = check(1, [("CNY", "10.01")])
    distinct = dict(payer, 交易币种="SYN-UNREAD", 跨账簿事件参考号="SYN-E99214")
    single = book(client, case, ("distinct.csv", csv_rows([distinct])))
    items = _check(client, case, 2, [("CNY", "10.01"), ("SYN-UNREAD", "10.01")])
    assert {(r["currency"], r["event_state"], r["event_id"]) for r in items} == {
        ("CNY", "confirmed", event), ("SYN-UNREAD", "unknown", None)}
    remove(client, case, single)
    rival = dict(payer, 交易时间="2026-02-01 15时", 交易币种="SYN-UNREAD")
    extra = book(client, case, ("other.csv", csv_rows([rival])))
    check(3, [("CNY", "20.02"), ("SYN-UNREAD", "10.01")])
    undecided = book(client, case, ("open.csv", csv_rows([dict(payer, 交易金额="unreadable")])))
    remove(client, case, extra)
    _reopen(database)
    check(2, [("CNY", "20.02")], unresolved=1)
    remove(client, case, undecided)
    _reopen(database)
    assert check(1, [("CNY", "10.01")]) == event


def test_every_standing_print_and_competitor_counts(database, make_case):
    """Exercise the current links directly, including a damaged synthetic journal and retained history."""
    from test_exported_codes import _read

    case, elsewhere = make_case("SYN copies"), make_case("SYN other case")
    nine, later, day = (_read(HEAD, row(clock, "出"))["records"][0]["details"]
                        for clock in ("上午9时", "下午3时", ""))
    unknown = "SYN-UNREAD"
    sources = set()
    ids = set()

    def put(flow, amount, code, evidence=nine, *, source=None, cid=case, own="6200000000000001",
            utc=None, serial="SYN-5409172"):
        key = source or f"SYN-{flow}"
        if key not in sources:
            database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,
                sheet,parser_version) values (?,?,'syn.csv',repeat('a',64),1,'B','{}','','funds-trace-table-v158')""",
                [key, cid])
            sources.add(key)
        role = "duplicate" if flow in ids else "imported"
        if flow not in ids:
            database.x("""insert into flows(id,case_id,trade_time,trade_time_utc,trade_no,payer_account,payee_account,
                self_account,amount,currency,balance) values (?,?,?,?,?,?,'6200000000000002',?,?,?,87.66)""",
                [flow, cid, DAY, utc, serial, own, own, amount, code])
            ids.add(flow)
        database.x("insert into flow_sources values (?,?,?,?,?)", [cid, key, flow, flow, role])
        if evidence is not None:
            database.x("insert into import_records values (?,?,?,'table.csv',?,'syn',?,'',?)",
                       [cid, key, flow, flow, role, json.dumps(evidence)])

    with database.transaction():
        put(1, "1.02", "CNY")
        put(2, "1.02", unknown)
        put(2, "1.02", unknown, later, source="conflicting")
        put(3, "1.03", "CNY")
        put(4, "1.03", unknown)
        put(4, "1.03", unknown, None, source="lost")
        put(5, "1.04", "CNY", day)
        put(6, "1.04", unknown)
        put(7, "1.04", "XX", later)
        put(8, "1.05", "CNY")
        put(9, "1.05", "USD")
        put(10, "1.05", unknown)
        put(11, "1.06", unknown, source="shared")
        put(12, "1.06", "CNY", source="shared")
        put(13, "1.07", "CNY", utc=DAY)
        put(14, "1.07", unknown)
        put(15, "1.08", "CNY", cid=elsewhere)
        put(16, "1.08", unknown)
        put(17, "1.09", "CNY", own="6200******0001")
        put(18, "1.09", unknown, own="6200******0001")
        # A damaged competing declaration is not proof that only the other currency fits.
        put(19, "1.10", "CNY")
        put(20, "1.10", "USD", {})
        put(21, "1.10", unknown)
        # A masked local number cannot identify a posting on a whole day.
        put(22, "1.11", "CNY", day, serial="54****72")
        put(23, "1.11", unknown, day, serial="54****72")
        # The same moment, balance and serial do not override distinct scoped event references.
        from app import event_resolution
        scope = dict(policy=event_resolution.POLICY, issuer="Synthetic issuer", channel="Synthetic clearing",
                     business_scope="Synthetic 2026")
        put(24, "1.12", "CNY", {**nine, event_resolution.DETAIL_FIELD: json.dumps(dict(scope, reference="SYN-A1"))})
        put(25, "1.12", unknown, {**nine, event_resolution.DETAIL_FIELD: json.dumps(dict(scope, reference="SYN-A2"))})
        put(26, "90071992547409.93", "CNY")
        put(27, "90071992547409.94", unknown)
        assert _twins(case) == _twins(elsewhere) == _twins(None) == set()
        # Historical links are retained here deliberately. They can neither contradict nor supply a copy.
        database.x("insert into import_source_operations values (?,'conflicting',null,false)", [case])
        assert _twins(case) == _twins(None) == {(1, 1, "CNY"), (2, 1, "CNY")}
        database.x("insert into import_source_operations values (?,'SYN-1',null,false)", [case])
        assert _twins(case) == _twins(None) == set()
        # When the two files order equal payments oppositely, neither position nor flow ID is a time.
        put(30, "1.15", "CNY", nine, source="ascending")
        put(31, "1.15", "CNY", later, source="ascending")
        put(32, "1.15", unknown, later, source="descending")
        put(33, "1.15", unknown, nine, source="descending")
        assert _twins(case) == _twins(None) == {
            (30, 30, "CNY"), (31, 31, "CNY"), (32, 31, "CNY"), (33, 30, "CNY")}


# Temporary replay of the assigned query.
def _old_twins(case=None):
    """(case_id, flow_id, kept_id, currency): the prints of one posting of which some write a currency nobody can
    read (01) and another original names it. The one read first is kept, so that what the user drew or judged of it
    stands, and reads the currency named; the others are not counted.

    The same own account, moment, amount, balance and way, out of no common original, and a transaction number or a
    clock to tell it by: two accounts of one number may open with the same sum on one day. A file of an archive and a
    table of a workbook are originals of their own, as they are uploaded one by one. One without a number is
    one with a number where nothing else is alike, and one without a balance is one with a balance where the other
    party and the summary are as well, as between prints of one currency (import_posting_overlap). Several alike in
    one original are matched one to one with another's, and nothing is where the others name two currencies. Read from the records as they stand, so that
    withdrawing one gives the others back."""
    from app.principal_ledger import KNOWN_CURRENCIES
    known = "(" + ",".join(f"'{name}'" for name in KNOWN_CURRENCIES) + ")"
    chosen = f"and f.case_id={case}" if case is not None else ""
    facts = ("coalesce(trade_time_utc,trade_time) moment,trade_time_utc is not null zoned,amount,balance,"
             "f.self_account=f.payer_account paid,coalesce(trade_no,'') number,"
             "trade_time<>date_trunc('day',trade_time) clocked,f.payer_account,f.payee_account,"
             "coalesce(f.payer_name,'') payer,coalesce(f.payee_name,'') payee,coalesce(f.summary,'') said")
    keys = "case_id,own,moment,zoned,amount,paid"
    spelled = "left join account_spellings s on s.case_id=f.case_id and s.raw=f.self_account"
    records = f"(select * from import_records where case_id={case})" if case is not None else "import_records"
    # A posting printed in several files is judged beside the rows of each of them: alone where it is so in all.
    placed = f"""select * exclude(source_id,member_path,nth,alone,single),max(nth) nth,bool_and(alone) alone,bool_and(single) single
          from (select *,row_number() over (partition by {keys},balance,number,named,source_id,member_path order by id) nth,
            count(*) over (partition by {keys},balance,named,source_id,member_path)=1 alone,
            count(*) over (partition by {keys},named,source_id,member_path)=1 single
          from (select p.*,o.source_id,o.member_path from"""
    printed = """(select distinct * from print_files) o
            on o.case_id=p.case_id and o.flow_id=p.id)) group by all"""
    # Each file of an upload, each table of a workbook is an original of its own. The files come by the flows' own
    # links, never by source: every record of one would meet every record of it. The records stream past the links.
    return f"""
        with open_rows as materialized (
          select f.case_id,f.id,coalesce(s.account,f.self_account) own,'' named,{facts} from flows f {spelled}
            where upper(trim(coalesce(f.currency,''))) not in {known} and trim(coalesce(f.currency,''))<>'' and amount>0
              and coalesce(f.self_account,'')<>'' and trade_time is not null
              and (coalesce(trade_no,'')<>'' or trade_time<>date_trunc('day',trade_time)) {chosen}
        ), named_rows as materialized (
          select p.* from (select f.case_id,f.id,coalesce(s.account,f.self_account) own,f.currency named,{facts} from flows f {spelled}
            where f.currency in {known} and exists (select 1 from open_rows) {chosen}) p
            semi join open_rows w using({keys})
        ), print_links as materialized (
          select l.case_id,l.flow_id,l.source_id,l.source_row from flow_sources l
          semi join (select case_id,id from open_rows union all select case_id,id from named_rows) p
            on p.case_id=l.case_id and p.id=l.flow_id
        ), print_files as materialized (
          select l.case_id,l.flow_id,l.source_id,coalesce(r.member_path,'') member_path from {records} r
          right join print_links l on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        ), open_prints as materialized (
          {placed} open_rows p left join {printed}
        ), named_prints as materialized (
          {placed} named_rows p left join {printed}
        ), print_pairs as materialized (
          select o.case_id,o.id flow_id,n.id named_id,n.named currency from open_prints o join named_prints n using({keys})
          where o.balance=n.balance and (o.number=n.number and o.nth=n.nth
              or (o.number='')<>(n.number='') and o.clocked and o.alone and n.alone)
            or (o.balance is null)<>(n.balance is null) and o.clocked and o.single and n.single
              and (o.number=n.number or o.number='' or n.number='') and (o.payer_account,o.payee_account,o.payer,o.payee,o.said)
                is not distinct from (n.payer_account,n.payee_account,n.payer,n.payee,n.said)
        ), print_origins as materialized (
          select p.case_id,p.flow_id,p.named_id,a.source_id,a.member_path from print_pairs p
          join print_files a on a.case_id=p.case_id and a.flow_id=p.flow_id
        ), one_original as materialized (
          select distinct p.case_id,p.flow_id,p.named_id from print_origins p
          join print_files b on b.case_id=p.case_id and b.flow_id=p.named_id and b.source_id=p.source_id and b.member_path=p.member_path
        ), one_posting as materialized (
          select case_id,flow_id,min(named_id) named_id,min(currency) currency from print_pairs p
          anti join one_original s using(case_id,flow_id,named_id)
          group by case_id,flow_id having count(distinct currency)=1
        ), its_prints as materialized (
          select case_id,named_id,flow_id,currency from one_posting
          union select case_id,named_id,named_id,currency from one_posting
        )
        select case_id,flow_id,min(flow_id) over (partition by case_id,named_id) kept_id,currency from its_prints"""


@pytest.mark.parametrize("bank", [False, True], ids=["explicit", "mixed-bank"])
def test_old_priced_case(client, database, make_case, monkeypatch, bank):
    from test_bank_posting_pairs import add_source, encoded, entries
    from app import analysis_snapshot, event_resolution
    from test_disjoint_hours_138 import questions
    from test_event_import import csv_rows
    from test_incremental_ledger_113 import book, payment

    with monkeypatch.context() as old:
        old.setattr(source_ledger, "open_currency_twins_sql", _old_twins)
        old.setattr(source_ledger, "_program", lambda: "prior-synthetic-program")
        old.setattr(event_resolution, "CACHE_VERSION", "event-observation-cache-v5")
        old.setattr(event_resolution, "BANK_SUMMARY_POLICY", "scoped-source-postings-v9")
        _reopen(database)
        case = make_case("SYN old dispute")
        for number, (clock, direction, balance, token) in enumerate([
                ("上午9时", "出", "87.66", "CNY"), ("上午10时", "出", "87.66", "SYN-UNREAD"), ("上午10时", "进", "", "CNY")]):
            register(client, case, (f"p{number}.csv", lines(HEADER, [*row(clock, direction), balance, token])))
        assert account_identity.wait_idle(45)
        assert len(_twins(case)) == 2
        assert len(questions(case)) == 1
        price = make_case("SYN old event")
        payer, recipient = payment(1, payer="6200000000000001", payee="6200000000000002")
        for item in (payer, recipient):
            item["交易时间"] = "2026-02-01 09时"
        rival = dict(payer, 交易时间="2026-02-01 15时", 交易币种="SYN-UNREAD")
        book(client, price, ("a.csv", csv_rows([payer, recipient])))
        book(client, price, ("b.csv", csv_rows([rival])))
        if bank:
            add_source(client, price, encoded(entries()))
            assert account_identity.wait_idle(45)
        assert event_resolution.summary(price)["policy"] == (event_resolution.BANK_SUMMARY_POLICY if bank else event_resolution.POLICY)
        assert len(_twins(price)) == 2
        before = [analysis_snapshot.revision(cid) for cid in (case, price)]
        old_records = db.q_raw("select * from import_records where case_id in (?,?) order by case_id,source_id,record_no",
                              [case, price])
        print("before re-opening",questions(case), event_resolution.summary(price),flush=True)

    _reopen(database)
    def still():
        print("after re-opening", questions(case), event_resolution.summary(price),
              "changed revision", [analysis_snapshot.revision(cid) != rev for cid,rev in zip((case, price), before)],
              "twins", _twins(case), _twins(price), flush=True)
        for cid in (case,price):
            stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
            page = client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()
            print("visible",stats["flows"],stats["amount_totals"],
                  [(item["currency"],item["amount"],item["event_state"],item.get("undecided")) for item in page["items"]],flush=True)
    still()
    print("after first reads", event_resolution.summary(price), flush=True)
    assert analysis_snapshot.revision(price) != before[1]
    assert questions(case) == []
    assert event_resolution.summary(price)["conflict_entries"] == 3
    assert _twins(case) == _twins(price) == set()
    _check(client, case, 3, [("CNY", "24.68"), ("SYN-UNREAD", "12.34")])
    expected = [("CNY", "59.43" if bank else "20.02"), ("SYN-UNREAD", "10.01")]
    for _ in range(2):
        assert event_resolution.summary(price)["excluded_reference_entries"] == 0
        assert event_resolution.summary(price)["conflict_entries"] == 3
        assert event_resolution.summary(price)["confirmed_events"] == int(bank)
        items = _check(client, price, 6 if bank else 3, expected)
        assert len([r for r in items if r["event_state"] == "conflict" and r["amount"] == "10.01"]) == 3
        assert db.q_raw("select * from import_records where case_id in (?,?) order by case_id,source_id,record_no",
                        [case, price]) == old_records
        now = analysis_snapshot.revision(price)
        _reopen(database)
        assert analysis_snapshot.revision(price) == now
