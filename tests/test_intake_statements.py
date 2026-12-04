"""F56/F57: electronic statements and UnionPay merchant files are read by their layout.

All statements are synthetic; the expected amounts are the literal values
written here.
"""
import io
import json
import zipfile
from decimal import Decimal

import pytest

from test_folder_evidence import complete
from test_intake_resilience import committed_total, directory, failures, upload, zipped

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
def test_unionpay_files_are_read_by_template_in_whole_cents(client, database, make_case, name, raw, reading, columns, card):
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
def test_statements_inside_a_folder_or_zip_are_read_by_their_bytes(client, database, make_case, route):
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
def test_a_file_outside_the_registered_template_is_not_read_in_cents(client, make_case, raw):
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
