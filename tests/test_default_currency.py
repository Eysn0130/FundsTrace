"""A table without any currency column keeps the released CNY default.

Only the absence of a currency column nominates CNY, and the record says so.
A currency column that is blank or carries an unknown value never does: a
blank cell may belong to a foreign-currency account, so the movement stays
pending rather than being written as CNY. The same holds for a column that
reads as a currency column but is not bound by this reader (货币名称 USD would
otherwise be entered as 12.34 CNY), and for a preamble that names any
foreign currency or whose currency label cannot be read as CNY.
"""
import time

import pytest

from test_cross_source_support import funds, register

HEAD = "交易时间,付款账号,收款账号,交易金额"
ROW = "2026-01-02 10:00:00,SYN-PAYER-0001,SYN-PAYEE-0002,12.34"


def test_table_without_currency_column_imports_as_cny_with_its_basis(client, make_case):
    cid = make_case("Synthetic no currency column")
    source = register(client, cid, ("plain.csv", f"{HEAD}\n{ROW}\n".encode()))
    [row] = source["rows"].values()
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    assert row["details"]["currency_basis"] == "沿用普通表格历史默认币种CNY；来源未提供币种"
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("value", ["", "XYZ"])
def test_a_currency_column_never_defaults_to_cny(client, make_case, value):
    cid = make_case(f"Synthetic currency column {value or 'blank'}")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("heading,value", [("货币名称", "USD"), ("账户币种", "美元"), ("记账币种", "USD"),
                                           ("币种(CCY)", "USD"), ("结算币种", ""), ("交易金额币种", "USD"),
                                           ("余额币种", "美元"), ("金额币别", "USD"), ("amount currency", "USD"),
                                           ("货币单位", "美元"), ("原币", "USD"), ("外币", "Y"), ("Curr", "USD")])
def test_an_unbound_currency_like_column_never_defaults_to_cny(client, make_case, heading, value):
    cid = make_case(f"Synthetic unbound currency {heading}")
    source = register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"
    assert row["details"]["currency_basis"] != "沿用普通表格历史默认币种CNY；来源未提供币种"
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("cover", ["币种:美元", "账户币种,美元", "币种：USD", "币种:韩元", "币种:外币",
                                   "币种:USDT", "币种:14", "账号,币种\nSYN-A,美元", "本表金额为美元",
                                   "Currency: GBP"])
def test_a_preamble_naming_a_foreign_currency_never_defaults_to_cny(client, make_case, cover):
    cid = make_case("Synthetic foreign preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    # 本表金额为美元 is also a measure statement, so the unit reader holds it first.
    expected = "unknown_unit" if cover.startswith("本表") else "invalid_currency"
    assert [row["reason_code"] for row in source["rows"].values() if row["disposition"] != "auxiliary"] == [expected]
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("cover", ["币种,韩元,开户行,SYN 支行", "币种,840,开户行,SYN 支行", "币种,14,开户行,SYN 支行",
                                   "户名,账号,币种\nSYN 户,SYN-A,韩元", "户名,账号,币种\nSYN 户,SYN-A,泰铢",
                                   "币种：人民币/美元", "币种：人民币 美元", "美元账户交易明细", "交易明细（美元）",
                                   "本账户为美元账户", "本表以美元计", "本表按港币列示", "以美元结算",
                                   "注：本账户不办理美元业务", "币种", "Account in HKD"])
def test_without_a_currency_column_any_foreign_or_unreadable_preamble_withholds_cny(client, make_case, cover):
    # Nothing else in such a table states its currency, so the preamble is
    # read strictly; the unit or measure readers may hold a statement first.
    cid = make_case("Synthetic strict preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [row["disposition"] for row in rows] == ["unresolved"]
    assert rows[0]["reason_code"] in {"invalid_currency", "unknown_unit", "conflicting_field"}
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("cover", ["币种:人民币", "交易明细（币种：人民币）", "账户币种,CNY", "币种：人民币（CNY）",
                                   "户名,账号,币种\nSYN 户,SYN-A,人民币", "币种：人民币；钞汇：现钞"])
def test_a_preamble_naming_cny_keeps_the_default(client, make_case, cover):
    cid = make_case("Synthetic CNY preamble")
    register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("heading", ["转入货币金额", "余额"])
def test_an_amount_heading_with_a_currency_word_is_not_a_currency_column(client, make_case, heading):
    cid = make_case(f"Synthetic amount heading {heading}")
    register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},1.00\n".encode()))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


def test_a_preamble_naming_one_foreign_currency_contradicts_a_cny_column(client, make_case):
    cid = make_case("Synthetic preamble against column")
    source = register(client, cid, ("plain.csv", f"币种:美元\n{HEAD},币种\n{ROW},CNY\n".encode()))
    assert [row["reason_code"] for row in source["rows"].values() if row["disposition"] != "auxiliary"] == ["invalid_currency"]
    assert funds(client, cid)[0] == 0


def test_repreview_without_currency_never_books_a_reported_currency_as_cny(client, make_case):
    """A repreview map that leaves out a single currency column keeps rows pending."""
    from app import table_import
    blob = f"{HEAD},交易币种\n{ROW},USD\n".encode()
    plan = table_import.parse(blob, suffix=".csv", mode="A",
                              mapping={"trade_time": "交易时间", "payer_account": "付款账号",
                                       "payee_account": "收款账号", "amount": "交易金额"})
    assert not plan["rows"]
    [record] = [item for item in plan["records"] if item["disposition"] != "auxiliary"]
    assert record["reason_code"] == "invalid_currency"


def test_two_currency_columns_keep_their_reading_on_repreview(client, make_case):
    """Two currency columns never enter an automatic map; a map without currency keeps reading them."""
    from app import table_import
    blob = f"{HEAD},交易币种,币种\n{ROW},USD,USD\n".encode()
    automatic = table_import.parse(blob, suffix=".csv")
    assert [(row["amount"], row["currency"]) for row in automatic["rows"]] == [(automatic["rows"][0]["amount"], "USD")]
    plan = table_import.parse(blob, suffix=".csv", mode="A",
                              mapping={"trade_time": "交易时间", "payer_account": "付款账号",
                                       "payee_account": "收款账号", "amount": "交易金额"})
    assert [row["currency"] for row in plan["rows"]] == ["USD"]


@pytest.mark.parametrize("heading", ["币种类别", "币种标识", "货币类别", "币种标志", "币种1"])
def test_currency_columns_named_beyond_the_known_tails_never_default(client, make_case, heading):
    cid = make_case(f"Synthetic currency heading {heading}")
    source = register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},USD\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"


@pytest.mark.parametrize("cover", ["账号,SYN-A,币种,人民币,开户行,SYN 支行\n起止日期,2026-01-01,至,2026-12-31",
                                   "查询期间2026年1月1日元旦前后", "单位：元"])
def test_preamble_text_that_is_not_a_currency_statement_keeps_the_default(client, make_case, cover):
    cid = make_case("Synthetic neutral preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("imported", "transaction_valid")]


@pytest.mark.parametrize("cover", ["查询期间2026年1月1日元旦前后", "注：本账户不办理美元业务"])
def test_preamble_mentions_do_not_withhold_a_cny_currency_column(client, make_case, cover):
    cid = make_case("Synthetic mention over CNY column")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD},币种\n{ROW},人民币\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("imported", "transaction_valid")]


def test_frozen_v17_keeps_a_blank_currency_cell_pending():
    """Ruling carried into frozen v17: a blank cell in a currency column is not CNY."""
    from app import table_import
    blob = f"{HEAD},币种\n{ROW},\n".encode()
    plan = table_import.parse(blob, suffix=".csv", profile="funds-trace-table-v17")
    assert not plan["rows"]
    assert [item["reason_code"] for item in plan["records"]] == ["invalid_currency"]


def _upload(client, cid, blob):
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("plain.csv", blob)})
    assert view.status_code == 200, view.text
    return view.json()


def _repreview_and_commit(client, cid, view, mapping):
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    repreview = client.post(f"{base}/preview", json={"mode": "A", "mapping": mapping})
    assert repreview.status_code == 200, repreview.text
    body = {"mode": "A", "mapping": mapping, "mark_accounts": []}
    if ready := repreview.json().get("ready_evidence") or repreview.json().get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(f"{base}/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    return job["result"]


def test_v1_repreview_of_two_currency_columns_keeps_reading_them(client, make_case):
    """Through the public import API: editing another field keeps both currency columns read."""
    cid = make_case("Synthetic v1 two currency columns")
    view = _upload(client, cid, f"{HEAD},摘要,交易币种,币种\n{ROW},SYN 货款,USD,USD\n".encode())
    assert "currency" not in view["mapping"]
    result = _repreview_and_commit(client, cid, view, {**view["mapping"], "summary": "摘要"})
    assert result["ok"] == 1
    assert funds(client, cid) == (1, [{"currency": "USD", "amount": "12.34"}])


def test_v1_repreview_that_drops_the_only_currency_column_keeps_rows_pending(client, make_case):
    """Through the public import API: a map without the single currency column books nothing as CNY."""
    cid = make_case("Synthetic v1 dropped currency column")
    view = _upload(client, cid, f"{HEAD},交易币种\n{ROW},USD\n".encode())
    assert view["mapping"].get("currency") == "交易币种"
    mapping = {key: value for key, value in view["mapping"].items() if key != "currency"}
    result = _repreview_and_commit(client, cid, view, mapping)
    assert result["ok"] == 0
    assert funds(client, cid)[0] == 0


LEDGER_HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额"


def _ledger_row(stamp, amount, balance):
    return f"{stamp},SYN-OWN-0001,SYN-OTHER-0002,借,{amount},{balance}"


@pytest.mark.parametrize("cover,reason", [("本表以美元计", "invalid_currency"), ("本表按港币列示", "invalid_currency"),
                                          ("美元账户交易明细", "invalid_currency"), ("币种,韩元,开户行,SYN 支行", "invalid_currency")])
def test_own_ledger_tables_read_the_preamble_strictly_too(client, make_case, cover, reason):
    cid = make_case("Synthetic own-ledger strict preamble")
    blob = f"{cover}\n{LEDGER_HEAD}\n{_ledger_row('2026-01-02 10:00:00', '1.03', '98.97')}\n".encode()
    source = register(client, cid, ("ledger.csv", blob))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("unresolved", reason)]
    assert funds(client, cid)[0] == 0


def _blocks(layout):
    """Synthetic sheets whose foreign-currency note sits after the first table header."""
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92")
    if layout == "account blocks":
        return [["账号：SYN-BOOK-1 币种：人民币"], LEDGER_HEAD.split(","), first.split(","), [],
                ["账号：SYN-BOOK-2 币种：美元"], LEDGER_HEAD.split(","), second.split(",")]
    if layout == "between blocks":
        return [LEDGER_HEAD.split(","), first.split(","), [], ["美元账户交易明细"],
                LEDGER_HEAD.split(","), second.split(",")]
    return [LEDGER_HEAD.split(","), first.split(","), second.split(","), ["注：以上金额为美元"]]


def _encode(rows, suffix):
    if suffix == ".csv":
        # Pad every line to one width: a ragged CSV is refused before any reading.
        width = max(len(row) for row in rows)
        return "\n".join(",".join([*row, *[""] * (width - len(row))]) for row in rows).encode() + b"\n"
    import io
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("layout", ["account blocks", "between blocks", "closing note"])
def test_a_foreign_currency_note_anywhere_in_the_sheet_withholds_cny(client, make_case, suffix, layout):
    # A note after the first header (a later account block, a line between
    # blocks, a closing note) states the currency as much as a preamble does.
    cid = make_case(f"Synthetic sheet note {layout}")
    source = register(client, cid, ("sheet" + suffix, _encode(_blocks(layout), suffix)))
    booked = [row for row in source["rows"].values() if row["disposition"] == "imported"]
    assert booked == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_summary_naming_a_foreign_currency_does_not_withhold_cny(client, make_case, suffix):
    # Cells of transaction rows are not notes: 购汇美元 is what the CNY movement paid for.
    cid = make_case("Synthetic summary mention")
    head = LEDGER_HEAD + ",摘要"
    rows = [head.split(","), (_ledger_row("2026-01-02 10:00:00", "1.03", "98.97") + ",购汇美元").split(",")]
    register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.03"}])


def _workbook(sheets):
    import io
    from openpyxl import Workbook
    book = Workbook()
    for number, (title, rows) in enumerate(sheets):
        sheet = book.active if number == 0 else book.create_sheet()
        sheet.title = title
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _zip(members):
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in members:
            archive.writestr(name, text.encode())
    return out.getvalue()


def _import_all(client, cid, name, blob):
    """Upload, commit the automatic reading and wait (any number of documents)."""
    view = _upload_named(client, cid, name, blob)
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(f"{base}/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    return job["result"]


def _upload_named(client, cid, name, blob):
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, blob)})
    assert view.status_code == 200, view.text
    return view.json()


ACCOUNT_SHEET = lambda currency: [["账号", "SYN-BOOK-1"], ["币种", currency]]
LEDGER_SHEET = [LEDGER_HEAD.split(","), _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")]
LEDGER_TEXT = f"{LEDGER_HEAD}\n{_ledger_row('2026-01-02 10:00:00', '1.03', '98.97')}\n"


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_sheet_of_the_same_workbook_decides_the_default(client, make_case, currency, booked):
    # Bank packages often state the currency on an account sheet beside the
    # transaction sheet; a foreign one there keeps the sheet from CNY.
    cid = make_case(f"Synthetic account sheet {currency}")
    _import_all(client, cid, "book.xlsx", _workbook([("账户信息", ACCOUNT_SHEET(currency)), ("交易明细", LEDGER_SHEET)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_file_of_the_same_package_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account file {currency}")
    blob = _zip([("账户信息.csv", f"账号,SYN-BOOK-1\n币种,{currency}\n"), ("交易明细.csv", LEDGER_TEXT)])
    _import_all(client, cid, "bundle.zip", blob)
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


def test_a_sibling_transaction_summary_is_not_a_currency_note(client, make_case):
    # Only notes and account sheets are read across sheets; a transaction row's
    # summary (购汇美元) on another sheet says nothing about this one.
    cid = make_case("Synthetic sibling summary")
    first = [[*LEDGER_HEAD.split(","), "摘要"], [*_ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","), "购汇美元"]]
    second = [LEDGER_HEAD.split(","), _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")]
    _import_all(client, cid, "book.xlsx", _workbook([("A", first), ("B", second)]))
    assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "3.08"}])


ACCOUNT_LIST_HEAD = ["户名", "账号", "币种", "开户日期", "余额"]
ACCOUNT_LIST_ROW = lambda currency: ["SYN 户", "SYN-BOOK-2", currency, "2020-01-01", "1000.00"]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_an_account_list_block_with_dates_and_balances_withholds_cny(client, make_case, suffix):
    # An account list row carries an opening date and a balance; it is still
    # not a transaction of the table, so its 美元 is read.
    cid = make_case("Synthetic account list block")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    rows = [LEDGER_HEAD.split(","), first, [], ACCOUNT_LIST_HEAD, ACCOUNT_LIST_ROW("美元"),
            LEDGER_HEAD.split(","), second]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_total_row_naming_a_foreign_currency_withholds_cny(client, make_case, suffix):
    cid = make_case("Synthetic foreign total row")
    rows = [LEDGER_HEAD.split(","), _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","),
            ["合计（美元）", "", "", "", "1.03", ""]]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_list_sheet_with_dates_and_balances_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account list sheet {currency}")
    _import_all(client, cid, "book.xlsx", _workbook([("账户信息", [ACCOUNT_LIST_HEAD, ACCOUNT_LIST_ROW(currency)]),
                                                      ("交易明细", LEDGER_SHEET)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_list_file_with_dates_and_balances_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account list file {currency}")
    listing = ",".join(ACCOUNT_LIST_HEAD) + "\n" + ",".join(ACCOUNT_LIST_ROW(currency)) + "\n"
    _import_all(client, cid, "bundle.zip", _zip([("账户信息.csv", listing), ("交易明细.csv", LEDGER_TEXT)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("note,where", [("英镑账户交易明细", "between"), ("美金账户交易明细", "between"),
                                        ("泰铢账户交易明细", "between"), ("注：以上金额为英镑", "after")])
def test_any_foreign_name_in_a_later_note_withholds_cny(client, make_case, suffix, note, where):
    # The note rows read after the first header use the same foreign names as the preamble.
    cid = make_case(f"Synthetic later note {note}")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    rows = ([LEDGER_HEAD.split(","), first, [], [note], LEDGER_HEAD.split(","), second] if where == "between"
            else [LEDGER_HEAD.split(","), first, second, [note]])
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("note", ["本账户为英镑账户", "美金账户"])
def test_any_foreign_name_on_another_sheet_withholds_cny(client, make_case, note):
    cid = make_case(f"Synthetic sheet note {note}")
    _import_all(client, cid, "book.xlsx", _workbook([("说明", [[note]]), ("交易明细", LEDGER_SHEET)]))
    assert funds(client, cid) == (0, [])


def test_any_foreign_name_in_another_file_withholds_cny(client, make_case):
    cid = make_case("Synthetic file note")
    _import_all(client, cid, "bundle.zip", _zip([("说明.csv", "本账户为英镑账户\n"), ("交易明细.csv", LEDGER_TEXT)]))
    assert funds(client, cid) == (0, [])


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_an_account_block_opening_with_its_date_is_still_a_note(client, make_case, suffix):
    # 开户日期 in the first column reads as a time, but the row has no money
    # in the table's amount column: it is an account row, not a transaction.
    cid = make_case("Synthetic dated account block")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    rows = [LEDGER_HEAD.split(","), first, [], ["开户日期", "账号", "币种", "余额"],
            ["2020-01-01", "SYN-BOOK-2", "美元", "1000.00"], LEDGER_HEAD.split(","), second]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("block_head,block_row", [
    # 开户日期 falls in the table's time column and 余额 in its amount column.
    (["开户日期", "账号", "户名", "币种", "余额"], ["2020-01-01", "SYN-BOOK-2", "SYN 户", "美元", "1000.00"]),
    (["开户日期", "账号", "户名", "账户币种", "余额"], ["2020-01-01 09:00:00", "SYN-BOOK-2", "SYN 户", "USD", "1000.00"]),
])
def test_an_account_block_aligned_with_time_and_amount_columns_withholds_cny(client, make_case, suffix,
                                                                              block_head, block_row):
    # The block row reads a time and money in the ledger's columns, but the
    # parser does not accept it as a transaction: its currency still applies.
    cid = make_case("Synthetic aligned account block")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    rows = [LEDGER_HEAD.split(","), first, [], block_head, block_row, LEDGER_HEAD.split(","), second]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0
