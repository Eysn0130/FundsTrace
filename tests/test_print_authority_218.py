"""A customer note can describe an instruction without becoming its identity."""
import hashlib
import json

import pytest

from app import importer
from app.services import import_posting_overlap as overlap
from test_cross_source_support import cold_reopen, withdraw
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _flows, _import, _sources, _table
from test_mirror_pending_groups import export_import
from test_posting_prints import counted


def test_prior_previews_compare_hold_positions_and_registered_readings_round_trip():
    current = overlap.POSTING_IDENTITY_VERSION
    for version in [None, *range(1, current), float(current), str(current), True, False]:
        request = {} if version is None else {overlap.POSTING_IDENTITY_KEY: version}
        assert not overlap.needs_new_preview(request, {overlap.FRESH_HOLD: []})
        assert overlap.needs_new_preview(request, {overlap.FRESH_HOLD: [2]})
        request[overlap.HOLD] = [2, 5]
        assert not overlap.needs_new_preview(request, {overlap.FRESH_HOLD: [5, 2]})
        assert overlap.needs_new_preview(request, {overlap.FRESH_HOLD: [2]})
        assert overlap.needs_new_preview(request, {overlap.FRESH_HOLD: [2, 6]})

    # The session version predates the source tag. v6 was the first tag.
    assert overlap.posting_identity_version(None) == 0
    for version in range(1, current + 1):
        readings = {"posting_identity": f"posting-identity-v{version}+unmapped-source-reference-v5"}
        assert importer.valid_readings(readings) == (version >= 6)
        if version >= 6:
            raw = importer.readings_json({"readings": readings})
            assert json.loads(raw) == readings
            assert overlap.posting_identity_version(raw) == version


HEAD = [*PAYMENT_HEAD, "摘要", "客户备注", "支付唯一编号"]


def _payment(note, number, currency="CNY", amount="13.51"):
    return [*PAYMENT_ROW[:3], amount, currency, "合成明细", note, number]


def _check_positions(client, case, copies):
    assert counted(client, case) == (5, [("CNY", "27.20"), ("USD", "13.51")])
    positions = []
    for flow in _flows(client, case):
        rows = sorted(source["member_row"] for source in _sources(client, case, flow["id"]))
        positions.append((flow["currency"], flow["amount"], rows))
    assert sorted(positions) == [
        ("CNY", "0.09", [7] * copies), ("CNY", "0.09", [8] * copies),
        ("CNY", "13.51", [2] * copies + [4] * copies), ("CNY", "13.51", [3] * copies),
        ("USD", "13.51", [5] * copies + [6] * copies)]


def _digest(note, currency):
    # Frozen fact order, independently populated from the source values.
    facts = ["", "2026-03-04 09:10:11", "", "SYN-PAY-A", "", "", "SYN-PAY-B", "",
             "13.51", None, currency, "合成明细；" + note, ""]
    return hashlib.sha256(json.dumps(facts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def test_numbered_customer_notes_keep_both_physical_rows_through_replay_and_restore(client, database, make_case):
    case = make_case()
    data = _table([HEAD, _payment("甲", "PAY001"), _payment("乙", "PAY002"), _payment("丙", "PAY001"),
                   _payment("丁", "PAY001", "USD"), _payment("戊", "PAY001", "USD"),
                   _payment("己", "", amount="0.09"), _payment("庚", "", amount="0.09")], "csv")
    first = _import(client, case, "payments.csv", data)
    assert (first["ok"], first["rows_dup"], first["table_summary"]["unresolved"]) == (5, 2, 0)
    _check_positions(client, case, 1)
    base = f"/api/v1/cases/{case}/imports/{first['source_id']}"
    records = client.get(base + "/records").raise_for_status().json()["items"]
    assert [record["disposition"] for record in records] == [
        "imported", "imported", "duplicate", "imported", "duplicate", "imported", "imported"]
    review = client.get(base + "/review", params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()
    notes = {row["source_row"]: cell["value"] for row in review["items"]
             for cell in row["original"] if cell["column"] == 7}
    assert notes == dict(enumerate("甲乙丙丁戊己庚", 2))
    for line, kept, currency in [(4, 2, "CNY"), (6, 5, "USD")]:
        details = records[line - 2]["details"]
        assert details["flow_sha256"] == _digest(notes[kept], currency)
        support = json.loads(details["table_structure_basis"])["duplicate_support"]
        assert support["not_adopted"] == ["summary"]
        assert support["observed_sha256"] == _digest(notes[line], currency)
        assert support["reading"] == first["readings"]["posting_identity"]
    cold_reopen(database)
    second = _import(client, case, "repeated.csv", data)
    assert (second["ok"], second["rows_dup"]) == (0, 7)
    _check_positions(client, case, 2)
    assert withdraw(client, case, first) == 200
    _check_positions(client, case, 1)
    _, restored = export_import(client, case)
    _check_positions(client, restored, 1)
    assert withdraw(client, case, second) == 200
    assert counted(client, case) == (0, [])
    third = _import(client, restored, "again.csv", data)
    assert (third["ok"], third["rows_dup"]) == (0, 7)
    _check_positions(client, restored, 2)
    assert withdraw(client, restored, third) == 200
    _check_positions(client, restored, 1)


def _conflicting_rows(later_note):
    differences = [
        ("付款卡号", "6222000000000001", "6222000000000002"),
        ("付款方户名", "合成甲", "合成乙"),
        ("付款方开户行", "合成甲银行", "合成乙银行"),
        ("业务活动", "支付", "退款"),
        ("收付标志", "收", "付"),
        ("处理状态", "支付成功", "退款成功"),
        ("原交易号", "TX1001", "TX1002"),
    ]
    rows = [[*HEAD, *(heading for heading, _, _ in differences)]]
    for at, (_, left, right) in enumerate(differences):
        for note, text in (("甲", left), (later_note, right)):
            cells = [""] * len(differences)
            cells[at] = text
            rows.append([*_payment(note, f"PAY{at + 1:03d}", amount=f"{at + 1}.00"), *cells])
    return rows


@pytest.mark.parametrize("later_note", ["乙", "甲"], ids=["different-notes", "equal-notes"])
def test_a_payment_number_never_overrides_a_conflicting_original_cell(client, make_case, later_note):
    case = make_case()
    rows = _conflicting_rows(later_note)
    result = _import(client, case, "independent.csv", _table(rows, "csv"))
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (14, 0, 0)
    assert counted(client, case) == (14, [("CNY", "56.00")])
    assert sorted([s["member_row"] for s in _sources(client, case, flow["id"])]
                  for flow in _flows(client, case)) == [[i] for i in range(2, 16)]


def test_only_an_own_number_can_join_remarks_and_ordinals(client, make_case):
    # One per pair for the first two amounts. Two per pair for the others.
    rows = [[*HEAD, "交易流水号", "行号", "原订单号"]]
    for cents, numbers, serials in [
        (1, ("PAY-0001", "PAY0001"), ("", "")),
        (2, ("", ""), ("SYN-S2", "SYN-S2")),
        (3, ("PAY003", "PAY003"), ("SYN-S3", "SYN-S4")),
        (4, ("PAY-1-23", "PAY123"), ("", "")),
        (5, ("", ""), ("", "")),
    ]:
        for note, number, serial in zip(("甲", "乙"), numbers, serials):
            rows.append([*_payment(note, number, amount=f"0.0{cents}"), serial, str(len(rows)), "PARENT01"])
    case = make_case()
    result = _import(client, case, "serials.csv", _table(rows, "csv"))
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (8, 2, 0)
    assert counted(client, case) == (8, [("CNY", "0.27")])
    assert sorted((flow["amount"], sorted(s["member_row"] for s in _sources(client, case, flow["id"])))
                  for flow in _flows(client, case)) == [
        ("0.01", [2, 3]), ("0.02", [4, 5]), ("0.03", [6]), ("0.03", [7]),
        ("0.04", [8]), ("0.04", [9]), ("0.05", [10]), ("0.05", [11])]


@pytest.mark.parametrize("single_first", [False, True])
def test_current_exports_repeat_only_the_named_instruction(client, make_case, single_first):
    """Fresh imports of the same pair the historical test restores. No simulated old reader."""
    from test_identity_dedup_p0 import FOLDED_HEAD, FOLDED_BLOB

    case = make_case()
    single = _table([[*FOLDED_HEAD, "客户备注"],
                     ["2026-03-04 09:10:11", "SYN-F-A", "SYN-F-B", "13.51", "CNY", "PAY000002", "synthetic note"]], "csv")
    uploads = [("payments.csv", FOLDED_BLOB), ("y.csv", single)]
    first, second = [_import(client, case, name, raw) for name, raw in (uploads[::-1] if single_first else uploads)]
    assert (first["ok"], second["ok"], second["rows_dup"]) == ((1, 1, 1) if single_first else (2, 0, 1))
    assert counted(client, case) == (2, [("CNY", "27.02")])
    assert sorted(sorted((s["filename"], s["member_row"]) for s in _sources(client, case, flow["id"]))
                  for flow in _flows(client, case)) == [[("payments.csv", 2)], [("payments.csv", 3), ("y.csv", 2)]]
    assert withdraw(client, case, first) == 200
    assert counted(client, case) == ((2, [("CNY", "27.02")]) if single_first else (1, [("CNY", "13.51")]))


def test_conflicting_instruction_columns_survive_separate_exports(client, database, make_case):
    case = make_case()
    header, *rows = _conflicting_rows("甲")
    receipts = []
    for i, name in enumerate(("left.csv", "right.csv")):
        receipt = _import(client, case, name, _table([header, *rows[i::2]], "csv"))
        receipts.append(receipt)
        assert (receipt["ok"], receipt["rows_dup"], receipt["table_summary"]["unresolved"]) == (7, 0, 0)
    assert counted(client, case) == (14, [("CNY", "56.00")])
    assert sorted([(s["filename"], s["member_row"]) for s in _sources(client, case, f["id"])]
                  for f in _flows(client, case)) == [[(name, n)] for name in ("left.csv", "right.csv") for n in range(2, 9)]
    _, restored = export_import(client, case)
    cold_reopen(database)
    assert counted(client, restored) == (14, [("CNY", "56.00")])
    assert withdraw(client, case, receipts[0]) == 200
    assert counted(client, case) == (7, [("CNY", "28.00")])
    assert counted(client, restored) == (14, [("CNY", "56.00")])
    again = _import(client, restored, "left-copy.csv", _table([header, *rows[::2]], "csv"))
    assert (again["ok"], again["rows_dup"]) == (0, 7)
    assert counted(client, restored) == (14, [("CNY", "56.00")])
    assert withdraw(client, restored, again) == 200
    assert counted(client, restored) == (14, [("CNY", "56.00")])


def test_no_instruction_evidence_survives_an_incomplete_original(database, monkeypatch):
    from contextlib import contextmanager
    import io

    from app import import_staging, table_import

    header, *rows = _conflicting_rows("甲")
    raw = _table([header, *rows], "csv")
    plan = import_staging.stage_plan(table_import.parse(raw, suffix=".csv", _structure_reading=True, _amount_sign=True))

    @contextmanager
    def source(session, *, snapshot):
        assert snapshot
        yield io.BytesIO(raw)
        if session["fail"]:
            raise OSError("synthetic failure closing the original")

    monkeypatch.setattr(import_staging, "PLAN_CHUNK", 2)
    try:
        overlap._capture_numbers(plan, {"suffix": ".csv", "fail": True}, source)
        assert not plan[overlap.NUMBER_MEMBERS] and not plan[overlap.NUMBER_CELLS]
        assert all("instruction_fields" not in r["details"].get("table_structure_basis", "") for r in plan["records"])
        overlap._capture_numbers(plan, {"suffix": ".csv", "fail": False}, source)
        assert plan[overlap.NUMBER_MEMBERS] == ["table.csv"]
        assert [r["source_row"] for r in plan["records"] if "instruction_fields" in
                r["details"].get("table_structure_basis", "")] == list(range(2, 14))
    finally:
        plan["_plan_store"].close()


def test_equal_serials_match_their_own_card_after_reordering(client, make_case):
    # Same payer account, payment number, amount and text. Only the alternate card differs.
    case = make_case()
    header = [*HEAD, "付款卡号"]
    left, right = [[*_payment("甲", "PAY001"), card] for card in ("6222000000000001", "6222000000000002")]
    first = _import(client, case, "original.csv", _table([header, left, right], "csv"))
    assert (first["ok"], first["rows_dup"]) == (2, 0)
    _, restored = export_import(client, case)
    later = _import(client, restored, "reordered.csv", _table([header, right, left], "csv"))
    assert (later["ok"], later["rows_dup"]) == (0, 2)
    assert counted(client, restored) == (2, [("CNY", "27.02")])
    assert sorted(sorted((s["filename"], s["member_row"]) for s in _sources(client, restored, flow["id"]))
                  for flow in _flows(client, restored)) == [
        [("original.csv", 2), ("reordered.csv", 3)], [("original.csv", 3), ("reordered.csv", 2)]]
