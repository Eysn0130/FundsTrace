"""The same original through a frozen preview, a new reading and a return to the old receipt."""
import json

import pytest

from app import table_structure_reading as structure
from app.services import imports, upgrade_reread
from test_cross_source_support import cold_reopen
from test_rows_that_state_no_payment import HEAD, OTHER, OWN, PARTY, ROWS, asked, book, booked, csv_of, line
from test_table_structure_reading import complete, preview
from test_upgrade_reread import facts, load, revert_current, status


def _row(at, way, amount, balance, name="虚构公司"):
    return [OWN, "2024-03-" + at, amount, way, PARTY if name else "", name, balance, ""]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("wrong", ["opening", "close", "neither"])
def test_only_the_previous_close_and_next_opening_can_clear_a_question(book, reverse, wrong):
    # The two credits and one debit are possible in the order +77, -77, +77 from zero.
    # An intermediate 0 on the previous day or 77 on the next cannot establish that order.
    rows = [_row("07 08:00:00", "出", "12.00", "0.00")]
    if wrong == "close":
        rows.append(_row("07 09:00:00", "进", "77.00", "77.00"))
    rows.extend([_row("08", "进", "77.00", "77.00"), _row("08", "进", "77.00", "77.00", ""),
                 _row("08", "出", "77.00", "0.00")])
    if wrong == "opening":
        rows.append(_row("09 09:00:00", "进", "77.00", "77.00"))
    rows.append(_row("09 10:00:00", "进", "50.00", "127.00"))
    if reverse:
        rows.reverse()
    number = next(i for i, row in enumerate(rows, 2) if not row[4])
    counts, waits, records = book(rows)
    assert len(counts) == len(rows) and not waits
    assert asked(records) == ({} if wrong == "neither" else {number: "status"})


def test_a_cut_day_cannot_clear_the_status_of_a_row(book, monkeypatch):
    from app import table_import
    monkeypatch.setattr(table_import, "_DAY_ROWS", 2)
    rows = [_row("08", "进", "77.00", "77.00"), _row("08", "进", "77.00", "77.00", ""),
            _row("08", "出", "77.00", "0.00"), _row("09", "进", "50.00", "127.00"),
            _row("09", "进", "10.00", "137.00")]
    counts, waits, records = book(rows)
    assert len(counts) == 5 and not waits and asked(records) == {3: "status"}


def _former(patch):
    patch.setattr(structure, "VERSION", 25)
    patch.setattr(structure, "POLICY", "table-structure-reading-v25")
    patch.setattr(structure, "ask_balance_lookalikes", lambda: False)
    patch.setitem(imports._READING_GATES, structure.RECEIPT_KEY, (25, structure.REPREVIEW))
    from app.services import import_posting_overlap as matching
    patch.setattr(matching, "POSTING_IDENTITY_VERSION", 20)
    patch.setattr(matching, "POSTING_IDENTITY_READING", "posting-identity-v20+unmapped-source-reference-v5")
    patch.setattr(upgrade_reread, "REREAD_GENERATION", 96)


def _blob():
    return csv_of(HEAD, *ROWS, line(9, "5310.00", "5310.00", ""))


@pytest.mark.parametrize("cached", [True, False])
def test_old_ready_session_requires_a_fresh_preview(client, database, make_case, monkeypatch, cached):
    from app import import_preview_cache
    cid = make_case()
    with monkeypatch.context() as former:
        _former(former)
        view = preview(client, cid, _blob(), "payments.csv")
    [request] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    assert json.loads(request["request_json"])["_readings"]["table_structure"] == 25
    assert view["stats"]["ok"] == 3
    if not cached:
        import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", structure.REPREVIEW, True)
    assert booked(database, cid) == ({}, {})
    load(client, cid, _blob(), "payments.csv")
    assert sorted(booked(database, cid)[0]) == [2, 3, 4, 5]


def test_p5_keeps_the_old_receipt_and_restores_the_old_rows(client, database, make_case, monkeypatch):
    cid = make_case()
    with monkeypatch.context() as former:
        _former(former)
        session = load(client, cid, _blob())
    before = facts(database, cid)
    assert list(booked(database, cid)[1]) == [5]
    def receipt():
        return database.q_raw("select result_json from import_sessions where import_id=?", [session])
    original = receipt()
    assert "table-structure-reading-v25" in original[0]["result_json"]
    assert "posting-identity-v20+" in original[0]["result_json"]
    cold_reopen(database)
    upgrade_reread.run_pending()
    current = status(client, cid)
    assert sorted(booked(database, cid)[0]) == [2, 3, 4, 5]
    assert (current["summary"]["added"], current["summary"]["removed"]) == (1, 0)
    assert current["summary"]["by_currency"][0]["added_amount"] == "5310.00"
    assert original == receipt()
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    assert facts(database, cid) == before and original == receipt()
    assert upgrade_reread.run_pending()["reread"] == 0


def test_a_currency_question_cannot_displace_a_repeated_balance_question(book):
    rows = [[*row, "SYN-UNREAD"] for row in [*ROWS, line(9, "5310.00", "5310.00", "")]]
    counted, waits, records = book(rows, head=[*HEAD, "币种"])
    assert len(counted) == 4 and not waits
    assert asked(records) == {2: "currency", 5: "status"}


def test_a_fee_waiver_is_not_a_kind_of_posting(book):
    counted, waits, records = book([*ROWS, line(9, "5310.00", "5310.00", "免手续费")])
    assert len(counted) == 4 and not waits and asked(records) == {5: "status"}


@pytest.mark.parametrize("which", ["blank", "format", "padding"])
def test_balance_status_depends_on_the_same_ledger_only(book, which):
    anonymous = _row("08", "进", "77.00", "77.00", "")
    first = _row("08", "进", "77.00", "77" if which == "format" else "77.00")
    rows = [anonymous, [""] * 8, first] if which == "blank" else [first, anonymous]
    if which == "padding":
        rows.extend([_row("08", "出", "77.00", "0.00"), _row("09", "进", "50.00", "127.00")])
        rows.extend([[OTHER, *_row("11", "进", "1.00", str(i + 1))[1:]] for i in range(210)])
    counts, waits, records = book(rows)
    assert not waits
    assert asked(records) == {"blank": {2: "status"}, "format": {3: "status"}, "padding": {}}[which]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("currency", [False, True])
def test_interleaved_accounts(book, reverse, currency):
    first = _row("08", "进", "77.00", "77.00", "")
    second = _row("08", "进", "77.00", "77.00")
    other = _row("08", "进", "6.00", "6.00")
    if not currency:
        other[0] = OTHER
    rows = [[*first, "CNY"], [*other, "USD" if currency else "CNY"], [*second, "CNY"]]
    counted, waits, records = book(rows[::-1] if reverse else rows, head=[*HEAD, "币种"])
    assert len(counted) == 3 and not waits and asked(records) == {4 if reverse else 2: "status"}


@pytest.mark.parametrize("reverse", [False, True])
def test_heading_cannot_hide_the_previous_close(book, reverse):
    rows = [_row("07", "进", "77.00", "77.00"), HEAD,
            _row("08", "出", "77.00", "0.00"), _row("08", "进", "77.00", "77.00"),
            _row("08", "进", "77.00", "77.00", ""), _row("09", "进", "50.00", "127.00")]
    if reverse:
        rows.reverse()
    number = next(i for i, row in enumerate(rows, 2) if not row[4])
    counted, waits, records = book(rows)
    assert len(counted) == 5 and not waits and asked(records) == {number: "status"}


@pytest.mark.parametrize("reverse", [False, True])
def test_anonymous_across_repeated_heading(book, reverse):
    rows = [_row("08", "进", "77.00", "77.00", ""), HEAD, _row("08", "进", "77.00", "77.00")]
    counted, waits, records = book(rows[::-1] if reverse else rows)
    assert len(counted) == 2 and not waits and asked(records) == {4 if reverse else 2: "status"}
