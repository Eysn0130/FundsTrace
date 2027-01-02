"""The amount called confirmed must survive every still-permitted answer."""

from decimal import Decimal

import pytest

from app import confirmed_totals, same_side_pairs
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _import, _table
from test_mirror_pending_groups import export_import
from test_posting_prints import CARD, HEAD, SECOND, THIRD, carried, ledger, load
from test_same_side_pending import _numbered


def totals(client, case):
    result = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    split = result["certainty"]
    assert split["state"] == "settled"

    def amount(part):
        [row] = part["amount_totals"]
        assert row["currency"] == "CNY"
        return Decimal(row["amount"])

    assert amount(result) == amount(split["confirmed"]) + amount(split["open"])
    assert result["flows"] == split["confirmed"]["cnt"] + split["open"]["cnt"]
    return result["flows"], amount(result), split["confirmed"]["cnt"], amount(split["confirmed"])


def answer(client, case, group, pair, verdict):
    revision = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()["analysis_revision"]
    client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
        "group_key": group["group_key"], "verdict": verdict, "analysis_revision": revision,
        "member_ids": pair, "scope": "pair"}).raise_for_status()


def three_listings(client, make_case, holder):
    # Three cards list the same six payments (10, 11, ..., 15). No balance is given.
    case = make_case()
    rows = [row for card, name in ((CARD, "合成甲"), (SECOND, holder), (THIRD, "合成甲"))
            for row in ledger(6, 交易卡号=card, 交易后余额="", 户名=name)]
    [upload] = carried("csv", [(HEAD, rows)])
    load(client, case, upload)
    return case


@pytest.mark.parametrize("choice", [0, 1])
def test_two_live_answers_can_make_three_listings_one(client, make_case, choice):
    case = three_listings(client, make_case, "合成丙")
    assert totals(client, case) == (18, 225, 6, 75)
    groups = same_side_pairs.undecided_groups(int(case))
    assert len(groups) == 6 and all(len(group["open_pairs"]) == 2 for group in groups)
    # No third question or fold has been invented. Resolve one set through the real endpoint.
    group = groups[0]
    left, right = (set(map(int, edge)) for edge in group["open_pairs"])
    assert len(left & right) == 1
    questions = confirmed_totals.questions(int(case))
    # Filtering out the common record does not prove the two remaining rows distinct.
    endpoints = {questions.fact_of[flow] for flow in left ^ right}
    value = questions.money[min(endpoints)][1]
    assert questions.open_part(endpoints) == {"CNY": (1, value)}
    assert questions.open_part({min(endpoints)}) == {}
    answer(client, case, group, group["open_pairs"][choice], "same")
    assert totals(client, case)[2:] == (6, 75)
    [remaining] = [item for item in same_side_pairs.undecided_groups(int(case))
                   if item["group_key"] == group["group_key"]]
    [last] = remaining["open_pairs"]
    answer(client, case, remaining, last, "same")
    assert totals(client, case) == (16, 225 - 2 * value, 6, 75)
    answer(client, case, remaining, last, "open")
    restored = totals(client, case)
    assert restored == (17, 225 - value, 6, 75)
    _, reopened = export_import(client, case)
    assert totals(client, reopened) == restored


def test_explicit_separation_survives_an_open_path(client, make_case):
    case = three_listings(client, make_case, "合成甲")
    assert totals(client, case) == (18, 225, 6, 75)
    group = same_side_pairs.undecided_groups(int(case))[0]
    assert len(group["open_pairs"]) == 3
    pair = group["open_pairs"][0]
    answer(client, case, group, pair, "separate")
    count, total, certain, money = totals(client, case)
    assert (count, total, certain) == (18, 225, 7)
    questions = confirmed_totals.questions(int(case))
    endpoints = {questions.fact_of[int(flow)] for flow in pair}
    assert money == 75 + questions.money[min(endpoints)][1]
    assert questions.open_part(endpoints) == {}
    answer(client, case, group, pair, "open")
    assert totals(client, case) == (18, 225, 6, 75)


def test_one_missing_reference_cannot_join_two_distinct_instructions(client, make_case):
    case = make_case()
    for name, data in [("U.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv")),
                       ("A.csv", _numbered(("SYN-A1",))), ("B.csv", _numbered(("SYN-A2",)))]:
        _import(client, case, name, data)
    assert totals(client, case) == (3, 300, 2, 200)
    [group] = same_side_pairs.undecided_groups(int(case))
    assert len(group["open_pairs"]) == 2


def test_indirect_candidates_do_not_span_disjoint_components_or_duplicate_direct_pairs():
    links = [(1, 2), (2, 3), (4, 5), (5, 6), (6, 4), (7, 8), (9, 10), (10, 11), (11, 12)]
    assert sorted(same_side_pairs._indirect_candidates(links)) == [(1, 3), (9, 11), (9, 12), (10, 12)]


def test_complete_pairs_and_oversized_blocks_need_no_new_case_read(monkeypatch):
    def unexpected(_case_id):
        pytest.fail("no missing edge calls for an identity check")

    monkeypatch.setattr(same_side_pairs, "_groups", unexpected)
    pending = [{"open_pairs": None}, {"open_pairs": [["1", "2"]]},
               {"open_pairs": [["4", "5"], ["4", "6"], ["5", "6"]]}]
    assert list(same_side_pairs.indirect_amount_overlaps(1, pending)) == []


def test_fee_under_two_account_numbers_does_not_enter_a_writer_during_totals(
        client, database, make_case, monkeypatch):
    from test_cross_source_support import _fee_case, _fee_files
    import test_cross_source_support as example

    for field in ("HEADERS", "CSV_HEADERS"):
        monkeypatch.setattr(example, field, ["本方户名" if h == "姓名(查询条件)" else h
                                           for h in getattr(example, field)])
    case, _ = _fee_case(client, make_case, _fee_files(), (0, 1))
    original = database.import_transaction

    def checked(*args, **kwargs):
        assert not database.in_read_snapshot()
        return original(*args, **kwargs)

    monkeypatch.setattr(database, "import_transaction", checked)
    # The other printed payment reference rules out one of the hypothetical joins.
    assert totals(client, case) == (5, Decimal("111.50"), 4, Decimal("111.00"))


def test_identity_comparison_never_uses_a_writer_to_escape_a_read_snapshot(database, make_case):
    from app import account_identity

    case = make_case()
    with database.read_snapshot():
        assert database.in_read_snapshot()
        assert account_identity._query("select cast(? as integer) as n", [case]) == [{"n": int(case)}]
        with pytest.raises(RuntimeError, match="Only one SELECT"):
            account_identity._query("select 1; select 2")
