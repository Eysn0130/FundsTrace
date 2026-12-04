"""F56/F57: electronic statements and UnionPay merchant files are read by their layout.

All statements are synthetic; the expected amounts are the literal values
written here.
"""
import io
import json
import zipfile
from decimal import Decimal

import pytest

from app import table_statements
from test_folder_evidence import complete
from test_intake_resilience import committed_total, csv_bytes, directory, failures, upload, zipped

MT940 = (":20:SYNMT940\r\n:25:SYN-BOOK\r\n:28C:1/1\r\n:60F:C260104CNY100,00\r\n"
         ":61:2601050105C20,25NTRFSYNCREDIT//SYNREF01\r\n:86:SYNTHETIC CREDIT\r\n"
         ":61:2601050105D5,10NTRFSYNDEBIT//SYNREF02\r\n:86:SYNTHETIC DEBIT\r\n"
         ":61:2601050105RC20,25NTRFSYNCREDIT//SYNREF03\r\n:86:SYNTHETIC CREDIT REVERSAL\r\n"
         ":61:2601050105RD5,10NTRFSYNDEBIT//SYNREF04\r\n:86:SYNTHETIC DEBIT REVERSAL\r\n"
         ":61:2601050105C12,34NTRFSYNKEPT//SYNREF05\r\n:86:SYNTHETIC CREDIT\r\n"
         ":62F:C260105CNY112,34\r\n").encode()

XBRL = ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" '
        'xmlns:bkrs="http://xbrl.mof.gov.cn/taxonomy/2023-12-31/bkrs" xmlns:iso4217="http://www.xbrl.org/2003/iso4217">'
        '<xbrli:context id="d"><xbrli:entity><xbrli:identifier scheme="urn:synthetic">SYN-REPORTER</xbrli:identifier>'
        '</xbrli:entity><xbrli:period><xbrli:instant>2026-01-05</xbrli:instant></xbrli:period></xbrli:context>'
        '<xbrli:unit id="cny"><xbrli:measure>iso4217:CNY</xbrli:measure></xbrli:unit>'
        '<bkrs:Currency contextRef="d">人民币</bkrs:Currency>'
        '<bkrs:CustomerSettlementBankAccount contextRef="d">SYN-A</bkrs:CustomerSettlementBankAccount>'
        '<bkrs:InformationOfReconcileDetailsTuple><bkrs:DateOfBookkeeping contextRef="d">2026-01-05</bkrs:DateOfBookkeeping>'
        '<bkrs:IdentificationOfCreditOrDebit contextRef="d">借</bkrs:IdentificationOfCreditOrDebit>'
        '<bkrs:TransactionAmount contextRef="d" unitRef="cny" decimals="2">12.34</bkrs:TransactionAmount>'
        '<bkrs:AccountBalance contextRef="d" unitRef="cny" decimals="2">87.66</bkrs:AccountBalance>'
        '<bkrs:AccountOfCounterparty contextRef="d">SYN-B</bkrs:AccountOfCounterparty>'
        '</bkrs:InformationOfReconcileDetailsTuple>'
        '<bkrs:AccountBalanceAtTheEndOfReconciliationCycleAmount contextRef="d" unitRef="cny" decimals="2">87.66'
        '</bkrs:AccountBalanceAtTheEndOfReconciliationCycleAmount></xbrli:xbrl>').encode()


def ofd(attachment=XBRL):
    stream = io.BytesIO()
    ns = 'xmlns:ofd="http://www.ofdspec.org/2016"'
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_STORED) as package:
        package.writestr("OFD.xml", f'<ofd:OFD {ns} Version="1.0" DocType="OFD"><ofd:DocBody>'
                                    '<ofd:DocRoot>Doc_0/Document.xml</ofd:DocRoot></ofd:DocBody></ofd:OFD>')
        package.writestr("Doc_0/Document.xml", f'<ofd:Document {ns}><ofd:Attachments>Attachments.xml</ofd:Attachments></ofd:Document>')
        package.writestr("Doc_0/Attachments.xml", f'<ofd:Attachments {ns}><ofd:Attachment ID="3" Name="s.xml">'
                                                  '<ofd:FileLoc>Attachments/s.xml</ofd:FileLoc></ofd:Attachment></ofd:Attachments>')
        if attachment is not None:
            package.writestr("Doc_0/Attachments/s.xml", attachment)
    return stream.getvalue()


UP_OUT = (b"203201151001000099991,01,99999991,999999999999901,SYNUP0001,0115100100,20320115 10:01:00,+000000001234\r\n"
          b"203201151002000099992,04,99999991,999999999999901,SYNUP0002,0115100200,20320115 10:02:00,-000000000234\r\n")


def zm_line(record, trace, moment, amount, query, order, fee, settle, code, original_query="", original_order=""):
    """One fixed-width line in the layout of the review's V2.2 sample (606 characters)."""
    line = [" "] * 606

    def put(start, width, value):
        line[start:start + width] = list(value.ljust(width)[:width])
    put(0, 3, record); put(4, 11, "99999991"); put(16, 11, "99999992"); put(28, 6, trace); put(35, 10, moment)
    put(46, 19, "9999990000000000000"); put(66, 12, amount); put(79, 4, "5999"); put(84, 2, "08"); put(87, 21, query)
    put(112, 32, order); put(148, 6, "000000" if not original_query else "000001")
    put(155, 10, "0000000000" if not original_query else "0115100100"); put(166, 13, fee); put(180, 13, settle)
    put(215, 2, code); put(269, 21, original_query); put(291, 15, "999999999999901"); put(386, 8, "SYN09001")
    put(474, 32, original_order)
    return "".join(line)


UP_ZM = ("\r\n".join([
    zm_line("S22", "000001", "0115100100", "000000001234", "203201151001000099991", "SYNUP1", "D000000000007", "C000000001227", "01"),
    zm_line("S30", "000002", "0115100200", "000000000234", "203201151002000099992", "SYNUP2", "C000000000001", "D000000000233", "04",
            "203201151001000099991", "SYNUP1"),
]) + "\r\n").encode("ascii")


def flows(client, cid):
    body = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "page_size": 200}).json()
    return sorted((item["payer_account"] or "", item["payee_account"] or "", item["amount"]) for item in body["items"])


def round_trip(client, cid, expected):
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text[:300]
    restored = client.post("/api/cases/import", files={"file": ("statements.fundcase", package.content)})
    assert restored.status_code == 200, restored.text[:300]
    assert committed_total(client, restored.json()["case_id"]) == expected


def reading_of(database, view):
    request = json.loads(database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
    return request.get("_reading"), request.get("_member_readings")


@pytest.mark.parametrize("name", ["statement.txt", "statement.sta", "statement.940"])
def test_mt940_is_read_by_tags_and_reversals_keep_their_own_direction(client, database, make_case, name):
    cid = make_case("SYN mt940")
    response = upload(client, cid, name, MT940)
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    assert view["table_summary"]["accepted"] == 5 and reading_of(database, view)[0] == "mt940-v1"
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 5 and job["result"]["reading"] == "mt940-v1", job
    # C and RD are money in, D and RC money out; nothing is folded by guess.
    assert flows(client, cid) == [("", "SYN-BOOK", "12.34"), ("", "SYN-BOOK", "20.25"), ("", "SYN-BOOK", "5.10"),
                                  ("SYN-BOOK", "", "20.25"), ("SYN-BOOK", "", "5.10")]
    inflow = Decimal("20.25") + Decimal("5.10") + Decimal("12.34")
    assert inflow - Decimal("5.10") - Decimal("20.25") == Decimal("112.34") - Decimal("100.00")
    round_trip(client, cid, (5, Decimal("63.04")))


@pytest.mark.parametrize("name, raw, reading", [("statement.xml", XBRL, "xbrl-v1"), ("statement.ofd", ofd(), "ofd-v1")])
def test_bank_xbrl_and_ofd_statements_read_their_detail_rows(client, database, make_case, name, raw, reading):
    cid = make_case("SYN xbrl")
    response = upload(client, cid, name, raw)
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    assert view["table_summary"]["accepted"] == 1 and reading_of(database, view)[0] == reading
    assert view["preview"][0]["balance"] == "87.66"
    complete(client, cid, view)
    # 借 is money out of the statement's own account; the period-end balance is no row.
    assert flows(client, cid) == [("SYN-A", "SYN-B", "12.34")]
    round_trip(client, cid, (1, Decimal("12.34")))


def test_an_ofd_without_a_statement_attachment_is_refused(client, make_case):
    response = upload(client, make_case("SYN bare ofd"), "picture.ofd", ofd(attachment=None))
    assert response.status_code == 400, response.text[:300]
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"


CARD = "9999990000000000000"


@pytest.mark.parametrize("name, raw, reading, columns, card", [
    ("99999991_999999999999901_out", UP_OUT, "unionpay-out-v1", {"原始金额字段"}, ""),
    ("INN32011588ZM_999999999999901", UP_ZM, "unionpay-zm-v2.2", {"手续费字段", "清算金额字段", "原查询流水号"}, CARD),
])
def test_unionpay_files_are_read_by_template_in_whole_cents(client, database, make_case, monkeypatch, name, raw, reading, columns, card):
    # The templates are off by default (review H1); this checks them as they would be once enabled.
    monkeypatch.setattr(table_statements, "UNIONPAY_TEMPLATES_ENABLED", True)
    cid = make_case("SYN unionpay")
    response = upload(client, cid, name, raw)
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    summary = view["table_summary"]
    assert summary["accepted"] == 2 and summary["record_total"] == 2 and reading_of(database, view)[0] == reading
    # One record per line; fee and settlement stay visible as source columns.
    assert columns <= set(summary["documents"][0]["columns"])
    complete(client, cid, view)
    # The merchant receives 12.34 for the sale and pays 2.34 back for the return (the card, when listed, is the other side).
    assert flows(client, cid) == sorted([(card, "999999999999901", "12.34"), ("999999999999901", card, "2.34")])
    round_trip(client, cid, (2, Decimal("14.68")))


@pytest.mark.parametrize("route", ["zip", "directory"])
def test_statements_inside_a_folder_or_zip_are_read_by_their_bytes(client, database, make_case, monkeypatch, route):
    monkeypatch.setattr(table_statements, "UNIONPAY_TEMPLATES_ENABLED", True)
    members = [("bank/mt940.txt", MT940), ("bank/statement.xml", XBRL), ("pay/99999991_999999999999901_out", UP_OUT),
               ("pay/INN32011588ZM_999999999999901", UP_ZM)]
    cid = make_case("SYN statements bundle")
    response = upload(client, cid, "bundle.zip", zipped(members)) if route == "zip" else directory(client, cid, members)
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    assert failures(view) == {} and view["table_summary"]["accepted"] == 10
    # Each statement's balance check names its member, once.
    assert sorted((check["member_path"].rsplit("/", 1)[-1], check["status"]) for check in view["table_summary"]["statement_balances"]) == [
        ("mt940.txt", "closed"), ("statement.xml", "unchecked")]
    readings = {path.rsplit("/", 1)[-1]: reading for path, reading in reading_of(database, view)[1].items()}
    assert readings["mt940.txt"] == "mt940-v1" and readings["statement.xml"] == "xbrl-v1"
    assert readings["99999991_999999999999901_out"] == "unionpay-out-v1"
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 10, job
    assert {path.rsplit("/", 1)[-1]: reading for path, reading in job["result"]["member_readings"].items()}[
        "INN32011588ZM_999999999999901"] == "unionpay-zm-v2.2"
    # 63.04 (MT940) + 12.34 (XBRL) + 14.68 (_out) + 14.68 (ZM).
    round_trip(client, cid, (10, Decimal("104.74")))


@pytest.mark.parametrize("raw", [
    UP_OUT.replace(b",+000000001234", b",+000000001234,extra"),
    b"203201151001000099991,01,99999991,999999999999901,SYNUP0001,0115100100,20320115 10:01:00,1234\r\n",
], ids=["nine-fields", "unsigned-amount"])
def test_a_file_outside_the_registered_template_is_not_read_in_cents(client, make_case, monkeypatch, raw):
    monkeypatch.setattr(table_statements, "UNIONPAY_TEMPLATES_ENABLED", True)
    # The unit is never guessed from the size of a number.
    view = upload(client, make_case("SYN not unionpay"), "lookalike.csv", raw).json()
    assert view["table_summary"]["accepted"] == 0


XBRL_OPENING = ('<bkrs:AccountBalanceAtTheBeginningOfReconciliationCycleAmount contextRef="d" unitRef="cny" decimals="2">'
                '100.00</bkrs:AccountBalanceAtTheBeginningOfReconciliationCycleAmount>').encode()


@pytest.mark.parametrize("name, raw, status, note", [
    ("closed.sta", MT940, "closed", "余额闭合：期初 100.00 + 本期净额 12.34 = 期末 112.34"),
    ("open.sta", MT940.replace(b":62F:C260105CNY112,34", b":62F:C260105CNY110,00"), "open",
     "余额不闭合：期初 100.00 + 本期净额 12.34 ≠ 期末 110.00（差额 2.34）"),
    ("closed.xml", XBRL.replace(b"<bkrs:InformationOfReconcileDetailsTuple>", XBRL_OPENING + b"<bkrs:InformationOfReconcileDetailsTuple>"),
     "closed", "余额闭合：期初 100.00 + 本期净额 -12.34 = 期末 87.66"),
    ("open.xml", XBRL.replace(b"<bkrs:InformationOfReconcileDetailsTuple>", XBRL_OPENING + b"<bkrs:InformationOfReconcileDetailsTuple>")
     .replace(b">87.66</bkrs:AccountBalanceAtTheEndOfReconciliationCycleAmount>", b">80.00</bkrs:AccountBalanceAtTheEndOfReconciliationCycleAmount>"),
     "open", "余额不闭合：期初 100.00 + 本期净额 -12.34 ≠ 期末 80.00（差额 7.66）"),
    ("unchecked.xml", XBRL, "unchecked", "缺少期初或期末余额，未核余额闭合"),
], ids=["mt940-closed", "mt940-open", "xbrl-closed", "xbrl-open", "xbrl-no-opening"])
def test_statement_balances_are_checked_and_shown_never_refused(client, make_case, name, raw, status, note):
    # Opening plus the period's net against closing, in exact decimals; rows count either way.
    cid = make_case("SYN statement balance")
    response = upload(client, cid, name, raw)
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    [check] = view["table_summary"]["statement_balances"]
    assert (check["status"], check["note"]) == (status, note)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == view["table_summary"]["accepted"] > 0, job
    assert job["result"]["table_summary"]["statement_balances"] == [check]
    metadata = client.get(f"/api/v1/cases/{cid}/sources/{job['result']['source_id']}/metadata").json()
    assert metadata["statement_balances"] == [check]



@pytest.mark.parametrize("name, raw", [("99999991_999999999999901_out", UP_OUT), ("INN32011588ZM_999999999999901", UP_ZM)])
def test_unionpay_templates_are_off_and_their_files_read_alike_alone_or_in_a_container(client, make_case, name, raw):
    # Review H1: until checked against the specifications, no amount is read from
    # these files. Review L-b: a member is read as the same file alone (a name
    # without a suffix as CSV), not set aside as an attachment.
    single = upload(client, make_case("SYN unionpay off"), name, raw)
    packed = upload(client, make_case("SYN unionpay off zip"), "pay.zip", zipped([(name, raw)]))
    if single.status_code != 200:
        assert single.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
        assert packed.status_code == 400 or name in failures(packed.json())
        return
    alone, member = single.json()["table_summary"], packed.json()["table_summary"]
    assert alone["accepted"] == member["accepted"] == 0 and alone["currency_totals"] == member["currency_totals"] == {}
    assert member["unresolved"] == alone["unresolved"]
    assert "格式尚未适配" not in str(member.get("member_failures", []))


def zm_records(count):
    return [zm_line("S22", f"{n:06d}", "0115100100", "000000000100", f"2032011510{n:011d}", f"SYNUP{n}", "D000000000001",
                    "C000000000099", "01") for n in range(count)]


@pytest.mark.parametrize("count", [2, 30], ids=["summary-in-head", "summary-past-head"])
def test_a_unionpay_summary_line_is_set_aside_whatever_the_file_size(client, make_case, monkeypatch, count):
    monkeypatch.setattr(table_statements, "UNIONPAY_TEMPLATES_ENABLED", True)
    lines = zm_records(count) + ["S99 合计 " + str(count).rjust(10)]
    raw = ("\r\n".join(lines) + "\r\n").encode()
    view = upload(client, make_case("SYN zm summary"), "INN32011588ZM_999999999999901", raw).json()
    assert view["table_summary"]["accepted"] == count and view["table_summary"]["record_total"] == count
    assert view["table_summary"]["currency_totals"] == {"CNY": f"{count}.00"}


def test_unionpay_zm_keeps_unregistered_record_types_pending_and_reads_trimmed_lines(client, make_case, monkeypatch):
    monkeypatch.setattr(table_statements, "UNIONPAY_TEMPLATES_ENABLED", True)
    lines = [line.rstrip() for line in zm_records(2)]
    lines.append(zm_line("S41", "000009", "0115100100", "000000000500", "203201151000000000009", "SYNUP9", "D000000000001",
                         "C000000000499", "01").rstrip())
    view = upload(client, make_case("SYN zm types"), "INN32011588ZM_999999999999901", ("\r\n".join(lines) + "\r\n").encode()).json()
    summary = view["table_summary"]
    assert (summary["accepted"], summary["unresolved"], summary["currency_totals"]) == (2, 1, {"CNY": "2.00"})
    assert "时间口径" in summary["documents"][0]["columns"]


def test_csv_members_are_screened_for_statements_by_their_head_only(monkeypatch):
    # Review M1: a large CSV member was decoded whole to decide whether it is a
    # statement. The screen sees the first 4 KiB, as for a single file.
    import tracemalloc
    from app import table_xls
    seen = []
    lines = table_statements._complete_lines

    def recorded(head, whole):
        seen.append(len(head))
        return lines(head, whole)

    monkeypatch.setattr(table_statements, "_complete_lines", recorded)
    member = ("交易时间,本方账号,交易对手账卡号,交易金额,收付标志,交易币种\n"
              + "2026-01-01 10:00:00,A,B,1.00,出,CNY\n" * 500_000).encode()
    tracemalloc.start()
    try:
        assert table_xls.detected_suffix(member, ".csv") == ".csv"
        assert table_xls.detected_suffix(member, "") == ""
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert seen and max(seen) <= 4096, max(seen)
    assert peak < 1024 * 1024, peak


@pytest.mark.parametrize("case", ["entries", "budget"])
def test_ofd_parts_are_read_within_one_budget(client, make_case, monkeypatch, case):
    # Review M2: every OFD part counted against one byte budget; entries are bounded.
    raw = ofd()
    if case == "entries":
        stream = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(stream, "w") as target:
            for info in source.infolist():
                data = source.read(info)
                if info.filename == "Doc_0/Attachments.xml":
                    data = data.replace(b"<ofd:FileLoc>Attachments/s.xml</ofd:FileLoc>",
                                        b"<ofd:FileLoc>Attachments/none.xml</ofd:FileLoc>" * 65)
                target.writestr(info, data)
        raw = stream.getvalue()
    else:
        # A small, compressed package whose parts expand past the budget.
        from app import table_markup
        stream = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as target:
            for info in source.infolist():
                data = source.read(info)
                if info.filename == "Doc_0/Attachments/s.xml":
                    data = data.replace(b"</xbrli:xbrl>", b" " * (256 * 1024) + b"</xbrli:xbrl>")
                target.writestr(info.filename, data)
        raw = stream.getvalue()
        monkeypatch.setattr(table_markup, "MAX_MARKUP_BYTES", 128 * 1024)
        assert len(raw) < 128 * 1024
    response = upload(client, make_case("SYN ofd budget"), "statement.ofd", raw)
    assert response.status_code == 400, response.text[:300]
    assert ("条目数" if case == "entries" else "合计") in response.json()["error"]["message"]


def test_plain_xml_is_kept_as_an_attachment_and_never_read_as_a_workbook(client, make_case):
    # Review M3: only SpreadsheetML or a bank XBRL statement is read; other XML is a document.
    plain = b'<?xml version="1.0"?><config><item>synthetic</item></config>'
    single = upload(client, make_case("SYN plain xml"), "settings.xml", plain)
    assert single.status_code == 400 and "XML" in single.json()["error"]["message"]
    assert "XLS" not in single.json()["error"]["message"]
    view = directory(client, make_case("SYN xml folder"), [("settings.xml", plain)]).json()
    assert view["table_summary"]["accepted"] == 0 and view["table_summary"]["documents_kept"] == 1


def test_mt940_details_bic_accounts_slashed_references_and_statement_notes(client, make_case):
    raw = (MT940.replace(b":25:SYN-BOOK", b":25:SYNBCNBJXXX/SYN-BOOK")
           .replace(b"NTRFSYNKEPT//SYNREF05", b"NTRFINV/2024")
           + b":86:SYNTHETIC STATEMENT NOTE\r\n")
    view = upload(client, make_case("SYN mt940 details"), "details.sta", raw).json()
    assert view["table_summary"]["accepted"] == 5
    rows = {row["trade_no"]: row for row in view["preview"]}
    assert rows["INV/2024"]["summary"] == "SYNTHETIC CREDIT"
    assert all(row["payee_account"] == "SYN-BOOK" or row["payer_account"] == "SYN-BOOK" for row in view["preview"])
    assert {":25:原文", "MT940账单级附注"} <= set(view["table_summary"]["documents"][0]["columns"])


def test_a_utf16_xbrl_statement_is_read(client, make_case):
    text = XBRL.decode().replace("<xbrli:xbrl", '<?xml version="1.0" encoding="UTF-16"?><xbrli:xbrl', 1)
    view = upload(client, make_case("SYN utf16 xbrl"), "statement.xml", text.encode("utf-16")).json()
    assert view["table_summary"]["accepted"] == 1


TWIN_MT940 = (":20:SYNTWIN\r\n:25:SYN-BOOK\r\n:60F:C260104CNY0,00\r\n"
              ":61:2601050105C100,00NTRFSYNA//SYNREF11\r\n:86:SYNTHETIC ONE\r\n"
              ":61:2601050105C100,00NTRFSYNA//SYNREF12\r\n:86:SYNTHETIC TWO\r\n"
              ":62F:C260105CNY200,00\r\n").encode()
_TWIN_TUPLE = ('<bkrs:InformationOfReconcileDetailsTuple><bkrs:DateOfBookkeeping contextRef="d">2026-01-05</bkrs:DateOfBookkeeping>'
               '<bkrs:IdentificationOfCreditOrDebit contextRef="d">贷</bkrs:IdentificationOfCreditOrDebit>'
               '<bkrs:TransactionAmount contextRef="d" unitRef="cny" decimals="2">100.00</bkrs:TransactionAmount>'
               '<bkrs:AccountOfCounterparty contextRef="d">SYN-B</bkrs:AccountOfCounterparty></bkrs:InformationOfReconcileDetailsTuple>')
TWIN_XBRL = XBRL.decode().replace(XBRL.decode()[XBRL.decode().index("<bkrs:InformationOfReconcileDetailsTuple>"):
                                                 XBRL.decode().index("</bkrs:InformationOfReconcileDetailsTuple>") + len("</bkrs:InformationOfReconcileDetailsTuple>")],
                                  _TWIN_TUPLE + _TWIN_TUPLE.replace("SYN-B", "SYN-C")).encode()


@pytest.mark.parametrize("name, raw", [("twins.sta", TWIN_MT940), ("twins.xml", TWIN_XBRL)], ids=["mt940", "xbrl"])
@pytest.mark.parametrize("route", ["single", "zip", "directory"])
def test_two_identical_looking_statement_rows_count_twice_in_every_carrier(client, make_case, name, raw, route):
    # Review H-a: same day, direction and amount; each row is its own physical line.
    cid = make_case("SYN statement twins")
    response = (upload(client, cid, name, raw) if route == "single"
                else upload(client, cid, "twins.zip", zipped([(name, raw)])) if route == "zip"
                else directory(client, cid, [(name, raw)]))
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    assert view["table_summary"]["accepted"] == 2, view["table_summary"]["reason_counts"]
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2, job
    assert committed_total(client, cid) == (2, Decimal("200.00"))


def cut_mt940(encoding):
    """An MT940 whose byte 4096 falls inside a Chinese character in this encoding."""
    for pad in range(400):
        lines = [":20:SYNCUT", ":25:SYN-BOOK", ":60F:C260104CNY0,00"]
        for n in range(60):
            lines += [f":61:2601050105C1,00NTRFSYN//SYNREF{n:03d}", ":86:合成说明" + ("X" * pad if n == 0 else "") + "中文附言"]
        lines.append(":62F:C260105CNY60,00")
        raw = ("\r\n".join(lines) + "\r\n").encode(encoding)
        try:
            raw[:4096].decode(encoding)
        except UnicodeDecodeError:
            return raw
    raise AssertionError("no cut inside a character")


@pytest.mark.parametrize("encoding", ["utf-8", "gb18030"])
@pytest.mark.parametrize("route", ["single", "zip"])
def test_a_head_cut_inside_a_character_still_reads_the_statement(client, database, make_case, encoding, route):
    # Review H-b: exactly 4096 bytes is not the whole file; a cut character is left for the next read.
    raw = cut_mt940(encoding)
    assert len(raw) > 4096
    cid = make_case("SYN cut head")
    response = upload(client, cid, "cut.sta", raw) if route == "single" else upload(client, cid, "cut.zip", zipped([("cut.sta", raw)]))
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    assert view["table_summary"]["accepted"] == 60 and failures(view) == {}


def test_ofd_entries_are_parsed_once_and_bounded_in_time(client, make_case):
    # Review M-a: repeated DocRoot and Attachments entries re-parsed the same parts.
    ns = 'xmlns:ofd="http://www.ofdspec.org/2016"'
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("OFD.xml", f'<ofd:OFD {ns}><ofd:DocBody>' + "<ofd:DocRoot>Doc_0/Document.xml</ofd:DocRoot>" * 8
                         + "</ofd:DocBody></ofd:OFD>")
        package.writestr("Doc_0/Document.xml", f'<ofd:Document {ns}>' + "<ofd:Attachments>Attachments.xml</ofd:Attachments>" * 64
                         + "</ofd:Document>")
        package.writestr("Doc_0/Attachments.xml", f'<ofd:Attachments {ns}>' + "<ofd:FileLoc>Attachments/page.xml</ofd:FileLoc>" * 64
                         + "</ofd:Attachments>")
        package.writestr("Doc_0/Attachments/page.xml", "<page>" + "<p>合成</p>" * 20000 + "</page>")
    started = __import__("time").monotonic()
    response = upload(client, make_case("SYN ofd repeats"), "repeats.ofd", stream.getvalue())
    assert __import__("time").monotonic() - started < 10
    assert response.status_code == 400 and "没有可读取的电子对账单" in response.json()["error"]["message"]


def xbrl_with(tuples, opening="2000.00", closing="987.66"):
    body = "".join('<bkrs:InformationOfReconcileDetailsTuple><bkrs:DateOfBookkeeping contextRef="d">2026-01-05</bkrs:DateOfBookkeeping>'
                   f'<bkrs:IdentificationOfCreditOrDebit contextRef="d">{side}</bkrs:IdentificationOfCreditOrDebit>'
                   + (f'<bkrs:TransactionAmount contextRef="d" unitRef="cny" decimals="2">{amount}</bkrs:TransactionAmount>' if amount else "")
                   + '<bkrs:AccountOfCounterparty contextRef="d">SYN-B</bkrs:AccountOfCounterparty></bkrs:InformationOfReconcileDetailsTuple>'
                   for side, amount in tuples)
    return ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:bkrs="http://xbrl.mof.gov.cn/taxonomy/2023-12-31/bkrs">'
            '<bkrs:Currency contextRef="d">人民币</bkrs:Currency>'
            '<bkrs:CustomerSettlementBankAccount contextRef="d">SYN-A</bkrs:CustomerSettlementBankAccount>'
            f'<bkrs:AccountBalanceAtTheBeginningOfReconciliationCycleAmount contextRef="d">{opening}</bkrs:AccountBalanceAtTheBeginningOfReconciliationCycleAmount>'
            + body +
            f'<bkrs:AccountBalanceAtTheEndOfReconciliationCycleAmount contextRef="d">{closing}</bkrs:AccountBalanceAtTheEndOfReconciliationCycleAmount>'
            '</xbrli:xbrl>').encode()


@pytest.mark.parametrize("tuples, accepted", [
    ([("借方", "1,012.34")], 1), ([("D", "1012.34")], None), ([("借", "1012.34"), ("借", None)], 1),
], ids=["jie-fang-thousands", "d-mark", "row-without-amount"])
def test_xbrl_balances_follow_the_rows_the_rules_read_and_never_refuse(client, make_case, tuples, accepted):
    # Review M-b: the net is the ordinary reading's amounts and directions; anything unread leaves it unchecked.
    response = upload(client, make_case("SYN xbrl rules"), "rules.xml", xbrl_with(tuples))
    assert response.status_code == 200, response.text[:300]
    summary = response.json()["table_summary"]
    [check] = summary["statement_balances"]
    if accepted is not None:
        assert summary["accepted"] == accepted
    if summary["unresolved"] == 0:
        assert check["status"] == "closed" and check["net"] == "-1012.34", check
    else:
        assert check["status"] == "unchecked" and "未核" in check["note"], check


def test_a_member_retained_as_unreadable_keeps_no_balance_check(client, make_case):
    # Review L-a: a statement read in part, then refused, leaves no check on another member.
    broken = MT940 + b":20:SYNSECOND\r\n:25:SYN-BOOK\r\n:60F:C260105CNY112,34\r\n:61:BROKEN LINE\r\n"
    view = upload(client, make_case("SYN partial statement"), "mixed.zip",
                  zipped([("a-broken.sta", broken), ("b.csv", csv_bytes())])).json()
    assert list(failures(view)) == ["a-broken.sta"]
    assert view["table_summary"].get("statement_balances", []) == []
