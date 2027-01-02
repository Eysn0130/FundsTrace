"""A question about one named person is answered for that person first. Synthetic books.

The cases, `N` the name asked for:
  a piece of N, in any field, with or without a payer      searched as N
  a piece that is N without its 有限公司, or finds the same   left as it is
  a piece that is a name of the books, and N is not        N first, as not found, then that one by its own name
  no search for N alone, without another condition         the program makes it
  N searched, and others or everybody too                  only what is about N is shown, the direction asked for first
  N may be two names, or another one searched may be N     left as it is
  the question asks for others, or for more than this       left as it is
"""
from itertools import permutations

import pytest

from app import analysis_snapshot
from app.services import canvas_named, case_database
from test_canvas_hours import answer, books, results  # noqa: F401
from test_canvas_query import desktop  # noqa: F401
from test_canvas_questions import SECOND_OWN
from test_event_import import csv_rows
from test_folder_evidence import accepted

ASKED = "他有没有给测试王五转过钱？"
GONE = "本案流水里没有出现“测试王五”。"
OTHER = {"payee": "测试吴三"}


def opens(shown, words):
    # What was not used of the question, or read by the program alone, is said before.
    return words in [one for one in shown.split("\n\n") if not one.startswith("注意：") and "模型没有按同样的条件查过" not in one][0]


@pytest.mark.parametrize("piece", [
    {"payee": "王五"}, {"payer": "王五"}, {"party": "王五"}, {"payer": "测试"}, {"payee": "测试"}, {"party": "测试"}, {"payer": "测试", "payee": "王五"},
    {"payer": "本方", "payee": "王五"}, {"payer": "测试林一", "payee": "王五"}, {"payee": "王五", "money": "本方付出，别人收了本方的钱"}, {"payee": "测试王五"}])
def test_a_piece_of_the_name_is_searched_as_the_name(answer, piece):  # noqa: F811
    for more in ([], [OTHER], [{}], [{"payee": "本方"}], [{"by": "对方"}, OTHER]):
        for searches in ([piece, *more], [*more, piece]):
            shown = answer(ASKED, *searches)
            assert opens(shown, "没有查到") and "测试王五" in shown.split("\n\n")[0] and GONE in shown, (searches, shown)
            assert "| 2026-" not in shown and "测试吴三" not in shown and "没有列出" not in shown and "合计" not in shown, (searches, shown)


@pytest.mark.parametrize("searches", [[OTHER], [{}], [{"payee": "本方"}], [{}, {"by": "对方"}, OTHER]])
def test_where_the_name_was_not_searched_the_program_does(answer, searches):  # noqa: F811
    shown = answer(ASKED, *searches)
    assert opens(shown, "没有查到") and GONE in shown and "| 2026-" not in shown, shown


def test_what_was_paid_to_the_person_is_shown_alone(answer):  # noqa: F811
    for searches in ([{"payee": "测试周二"}, OTHER], [OTHER, {"payee": "周二"}], [{}, OTHER], [{"payee": "6230000000000023"}, {}]):
        shown = answer("他有没有给测试周二转过钱？", *searches)
        assert "8,450.75" in shown and "600.00" not in shown and "41,200.00" not in shown and "测试吴三" not in shown, (searches, shown)


def test_both_directions_of_the_person_stay(answer):  # noqa: F811
    paid, got = {"payer": "本方", "payee": "测试周二"}, {"payer": "测试周二", "payee": "本方"}
    for question, first in (("他有没有给测试周二转过钱？", "收款方：测试周二"), ("测试周二有没有给他转过钱？", "付款方：测试周二")):
        for searches in permutations([paid, got]):
            shown = answer(question, *searches)
            assert len(results(shown)) == 2 and first in results(shown)[0], shown
    # What was asked for comes first, also where there is none of it.
    for searches in permutations([{"payer": "青石建材", "payee": "本方"}, {"payer": "本方", "payee": "青石建材"}]):
        shown = answer("青石建材有没有给他打过钱？", *searches)
        assert opens(shown, "没有查到") and "83,000.40" in shown, shown


@pytest.mark.parametrize("question, searches", [
    ("谁给测试周二付过钱？", [{"payee": "测试周二"}, OTHER]), ("测试周二的钱给了谁？", [{"payer": "测试周二"}, OTHER]), ("和测试周二往来最多的人是谁？", [{"party": "测试周二"}, {"by": "对方"}]),
    ("测试周二收到的钱后来去了哪里？", [{"payee": "测试周二"}, OTHER]), ("他给测试周二和测试吴三转过钱吗？", [{"payee": "测试周二"}, OTHER]),
    ("他给测试周二转过钱吗？测试吴三呢？", [{"payee": "测试周二"}, OTHER]), ("他5月给测试周二转过钱吗？", [{"payee": "测试周二", "when": "5月"}, OTHER]),
    # Two names without a word between them, and one that the model found under another name.
    ("他有没有给周二吴三转过钱？", [{"payee": "周二"}, {"payee": "吴三"}]), ("他有没有给青石公司转过钱？", [{"payee": "测试青石建材"}]), ("他有没有给远山物流公司转过钱？", [{"payee": "远山物流"}])])
def test_other_questions_are_left_as_they_are(answer, question, searches):  # noqa: F811
    for order in permutations(searches):
        shown = answer(question, *order)
        assert len(results(shown)) >= len(searches) and "没有出现" not in shown, shown


@pytest.fixture
def alike(client, make_case, books):  # noqa: F811
    """Books that have 王五 and 王五金, 青山商行 and its branch. `answer` asks of them."""
    cid, mine, lines = make_case("Synthetic names"), SECOND_OWN["A"], []
    for number, (name, amount) in enumerate((("王五", "1100.00"), ("王五金", "2200.00"), ("青山商行", "3300.00"), ("青山商行一分店", "4400.00")), 1):
        lines.append({"交易流水号": f"SYN{number:04}", "交易时间": f"2026-05-0{number} 09:00:00", "本方账号": mine[0], "本方户名": mine[1], "付款账号": mine[0], "付款人名称": mine[1],
                      "收款账号": f"62300000000001{number:02}", "收款人名称": name, "交易金额": amount, "交易币种": "CNY", "摘要": "往来"})
    accepted(client, cid, [("A.csv", csv_rows(lines))], scope_bank=None)
    books.update(case_id=cid, analysis_revision=analysis_snapshot.revision(cid))
    yield
    case_database.release(cid)


@pytest.mark.parametrize("name, amount, other", [
    ("王五", "1,100.00", "王五金"), ("王五金", "2,200.00", "王五"), ("青山商行", "3,300.00", "青山商行一分店"), ("青山商行一分店", "4,400.00", "青山商行")])
def test_a_name_inside_another_is_not_merged(alike, answer, name, amount, other):  # noqa: F811
    for searches in ([{"payee": name}], [{"payee": other}], [{"payee": name}, {"payee": other}], [{"payee": other}, {"payee": name}]):
        shown = answer(f"他有没有给{name}转过钱？", *searches)
        assert [one for one in ("1,100.00", "2,200.00", "3,300.00", "4,400.00") if one in shown] == [amount], (searches, shown)


@pytest.mark.parametrize("name, piece, amount", [
    *((name, "王五", "1,100.00") for name in ("王五先生", "王五老师", "老婆王五", "朋友王五", "王五这个人", "王五春节", "王五现金")),
    *((name, "青山商行", "3,300.00") for name in ("供应商青山商行", "北京青山商行", "青山商行二分店")), ("王五金属", "王五金", "2,200.00")])
def test_a_name_with_a_word_beside_it_loses_nothing(alike, answer, name, piece, amount):  # noqa: F811
    for searches in ([{"payee": piece}], [{}, {"payee": piece}], [{"payee": piece}, {"payee": name}]):
        shown = answer(f"他有没有给{name}转过钱？", *searches)
        assert opens(shown, "没有查到") and f"没有出现“{name}”" in shown, shown
        assert f"收款方：{piece}**" in shown and [one for one in ("1,100.00", "2,200.00", "3,300.00", "4,400.00") if one in shown] == [amount], (searches, shown)


def test_the_first_time_is_no_part_of_a_name(alike, answer):  # noqa: F811
    for searches in ([{"payee": "王五"}], [{}, {"payee": "王五"}], [{"payee": "王五"}, {"payee": "王五第一次"}]):
        shown = answer("他有没有给王五第一次转过钱？", *searches)
        assert "收款方：王五**" in results(shown)[0] and "**最早的一笔**：2026-05-01" in shown and "2,200.00" not in shown, (searches, shown)


@pytest.mark.parametrize("searches", [
    [{"payee": "王五", "when": "4月"}, {}], [{"payee": "王五", "over": "50000"}, {"by": "对方"}], [{"payer": "王五金", "payee": "王五"}], [{"payer": "王五金", "payee": "王五"}, {}],
    [{"payee": "王五", "summary": "借款"}], [{"payee": "王五", "clock_from": "20:00"}, {"payee": "王五金"}], [{"payee": "6230000000000101"}]])
def test_a_narrower_search_is_not_the_answer(alike, answer, searches):  # noqa: F811
    for order in permutations(searches):
        shown = answer("他有没有给王五转过钱？", *order)
        assert "1,100.00" in results(shown)[0] + shown.split("\n\n")[1] and "2,200.00" not in shown and "11,000.00" not in shown, (order, shown)


@pytest.mark.parametrize("question, asked", [
    (ASKED, ("payee", "测试王五")), ("他给王五付过钱吗", ("payee", "王五")), ("付给远山物流多少钱，几笔？", ("payee", "远山物流")), ("他一共转给王五金多少钱", ("payee", "王五金")),
    ("他收过测试周二的钱吗", ("payer", "测试周二")), ("测试周二给他转过多少", ("payer", "测试周二")), ("海港代理一共付给他多少钱？", ("payer", "海港代理")),
    *((one, None) for one in (
        "谁给王五付过钱", "王五的钱给了谁", "和王五往来最多的人是谁", "王五收到的钱后来去了哪里", "他给谁转过钱", "他给王五和李四转过钱吗", "他给王五、李四转过钱吗", "他给王五转过钱吗，李四呢",
        "他给王五转过三万吗", "他5月给王五转过钱吗", "五月给他转过钱吗", "以前给他转过钱吗", "周二给他打过钱吗", "他给朋友转过钱吗", "他给公司转过钱吗", "他给别人转过钱吗", "给6210转过钱吗",
        "他给王五6210转过钱吗", "他给本方王五转过钱吗", "测试林一给他转过钱吗", "他有没有给王五还过钱", "他给王五转过钱后还给谁转过", "除了王五他给谁转过钱"))])
def test_the_questions_about_one_person(question, asked):
    assert canvas_named.read(question, {"测试林一", "6210000000000011"}) == asked
