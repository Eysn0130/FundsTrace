"""Coordinator review of 8fd8bad (2026-12-04): H2, H3/M3, H4, M1, M2, M5, L3 and the re-preview gate (item 2).

Each case failed on 27b3468. Ruling D3 throughout: rows of one file are two
payments unless the record's own number or a balance proves them one; files
align as multisets. Every row is synthetic: one payer, one payee, the same
second, CNY 100 unless stated.
"""
import io
import json
import time
import zipfile

import openpyxl
import pytest

from test_folder_evidence import accepted
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _commit, _flows, _graph, _send, _table
from test_recheck_carriers import _paid, _restored_as_format_six, _zip
from test_same_side_pending import _upload


def _records(client, case_id, view):
    return client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]


# H2: every sheet of one workbook is one file. Two sheets each holding one equal row are two payments,
# not one aligned across the sheets as if they were two files (27b3468: 1 and 2).
def _workbook(*sheets):
    book = openpyxl.Workbook()
    first = True
    for rows in sheets:
        sheet = book.active if first else book.create_sheet()
        first = False
        sheet.append(PAYMENT_HEAD)
        for _ in range(rows):
            sheet.append(PAYMENT_ROW)
        for line in sheet.iter_rows():
            for cell in line:
                cell.number_format = "@"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("carrier", ["table", "directory"])
@pytest.mark.parametrize("sheets,payments", [((1, 1), 2), ((2, 1), 3)], ids=["one-and-one", "two-and-one"])
def test_rows_on_the_sheets_of_one_workbook_are_rows_of_one_file(client, make_case, carrier, sheets, payments):
    """A workbook in a ZIP is refused as a member type not adapted yet, so the archive carrier is the
    directory entry."""
    case_id = make_case(f"Synthetic workbook {carrier} {sheets}")
    blob = _workbook(*sheets)
    if carrier == "directory":
        accepted(client, case_id, [("SYN-W.xlsx", blob)], scope_bank=None)
    else:
        _upload(client, case_id, "SYN-W.xlsx", blob)
    assert _paid(client, case_id) == (payments, f"{payments}00.00", [])


# H3/M3: a cell no heading names (a blank heading, or a later column of a repeated heading) that holds
# text. Inside one file the rows are two payments without a dot, in every carrier (27b3468: the former
# merge, one payment). Across files the unknown cell may hold a number: two payments and a dot.
UNNAMED = _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "SYN-a"], [*PAYMENT_ROW, "SYN-b"]], "csv")
REPEATED = _table([[*PAYMENT_HEAD, "柜员代码", "柜员代码"], [*PAYMENT_ROW, "T01", "SYN-a"], [*PAYMENT_ROW, "T01", "SYN-b"]], "csv")
# Review of 3beacb1, H-a: two columns named 备注, the first read as the summary, the second holding
# text; the two rows are equal cell for cell (3beacb1: 2 in a table and the legacy route, both rows
# held in a ZIP member and the directory entry, 0), and the second remark differing.
REMARKS = _table([[*PAYMENT_HEAD, "备注", "备注"], [*PAYMENT_ROW, "合成", "SYN-a"], [*PAYMENT_ROW, "合成", "SYN-a"]], "csv")
REMARKS_APART = _table([[*PAYMENT_HEAD, "备注", "备注"], [*PAYMENT_ROW, "合成", "SYN-a"], [*PAYMENT_ROW, "合成", "SYN-b"]],
                       "csv")


@pytest.mark.parametrize("carrier", ["table", "zip", "directory", "legacy"])
@pytest.mark.parametrize("blob", [UNNAMED, REPEATED, REMARKS, REMARKS_APART],
                         ids=["unnamed", "repeated-name", "repeated-remark", "repeated-remark-apart"])
def test_an_unnamed_cell_that_differs_makes_two_payments_inside_a_file(client, make_case, carrier, blob):
    from test_recheck_routes import _legacy
    case_id = make_case(f"Synthetic unnamed {carrier} {len(blob)}")
    if carrier == "legacy":
        _legacy(client, case_id, "SYN-U.csv", blob)
    elif carrier == "zip":
        _upload(client, case_id, "SYN-U.zip", _zip([("SYN-U.csv", blob)]))
    elif carrier == "directory":
        accepted(client, case_id, [("SYN-U.csv", blob)], scope_bank=None)
    else:
        _upload(client, case_id, "SYN-U.csv", blob)
    assert _paid(client, case_id) == (2, "200.00", [])


def test_an_unnamed_cell_beside_a_registered_row_is_possibly_one_number(client, make_case):
    case_id = make_case("Synthetic unnamed across files")
    _upload(client, case_id, "SYN-A.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    _upload(client, case_id, "SYN-U.csv", _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "SYN-a"]], "csv"))
    assert _paid(client, case_id) == (2, "200.00", [1])


# Review of 3beacb1, H-b: two exports of one format, each with an unnamed last column, overlap. Both
# originals are readable, so the unnamed cells are compared as text: the same text is one kind of row
# (the multiset alignment), other text may be one number (a dot). 3beacb1: 3 payments, 270, no dot.
OTHER_ROW = ["2026-03-04 10:00:00", *PAYMENT_ROW[1:3], "70.00", *PAYMENT_ROW[4:]]


@pytest.mark.parametrize("carrier", ["table", "zip"])
@pytest.mark.parametrize("x_again,expected", [("x", (2, "170.00", [])), ("z", (3, "270.00", [1]))],
                         ids=["same-unnamed-text", "other-unnamed-text"])
@pytest.mark.parametrize("jan_first", [True, False], ids=["jan-first", "janfeb-first"])
def test_overlapping_exports_with_an_unnamed_column_align_by_its_text(client, make_case, carrier, x_again, expected,
                                                                      jan_first):
    case_id = make_case(f"Synthetic unnamed overlap {carrier} {x_again} {jan_first}")
    head = [*PAYMENT_HEAD, ""]
    files = [("SYN-jan.csv", _table([head, [*PAYMENT_ROW, "x"]], "csv")),
             ("SYN-janfeb.csv", _table([head, [*PAYMENT_ROW, x_again], [*OTHER_ROW, "y"]], "csv"))]
    for name, blob in files if jan_first else files[::-1]:
        if carrier == "zip":
            _upload(client, case_id, name.replace(".csv", ".zip"), _zip([(name, blob)]))
        else:
            _upload(client, case_id, name, blob)
    assert _paid(client, case_id) == expected


def test_unnamed_cells_survive_a_package_round_trip(client, make_case):
    """H-b: the unnamed cells are stored with the number cells (kind ``unnamed``) and travel in the
    package, so the restored case keeps the pending pair and a later copy still aligns."""
    from test_mirror_pending_groups import export_import
    case_id = make_case("Synthetic unnamed package")
    head = [*PAYMENT_HEAD, ""]
    _upload(client, case_id, "SYN-jan.csv", _table([head, [*PAYMENT_ROW, "x"]], "csv"))
    _upload(client, case_id, "SYN-janfeb.csv", _table([head, [*PAYMENT_ROW, "z"], [*OTHER_ROW, "y"]], "csv"))
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (3, "270.00", [1])
    _upload(client, restored, "SYN-jan-again.csv", _table([head, [*OTHER_ROW, "y"]], "csv"))
    assert _paid(client, restored) == (3, "270.00", [1])


def test_overlapping_exports_without_the_unnamed_column_align_as_before(client, make_case):
    """Control: the same two exports without the unnamed column, 2 payments, 170 (on 3beacb1 too)."""
    case_id = make_case("Synthetic overlap control")
    _upload(client, case_id, "SYN-jan.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    _upload(client, case_id, "SYN-janfeb.csv", _table([PAYMENT_HEAD, PAYMENT_ROW, OTHER_ROW], "csv"))
    assert _paid(client, case_id) == (2, "170.00", [])


# Review of df74368, M2: one payment's time with +08:00 written with T in one file and a space in the
# other, two columns named 备注, the rows otherwise equal: a copy of the first row in every carrier
# (df74368: 1 as two tables, both rows held in a ZIP or the directory entry, 0).
RESPELL_HEAD = [*PAYMENT_HEAD, "交易流水号", "备注", "备注"]


def _respelled_remark(separator, remark):
    return _table([RESPELL_HEAD, ["2026-11-28" + separator + "09:33:21+08:00", *PAYMENT_ROW[1:], "SYN-100", "合成", remark]],
                  "csv")


def _load(client, case_id, carrier, files):
    if carrier == "zip":
        _upload(client, case_id, "SYN.zip", _zip(files))
    elif carrier == "directory":
        accepted(client, case_id, files, scope_bank=None)
    else:
        for name, blob in files:
            _upload(client, case_id, name, blob)


@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
def test_a_respelled_time_beside_a_repeated_remark_reads_alike_in_every_carrier(client, make_case, carrier):
    """A table reads no summary from two columns of one name, an archive member reads both into it
    (a reading difference, F62): rows whose second 备注 differs are two facts there, so only equal
    rows are compared across carriers here."""
    case_id = make_case(f"Synthetic respelled remark {carrier}")
    _load(client, case_id, carrier, [("SYN-T.csv", _respelled_remark("T", "SYN-a")),
                                     ("SYN-S.csv", _respelled_remark(" ", "SYN-a"))])
    # One payment in every carrier. Two members of one archive or directory meet as two archive
    # uploads do (review of ec995dc, medium 1): the later member's row is held under the guard on
    # alternate column readings, where two tables record it as a duplicate (F62).
    assert (_paid(client, case_id), database_held(client, case_id)) == (
        (1, "100.00", []), 0 if carrier == "table" else 1)


# Review of df74368, L1: the same respelling beside a column with no heading. Its text is compared:
# the same text is a copy (df74368: held as cells that cannot be checked), other text is held as a
# respelled row whose other cells differ; a table, a ZIP and the directory entry alike.
UNNAMED_HEAD = [*PAYMENT_HEAD, "交易流水号", ""]


def _respelled_unnamed(separator, text):
    return _table([UNNAMED_HEAD, ["2026-11-28" + separator + "09:33:21+08:00", *PAYMENT_ROW[1:], "SYN-100", text]], "csv")


@pytest.mark.parametrize("carrier", ["table", "zip", "directory"])
@pytest.mark.parametrize("text,held", [("x", 0), ("y", 1)], ids=["same-text", "other-text"])
def test_a_respelled_time_beside_an_unnamed_cell_compares_its_text(client, make_case, carrier, text, held):
    case_id = make_case(f"Synthetic respelled unnamed {carrier} {text}")
    _load(client, case_id, carrier, [("SYN-T.csv", _respelled_unnamed("T", "x")),
                                     ("SYN-S.csv", _respelled_unnamed(" ", text))])
    assert (_paid(client, case_id), database_held(client, case_id)) == ((1, "100.00", []), held)


def database_held(client, case_id):
    """Rows held for review in this case (the respelled row whose other cells differ)."""
    from app import db
    return db.q_raw("""select count(*) n from import_records where case_id=?
        and disposition not in ('imported','duplicate') and reason_code='conflicting_field'""", [case_id])[0]["n"]


# H4: rows naming payer and payee without accounts (27b3468: folded by the writer, one payment).
NAMES = ["交易时间", "付款方名称", "收款方名称", "交易金额", "交易币种"]
NAMED_ROW = ["2026-03-04 09:10:11", "合成付款人", "合成收款人", "100.00", "CNY"]


def test_two_equal_rows_naming_parties_without_accounts_are_two_payments(client, make_case):
    case_id = make_case("Synthetic names only")
    view, receipt = _upload(client, case_id, "SYN-N.csv", _table([NAMES, NAMED_ROW, NAMED_ROW], "csv"))
    assert (receipt["ok"], receipt["rows_dup"]) == (2, 0)
    _, again = _upload(client, case_id, "SYN-N.csv", _table([NAMES, NAMED_ROW, NAMED_ROW], "csv"))
    assert (again["ok"], again["rows_dup"]) == (0, 2)


# M-b (review of 3beacb1): one number of the record's own goes before an unnamed cell. SYN-P1 on two
# rows whose unnamed cell reads x and y is one payment; the explanation names the unnamed column
# (3beacb1: two payments).
@pytest.mark.parametrize("carrier", ["table", "zip"])
def test_one_own_number_beside_unnamed_cells_that_differ_is_one_payment(client, make_case, carrier):
    case_id = make_case(f"Synthetic own number unnamed {carrier}")
    blob = _table([[*PAYMENT_HEAD, "支付唯一编号", ""], [*PAYMENT_ROW, "SYN-P1", "x"], [*PAYMENT_ROW, "SYN-P1", "y"]], "csv")
    view, receipt = (_upload(client, case_id, "SYN-P.zip", _zip([("SYN-P.csv", blob)])) if carrier == "zip"
                     else _upload(client, case_id, "SYN-P.csv", blob))
    assert (receipt["ok"], receipt["rows_dup"]) == (1, 1)
    notes = [record["details"].get("reason", "") for record in _records(client, case_id, view)]
    assert "无列名" in notes[1] and "按同一编号记为一笔" in notes[1], notes


# M1: one number of the record's own with other columns differing is one payment, and the explanation
# names the differing cells (27b3468: both rows held, nothing counted).
def test_one_own_number_with_other_cells_differing_is_one_payment_and_says_which(client, make_case):
    case_id = make_case("Synthetic own number")
    blob = _table([[*PAYMENT_HEAD, "支付唯一编号", "柜员代码", "附加码"], [*PAYMENT_ROW, "PAY0001", "T01", ""],
                   [*PAYMENT_ROW, "PAY0001", "T02", "SYN-X"]], "csv")
    view, receipt = _upload(client, case_id, "SYN-M.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"]) == (1, 1)
    notes = [record["details"].get("reason", "") for record in _records(client, case_id, view)]
    assert "柜员代码" in notes[1] and "附加码" in notes[1] and "按同一编号记为一笔" in notes[1], notes


# M2: only the record's own number folds; a shared parent number (原订单号) or merchant order number
# (商户订单号) never makes two rows one (27b3468: the merchant order number folded them).
@pytest.mark.parametrize("heading", ["原订单号", "商户订单号"])
def test_a_shared_parent_or_merchant_order_number_never_folds_two_rows(client, make_case, heading):
    case_id = make_case(f"Synthetic parent {heading}")
    blob = _table([[*PAYMENT_HEAD, heading], [*PAYMENT_ROW, "SYN-ORDER-1"], [*PAYMENT_ROW, "SYN-ORDER-1"]], "csv")
    _, receipt = _upload(client, case_id, "SYN-P.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"]) == (2, 0)


# Review of 3beacb1, low: a sub-merchant order number is the record's own number (3beacb1: a parent
# number, two payments).
def test_a_shared_sub_merchant_order_number_is_one_payment(client, make_case):
    case_id = make_case("Synthetic sub-merchant order")
    blob = _table([[*PAYMENT_HEAD, "子商户订单号"], [*PAYMENT_ROW, "SYN-SUB-1"], [*PAYMENT_ROW, "SYN-SUB-1"]], "csv")
    _, receipt = _upload(client, case_id, "SYN-S.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"]) == (1, 1)


# M5: the stored fields decide without the original. After a format-6 package (no originals, no
# number cells) another file whose stored summary differs (an extra 备注 column) is told apart by it,
# as it is beside a readable original: counted, 200 (27b3468: held, 100). And a stored transaction
# number of the record's own names one posting: another export of the same two payments with an
# unmapped extra column adds nothing (27b3468: both counted again, 400).
@pytest.mark.parametrize("packaged", [False, True], ids=["directly", "after-a-format-6-package"])
def test_a_stored_summary_tells_rows_apart_without_the_original(client, make_case, packaged):
    from test_recheck_carriers import NUMBERED_HEAD, _numbered
    case_id = make_case(f"Synthetic stored summary {packaged}")
    _upload(client, case_id, "SYN-A.csv", _numbered("SYN-1-23"))
    if packaged:
        case_id = _restored_as_format_six(client, case_id)
    _, receipt = _upload(client, case_id, "SYN-B.csv", _table([[*NUMBERED_HEAD, "备注"], [*PAYMENT_ROW, "SYN123", "合成备注"]], "csv"))
    assert (receipt["ok"], receipt["rows_dup"]) == (1, 0)
    assert _paid(client, case_id)[:2] == (2, "200.00")


SERIAL_HEAD = [*PAYMENT_HEAD, "交易流水号"]


def test_a_stored_own_transaction_number_decides_without_the_original(client, make_case):
    case_id = make_case("Synthetic stored serial")
    _upload(client, case_id, "SYN-A.csv", _table([SERIAL_HEAD, [*PAYMENT_ROW, "SYN-T1"], [*PAYMENT_ROW, "SYN-T2"]], "csv"))
    restored = _restored_as_format_six(client, case_id)
    _, receipt = _upload(client, restored, "SYN-B.csv", _table([[*SERIAL_HEAD, "柜员代码"], [*PAYMENT_ROW, "SYN-T1", "T01"],
                                                               [*PAYMENT_ROW, "SYN-T2", "T01"]], "csv"))
    assert (receipt["ok"], receipt["rows_dup"]) == (0, 2)
    assert _paid(client, restored) == (2, "200.00", [])


# L3: each committed table source records the duplicate reading it was committed under, through the
# readings of T1 (importer.SOURCE_READINGS): the receipt, the records page and a package round trip.
def test_a_receipt_names_the_duplicate_reading_it_was_committed_under(client, make_case, database):
    from app import importer
    from app.services import import_posting_overlap
    from test_mirror_pending_groups import export_import
    reading = import_posting_overlap.POSTING_IDENTITY_READING
    assert reading == (f"posting-identity-v{import_posting_overlap.POSTING_IDENTITY_VERSION}"
                       f"+{import_posting_overlap.SOURCE_REFERENCE_POLICY}")
    assert reading in importer.SOURCE_READINGS["posting_identity"]
    case_id = make_case("Synthetic receipt stamp")
    view, receipt = _upload(client, case_id, "SYN-A.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    assert receipt["readings"]["posting_identity"] == reading
    page = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()
    assert page["readings"]["posting_identity"] == reading
    _, restored = export_import(client, case_id)
    [stored] = database.q_raw("select readings_json from import_sources where case_id=?", [restored])
    assert json.loads(stored["readings_json"])["posting_identity"] == reading


# Item 2: a session previewed under an older duplicate reading commits only when both readings read its
# rows alike. Here the older reading held two rows the current reading counts (27b3468: the commit kept
# the frozen holds and wrote nothing).
def test_a_session_whose_former_holds_are_now_accepted_asks_for_a_new_preview(client, make_case, monkeypatch):
    from app import db
    from app.services import import_posting_overlap
    case_id = make_case("Synthetic former holds")
    # Rows apart by a teller code and no number: two payments now; the former reading held them.
    blob = _table([[*PAYMENT_HEAD, "柜员代码"], [*PAYMENT_ROW, "T01"], [*PAYMENT_ROW, "T02"]], "csv")
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: ("unknown", []))
        view = _send(client, case_id, "SYN-F.csv", blob)
    assert view["stats"]["accepted"] == 0
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    del request[import_posting_overlap.POSTING_IDENTITY_KEY]
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    assert client.post(f"{base}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert (job["stage"], job["error_code"]) == ("error", "posting_identity_repreview"), job
    assert _flows(client, case_id) == []


# Item 3 (F47): a related pair may differ in amount. Judged one payment, the record of the smaller
# stable content key is kept and its amount counts; the pair card names that record and the exact
# difference before and after the answer (27b3468: no kept record or difference on the pair).
def test_a_related_pair_of_different_amounts_names_the_amount_that_counts(client, make_case):
    import hashlib
    from test_recheck_number_roles import REFUND_HEAD, REFUNDS, _csv, _fund, _funds, _refund
    from test_same_side_pending import _decide, _flow_of, _group
    case_id = make_case("Synthetic F47 amounts")
    business, fund = _csv(REFUND_HEAD, _refund(0, trade=REFUNDS[0])), _funds(_fund(0, amount="12.30"))
    _upload(client, case_id, "SYN-BIZ.csv", business)
    _upload(client, case_id, "SYN-FUND.csv", fund)
    assert _paid(client, case_id) == (2, "24.64", [1])
    # Independent of the code: the stable key starts with the source file's digest.
    kept = "12.34" if hashlib.sha256(business).hexdigest() < hashlib.sha256(fund).hexdigest() else "12.30"

    def pair():
        group = _group(client, case_id, _flow_of(client, case_id, ("SYN-BIZ.csv", 2)))
        [item] = client.get(f"/api/v1/cases/{case_id}/same-side-groups/{group['group_key']}/pairs").json()["items"]
        return item["relation"], item[item["kept"]]["amount"], item["amount_difference"]

    assert pair() == ("related", kept, "0.04")
    assert _decide(client, case_id, [("SYN-BIZ.csv", 2), ("SYN-FUND.csv", 2)], "same").status_code == 200
    assert _paid(client, case_id) == (1, kept, [])
    assert pair() == ("related", kept, "0.04")


# Review of df74368, M1: the balance proves a reprint only with T3's chain semantics. Three cases of
# one own account, no issued number (the record's own numbers left blank), built here because the
# reviewer's A/B/C were not forwarded: A, a reprint in the middle whose next row's movement closes
# from the kept row (one payment, the stand-in agrees); B, a reprint at the end of the stream (nothing
# proves it: held, not folded); C, the next row in another segment (another own account: nothing
# proves it). B and C fail strictly until ``_balance_proves_one_posting`` reads the balance chain.
def _ledger(*rows):
    from test_archive_profile_upgrade import transaction
    from test_table_container_identity import csv_bytes
    blank = {"交易流水号": "", "凭证号": "", "传票号": "", "日志号": ""}
    return csv_bytes([transaction(amount=amount, **blank, **{"交易余额": balance, "交易时间": when, **changes})
                      for amount, balance, when, changes in rows])


REPRINT = ("1.23", "98.77", "2026-01-01 10:00:00", {})
BALANCE_CASES = {
    "A-middle": (_ledger(REPRINT, REPRINT, ("1.00", "97.77", "2026-01-01 10:05:00", {})), (2, 1, 0)),
    "B-end": (_ledger(("2.00", "100.00", "2026-01-01 09:55:00", {}), REPRINT, REPRINT), (2, 0, 1)),
    "C-other-segment": (_ledger(REPRINT, REPRINT, ("1.00", "49.00", "2026-01-01 10:05:00", {"交易账号": "SYN-OWN-2"})),
                        (2, 0, 1)),
}


@pytest.mark.parametrize("case", [
    "A-middle",
    pytest.param("B-end", marks=pytest.mark.xfail(strict=True, reason="T3 merged (e90e99eb), still open: at a segment end the reprint proof folds two rows of one balance; the balance chain does not decide reprints")),
    pytest.param("C-other-segment", marks=pytest.mark.xfail(strict=True, reason="T3 merged (e90e99eb), still open: at a segment end the reprint proof folds two rows of one balance; the balance chain does not decide reprints")),
])
def test_the_balance_proves_a_reprint_only_through_the_next_rows_movement(client, make_case, case):
    blob, expected = BALANCE_CASES[case]
    case_id = make_case(f"Synthetic balance {case}")
    _, receipt = _upload(client, case_id, "SYN-ledger.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"], database_held(client, case_id)) == expected


# Review of 1866aa1, H1: two exports of one payment under a heading written twice (two 备注). The reader
# labels the columns "备注 [列6]" and "备注 [列7]"; the second is unnamed in the original header, at
# capture as at import (``_named_cells``). The same text is one kind of row (DA then DB, DB then DA: one
# payment). DA then DZ: since #165 (cell reading v7) a table also joins the two 备注 columns into the
# summary, so the stored summaries of DA and DZ differ as they do in an archive member; across two
# uploads the guard on alternate column readings holds the later row, in a table as in two archives
# (1 payment and 1 held row; coordinator ruling 2026-12-09: rather held than swallowed, no rule that a
# repeated heading's column is not a fact). Two members of one archive or directory meet as two
# uploads do (review of ec995dc, medium 1): the later row is held there too (formerly the alignment
# read both rows, two payments). Whatever the carrier, a row said pending has a dot.
# (1866aa1: the table counted DB again, 2 payments, no dot; it read the member as having no unnamed cell.)
REPEATED_HEAD = [*PAYMENT_HEAD, "备注", "备注"]
DA = _table([REPEATED_HEAD, [*PAYMENT_ROW, "合成", "SYN-a"]], "csv")
DB = DA.replace(b"\n", b"\r\n")
DZ = _table([REPEATED_HEAD, [*PAYMENT_ROW, "合成", "SYN-z"]], "csv")


def _carry(client, case_id, carrier, files):
    if carrier == "table":
        for name, blob in files:
            _upload(client, case_id, name, blob)
    elif carrier == "zip-each":
        for name, blob in files:
            _upload(client, case_id, name.replace(".csv", ".zip"), _zip([(name, blob)]))
    elif carrier == "zip-one":
        _upload(client, case_id, "SYN-both.zip", _zip(files))
    else:
        accepted(client, case_id, files, scope_bank=None)


def _said_pending_has_a_dot(client, case_id):
    from app import db
    said = any("待核" in json.loads(row["details_json"]).get("reason", "") for row in db.q_raw(
        "select details_json from import_records where case_id=? and disposition in ('imported','duplicate')", [case_id]))
    return not said or bool(_paid(client, case_id)[2])


@pytest.mark.parametrize("carrier", ["table", "zip-each", "zip-one", "directory"])
@pytest.mark.parametrize("files,expected", [
    ((("SYN-DA.csv", DA), ("SYN-DB.csv", DB)), {"*": (1, "100.00", [])}),
    ((("SYN-DB.csv", DB), ("SYN-DA.csv", DA)), {"*": (1, "100.00", [])}),
    # Across two uploads (two tables or two archives) the guard holds the later row (hotfix #162: an
    # extra column read into the summary must never book the same rows twice; #165 reading v7 makes the
    # table read the second 备注 into the summary too); within one upload the alignment decides.
    # Review of ec995dc, medium 1: two members of one archive or directory meet as two uploads do,
    # so one container holds the later row too (formerly 2 payments, no dot).
    ((("SYN-DA.csv", DA), ("SYN-DZ.csv", DZ)), {"*": (1, "100.00", [])}),
], ids=["da-db", "db-da", "da-dz"])
def test_exports_under_a_repeated_heading_read_alike_in_every_carrier(client, make_case, carrier, files, expected):
    from app import db
    case_id = make_case(f"Synthetic repeated heading {carrier} {files[0][0]} {files[1][0]}")
    _carry(client, case_id, carrier, list(files))
    assert _paid(client, case_id) == expected.get(carrier, expected["*"])
    assert _said_pending_has_a_dot(client, case_id)
    if files[1][1] is not DZ:
        # M1 of the review of 97af85f, a known limitation (F62): the same text read twice is one
        # payment in every carrier, but how the second row is recorded follows the carrier. The
        # number join (by_numbers) answers only when the later row comes in an ordinary table;
        # between two archives, or two members of one archive or directory (review of ec995dc,
        # medium 1: members meet as uploads do), the guard on alternate column readings holds it for
        # review. The amount is the same either way.
        records = db.q_raw("""select r.disposition, r.reason_code from import_records r
            join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
            where r.case_id=? order by o.batch_id, r.record_no""", [case_id])
        assert [(row["disposition"], row["reason_code"]) for row in records] == [
            ("imported", "transaction_valid"),
            ("duplicate", "transaction_valid") if carrier == "table" else ("unresolved", "conflicting_field")]


def test_a_repeated_heading_export_after_a_package_reads_as_in_the_case(client, make_case):
    from test_mirror_pending_groups import export_import
    original = make_case("Synthetic repeated heading package")
    _upload(client, original, "SYN-DA.csv", DA)
    _, restored = export_import(client, original)
    for case_id in (original, restored):
        _upload(client, case_id, "SYN-DB.csv", DB)
    assert _paid(client, restored) == _paid(client, original) == (1, "100.00", [])


# Review of 1866aa1, M1: a session prepared under an older duplicate reading that commits (the gate
# found both readings holding the same rows) was read anew by the current one and records it.
def test_a_former_session_that_commits_records_the_current_reading(client, make_case):
    from app import db
    from app.services import import_posting_overlap
    case_id = make_case("Synthetic former session reading")
    view = _send(client, case_id, "SYN-F.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    del request[import_posting_overlap.POSTING_IDENTITY_KEY]
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    result = _commit(client, case_id, view)
    assert result["readings"]["posting_identity"] == import_posting_overlap.POSTING_IDENTITY_READING


# Review of 9d82475, blocker: a table and an archive read two 备注 columns differently (the table reads
# no summary from them, an archive joins them into it; F62). Meeting across those readings the former
# guard holds the later row, so the order of carriers never adds a payment without a dot (9d82475: a
# table then a ZIP or the directory counted 2 payments, 200, no dot; the other order 1).
CROSS_HEAD = [*PAYMENT_HEAD, "备注", "备注"]
CROSS_A = _table([CROSS_HEAD, [*PAYMENT_ROW, "甲", "丙"]], "csv")


def _cross_b(second):
    return _table([[*CROSS_HEAD, "柜员代码"], [*PAYMENT_ROW, "甲", second, ""]], "csv")


@pytest.mark.parametrize("second", ["丙", "丁"], ids=["same-text", "other-text"])
@pytest.mark.parametrize("carrier", ["zip", "directory"])
def test_a_table_and_an_archive_reading_two_remarks_count_alike_in_either_order(client, make_case, carrier, second):
    results = []
    for table_first in (True, False):
        case_id = make_case(f"Synthetic cross reading {carrier} {second} {table_first}")
        steps = [lambda: _upload(client, case_id, "SYN-DA.csv", CROSS_A),
                 lambda: _carry(client, case_id, "zip-each" if carrier == "zip" else "directory",
                                [("SYN-DB.csv", _cross_b(second))])]
        for step in steps if table_first else steps[::-1]:
            step()
        results.append(_paid(client, case_id))
        assert _said_pending_has_a_dot(client, case_id)
    assert results[0] == results[1], results
    assert results[0] != (2, "200.00", []), results


# External recheck of main 8d51757, item A: a repeated or blank heading never wipes out another column's
# own number. Two rows of SYN-EX-11 and SYN-EX-22 under two columns named 支付唯一编号, or a blank
# heading holding the same text: 2 payments, 36.44, in one file and split in two files either way
# (main 8d51757: 1 payment, 18.22; fixed on this branch by H3, M-b and H1).
AUDIT_HEAD = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种"]
AUDIT_ROW = ["2026-04-13 13:47:18", "SYN-AUD-A", "SYN-AUD-B", "18.22", "CNY"]
AUDIT_FILES = {
    "repeated-number-heading": [[*AUDIT_HEAD, "支付唯一编号", "支付唯一编号"], [*AUDIT_ROW, "SYN-EX-11", "SYN-EX-11"],
                                [*AUDIT_ROW, "SYN-EX-22", "SYN-EX-22"]],
    "blank-heading-same-text": [[*AUDIT_HEAD, "支付唯一编号", ""], [*AUDIT_ROW, "SYN-EX-11", "abc"],
                                [*AUDIT_ROW, "SYN-EX-22", "abc"]],
}


@pytest.mark.parametrize("split", ["one-file", "two-files", "two-files-reversed"])
@pytest.mark.parametrize("kind", sorted(AUDIT_FILES))
def test_a_repeated_or_blank_heading_never_wipes_out_an_own_number(client, make_case, kind, split):
    head, first, second = AUDIT_FILES[kind]
    case_id = make_case(f"Synthetic audit A {kind} {split}")
    if split == "one-file":
        _upload(client, case_id, "SYN-a.csv", _table([head, first, second], "csv"))
    else:
        files = [("SYN-a1.csv", _table([head, first], "csv")), ("SYN-a2.csv", _table([head, second], "csv"))]
        for name, blob in files if split == "two-files" else files[::-1]:
            _upload(client, case_id, name, blob)
    assert _paid(client, case_id) == (2, "36.44", [])


# External recheck, item C: a placeholder in a number cell (-, —, /, N/A, No., 无) states no number, as a
# blank cell does: beside SYN-X5429 the rows may hold one number, two payments and a dot, in either order,
# in a table or a ZIP, and after a package round trip (main 8d51757: no dot for -, /, N/A and No.).
# Two real numbers stay two payments without a dot.
C_ROW = ["2026-04-13 13:47:18", "SYN-AUD-A", "SYN-AUD-B", "35.75", "CNY"]


def _c_file(number):
    return _table([[*AUDIT_HEAD, "支付唯一编号"], [*C_ROW, number]], "csv")


@pytest.mark.parametrize("carrier", ["table", "zip"])
@pytest.mark.parametrize("placeholder_first", [True, False], ids=["placeholder-first", "number-first"])
@pytest.mark.parametrize("placeholder", ["-", "—", "/", "N/A", "No.", "无"])
def test_a_placeholder_number_is_no_number(client, make_case, placeholder, placeholder_first, carrier):
    case_id = make_case(f"Synthetic placeholder {placeholder} {placeholder_first} {carrier}")
    files = [("SYN-c1.csv", _c_file(placeholder)), ("SYN-c2.csv", _c_file("SYN-X5429"))]
    for name, blob in files if placeholder_first else files[::-1]:
        if carrier == "zip":
            _upload(client, case_id, name.replace(".csv", ".zip"), _zip([(name, blob)]))
        else:
            _upload(client, case_id, name, blob)
    assert _paid(client, case_id) == (2, "71.50", [1])


def test_a_placeholder_number_reads_alike_after_a_package(client, make_case):
    from test_mirror_pending_groups import export_import
    original = make_case("Synthetic placeholder package")
    _upload(client, original, "SYN-c1.csv", _c_file("-"))
    _, restored = export_import(client, original)
    for case_id in (original, restored):
        _upload(client, case_id, "SYN-c2.csv", _c_file("SYN-X5429"))
    assert _paid(client, restored) == _paid(client, original) == (2, "71.50", [1])


def test_two_real_numbers_stay_two_payments_without_a_dot(client, make_case):
    case_id = make_case("Synthetic real numbers")
    for name, number in (("SYN-c1.csv", "SYN-X5428"), ("SYN-c2.csv", "SYN-X5429")):
        _upload(client, case_id, name, _c_file(number))
    assert _paid(client, case_id) == (2, "71.50", [])
