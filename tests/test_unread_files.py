"""A file that was not read is a file, never one undecided row: in the case's figures, the batches and the list of imports."""
import io
import time
import zipfile

import openpyxl
import pytest

HEAD = "账号,交易时间,交易金额,借贷标志,对方账号\n"
OWN, OTHER = "6200990000000000001", "6000990000000000012"


def payments(count, first=1):
    return HEAD + "".join(f"{OWN},2024-03-{1 + n // 24:02d} {n % 24:02d}:10:05,{first + n}.25,借,{OTHER}\n" for n in range(count))


def zipped(**members):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, blob in members.items():
            archive.writestr(name, blob if isinstance(blob, bytes) else blob.encode("utf-8-sig"))
    return out.getvalue()


def bring_in(client, case, name, blob):
    view = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (name, blob)}, data={"mode": "B"})
    assert view.status_code == 200, view.text
    view = view.json()
    done = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json={
        "mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
        **({"ready_revision": view["ready_evidence"]["revision"]} if view.get("ready_evidence") else {})})
    assert done.status_code == 200, done.text
    limit = time.monotonic() + 60
    while (item := client.get(f"/api/v1/cases/{case}/imports").json()["items"][0])["stage"] not in ("done", "error") and time.monotonic() < limit:
        time.sleep(.05)
    assert item["stage"] == "done", item
    return item


def shown(client, case):
    """(payments, undecided rows without the files, files not read) of the case; (imported, skipped, files not read) of its batches."""
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    cover = stats["import_coverage"]
    batches = client.get("/api/batches", params={"case_id": case}).json()
    assert [bool(row["sheets_unread"]) for row in batches].count(True) == cover.get("unread_sheets", 0)
    return ((stats["flows"], cover["unresolved_records"] - cover.get("unread_file_records", 0), cover.get("unread_files", 0)),
            [(row["rows_imported"], row["rows_skipped"], row["files_unread"]) for row in batches], cover)


def test_a_broken_file_is_counted_as_a_file_until_its_import_is_withdrawn(client, make_case):
    case = make_case("SYN unread")
    broken = payments(500, 100).replace(f",{OTHER}\n", f',"{OTHER}\n', 1)  # one quotation mark that never closes
    item = bring_in(client, case, "a.zip", zipped(**{"好.csv": payments(8), "坏.csv": broken, "坏.xlsx": b"PK\3\4 no workbook",
                                                      "空.csv": b"", "登记表.csv": "甲,乙,丙\n合成一,1,2\n合成二,3,4\n"}))
    listed = {failure["member_path"]: failure.get("rows") for failure in item["result"]["table_summary"]["member_failures"]}
    assert listed == {"坏.csv": 1, "坏.xlsx": 1, "空.csv": 1, "登记表.csv": 3}
    case_figures, batches, cover = shown(client, case)
    assert case_figures == (8, 3, 4) and batches == [(8, 3, 4)]
    assert cover["unread_file_records"] == 3 and not cover["financial_interpretation_complete"]
    # The repaired file under its old name is another file; the first import still says what it left out.
    bring_in(client, case, "坏.csv", payments(500, 100).encode("utf-8-sig"))
    case_figures, batches, _cover = shown(client, case)
    assert case_figures == (508, 3, 4) and batches == [(500, 0, 0), (8, 3, 4)]
    first = client.get("/api/batches", params={"case_id": case}).json()[1]["id"]
    assert client.delete(f"/api/batches/{first}", params={"case_id": case}).status_code == 200
    case_figures, batches, cover = shown(client, case)
    # The records of a withdrawn import stay on record, as before.
    assert case_figures == (500, 3, 0) and batches == [(500, 0, 0)] and "unread_files" not in cover


def test_a_case_whose_files_were_all_read_says_nothing_of_files(client, make_case):
    case = make_case("SYN read")
    # What the system puts into a ZIP is neither an unread file nor a skipped row.
    bring_in(client, case, "a.zip", zipped(**{"一.csv": payments(8), "二.csv": payments(5, 100), "Thumbs.db": b"x", "__MACOSX/._一.csv": b"y"}))
    case_figures, batches, cover = shown(client, case)
    assert case_figures == (13, 0, 0) and batches == [(13, 0, 0)]
    assert not {"unread_files", "unread_file_records"} & set(cover)


def test_the_same_unread_file_in_two_imports_is_one_file_of_the_case(client, make_case):
    case = make_case("SYN twice")
    bad = b"PK\3\4 no workbook"
    bring_in(client, case, "a.zip", zipped(**{"一.csv": payments(8), "坏.xlsx": bad}))
    bring_in(client, case, "b.zip", zipped(**{"二.csv": payments(5, 100), "坏.xlsx": bad}))
    case_figures, batches, _cover = shown(client, case)
    assert case_figures == (13, 0, 1) and batches == [(5, 0, 1), (8, 0, 1)]


def test_a_sheet_that_was_not_read_is_called_a_sheet(client, make_case):
    case, book, out = make_case("SYN sheet"), openpyxl.Workbook(), io.BytesIO()
    for line in payments(8).splitlines():
        book.active.append(line.split(","))
    for row in ("甲乙丙", "丁戊己"):
        (book["附注"] if "附注" in book.sheetnames else book.create_sheet("附注")).append(list(row))
    book.save(out)
    bring_in(client, case, "网银.xlsx", out.getvalue())
    case_figures, batches, cover = shown(client, case)
    assert case_figures == (8, 2, 0) and batches == [(8, 2, 0)]
    assert cover["unread_sheets"] == 1 and not {"unread_files", "unread_file_records"} & set(cover)


def test_a_table_under_an_unclear_heading_below_a_good_one_is_named_with_its_place(client, make_case):
    two = "\n".join([
        "date,payer_account,payee_account,amount,extra1,extra2", f"2026-01-01,{OWN},{OTHER},1.23,,",
        # Headings and a payment's values in one row: which columns the rows below it have is not known.
        "2026-01-02,payee_account,payer_account,100,date,amount", f"2026-01-04,{OWN},{OTHER},99.00,2026-01-03,2.34"])
    case = make_case("SYN below")
    item = bring_in(client, case, "a.zip", zipped(**{"好.csv": payments(8), "两张.csv": two}))
    summary = item["result"]["table_summary"]
    assert summary["unread_regions"] == [{"member_path": "两张.csv", "source_row": 3, "rows": 2}] and "member_failures" not in summary
    # They are rows without a meaning, not a file, in every figure.
    case_figures, batches, cover = shown(client, case)
    assert case_figures == (9, 2, 0) and batches == [(9, 2, 0)] and not cover["financial_interpretation_complete"]
    case = make_case("SYN good")
    assert "unread_regions" not in bring_in(client, case, "b.csv", payments(8).encode())["result"]["table_summary"]


@pytest.mark.parametrize("carrier", ["zip", "xlsx"])
@pytest.mark.parametrize("gap", [0, 1])
def test_a_table_beside_a_good_one_is_named_with_its_place(client, make_case, carrier, gap):
    """The payments of the good table count; the import record names the columns beside them, and the case is not complete."""
    from test_second_table_under_an_unknown_heading import HEAD, LATER, OWN, ledger
    lines = [HEAD + [""] * gap + ["甲", "乙", "丙", "丁", "戊", "己", "庚"],
             *(left + [""] * gap + right for left, right in zip(ledger(OWN), ledger(LATER, year=2025, swap="money")))]
    if carrier == "zip":
        content, name = zipped(**{"好.csv": payments(8, 300), "并排.csv": "\n".join(map(",".join, lines)) + "\n"}), "a.zip"
    else:
        workbook = openpyxl.Workbook()
        for line in lines:
            workbook.active.append(line)
        good = workbook.create_sheet("好")
        for line in payments(8, 300).splitlines():
            good.append(line.split(","))
        out = io.BytesIO()
        workbook.save(out)
        content, name = out.getvalue(), "a.xlsx"
    case = make_case("SYN beside")
    item = bring_in(client, case, name, content)
    summary = item["result"]["table_summary"]
    [place] = summary["unread_regions"]
    assert (place["source_row"], place["rows"], place["columns"]) == (2, len(lines) - 1, [8 + gap, 14 + gap]) and "member_failures" not in summary
    case_figures, batches, cover = shown(client, case)
    assert case_figures == (8 + len(lines) - 1, 0, 0) and batches == [case_figures] and not cover["financial_interpretation_complete"]
    batch = client.get("/api/batches", params={"case_id": case}).json()[0]["id"]
    bring_in(client, case, "c.csv", payments(3, 600).encode())
    assert client.delete(f"/api/batches/{batch}", params={"case_id": case}).status_code == 200
    assert shown(client, case)[2]["financial_interpretation_complete"]


@pytest.mark.parametrize("cells, columns", [(["2025-03-04 10:00:00", "77.10", "合成乙"], [8, 10]), (["", "31", ""], None), (["", "收款500元", ""], [9, 9])])
def test_one_row_beside_a_table_is_named_and_a_column_of_figures_is_not(client, make_case, cells, columns):
    """The place follows the question of the row: one payment or one sum in words beside the table, not row numbers or codes."""
    from test_second_table_under_an_unknown_heading import HEAD, OWN, ledger
    figures = [["", str(30 + n), ""] for n in range(8)]
    beside = [cells if n == 3 else ["", "", ""] for n in range(8)] if columns else figures
    lines = [HEAD + ["", "", ""], *(left + right for left, right in zip(ledger(OWN), beside))]
    case = make_case("SYN one row")
    summary = bring_in(client, case, "a.csv", ("\n".join(map(",".join, lines)) + "\n").encode())["result"]["table_summary"]
    places = [(place["source_row"], place["rows"], place["columns"]) for place in summary.get("unread_regions", ())]
    assert places == ([(5, 1, columns)] if columns else []) and summary["accepted"] == 8
    assert shown(client, case)[2]["financial_interpretation_complete"] is not bool(columns)


@pytest.mark.parametrize("packed", [False, True])
def test_a_case_of_an_earlier_version_gets_the_new_reading_and_the_count_of_unread_files(client, database, make_case, monkeypatch, packed):
    """The reread brings the side that was passed over, and before, after and once taken back the files not read are files."""
    from app import table_structure_reading
    from app.services import imports, upgrade_reread
    from test_import_money_sides import MOVES, table
    from test_ordinary_role_headers import cold_reopen, status

    case, ledger = make_case("SYN earlier version"), table("存入金额", "转出金额", MOVES)
    unread = {"坏.xlsx": b"PK\3\4 no workbook", "登记表.csv": "甲,乙,丙\n合成一,1,2\n合成二,3,4\n"}
    with monkeypatch.context() as old:
        # V25 can also recognize both sides through the unseen-heading
        # vocabulary. Select v23 for both a direct file and an archive member.
        reading = table_structure_reading.reading

        def former(enabled, source_name="", fixed=None, days=False, *, reversal_spelling=None):
            return reading(23 if enabled is True else enabled, source_name, 23 if fixed is True else fixed,
                           days, reversal_spelling=False)

        old.setattr(table_structure_reading, "reading", former)
        old.setattr(table_structure_reading, "POLICY", "table-structure-reading-v23")
        old.setattr(upgrade_reread, "REREAD_GENERATION", 81)
        old.setattr(imports, "_READING_GATES", {**imports._READING_GATES, "table_structure": (23, table_structure_reading.REPREVIEW)})
        if packed:
            bring_in(client, case, "a.zip", zipped(**{"流水.csv": ledger}, **unread))
        else:
            bring_in(client, case, "流水.csv", ledger)
            bring_in(client, case, "a.zip", zipped(**{"好.csv": payments(8)}, **unread))
    others = 0 if packed else 8
    figures = shown(client, case)[0]
    assert (figures[0], figures[2]) == (others + 2, 2)
    cold_reopen(database)
    upgrade_reread.run_pending()
    now = status(client, case)
    assert (now["state"], now["needs_review"], now["generation"]) == ("current", [], upgrade_reread.REREAD_GENERATION)
    figures, batches, _cover = shown(client, case)
    assert (figures[0], figures[2]) == (others + 4, 2) and sum(row[2] for row in batches) == 2
    reverted = client.post(f"/api/v1/cases/{case}/reread/revert", json={"expected_revision": now["revert_revision"]})
    assert reverted.status_code == 200, reverted.text
    figures = shown(client, case)[0]
    assert (figures[0], figures[2]) == (others + 2, 2)
