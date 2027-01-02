"""The overlap check holds an upload's rows compactly and its decoded tables within a bound."""
import datetime as dt
from decimal import Decimal

import pytest

from app import import_staging
from app.services import import_posting_overlap as overlap
from test_automatic_table_import import preview as upload
from test_folder_evidence import archive, complete
from test_same_ledger_repeat import _file, _row


def test_row_facts_read_as_the_staged_rows(database):
    store = import_staging.PlanStore()
    try:
        rows = store.sequence("rows")
        plain = [{"_source_row": number, "payer_account": "SYN-1", "amount": Decimal("1.50"), "balance": None,
                  "trade_time": dt.datetime(2026, 1, 1, 10, number), "notes": {"a": [number]}, **({"extra": ""} if number == 3 else {})}
                 for number in range(1, 5)]
        rows.extend(plain)
        facts = import_staging.row_facts(rows)
        assert facts == plain and plain == [dict(row) for row in facts]
        for row, expected in zip(facts, plain):
            assert list(row) == list(expected) and len(row) == len(expected)
            assert row.get("balance", "?") is None and row.get("missing") is None and row.get("missing", 1) == 1
            assert ("extra" in row) == ("extra" in expected) and {**row, "x": 1} == {**expected, "x": 1}
            with pytest.raises(KeyError):
                row["missing"]
            with pytest.raises(TypeError):
                row["amount"] = Decimal(0)
        assert facts[0]["payer_account"] is facts[3]["payer_account"]
        rows.remove_numbers({1})
        facts[2].update({"amount": Decimal("9.00"), "new": "SYN"})
        assert facts[2]["amount"] == rows[1]["amount"] == Decimal("9.00") and facts[2]["new"] == rows[1]["new"] == "SYN"
        assert dict(facts[2]) == dict(rows[1]) and facts[1] == plain[1]
        plain[2].update({"amount": Decimal("9.00"), "new": "SYN"})
    finally:
        store.close()
    assert facts == plain  # They outlive the plan.
    assert import_staging.row_facts(plain) is plain


def test_decoded_sheets_stay_within_the_bound():
    kept = overlap._DecodedSheets()
    size = kept.KEPT_BYTES // 2
    for number in range(4):
        kept.keep(number, [number], size)
    assert list(kept) == [2, 3]
    kept.keep("large", ["large"], kept.KEPT_BYTES * 2)
    assert list(kept) == ["large"]


def _tables():
    """Two books of one posting set, a row listed again, and issued numbers of their own."""
    rows = [_row(f"10:0{minute}:00", "贷", "10.00", f"{minute + 1}0.00", f"SYN-{minute}") for minute in range(6)]
    return [("a.csv", _file(*rows)), ("b.csv", _file(*rows[2:], rows[3])), ("c/a.csv", _file(*rows[:4]))]


def _stored(client, database, cid, payload, name):
    view = upload(client, cid, payload, name)
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done", job
    source = view["import_id"]
    return [view["table_summary"], job["result"]["table_summary"], *(
        [{key: value for key, value in row.items() if key not in ("case_id", "source_id", "flow_id", "id")} for row in database.q_raw(
            f"select * from {table} where case_id=? and source_id=? order by {order}", [cid, source])]
        for table, order in (("import_records", "record_no"), ("source_number_cells", "member_path,source_row"), ("flow_sources", "source_row")))]


@pytest.mark.parametrize("name", ["SYN.zip", "SYN.csv"])
def test_one_table_in_memory_at_a_time_stores_the_same(client, database, make_case, monkeypatch, name):
    payload = archive(_tables()) if name.endswith("zip") else _tables()[1][1]

    def outcome(title):
        cid = make_case(title)
        first = _stored(client, database, cid, archive(_tables()[:1]), "earlier.zip")
        return str([first, _stored(client, database, cid, payload, name)])

    def without_ids(text):
        import re
        return re.sub(r"[0-9a-f]{32}(?![0-9a-f])", "ID", text)

    kept = without_ids(outcome("SYN kept"))
    monkeypatch.setattr(overlap._DecodedSheets, "KEPT_BYTES", 1)
    monkeypatch.setattr(overlap._RegionCitations, "settled", lambda _self: None)
    monkeypatch.setattr(import_staging, "row_facts", lambda rows: rows)
    assert kept == without_ids(outcome("SYN one at a time"))


def test_numbers_of_an_upload_with_an_unreadable_member_are_all_void(monkeypatch):
    """``each`` has taken the first member when the second fails: nothing of it may stay."""
    plan = {"documents": [{"member_path": path, "columns": ["交易流水号"], "header_rows": [1]} for path in ("a.csv", "b.csv")],
            "members": [{"member_path": path, "sha256": "0" * 64} for path in ("a.csv", "b.csv")], "profile": "SYN",
            "records": [{"member_path": path, "source_row": 2, "disposition": "accepted"} for path in ("a.csv", "b.csv")]}
    original = 1, False, (("交易流水号",), ("SYN-1",)), None, False, None, False, 0, None, None, frozenset(), ()

    def read(*_args, each, **_options):
        each({("a.csv", 2): original})
        return failed

    monkeypatch.setattr(overlap, "_original_rows", read)
    monkeypatch.setattr(overlap.table, "source_readings", lambda _plan: {})
    monkeypatch.setattr(overlap, "plan_merged_columns", lambda _plan: {})
    failed = {}
    overlap._capture_numbers(plan, {}, None, None)
    assert plan[overlap.NUMBER_MEMBERS] == ["a.csv"] and plan[overlap.NUMBER_CELLS]
    failed = None
    overlap._capture_numbers(plan, {}, None, None)
    assert plan[overlap.NUMBER_MEMBERS] == [] and plan[overlap.NUMBER_CELLS] == {}
