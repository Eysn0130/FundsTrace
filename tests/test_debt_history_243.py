"""A registered loan keeps its original facts across old readings, re-read and return."""
from decimal import Decimal
import io

import pytest

from app import importer, table_amount_sign as sign, table_import
from app.services import imports, upgrade_reread
from test_api_v1 import poll
from test_confirmed_totals import shown
from test_cross_source_support import register, withdraw
from test_debt_direction_243 import examine, ledger, profile, reopen, statement
from test_owed_tables import OWN
from test_row_direction_answer import source
from test_separate_balance_books_202 import HEAD, OTHER, WAGES
from test_table_question_answers import _debt
from test_table_structure_reading import lines
from test_upgrade_reread import check_batch_switch, facts, revert_current


def wage_and_loan(signed=False, flags=True):
    # The original loan ticket pairs a 90,000.00 wage account with a separate
    # 9,000.00 opening debt under the same physical heading.
    def book(rows, stated):
        return [[account, when, text, amount if signed else amount.lstrip("-"), left,
                 ("收入" if Decimal(amount) > 0 else "支出") if stated else "", "CNY"]
                for account, when, text, amount, left in rows]
    return (book(_debt(OWN, 3, "90000", owed=False, moves=WAGES), flags),
            book(_debt(OTHER, 4, "9000", owed=True), False))


def test_the_loan_alone_and_on_either_side_of_wages():
    for signed in (True, False):
        for flags in (True, False):
            wages, loan = wage_and_loan(signed, flags)
            for rows in (loan, wages + loan, loan + wages):
                records, posted = examine([HEAD, *rows])
                original = [n for n, row in enumerate(rows, 2) if row[0] == OTHER]
                eligible = original if signed else original[1:]
                assert posted.keys() & set(original) == set(eligible)
                assert len(eligible) == (10 if signed else 9)
                assert sum(posted[n]["amount"] for n in eligible) == Decimal("2033.70" if signed else "1533.60")
                for n in eligible:
                    d = records[n][1]
                    assert (sign.QUESTION in d) == (n == eligible[0])
                    assert d.get(sign.DIRECTION_ASKED_BY) == (None if n == eligible[0] else str(eligible[0]))


def previous_reading(old):
    old.setattr(imports, "AMOUNT_SIGN_READING", 31)
    old.setitem(imports._READING_GATES, "amount_sign", (31, sign.REPREVIEW))
    old.setattr(upgrade_reread, "REREAD_GENERATION", 124)
    old.setattr(sign, "VERSION", 31)
    old.setattr(sign, "READING", "amount-sign-reading-v31")


@pytest.mark.parametrize("version", [29, 30, 31, 32, True, None])
def test_old_requests_keep_their_own_interpretation_and_label(version):
    request = {imports.READINGS_KEY: {**imports._current_readings(), "amount_sign": version}}
    reading = sign.session_read(request)
    wages, loan = wage_and_loan()
    plan = table_import.parse(io.BytesIO(lines(HEAD, *wages, *loan)), suffix=".csv", _source_name="loan.csv",
                              _structure_reading=True, _auto_event_profile=True, _amount_sign=reading)
    labels = table_import.source_readings(plan)
    if version in (29, 31, 32):
        assert type(reading) is int and reading == version
        assert labels["amount_sign"] == f"amount-sign-reading-v{version}"
    else:
        # Historical v30 receipts remain readable. The frozen session path
        # already disabled v30, unknown versions and non-integer markers.
        assert reading is False and "amount_sign" not in labels
        assert importer.valid_readings({**labels, "amount_sign": "amount-sign-reading-v30"})
    assert importer.valid_readings(labels)
    assert len(plan["rows"]) == 14
    if version == 32:
        # Five wages and nine supported debt movements. The unsigned
        # opener is a question of its own beside the first supported step.
        assert [r["source_row"] for r in plan["records"] if r["disposition"] == "accepted"] == [
            *range(2, 7), *range(8, 17)]
        assert [r["source_row"] for r in plan["records"] if sign.QUESTION in r["details"]] == [7, 8]
        assert {r["source_row"]: r["details"][sign.DIRECTION_ASKED_BY] for r in plan["records"]
                if sign.DIRECTION_ASKED_BY in r["details"]} == dict.fromkeys(range(9, 17), "8")
        return
    assert not any(sign.QUESTION in r["details"] or sign.DIRECTION_ASKED_BY in r["details"]
                   for r in plan["records"] if r["disposition"] == "accepted")


def test_old_card_actions_and_unsupported_opener_replay_without_silent_repair():
    old, _ = examine(statement(), reading=31)
    assert {n for n in range(3, 15) if old[n][1].get(sign.DIRECTION_ASKED_BY)} == {4, 5, 7, 8, 10, 11, 13, 14}
    assert len(examine(statement(title="银行卡"), reading=31)[1]) == 12
    assert len(examine(statement(title="银行卡"))[1]) == 11
    assert examine(statement("交易后金额"), reading=31)[1][3]["balance"] == Decimal("79900.00")
    assert examine(statement("交易后金额"))[1][3]["balance"] is None


def test_a_changed_loan_preview_requires_a_fresh_confirmation(client, database, make_case, monkeypatch):
    case = int(make_case("Synthetic stale loan preview"))
    base = f"/api/v1/cases/{case}/imports"
    wages, loan = wage_and_loan()
    with monkeypatch.context() as old:
        previous_reading(old)
        view = client.post(base + "/preview", files={"file": ("loan.csv", lines(HEAD, *wages, *loan))}).raise_for_status().json()
    client.post(base + "/" + view["import_id"] + "/commit", json={
        "mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
        "ready_revision": view["ready_evidence"]["revision"]}).raise_for_status()
    job = poll(client, case, view["import_id"])
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", sign.REPREVIEW, True)
    assert not ledger(database, case) and not database.q_raw("select id from flows where case_id=?", [case])


def test_loan_reread_preserves_batch_and_returns_to_frozen_reading(client, database, make_case, monkeypatch):
    case = int(make_case("Synthetic loan re-read"))
    wages, loan = wage_and_loan()
    raw = lines(HEAD, *wages, *loan)
    with monkeypatch.context() as old:
        previous_reading(old)
        registered = register(client, case, ("loan.csv", raw))
        reopen(database)
    sid = registered["source_id"]
    original = facts(database, case), ledger(database, case)
    frozen = imports.progress(case, sid)["result"]
    assert frozen["readings"]["amount_sign"] == "amount-sign-reading-v31"
    assert shown(profile(client, case, OTHER)["certainty"]) == (9, "1533.60", 0, "0.00")
    assert upgrade_reread.run_pending()["reread"] == 1
    reopen(database)
    now = source(database, case)
    receipt = imports.progress(case, now)["result"]
    # The old batch is preserved in history and becomes live again only on return.
    assert now != sid and receipt["batch_id"] != registered["batch_id"]
    check_batch_switch(client, database, case, receipt, frozen)
    assert receipt["readings"]["amount_sign"] == sign.READING
    assert imports.progress(case, sid)["result"]["readings"] == frozen["readings"]
    assert shown(profile(client, case, OTHER)["certainty"]) == (0, "0.00", 9, "1533.60")
    assert shown(profile(client, case, OWN)["certainty"]) == (5, "24166.55", 0, "0.00")
    assert len(facts(database, case)["flows"]) == 14
    assert client.get(f"/api/v1/cases/{case}/sources/{now}/file").raise_for_status().content == raw
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    reopen(database)
    assert source(database, case) == sid
    assert (facts(database, case), ledger(database, case)) == original
    assert imports.progress(case, sid)["result"] == frozen
    check_batch_switch(client, database, case, frozen, receipt, returned=True)
    assert shown(profile(client, case, OTHER)["certainty"]) == (9, "1533.60", 0, "0.00")
    assert upgrade_reread.run_pending()["reread"] == 0
    assert withdraw(client, case, registered) == 200
    reopen(database)
    assert not ledger(database, case)


def test_an_upgrade_that_loses_the_generic_opener_keeps_the_old_book_for_review(client, database, make_case, monkeypatch):
    from test_upgrade_reread import status
    case = int(make_case("Synthetic card needing review"))
    raw = lines(*statement(title="银行卡"))
    with monkeypatch.context() as old:
        previous_reading(old)
        registered = register(client, case, ("generic.csv", raw))
        reopen(database)
    sid = registered["source_id"]
    before = facts(database, case), ledger(database, case)
    assert len(before[0]["flows"]) == 12
    assert upgrade_reread.run_pending()["reread"] == 1
    reopen(database)
    assert source(database, case) == sid
    assert (facts(database, case), ledger(database, case)) == before
    [review] = status(client, case)["needs_review"]
    assert review["filename"] == "generic.csv" and review["reason"] == "reread_loses_payments"
    assert imports.progress(case, sid)["result"]["readings"]["amount_sign"] == "amount-sign-reading-v31"


@pytest.mark.parametrize("newest", [True, False])
@pytest.mark.parametrize("signed", [True, False])
def test_frozen_grouping_on_a_page_without_an_explicit_credit_title(newest, signed):
    import json
    from test_owed_tables import CARD, DEBT, _rows
    book = [["交易明细"], [f"账号：{OWN}"], ["交易日", "摘要", "金额", "余额"],
            *_rows(CARD, DEBT, "1200.00", signed, newest)]
    old, posted = examine(book, reading=31)
    assert not posted
    assert [json.loads(old[n][1][sign.OPEN_ROW]).get("again") for n in range(4, 14)] == [None] + [4] * 9
    now, posted = examine(book)
    assert not posted
    assert all("again" not in json.loads(now[n][1][sign.OPEN_ROW]) for n in range(4, 14))
    unsupported = set() if signed else {13 if newest else 4}
    movements = set(range(4, 14)) - unsupported
    assert {n: now[n][1].get(sign.DIRECTION_ASKED_BY) for n in range(4, 14)} == {
        n: str(min(movements)) if n in movements and n != min(movements) else None for n in range(4, 14)}


@pytest.mark.parametrize("packed", [False, True])
def test_frozen_v31_preview_keeps_identical_reversal_endpoints(client, database, make_case, monkeypatch, packed):
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen, funds
    from test_review_direction_fixes import _commit, _zip
    from test_table_structure_reading import records
    from test_two_ended_reversal_167 import _csv, _originals

    raw = _csv(_originals())
    name, payload = ("records.zip", _zip("pair.csv", raw)) if packed else ("pair.csv", raw)

    def commit(case, view):
        job = _commit(client, case, view)
        assert (job["stage"], job.get("error_code")) == ("done", None)
        cold_reopen(database)
        assert funds(client, case) == (0, [])
        rows = records(client, case, view)
        return [(r["source_row"], r["reason_code"], r["details"]["reversal_pair_row"],
                 r["details"]["reversal_endpoints"]) for r in rows]

    first, new, waiting = [make_case(f"Synthetic {k} paired reader") for k in ("prior", "current", "waiting")]
    with monkeypatch.context() as old:
        previous_reading(old)
        old.setattr(imports, "AMOUNT_SIGN_READING", True)
        prior = commit(first, preview(client, first, payload, filename=name))
        frozen = preview(client, waiting, payload, filename=name)
    current = commit(new, preview(client, new, payload, filename=name))
    assert [(pos, code, pair) for pos, code, pair, _ in prior] == [(2, "reversal_pair", "3"), (3, "reversal_pair", "2")]
    assert current == prior
    assert commit(waiting, frozen) == prior


@pytest.mark.parametrize("event", [False, True])
@pytest.mark.parametrize("version", [32, 33, 34, 35, 36, True])
@pytest.mark.parametrize("reading,retry", [(29, 6), (31, 3), (31, 4), (31, 5), (31, 6), (32, 6), (True, 6)])
def test_replayed_endpoint_authority_stays_in_its_registered_profiles(event, version, reading, retry):
    from test_two_ended_reversal_167 import _csv, _originals
    from app import table_import, table_amount_sign

    raw = _csv(_originals())
    plan = table_import.parse(raw, suffix=".csv", _structure_reading=version, _auto_event_profile=event,
                              _amount_sign=reading, _return_interval=retry)
    assert (plan["profile"] == table_import.VOUCHER_REFERENCE_EVIDENCE_PROFILE) is event
    eligible = version != 32 and reading != 29 and retry >= 4
    assert [(r["source_row"], r["reason_code"], table_amount_sign.ENDS_FIELD in r["details"])
            for r in plan["records"]] == [(2, "reversal_pair", eligible), (3, "reversal_pair", eligible)]
    assert not plan["rows"]


def test_uncached_event_pair_must_prove_its_own_decoder(client, database, make_case, monkeypatch):
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen, funds
    from test_review_direction_fixes import _commit
    from test_repayment_lifecycle import receipt as active_reading
    from test_two_ended_reversal_167 import _csv, _originals
    from app import import_preview_cache

    raw = _csv(_originals())
    case = make_case("Synthetic event whose preview cache was lost")
    view = preview(client, case, raw, filename="pair.csv")
    import_preview_cache.discard(view["import_id"])
    job = _commit(client, case, view)
    assert (job["stage"], job.get("error_code")) == ("done", None)
    cold_reopen(database)
    assert funds(client, case) == (0, [])
    readings = active_reading(database, case)
    assert "table_structure" not in readings
    assert readings["table_decoding"] == table_import.VOUCHER_REFERENCE_PROFILE

    # If selection no longer agrees, do not assume the decoder just
    # because the earlier upload selected the evidence profile.
    changed = make_case("Synthetic selection disagreement")
    stale = preview(client, changed, raw, filename="pair.csv")
    import_preview_cache.discard(stale["import_id"])
    selector = table_import._declared_table_layouts

    def disagree(*args, **kwargs):
        _, *remaining = selector(*args, **kwargs)
        return (False, *remaining)

    monkeypatch.setattr(table_import, "_declared_table_layouts", disagree)
    blocked = _commit(client, changed, stale)
    assert blocked["stage"] == "error"
    assert not database.q_raw("select * from import_sources where case_id=?", [changed])
    assert funds(client, changed) == (0, [])
