"""The work of a posting comparison and the evidence it leaves, on synthetic originals."""
from contextlib import contextmanager
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json

import pytest

from app import import_staging, table_amount_sign as sign, table_import
from app.services import import_posting_overlap as overlap, import_reprints
from test_automatic_table_import import preview
from test_folder_evidence import archive, complete


def _upload(client, case, data, name="book.csv"):
    view = preview(client, case, data, name)
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    source = view["import_id"]
    base = f"/api/v1/cases/{case}"
    assert client.get(f"{base}/imports/{source}").raise_for_status().json()["result"] == job["result"]
    assert client.get(f"{base}/sources/{source}/file").raise_for_status().content == data
    return source, job["result"]


def _book(first, count):
    rows = ["交易流水号,交易时间,本方账号,对方账号,交易金额,收付标志,币种,支付唯一编号"]
    for i in range(first, first + count):
        rows.append(f"SYN-{i:05d},2026-03-02 10:00:{i:02d}.123456,000SYN-A,000SYN-B,{i + 1}.07,支出,"
                    f"{'USD' if i % 2 else 'CNY'},SYN-P{i:05d}")
    return ("\n".join(rows) + "\n").encode()


def test_commit_reads_number_positions_with_clocks_and_keeps_every_reference(client, make_case, database, monkeypatch):
    monkeypatch.setattr(import_staging, "PLAN_CHUNK", 3)
    reads, headers, batches = [], [], []
    capture, header, decorate = overlap._capture_numbers, overlap._region_header, overlap._with_clocks

    def observe(plan, *args, **kwargs):
        store = plan["_plan_store"]
        before = store.decode_calls
        result = capture(plan, *args, **kwargs)
        reads.append(store.decode_calls - before)
        return result

    def batch(clocks, found, mains):
        batches.append(len(found))
        return decorate(clocks, found, mains)

    def region(document, rows, first):
        headers.append((document["member_path"], first))
        return header(document, rows, first)

    monkeypatch.setattr(overlap, "_with_clocks", batch)
    monkeypatch.setattr(overlap, "_capture_numbers", observe)
    monkeypatch.setattr(overlap, "_region_header", region)
    case = make_case()
    members = [("a.csv", _book(0, 17)), ("b.csv", _book(17, 17))]
    source, result = _upload(client, case, archive(members), "book.zip")
    assert (result["ok"], result["rows_dup"], result["skipped"]) == (34, 0, 0)
    found = database.q_raw("""
        select r.record_no,r.source_row,r.member_path,r.record_key,m.sha256,r.disposition,f.trade_no,f.amount,
               f.currency,f.trade_time,f.payer_account,f.payee_account,c.column_index,c.heading,c.literal,c.kind
        from import_records r join flow_sources l
          on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
        join flows f on f.case_id=l.case_id and f.id=l.flow_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join source_number_cells c on c.case_id=r.case_id and c.source_id=r.source_id
          and c.member_path=r.member_path and c.source_row=r.source_row
        where r.case_id=? and r.source_id=? order by r.record_no""", [case, source])
    assert len(found) == 34
    for i, row in enumerate(found):
        path, data = members[i // 17]
        sha, line = hashlib.sha256(data).hexdigest(), i % 17 + 2
        identity = json.dumps(["funds-trace-table-v5", path, sha, line], separators=(",", ":")).encode()
        assert row == dict(record_no=i + 1, source_row=line, member_path=path, sha256=sha,
                           record_key=hashlib.sha256(identity).hexdigest(), disposition="imported",
                           trade_no=f"SYN-{i:05d}", amount=Decimal(f"{i + 1}.07"), currency="USD" if i % 2 else "CNY",
                           trade_time=dt.datetime(2026, 3, 2, 10, 0, i, 123456), payer_account="000SYN-A",
                           payee_account="000SYN-B", column_index=8, heading="支付唯一编号", literal=f"SYN-P{i:05d}", kind="issued")
    # More than ten cache pages. Reading all clocks, then all coordinates, would decode each record twice.
    assert len(reads) == 1 and 0 < reads[0] <= 34, reads
    assert sum(batches) == 34 and max(batches) <= import_staging.PLAN_CHUNK, batches
    assert sorted(headers) == [("a.csv", 1), ("b.csv", 1)]


@pytest.mark.parametrize("bad", ["amount", "balance"])
def test_empty_history_still_checks_malformed_fingerprints(bad):
    # No own side and no earlier flow. Even this row must fail during the
    # original Decimal conversion, before asking for alternative candidates.
    row = {"amount": "10.25", "balance": None, bad: "invalid"}
    with pytest.raises(InvalidOperation):
        import_reprints.candidates(1, {0: [row]}, {}, set())


def test_late_clock_reads_the_whole_member_and_rebinding_rereads_edits(database, monkeypatch):
    data = ("交易时间,付款账号,收款账号,交易金额,交易币种\n"
            "2026-03-01,SYN-A,SYN-B,10.01,CNY\n"
            "2026-03-02,SYN-A,SYN-B,20.02,CNY\n"
            "2026-03-03,SYN-A,SYN-B,30.03,CNY\n").encode()
    plan = import_staging.stage_plan(table_import.parse(io.BytesIO(data), suffix=".csv", _structure_reading=True))
    reads = []

    @contextmanager
    def original(session, *, snapshot):
        assert snapshot
        reads.append(session["sha256"])
        yield io.BytesIO(data)

    def capture():
        # Each binding starts without the previous binding's receipt.
        for key in (overlap.NUMBER_MEMBERS, overlap.NUMBER_CELLS):
            plan.pop(key, None)
        overlap._capture_numbers(plan, {"suffix": ".csv", "sha256": hashlib.sha256(data).hexdigest()}, original)
        assert plan[overlap.NUMBER_MEMBERS] == ["table.csv"]
        return {json.loads(key)[2]: cells for key, cells in plan.get(overlap.NUMBER_CELLS, {}).items()}

    def note(clock):
        return json.dumps({"clock": f"原表的时刻「{clock}」没有写日期"})

    monkeypatch.setattr(import_staging, "PLAN_CHUNK", 1)
    field = table_import.table_structure_reading.DETAIL_FIELD
    try:
        # V28 reads the physical roles even in a two-ended table that
        # names no number. Each independent binding reads this member once.
        digest = hashlib.sha256(data).hexdigest()
        assert capture() == {} and reads == [digest]
        last = plan["records"][2]["details"]
        last[field] = note("93005")
        assert capture() == {4: [1, 6, [[6, overlap.WRITTEN_CLOCK, "09:30:05", "issued"]]]}
        assert reads == [digest] * 2
        first = plan["records"][0]["details"]
        first[field], last[field] = note("00:00:00"), note("123456")
        assert capture() == {2: [1, 6, [[6, overlap.WRITTEN_CLOCK, "时刻 00:00:00", "issued"]]],
                             4: [1, 6, [[6, overlap.WRITTEN_CLOCK, "12:34:56", "issued"]]]}
        assert reads == [digest] * 3
        last[field] = "{"
        with pytest.raises(json.JSONDecodeError):
            capture()
        assert overlap.NUMBER_CELLS not in plan and overlap.NUMBER_MEMBERS not in plan
    finally:
        plan["_plan_store"].close()


def test_balance_check_reads_edits_without_pinning_live_rows(database, monkeypatch):
    monkeypatch.setattr(import_staging, "PLAN_CHUNK", 1)
    fixed = dict(self_account="SYN-A", trade_time=dt.datetime(2026, 4, 5, 10, 5, 7),
                 currency="CNY", amount=Decimal("10.01"), balance=Decimal("51.10"), trade_no="SYN-1")
    rows = [{**fixed, "_source_row": 2, "payer_account": "SYN-B", "payee_account": "SYN-A"},
            {**fixed, "_source_row": 4, "payer_account": "SYN-A", "payee_account": "SYN-B"}]
    records = [dict(record_no=i + 1, source_row=i % 2 + 2, member_path=f"{i // 2}.csv", details={}) for i in range(4)]
    plan = import_staging.stage_plan(dict(rows=rows, records=records))
    store = plan["_plan_store"]
    pinned = []

    def booked(*args, **kwargs):
        pinned.append(sum(kind == "rows" for kind, _ in store._live))
        return []

    monkeypatch.setattr(overlap, "_booked", booked)
    try:
        assert overlap.balanced_otherwise(1, plan, plan["rows"]) == {}
        plan["records"][1]["details"]["direction_basis"] = sign.RUNNING_BASIS
        assert overlap.balanced_otherwise(1, plan, plan["rows"]) == {4: overlap.BALANCED_REASON}
        plan["rows"][1]["balance"] = Decimal("41.09")
        assert overlap.balanced_otherwise(1, plan, plan["rows"]) == {}
        plan["rows"][1]["balance"] = Decimal("51.10")
        assert overlap.balanced_otherwise(1, plan, plan["rows"], held={2}) == {}
        plan["records"][3]["details"][sign.ANSWER] = sign.answer("out", [])
        assert overlap.balanced_otherwise(1, plan, plan["rows"]) == {}
        assert max(pinned) <= 1
    finally:
        store.close()


def test_late_original_failure_voids_every_number_page(database, monkeypatch):
    data = _book(0, 7)
    plan = import_staging.stage_plan(table_import.parse(io.BytesIO(data), suffix=".csv", _structure_reading=True))
    seen = []

    @contextmanager
    def original(session, *, snapshot):
        assert snapshot
        yield io.BytesIO(data)
        raise OSError("synthetic failure finishing the original read")

    numbers = overlap.number_cells

    def counted(*args):
        result = numbers(*args)
        seen.extend(result)
        return result

    monkeypatch.setattr(import_staging, "PLAN_CHUNK", 2)
    monkeypatch.setattr(overlap, "number_cells", counted)
    try:
        overlap._capture_numbers(plan, {"suffix": ".csv"}, original)
        assert len(seen) == 7
        assert plan[overlap.NUMBER_MEMBERS] == [] and plan[overlap.NUMBER_CELLS] == {}
    finally:
        plan["_plan_store"].close()


def test_page_heads_share_the_layout_only_within_one_binding(client, database, make_case, monkeypatch):
    from test_near_times import account, brought
    from test_reprinted_page_head import printed, state, statement

    reads, layout = [], import_reprints._tables_of

    def measure(plan, positions, *noted):
        reads.append(len(positions))
        return layout(plan, positions, *noted)

    monkeypatch.setattr(import_reprints, "_tables_of", measure)
    case = make_case()
    owners = {kind: account(i) for i, kind in enumerate(("moving", "none"))}
    rows = statement(0)
    pages = [rows[:5], rows[3:]]
    brought(client, case, {own: printed(own, pages, kind) for kind, own in owners.items()})
    # Two own numbers leave one question per movement. Only the ledger
    # without balances has two further questions about its own repeated page.
    assert state(case, owners) == {"moving": (8, 8), "none": (10, 2)}
    pairs = database.q_raw("""
        select a.self_account one,b.self_account other,a.amount,b.amount paired
        from same_side_group_pairs p join flows a on a.case_id=p.case_id and a.id=p.left_id
        join flows b on b.case_id=p.case_id and b.id=p.right_id
        where p.case_id=? and p.judged is null""", [case])
    assert all(p["amount"] == p["paired"] for p in pairs)
    assert sorted((tuple(sorted((p["one"], p["other"]))), p["amount"]) for p in pairs) == sorted(
        [(tuple(sorted(owners.values())), Decimal(row["amount"])) for row in rows] +
        [((owners["none"], owners["none"]), Decimal(row["amount"])) for row in rows[3:5]])
    assert reads == [20, 20]  # Once in preview and once on the current plan at commit.


def test_table_layout_is_dropped_before_reading_originals(monkeypatch):
    # Whole-table candidates open the original. A later page check must
    # observe an edited location even with the same plan and position IDs.
    plan = {"documents": [{"member_path": path, "header_rows": [1, 4]} for path in ("a", "b")],
            "records": [{"member_path": path, "source_row": line} for path in ("a", "b") for line in (2, 5)]}
    by_position = {pos: {"amount": Decimal(pos % 2 + 1)} for pos in range(1, 5)}
    layout, lines = import_reprints._tables_of, []

    def measure(*args):
        result = layout(*args)
        lines.append(result[2][1])
        return result

    def read(members):
        assert members == {"a", "b"}
        plan["records"][0]["source_row"] = 3
        return []

    monkeypatch.setattr(import_reprints, "_tables_of", measure)
    import_reprints.table_prints(plan, by_position, read)
    assert lines == [2, 3]


def test_capture_does_not_vouch_for_a_later_edit(client, database, make_case, monkeypatch):
    case, data = make_case(), _book(0, 7)
    view = preview(client, case, data)
    source = view["import_id"]
    base = f"/api/v1/cases/{case}/imports/{source}"
    capture, observed = overlap._capture_numbers, []

    def change(plan, *args, **kwargs):
        result = capture(plan, *args, **kwargs)
        observed.append(len(plan[overlap.NUMBER_CELLS]))
        plan["records"][-1]["details"]["flow_sha256"] = "0" * 64
        return result

    with monkeypatch.context() as fault:
        fault.setattr(overlap, "_capture_numbers", change)
        job = complete(client, case, view, ready=True)
    assert observed == [7]
    assert (job["stage"], job["error_code"]) == ("error", "import_integrity_failed")
    for name in ("flows", "batches", "import_sources", "import_records", "flow_sources", "source_number_cells"):
        assert database.q_raw(f"select count(*) n from {name} where case_id=?", [case]) == [{"n": 0}]
    # Re-preview the retained original. Retrying the completed request must not write it twice.
    again = client.post(base + "/preview", json={"mode": view["mode"], "mapping": view["mapping"]}).raise_for_status().json()
    done = complete(client, case, again, ready=True)
    assert done["stage"] == "done" and done["result"]["ok"] == 7
    assert complete(client, case, again, ready=True)["result"] == done["result"]
    assert database.q_raw("select count(*) n, sum(amount) amount from flows where case_id=?", [case]) == [
        {"n": 7, "amount": Decimal("28.49")}]
    assert database.q_raw("select count(*) n from source_number_cells where case_id=? and source_id=?", [case, source]) == [
        {"n": 7}]


@pytest.mark.parametrize("varied,changed", [(True, False), (True, True), (False, False)])
def test_repeated_sections_need_different_postings_and_matching_original_cells(varied, changed):
    plan = {"documents": [{"member_path": "book", "header_rows": [1, 4]}],
            "records": [{"member_path": "book", "source_row": row} for row in (2, 3, 5, 6)]}
    amounts = ["1.20", "2.30" if varied else "1.20"] * 2
    positions = {i: {"amount": Decimal(amount)} for i, amount in enumerate(amounts, 1)}
    opened = []

    def sheets(members):
        opened.append(members)
        header = ["交易金额", "备用列"]
        a, b, c, d = amounts
        return [("book", [header, [a, "甲"], [b, "甲"], header, [c, "甲"], [d, "乙" if changed else "甲"]])]

    copies = import_reprints.same_tables(plan, positions, sheets)
    assert {pos: kept for pos, (kept, _) in copies.items()} == ({3: 1, 4: 2} if varied and not changed else {})
    assert opened == ([{"book"}] if varied else [])
