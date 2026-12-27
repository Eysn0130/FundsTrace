"""Rows the import keeps waiting hold a traced step open only where they may stand in the traced account's own book."""
from datetime import datetime
import io
import json

import pytest

from app import analysis_snapshot, db, ledger_navigation
from test_proven_destinations import A, C, D, E, NAMES, graph, imported, statement, trace
from test_trace_ledger_end import _load
from test_trace_retained_balance import _UNTIL, _carded, _start, _step

CARD, UNKNOWN, MASKED = "6217000010000009", "6222000099990009", "6222********0009"
# What may be A, whatever hides the rest of it.
PARTS_OF_A = ("6222********0001", "6222*0001", "6222xxxxxxxx0001", "6222…0001", "尾号0001", "0001")
_POSTED = statement(D, ("2025-01-02 09:00:00", E, "出", "9.00"))


def _waiting(own, peer, *amounts, balances=("", "")):
    """Rows of ``own`` whose direction nobody can read, half an hour before the payment that ends the step."""
    rows = [(f"2026-05-19 10:3{place}:00", peer, "?", amount) for place, amount in enumerate(amounts)]
    lines = statement(own, *rows).decode().splitlines()
    return "".join(f"{line},{value}\n" for line, value in zip(lines, ["余额", *balances])).encode()


def _step_beside(client, make_case, content, *, booked=_POSTED):
    cid = make_case("SYN waiting rows of a book")
    anchor = _start(client, cid)
    if booked:
        imported(client, cid, booked, "book.csv")
    trace(client, cid, anchor)
    assert _step(client, cid, anchor) == _UNTIL
    batch = imported(client, cid, content, "waiting.csv")["result"]["batch_id"]
    assert db.q_raw("""select count(*) n from import_records where case_id=? and disposition in ('unresolved','review')""",
                    [cid]) == [{"n": 2}]
    return cid, anchor, batch


def _open(client, cid, anchor):
    pending = bool(graph(client, cid)["trace_pending"])
    assert (_step(client, cid, anchor)["rule"] == "window_empty") is pending
    return pending


@pytest.fixture(autouse=True)
def names(monkeypatch):
    for number, name in ((CARD, NAMES[A]), (UNKNOWN, "合成未知户"), (MASKED, "合成未知户"), *((part, "") for part in PARTS_OF_A), ("", "")):
        monkeypatch.setitem(NAMES, number, name)


@pytest.mark.parametrize("peer", ["", E], ids=["no other party", "another party"])
@pytest.mark.parametrize("amounts", [("3.00", "3.00"), ("3.00", "")], ids=["cancel out", "unread amount"])
def test_rows_of_another_booked_account_hold_nothing_open(client, make_case, peer, amounts):
    cid, anchor, _ = _step_beside(client, make_case, _waiting(D, peer, *amounts))
    assert not _open(client, cid, anchor)


@pytest.mark.parametrize("own,peer", [(A, E), (D, A), *((D, part) for part in PARTS_OF_A), ("", E), (UNKNOWN, E), (MASKED, E)],
                         ids=["own book", "names the account", *(f"may name it as {part}" for part in PARTS_OF_A), "no own number", "a number no ledger is booked under", "masked"])
def test_rows_that_may_be_of_the_account_hold_it_open(client, make_case, own, peer):
    cid, anchor, batch = _step_beside(client, make_case, _waiting(own, peer, "3.00", "3.00"))
    assert _open(client, cid, anchor)
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert _step(client, cid, anchor) == _UNTIL


def test_rows_under_a_card_of_the_account_hold_it_open(client, make_case):
    card = _carded(statement(A, ("2025-01-02 09:00:00", E, "出", "9.00")))
    cid, anchor, _ = _step_beside(client, make_case, _waiting(CARD, E, "3.00", "3.00"), booked=card)
    assert _open(client, cid, anchor)


def test_a_printed_balance_that_does_not_fit_leaves_no_row_out(client, make_case):
    """It may be the available balance, or that of another kind of account."""
    cid, anchor, _ = _step_beside(client, make_case, _waiting(A, C, "3.00", "3.00", balances=("7000.00", "9000.00")))
    assert _open(client, cid, anchor)


def test_rows_count_again_once_the_book_they_named_is_withdrawn(client, make_case):
    cid = make_case("SYN the book goes")
    anchor = _start(client, cid)
    book = imported(client, cid, _POSTED, "book.csv")["result"]["batch_id"]
    trace(client, cid, anchor)
    imported(client, cid, _waiting(D, "", "3.00", "3.00"), "waiting.csv")
    assert not _open(client, cid, anchor)
    client.delete(f"/api/batches/{book}", params={"case_id": cid}).raise_for_status()
    assert _open(client, cid, anchor)


@pytest.mark.parametrize("first", [True, False], ids=["book first", "waiting first"])
def test_rows_stop_counting_once_the_book_they_name_arrives(client, make_case, first):
    cid = make_case("SYN the book comes")
    anchor = _start(client, cid)
    trace(client, cid, anchor)
    files = [(_POSTED, "book.csv"), (_waiting(D, "", "3.00", "3.00"), "waiting.csv")]
    for content, name in files if first else files[::-1]:
        imported(client, cid, content, name)
    assert not _open(client, cid, anchor)


@pytest.mark.parametrize("sheet,opens", [
    ([["登录时间", "登录账号", "IP地址", "端口"], ["2026-05-19 10:30:00", D, "192.0.2.1", "8080"]], False),
    ([["本次查询结果仅供参考"], ["第 1 页"]], False),
    ([["编号", "对方", "本次数额"], ["1", C, "90.00"], ["2", C, "80.00"]], True),
    ([["办理时点", "备用一", "本次数额"], ["2026-05-19 10:30:00", C, "90.00"]], True)],
    ids=["log-ins", "a note", "amounts without a day", "may be postings"])
def test_an_unread_table_holds_open_only_if_it_may_list_postings(client, make_case, sheet, opens):
    from openpyxl import Workbook
    book, stream, cid = Workbook(), io.BytesIO(), make_case("SYN enclosed table")
    anchor = _start(client, cid)
    trace(client, cid, anchor)
    for line in _POSTED.decode().splitlines():
        book.active.append(line.split(","))
    other = book.create_sheet("附表")
    for line in sheet:
        other.append(line)
    book.save(stream)
    _load(client, cid, stream.getvalue(), "b.xlsx")
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid])[0]["n"]
    assert _open(client, cid, anchor) is opens


@pytest.mark.parametrize("side", ["self", "counter"])
def test_a_further_identity_column_that_names_the_account_counts(client, make_case, side):
    """A table may give one side several columns; the first is blank or names another."""
    cid, _, _ = _step_beside(client, make_case, _waiting(D, "", "3.00", "3.00"))
    [own] = db.q_raw("select distinct self_account from effective_flows where case_id=? and raw_self_account=?", [cid, A])
    asked = cid, own["self_account"], "CNY", datetime(2026, 5, 19, 9), datetime(2026, 5, 19, 11)
    assert not ledger_navigation.unposted_may_cancel(*asked)
    db.x("""update import_identity_cells set others_json=? where case_id=? and side=?""",
         [json.dumps([{"column": 11, "value": A, "kind": "account"}]), cid, side])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)  # As every write to a case does.
    assert ledger_navigation.unposted_may_cancel(*asked)


def test_a_number_with_hidden_digits_makes_no_book(client, make_case):
    cid = make_case("SYN hidden digits")
    _start(client, cid)
    assert len(ledger_navigation.written_books(cid)) == 1
    db.x("update flows set self_account='6222xxxx0009' where case_id=?", [cid])
    assert ledger_navigation.written_books(cid) == {}


def test_an_original_that_cannot_be_read_for_now_only_holds_the_step_open(client, make_case, monkeypatch):
    from app.services import imports, tracing
    from app.services.cases import ServiceError
    from app.services.decisions import unread_postings
    unreadable = True

    def source(*args, real=imports.get_source_file):
        if unreadable:
            raise ServiceError(503, "source_unreadable", "")
        return real(*args)
    monkeypatch.setattr(unread_postings.imports, "get_source_file", source)
    cid = make_case("SYN unreadable for now")
    anchor = _start(client, cid)
    trace(client, cid, anchor)
    from openpyxl import Workbook
    book, stream = Workbook(), io.BytesIO()
    for line in _POSTED.decode().splitlines():
        book.active.append(line.split(","))
    book.create_sheet("附表").append(["本次查询结果仅供参考"])
    book.save(stream)
    _load(client, cid, stream.getvalue(), "b.xlsx")
    ledger_navigation.read_unread_tables(cid)
    assert _open(client, cid, anchor)
    unreadable = False
    db.x("update trace_status set stale=true where case_id=?", [cid])
    assert tracing.refresh(cid)
    assert not _open(client, cid, anchor)
