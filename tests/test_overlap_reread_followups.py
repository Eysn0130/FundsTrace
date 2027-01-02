"""Follow-ups of the reread hotfix (F74): every original is re-read as its import read it.

Synthetic tables only; expected values are counted by hand: the 31-column
feedback rows are 100.00 in and 20.00 out (120.00), the ledger six rows
of 10-60 (210.00), the two exports three payments (60.06).
"""
import io
import json
import zipfile

import pytest

from test_overlap_reading_context import ROWS, export
from test_table_structure_reading import LEDGER, committed, feedback_table, ledger_rows, preview, raw_lines, records

COLS31 = ("交易卡号 交易账号 交易方户名 交易方证件号码 交易时间 交易金额 交易余额 收付标志 交易对手账卡号 现金标志 对手户名 "
          "对手身份证号 对手开户银行 摘要说明 交易币种 交易网点名称 交易发生地 交易是否成功 传票号 IP地址 MAC地址 对手交易余额 "
          "交易流水号 日志号 凭证种类 凭证号 交易柜员号 备注 商户名称 交易类型 查询反馈结果原因").split()


def send(client, case, carrier, files):
    base = f"/api/v1/cases/{case}/imports"
    if carrier == "directory":
        response = client.post(base + "/directory/preview", files=[("files", item) for item in files])
    elif carrier == "zip":
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as target:
            for name, data in files:
                target.writestr(name, data)
        response = client.post(base + "/preview", files={"file": ("pack.zip", stream.getvalue())})
    else:
        [item] = files
        response = client.post(base + "/preview", files={"file": item})
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    committed(client, case, view)
    return records(client, case, view)


def money(client, case):
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    return stats["flows"], stats["amount_totals"]


def trailing(payload):
    return b"".join(line + (b",\n" if number else b"\n") for number, line in enumerate(payload.splitlines()))


@pytest.mark.parametrize("layout", ["footer", "trailing"])
@pytest.mark.parametrize("second", ["alone", "zip"])
def test_a_table_selected_into_a_dedicated_family_is_reread_as_decoded(client, database, make_case, layout, second):
    # Alone, the 31-column table with a footer or trailing commas is decoded leniently and selected into
    # its dedicated profile; a later copy of the same rows meets it as duplicates, never as unreadable.
    plain = feedback_table(COLS31, False)
    first = feedback_table(COLS31, True) if layout == "footer" else trailing(plain)
    case = make_case(f"{layout} {second}")
    send(client, case, "alone", [("a.csv", first)])
    [source] = database.q("select readings_json from import_sources where case_id=?", [case])
    # Its rows were not read by the structure reading: it records only how it was decoded.
    recorded = json.loads(source["readings_json"])
    assert recorded["table_decoding"] == "funds-trace-table-v69" and "table_structure" not in recorded
    again = send(client, case, second, [("b.csv", plain)])
    assert money(client, case) == (2, [{"currency": "CNY", "amount": "120.00"}])
    assert {(record["disposition"], record["reason_code"]) for record in again} == {("duplicate", "transaction_valid")}


@pytest.mark.parametrize("first,second", [("zip", "zip"), ("zip", "alone"), ("alone", "zip")])
def test_a_joined_back_line_is_joined_back_on_reread(client, make_case, first, second):
    # A summary split by a bare comma is joined back on import (F23); a clean copy of the ledger meets every row.
    rows = ledger_rows()
    bad, good = list(rows), list(rows)
    bad[2] = ",".join(rows[2][:7]) + ",货款,首付"
    good[2] = ",".join(rows[2][:7]) + ',"货款,首付"'
    case = make_case(first + second)
    send(client, case, first, [("l.csv", raw_lines(LEDGER, *bad))])
    again = send(client, case, second, [("m.csv", raw_lines(LEDGER, *good))])
    assert money(client, case) == (6, [{"currency": "CNY", "amount": "210.00"}])
    assert {record["disposition"] for record in again} == {"duplicate"}, [r["reason_code"] for r in again]


@pytest.mark.parametrize("carrier", ["directory", "zip"])
def test_one_upload_of_two_overlapping_exports_reads_like_two_uploads(client, make_case, carrier):
    # The earlier member stands (3 flows, 60.06); the later one's copies are judged as a later upload's are.
    a, b = ("a.csv", export(ROWS[:3])), ("b.csv", export(ROWS[:3], extra="交易说明"))
    together, apart = make_case("together"), make_case("apart")
    send(client, together, carrier, [a, b])
    send(client, apart, carrier, [a])
    send(client, apart, carrier, [b])
    outcome = lambda case: (money(client, case),
                            client.get(f"/api/v1/cases/{case}/stats").json()["import_coverage"]["unresolved_records"])
    assert outcome(together) == outcome(apart) == ((3, [{"currency": "CNY", "amount": "60.06"}]), 3)


def test_a_standalone_original_that_no_longer_decodes_holds_no_money_back(client, database, make_case, monkeypatch):
    """Ruling of 2026-12-24: rows are never held whole for want of a comparison. The facts both tables write are one,
    a remark only one of them has contradicts nothing, and they count once."""
    from app.services import import_posting_overlap
    case = make_case()
    send(client, case, "alone", [("a.csv", export(ROWS[:3], numbered=False))])
    registered = database.q("select source_id from import_sources where case_id=?", [case])[0]["source_id"]
    real, original_rows, current = import_posting_overlap._decode_table, import_posting_overlap._original_rows, {}

    def broken(raw, suffix, profile, readings, **kwargs):
        if current.get("registered"):
            current["met"] = True
            raise import_posting_overlap.table.TableImportError("synthetic decode failure")
        return real(raw, suffix, profile, readings, **kwargs)

    def tracking(session, *args, **kwargs):
        current["registered"] = session.get("import_id") == registered
        try:
            return original_rows(session, *args, **kwargs)
        finally:
            current["registered"] = False

    monkeypatch.setattr(import_posting_overlap, "_decode_table", broken)
    monkeypatch.setattr(import_posting_overlap, "_original_rows", tracking)
    again = send(client, case, "alone", [("b.csv", export(ROWS[:3], extra="备注", numbered=False))])
    assert current["met"] and not [record for record in again if record["disposition"] == "unresolved"]
    assert money(client, case) == (3, [{"currency": "CNY", "amount": "60.06"}])


# Review of bf38c8a ---------------------------------------------------------

@pytest.mark.parametrize("first,second", [("alone", "alone"), ("zip", "alone"), ("alone", "zip")])
def test_a_joined_back_line_meeting_another_spelling_of_its_text_adds_no_payment(client, make_case, first, second):
    # 高: R4's summary was split by a bare comma (货款,首付) and joined back on import; a clean copy writes
    # 货款，首付. The copy is not a new payment: still 6 flows, 210.00, and nothing is asked. A text tells no payments
    # apart; the balance proves R4 one with the row registered, which the case decides after the import (ruling of
    # 2026-12-26): the row is kept as a second print of that payment, the others repeat theirs in every cell.
    rows = ledger_rows()
    bad, good = list(rows), list(rows)
    bad[2] = ",".join(rows[2][:7]) + ",货款,首付"
    good[2] = ",".join(rows[2][:7]) + ",货款，首付"
    case = make_case(first + second)
    send(client, case, first, [("l.csv", raw_lines(LEDGER, *bad))])
    again = send(client, case, second, [("m.csv", raw_lines(LEDGER, *good))])
    assert money(client, case) == (6, [{"currency": "CNY", "amount": "210.00"}])
    assert [record["disposition"] for record in again] == ["duplicate"] * 2 + ["imported"] + ["duplicate"] * 3, [
        record["reason_code"] for record in again]
    from app import db, same_side_pairs
    folds = db.q_raw("select flow_id,kept_id from same_side_folds where case_id=?", [case])
    assert len(folds) == 2 and len({fold["kept_id"] for fold in folds}) == 1
    assert same_side_pairs.undecided_count(case) == 0


CHANNEL_LEDGER = ["交易时间", "交易渠道", *LEDGER[1:]]


@pytest.mark.parametrize("first,second", [("alone", "alone"), ("zip", "alone"), ("directory", "alone"), ("alone", "zip"),
                                          ("zip", "zip")])
def test_a_joined_back_line_of_a_table_with_two_text_columns_is_reread_as_recorded(client, make_case, first, second):
    # 中3: 交易渠道 and 摘要 are both text columns; the import joined R4's split summary back into 摘要
    # (column 9), the only placement whose row is valid. A clean copy, through any carrier, is six duplicates.
    rows = [[row[0], "网银", *row[1:]] for row in ledger_rows()]
    lines = [*rows]
    lines[2] = ",".join(rows[2][:8]) + ",货款,首付"
    clean = [*rows]
    clean[2] = ",".join(rows[2][:8]) + ',"货款,首付"'
    case = make_case(first + second)
    send(client, case, first, [("c.csv", raw_lines(CHANNEL_LEDGER, *lines))])
    again = send(client, case, second, [("d.csv", raw_lines(CHANNEL_LEDGER, *clean))])
    assert money(client, case) == (6, [{"currency": "CNY", "amount": "210.00"}])
    assert {record["disposition"] for record in again} == {"duplicate"}, [r["reason_code"] for r in again]


@pytest.mark.parametrize("layout", ["footer", "trailing"])
def test_a_dedicated_family_copy_after_a_package_is_told_by_its_balance(client, database, make_case, layout):
    # 中2: the 31-column table alone (footer or trailing commas) is now read whole for its number cells at
    # import (its member is marked complete; every number column of this family is a mapped field, so no
    # cell is left over). The complete mark travels in a package only beside cells, so after a round trip
    # (no original) no number tells whether a clean copy's rows are the same. The balance after each posting
    # does (2026-12-23): one account, second, amount, direction and balance are one posting. No flow is
    # added (2 flows, 120.00).
    from app import case_packages
    plain = feedback_table(COLS31, False)
    first = feedback_table(COLS31, True) if layout == "footer" else trailing(plain)
    case = make_case(layout)
    send(client, case, "alone", [("a.csv", first)])
    assert database.q("select count(*) n from source_number_members where case_id=?", [case])[0]["n"] == 1
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    again = send(client, restored, "alone", [("b.csv", plain)])
    assert money(client, restored) == (2, [{"currency": "CNY", "amount": "120.00"}])
    assert {record["disposition"] for record in again} == {"duplicate"}
    # Without the round trip the original is there: the copy's rows are duplicates.
    case = make_case(f"{layout} kept")
    send(client, case, "alone", [("a.csv", first)])
    again = send(client, case, "alone", [("b.csv", plain)])
    assert {(record["disposition"], record["reason_code"]) for record in again} == {("duplicate", "transaction_valid")}


def test_a_copy_held_before_its_balance_was_read_is_a_duplicate_after_the_upgrade(client, database, make_case, monkeypatch):
    """Held as number unknown under posting-identity-v10; read again it is one more print, and no money moves."""
    from app import case_packages
    from app.services import import_posting_overlap as overlap, import_reprints, upgrade_reread
    case = make_case("held before")
    send(client, case, "alone", [("a.csv", feedback_table(COLS31, True))])
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    with monkeypatch.context() as old:
        old.setattr(import_reprints, "registered", lambda *args: {})
        old.setattr(overlap, "POSTING_IDENTITY_VERSION", 10)
        old.setattr(overlap, "POSTING_IDENTITY_READING", f"posting-identity-v10+{overlap.SOURCE_REFERENCE_POLICY}")
        old.setattr(import_reprints, "across", lambda *args: ({}, {}))
        held = send(client, restored, "alone", [("b.csv", feedback_table(COLS31, False))])
    assert {(row["disposition"], row["reason_code"]) for row in held} == {("unresolved", "overlap_number_unknown")}
    database.x("update case_rereads set generation=27 where case_id=?", [restored])
    before = money(client, restored)

    def dispositions():
        return {row["disposition"] for row in database.q_raw("""select r.disposition from import_records r
            join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
            join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
            where r.case_id=? and s.filename='b.csv'""", [restored])}
    assert dispositions() == {"unresolved"}
    assert upgrade_reread.run_pending()["reread"] == 1
    assert dispositions() == {"duplicate"} and money(client, restored) == before == (2, [{"currency": "CNY", "amount": "120.00"}])
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


@pytest.mark.parametrize("change,twice,there,same", [
    ({"trade_no": ""}, False, {}, "balance"), ({"balance": "101.00"}, False, {}, None), ({"balance": None}, False, {}, "number"),
    ({"trade_no": "", "seconds": False}, False, {}, None), ({"trade_no": "SYN-2"}, False, {}, None),
    ({"self_account": ""}, False, {}, None), ({"trade_no": ""}, True, {}, None), ({"trade_no": ""}, False, {8: {}}, None),
    ({"trade_no": ""}, False, {8: {"balance": "57.00"}}, "balance"),
    # One number and one balance are one posting, however often it is printed and whatever clock it is written with
    # (ruling of 2026-12-24, 07:50; before, two rows or no second left the pair held).
    ({}, False, {}, "posting"), ({}, True, {}, "posting"), ({"seconds": False}, False, {}, "posting"),
    ({}, False, {8: {}}, "posting"), ({}, False, {8: {"balance": "57.00"}}, "posting"),
])
def test_a_registered_flow_is_told_by_its_number_or_its_balance(change, twice, there, same):
    """By the balance alone neither two rows of one second, amount, direction and balance nor a minute tell."""
    from app.services import import_reprints
    stored = {"self_account": "SYN-A", "payer_account": "SYN-A", "payee_account": "SYN-B", "balance": "100.00",
              "amount": "5.00", "trade_no": "SYN-1"}
    item = {**stored, **change}
    flows = {7: stored, **{flow: {**stored, **other} for flow, other in there.items()}}
    assert import_reprints.printed_again(item, flows, [item] * twice, sorted, seconds=flows if change.get("seconds", True) else ()) == (
        (7, same) if same else None)


@pytest.mark.parametrize("recorded", ["session", "structure", "decoding"])
def test_the_posting_review_decodes_a_misaligned_original_as_its_import_did(monkeypatch, recorded):
    # 低2: both decode sites of the ordinary posting review go through _session_sheet; a session whose
    # original has a misaligned middle line decodes (6 rows) under its preview's session reading, the
    # structure reading its source recorded, or only the decoding it recorded (table_decoding).
    from app import table_structure_reading
    from app.services import import_posting_overlap, ordinary_posting_review
    rows = ledger_rows()
    rows[2] = ",".join(rows[2][:7]) + ",货款,首付"
    raw = raw_lines(LEDGER, *rows)
    readings = {"session": None,
                "structure": {table_structure_reading.RECEIPT_KEY: table_structure_reading.POLICY},
                "decoding": {table_structure_reading.DECODING_KEY: "funds-trace-table-v69"}}[recorded]
    session = {"import_id": None, "request_json": json.dumps({table_structure_reading.SESSION_KEY: table_structure_reading.VERSION}),
               "mode": "auto", "mapping_json": "{}", "suffix": ".csv", "filename": "l.csv"}
    if readings is not None:
        monkeypatch.setattr(import_posting_overlap, "_registered_readings", lambda _session: readings)
    monkeypatch.setattr(ordinary_posting_review.imports, "_table_profile", lambda _session: "funds-trace-table-v69")
    sheet = ordinary_posting_review._session_sheet(session, raw)
    assert len(sheet["rows"]) == 7 and sheet["misaligned_rows"]
    source = open(ordinary_posting_review.__file__, encoding="utf-8").read()
    assert source.count("_session_sheet(") == 3 and "table._csv(" not in source


def test_a_program_not_knowing_table_decoding_refuses_its_package_plainly(client, database, make_case, monkeypatch):
    # 中1: like xlsx_long_numbers and structure reading v2, a new reading key keeps the package format;
    # a program without it refuses the package with 来源读法版本无效, never reading it some other way.
    from app import case_packages, importer
    case = make_case()
    send(client, case, "alone", [("a.csv", feedback_table(COLS31, True))])
    package = case_packages.export_package(case)[0]
    older = {name: versions for name, versions in importer.SOURCE_READINGS.items() if name != "table_decoding"}
    monkeypatch.setattr(importer, "SOURCE_READINGS", older)
    with pytest.raises(Exception) as refused:
        case_packages.import_package(package)
    assert "来源读法版本无效" in str(refused.value)


# Second review of 73706e2 ---------------------------------------------------

def four_row_versions(two_texts=False):
    """(B, DIFF, SAME): four ledger rows (100.00) whose R3 summary is split by a bare comma, written 货款，首付,
    or quoted alike; with two_texts a 交易渠道 column precedes the rest."""
    rows = ledger_rows(4)
    if two_texts:
        rows = [[row[0], "网银", *row[1:]] for row in rows]
    head = CHANNEL_LEDGER if two_texts else LEDGER
    width = len(head) - 1

    def written(summary):
        out = list(rows)
        out[1] = ",".join(rows[1][:width]) + "," + summary
        return raw_lines(head, *out)
    return written("货款,首付"), written("货款，首付"), written('"货款,首付"')


def unresolved(client, case):
    return client.get(f"/api/v1/cases/{case}/stats").json()["import_coverage"]["unresolved_records"]


@pytest.mark.parametrize("two_texts", [False, True], ids=["one-text", "two-texts"])
@pytest.mark.parametrize("first_name", ["DIFF", "B"])
@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
def test_a_joined_back_row_and_another_spelling_meet_in_either_order(client, make_case, carrier, first_name, two_texts):
    # 高: whichever side was joined back, B (货款,首付 split) and DIFF (货款，首付) meet as 4 flows, 100.00.
    # A text tells no payments apart: the row is a repeat, nothing held (posting-identity-v14).
    b, diff, _same = four_row_versions(two_texts)
    first, second = (diff, b) if first_name == "DIFF" else (b, diff)
    case = make_case(f"{carrier} {first_name} {two_texts}")
    send(client, case, carrier, [("first.csv", first)])
    send(client, case, carrier, [("second.csv", second)])
    assert (money(client, case), unresolved(client, case)) == ((4, [{"currency": "CNY", "amount": "100.00"}]), 0)


@pytest.mark.parametrize("two_texts", [False, True], ids=["one-text", "two-texts"])
@pytest.mark.parametrize("order", ["B first", "DIFF first"])
@pytest.mark.parametrize("carrier", ["zip", "directory"])
def test_a_joined_back_row_and_another_spelling_in_one_upload(client, make_case, carrier, order, two_texts):
    # 高: B and DIFF in one upload, in either order: 4 flows, 100.00, nothing held (posting-identity-v14).
    b, diff, _same = four_row_versions(two_texts)
    files = [("b.csv", b), ("d.csv", diff)]
    if order == "DIFF first":
        files.reverse()
    case = make_case(f"{carrier} {order} {two_texts}")
    send(client, case, carrier, files)
    assert (money(client, case), unresolved(client, case)) == ((4, [{"currency": "CNY", "amount": "100.00"}]), 0)


@pytest.mark.parametrize("order", ["B first", "SAME first"])
@pytest.mark.parametrize("carrier", ["alone", "zip", "directory", "together-zip", "together-directory"])
def test_a_joined_back_row_and_the_same_text_are_duplicates(client, make_case, carrier, order):
    # 高 (control): B and SAME (the summary quoted alike) are the same rows: 4 flows, 100.00, nothing pending.
    b, _diff, same = four_row_versions()
    files = [("b.csv", b), ("s.csv", same)]
    if order == "SAME first":
        files.reverse()
    case = make_case(f"{carrier} {order}")
    if carrier.startswith("together-"):
        send(client, case, carrier.split("-")[1], files)
    else:
        send(client, case, carrier, files[:1])
        again = send(client, case, carrier, files[1:])
        assert {record["disposition"] for record in again} == {"duplicate"}, [r["reason_code"] for r in again]
    assert (money(client, case), unresolved(client, case)) == ((4, [{"currency": "CNY", "amount": "100.00"}]), 0)
