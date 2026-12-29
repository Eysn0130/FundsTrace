"""Who paid and who is asked for stay as the call and the question say. Synthetic books."""
import pytest

from test_canvas_hours import answer, books, results  # noqa: F401
from test_canvas_query import desktop  # noqa: F401


@pytest.fixture
def money(books):  # noqa: F811
    from app.services.canvas_flows import MONEY
    return {side: words for words, side in MONEY.items()}


def ways(shown, column):
    """The names in one column of the listed payments and the sums."""
    return {line.split(" | ")[column] for line in shown.splitlines() if line.startswith("| 2026-")}


@pytest.mark.parametrize("side, column", [("payer", 1), ("payee", 2)])
def test_a_piece_of_a_name_keeps_to_the_own_side(answer, money, side, column):  # noqa: F811
    # 测试 is in the own holder's name and in every other side's.
    shown = answer("把测试的流水列出来", {side: "测试", "money": money[side], "order": "时间从早到晚", "limit": 30})
    assert ways(shown, column) == {"测试林一"}, shown
    assert f"{'付款方' if side == 'payer' else '收款方'}：测试林一" in results(shown)[0]


@pytest.mark.parametrize("side, other, column", [("payer", "payee", 1), ("payee", "payer", 2)])
def test_a_piece_of_a_name_on_the_other_side_keeps_the_direction(answer, money, side, other, column):  # noqa: F811
    for given in ({}, {side: "本方"}):
        shown = answer("把测试的流水列出来", {other: "测试", "money": money[side], "order": "时间从早到晚", "limit": 30, **given})
        assert ways(shown, column) == {"测试林一"} and "：本方" in results(shown)[0], shown


@pytest.mark.parametrize("given, title", [({"payer": "林一"}, "付款方：林一"), ({"payer": "测试林一"}, "付款方：测试林一"), ({"payee": "周二"}, "付款方：本方；收款方：周二")])
def test_a_name_that_fits_one_side_only_is_read_as_before(answer, money, given, title):  # noqa: F811
    assert title in results(answer("把他的付款列出来", {**given, "money": money["payer"]}))[0]


def test_a_name_cut_in_two_is_put_together(answer, money):  # noqa: F811
    paid = {"money": money["payer"]}
    cut = {"payer": "测试", "payee": "王五", **paid}
    for searches in ([cut], [cut, {"payer": "测试", **paid}], [{**cut, "payer": "王五", "payee": "测试"}, {"party": "测试"}]):
        shown = answer("他有没有给测试王五转过钱？", *searches)
        assert "没有出现“测试王五”" in shown and "| 2026-" not in shown and not results(shown.replace("**没有", "")), shown


@pytest.mark.parametrize("question, searches, listed", [
    ("他有没有给测试周二转过钱？", [{"payer": "测试林一", "payee": "周二"}], "5,000.00"),  # There is one of that name.
    ("他给测试周二、王五转过钱吗？", [{"payee": "测试周二"}, {"payee": "王五"}], "5,000.00"),
    ("他给王五转过钱吗？那测试周二呢？", [{"payee": "王五"}, {"payee": "测试周二"}], "5,000.00")])
def test_two_people_stay_two(answer, question, searches, listed):  # noqa: F811
    assert listed in answer(question, *searches)


def test_the_first_of_two_things_is_not_turned_to_the_person_of_the_second(answer):  # noqa: F811
    question, searches = "超过三万的收款和付给测试周二的钱", [{"payee": "本方", "over": "30000"}, {"payer": "本方", "payee": "测试周二"}]
    for order in (searches, searches[::-1]):
        shown = answer(question, *order)
        assert "88,000.00" in shown and "8,450.75" in shown and len(results(shown)) == 2, shown
