"""The counter-account question needs the same payments the actual import would book."""
from decimal import Decimal

import pytest

from app import account_identity
from app.services import imports
from app.services.decisions import import_queue
from test_decisions_import_queue import models  # noqa: F401
from test_import_party_second_book import MADE, asked, book, meaning, preview, repreview, staged, table, reviewer  # noqa: F401


def _offered(case, view):
    questions, _ = import_queue.plan(case, view["import_id"], view)
    return [scope["second_book"] for _, _, _, scope, _ in questions if "second_book" in scope]


def test_second_book_compares_the_preview_in_its_printed_unit_and_currency(client, database, make_case, models):
    case = make_case("Other books are in yuan")
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.95)
    for party in range(3):
        book(client, case, MADE, party)
    assert account_identity.wait_idle(30)
    assert database.q_raw("select sum(amount) amount from flows where case_id=?", [case]) == [{"amount": Decimal("615.00")}]

    def matching(label, content, totals, expect):
        view = preview(client, case, content.encode(), filename=label + ".csv")
        assert view["table_summary"]["currency_totals"] == totals
        assert _offered(case, view) == ([{"rows": 6, "parties": 3, "silent": 0}] if expect else [])
        assert import_queue.settle(client.app, 30)
        answers = staged(client, case, view).raise_for_status().json()["decisions"]
        proposals = [item for item in answers if item["field"] == "counter_account" and item["status"] == "suggested"]
        assert [item["admission"] for item in proposals] == (["confirm_required"] if expect else [])

    raw = table(MADE).decode()
    matching("base", raw, {"CNY": "1266.00"}, True)
    matching("ten-thousands", raw.replace("交易金额", "交易金额(万元)"), {"CNY": "12660000.00"}, False)
    matching("hundredths", raw.replace("交易金额", "交易金额(分)"), {"CNY": "12.66"}, False)
    # The original book's 100 yuan is the same as 10,000 fen. A simple
    # refusal of every scaled table would lose all six valid matches.
    cents = table([(at, party, str(int(Decimal(value) * 100)), number) for at, party, value, number in MADE])
    matching("same-fen", cents.decode().replace("交易金额", "交易金额(分)"), {"CNY": "1266.00"}, True)
    no_code = raw.replace("币种", "其他").replace(",CNY,", ",,")
    matching("foreign", "币种：美元" + "," * 9 + "\n" + no_code, {"": "1266.00"}, False)
    matching("conflict", "币种：美元" + "," * 9 + "\n" + raw, {}, False)


def test_stored_day_marker_is_not_a_match_within_two_minutes_of_midnight(client, make_case, models):
    case = make_case("Credits in the afternoon")
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.95)
    afternoon = [(at[:10] + " 15时", *rest) for at, *rest in MADE]
    for party in range(3):
        book(client, case, afternoon, party)
    view, questions = asked(client, case, [(at[:10] + " 00:01:00", *rest) for at, *rest in MADE], ())
    assert not questions
    assert import_queue.settle(client.app, 30)
    assert not [item for item in staged(client, case, view).raise_for_status().json()["decisions"]
                if item["field"] == "counter_account" and item["status"] == "suggested"]


@pytest.mark.parametrize("changed", [False, True])
def test_missing_or_replaced_original_vetoes_confirmation(client, database, make_case, models, changed):
    case = make_case("Lost supporting statement")
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.95)
    batches = [book(client, case, MADE, party) for party in range(3)]
    view, claims = asked(client, case, MADE, ())
    assert claims and import_queue.settle(client.app, 30)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    [operation] = database.q_raw("select source_id from import_source_operations where case_id=? and batch_id=? and active",
                                 [case, batches[0]])
    source = operation["source_id"]
    path = imports._path(source, ".csv")
    original = client.get(f"/api/v1/cases/{case}/sources/{source}/file").raise_for_status().content
    assert path.is_file() and not path.is_symlink() and path.read_bytes() == original and b"SYNB2026000077" in original
    aside = path.with_suffix(".preserved")
    assert not aside.exists()
    path.rename(aside)
    try:
        if changed:
            with path.open("xb") as f:
                f.write(original.replace(b"SYNB2026000077", b"SYNB2026000078"))
        assert not _offered(case, view)
        result = repreview(client, case, view, column_decisions=[
            {"receipt_id": decision["position"], "confirmed_by_user": True}])
        assert result.status_code == 422 and result.json()["error"]["code"] == "column_decision_unproven"
    finally:
        if changed and path.exists():
            path.unlink()
        aside.rename(path)
    assert path.read_bytes() == original
    assert _offered(case, view) == [{"rows": 6, "parties": 3, "silent": 0}]
    assert database.q_raw("select count(*) n from flows where case_id=?", [case]) == [{"n": 6}]
