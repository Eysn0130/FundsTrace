"""Who paid whom, told by the program, and the model's words held to it. Synthetic books with independent sums."""
from datetime import date
import json
import os

import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_dates, canvas_flows, case_database, case_database_review as review
from test_canvas_questions import OWN, PEERS, ROWS, total
from test_event_import import csv_rows
from test_folder_evidence import accepted


def book(client, make_case, rows=ROWS):
    cid = make_case("Synthetic flows")
    files = {}
    for number, (name, when, way, peer, amount, currency, summary) in enumerate(rows, 1):
        payer, payee = (OWN, PEERS[peer]) if way == "出" else (PEERS[peer], OWN)
        files.setdefault(name, []).append({
            "交易流水号": f"SYN{number:04}", "交易时间": when, "本方账号": OWN[0], "本方户名": OWN[1],
            "付款账号": payer[0], "付款人名称": payer[1], "收款账号": payee[0], "收款人名称": payee[1],
            "交易金额": amount, "交易币种": currency, "摘要": summary})
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == len(rows)
    return cid


@pytest.fixture
def ask(client, make_case):
    cid = book(client, make_case)
    opened = []

    class Asked:
        def __init__(self):
            self.facts = canvas_flows.Facts()
            scope = {"case_id": cid, "canvas_id": 0, "session_id": "synthetic", "generation": 1,
                     "analysis_revision": analysis_snapshot.revision(cid)}
            self.tools = {t.name.removeprefix("case_db_").removeprefix("case_"): t for t in review.for_canvas(scope, lambda: True, self.facts, opened.append)}

        def __call__(self, **given):
            return self.tools["summary"].run(given)[0]

        def query(self, sql):
            return self.tools["query"].run({"sql": sql})[0]

        def answer(self, text):
            return canvas_answer.answer(self.facts, text)

    Asked.opened = opened
    yield Asked
    case_database.release(cid)


def money(value):
    return format(value, ",.2f")


def test_totals_name_both_sides_and_keep_currencies_apart(ask):
    text = ask()()
    assert f"| 合成甲 | 4 个对方 | CNY | 8 | {money(total(way='出'))} |" in text
    assert f"| 3 个对方 | 合成甲 | CNY | 4 | {money(total(way='入'))} |" in text
    assert "| 合成甲 | 合成丁 | USD | 1 | 3,000.00 |" in text and "| 合成丁 | 合成甲 | USD | 1 | 700.00 |" in text
    assert "共 14 笔（付出 9 笔，收入 5 笔）" in text
    text = ask()(payer="本方", by="对方")
    assert f"收本方钱最多的：合成戊咨询，CNY {money(total(way='出', peer='戊'))}" in text
    text = ask()(payee="合成甲", by="对方")
    assert "付给本方钱最多的：合成乙商贸，CNY 71,000.00" in text and "| 合成甲 | 合成" not in text
    text = ask()(party="合成乙商贸")
    assert "| 合成甲 | 合成乙商贸 | CNY | 2 | 16,666.67 |" in text and "| 合成乙商贸 | 合成甲 | CNY | 2 | 71,000.00 |" in text


def test_conditions(ask):
    assert f"| {money(total(way='出', time='2026-03'))} |" in ask()(payer="本方", when="三月")
    assert "| 2026-03 | 合成甲 | 3 个对方 | CNY | 3 | 5,461.25 |" in ask()(payer="本方", by="月份")
    text = ask()(clock_from="19:00", order="时间从早到晚")
    assert text.count("SYN") == 2 and "SYN0008" in text and "SYN0014" in text
    text = ask()(over="10000", order="金额从大到小")
    assert [text.index(x) for x in ("50,000.00 |", "36,500.00 |", "21,000.00 |", "12,345.67 |")] == sorted(
        text.index(x) for x in ("50,000.00 |", "36,500.00 |", "21,000.00 |", "12,345.67 |"))
    assert "SYN0003" not in ask()(over="8000", order="金额从大到小") and "SYN0003" in ask()(at_least="8000", order="金额从大到小")
    # The largest of each currency, never one across them.
    text = ask()(payer="本方", order="金额从大到小", limit=1)
    assert "SYN0007" in text and "SYN0009" in text and text.count("SYN") == 2
    assert "SYN0014" in ask()(order="时间从晚到早", limit=1)


def test_a_trade_number_is_found_and_its_original_read(ask):
    asked = ask()
    text = asked(trade_no="syn0009", original=True)
    assert "| 合成甲 | 合成丁 | USD | 3,000.00 | 境外汇款 | SYN0009 | 二月.csv 第 5 行 |" in text
    assert "原件 二月.csv 第 5 行原格" in text and "= 3000.00" in text and "= USD" in text
    assert len(asked.opened) == 1


def test_same_amount_out_and_back(ask):
    text = ask()(by="同额往返")
    assert "有 2 对" in text and "合成甲 付给 合成丁 | 2026-01-09 14:02:41 | 合成丁 付给 合成甲 | 2026-03-19 17:30:45" in text
    assert text.index("合成丁 付给 合成甲") < text.index("合成戊咨询 付给 合成甲")


def test_nothing_found_and_a_name_the_case_has_not(ask):
    asked = ask()
    text = asked(payer="本方", payee="合成己")
    assert "没有查到符合条件的流水" in text and "没有出现“合成己”" in text
    said = asked.answer("本案中没有给“合成己”转过钱。\n\n- 合成丙物流（3 笔，共 4670.25 CNY + 3000.00 USD）")
    assert "没有给“合成己”转过钱" in said and "4670.25" not in said


def test_a_condition_that_cannot_be_read_is_answered(ask):
    asked = ask()
    for given in ({"payer": "本方", "payee": "他"}, {"when": "周二"}, {"when": "最近"}, {"over": "一万"}, {"by": "随便"}, {"amount": "1"}, {"limit": "3"}):
        assert asked.tools["summary"].run(given)[1]["numbers"] == {"refused": 1}, given


def test_one_account_with_and_without_a_name_is_one_party_and_one_name_on_two_accounts_is_not(client, make_case):
    cid = make_case("Synthetic parties")
    rows = [{"交易流水号": f"SYN-{n}", "交易时间": f"2026-01-0{n} 09:00:00", "本方账号": "SYN-A", "付款账号": "SYN-A",
             "收款账号": account, "收款人名称": name, "交易金额": amount, "交易币种": "CNY"}
            for n, (account, name, amount) in enumerate([
                ("SYN-1", "合成同名", "60.00"), ("SYN-1", "", "50.00"), ("SYN-2", "合成同名", "70.00"), ("SYN-3", "", "100.00")], 1)]
    accepted(client, cid, [("a.csv", csv_rows(rows))], scope_bank=None)
    tool = canvas_flows.Flows(canvas_flows.Facts(), lambda source: None)
    text = tool.read(case_database.snapshot(cid), {"money": list(canvas_flows.MONEY)[0], "by": "对方"})
    print(text)
    assert "收本方钱最多的：合成同名（SYN-1），CNY 110.00" in text and "| SYN-A | 合成同名（SYN-2） | CNY | 1 | 70.00 |" in text
    assert "| SYN-A | SYN-3 | CNY | 1 | 100.00 |" in text and "同名的不同账户分开列" in text
    case_database.release(cid)


def test_names_are_matched_as_written(ask):
    for value in ("%", "_", "' or 1=1 --", "合成甲' or '1'='1"):
        assert "没有查到" in ask()(payer=value)


# What the model wrote in the runs that failed, kept to the shape of its mistakes.
WRONG = [
    "收钱最多的是合成乙商贸，共收到 71,000.00 CNY。",
    "合成乙商贸收到合成甲的钱：\n1. 2026-01-03，CNY 50,000.00\n2. 2026-02-14，CNY 21,000.00",
    "合成甲收到合成乙商贸 16,666.67 元 CNY（2 笔）。",
    "合成丁打过 2 笔钱给合成甲，共 8,700 元。",
    "总共收进来 74,000.00 CNY。", "合计 74,700.00。",
    "他给合成丁转了 700 美元。", "合成丁付给本方 3,000.00 USD。",
    "转出 66,048.17 美元。", "三月份支出 5,461.52 元。",
    "最大的一笔支出是 12,345.67 元，付给合成乙商贸。",
    "合成丁借给合成甲的钱后来已经还了。",
    "尚余 2,300 美元未退回。", "净流出 2300.00 USD。",
    "2026 年 2 月 11 日，合成甲付给合成戊咨询 36,500 元。",
    "他没有给合成丁转过钱。", "他一共付出 10 笔。",
    "| 合成乙商贸 | 收款 | 71,000.00 |",
    "从合成甲收到最多的是合成乙商贸。", "给合成乙商贸打了 5 万元。",
]
RIGHT = [
    "收他钱最多的是合成戊咨询，36,650.25 元。",
    "2026 年 1 月 9 日，合成甲借给合成丁 8,000 元，2026 年 3 月 19 日合成丁还给合成甲 8,000 元。",
    "他付给合成丁 3,000 美元，合成丁退给他 700 美元。",
    "二月十日那笔 36,500.00 元付给了合成戊咨询。",
    "一共 14 笔，付出 9 笔，收入 5 笔。", "金额相同不代表就是同一件事，建议再看合同。",
    "最大的一笔支出是 36,500 元，付给合成戊咨询。", "合成乙商贸给他打了 5 万元。",
]


@pytest.fixture
def full(ask):
    asked = ask()
    asked()
    asked(payer="本方", by="对方")
    asked(payee="本方", by="对方")
    asked(order="时间从早到晚", limit=20)
    asked(payer="本方", order="金额从大到小", limit=1)
    return asked


def test_a_wrong_amount_side_or_currency_is_not_shown_and_what_agrees_is(full):
    reader = canvas_answer._Reader(full.facts)
    assert {text: reader.kept(text) for text in WRONG} == dict.fromkeys(WRONG, "")
    assert [reader.kept(text) for text in RIGHT] == RIGHT
    # The program's own result stands in any case.
    assert all("| 付款方 | 收款方 | 币种 |" in full.answer(text) for text in WRONG)


def test_lists_headings_and_offers_are_left_to_the_program(full):
    text = "## 结果\n\n**合计：**\n- 71,000.00 CNY\n\n合成乙商贸付给合成甲 71,000.00 元。如需查看原件，请告诉我。"
    assert canvas_answer._Reader(full.facts).kept(text) == "合成乙商贸付给合成甲 71,000.00 元。"


def test_the_own_side_in_words(ask):
    paid, received = canvas_flows.MONEY
    text = ask()(money=paid, by="对方")
    assert "收本方钱最多的：合成戊咨询" in text and "反过来看，付给本方钱最多的：合成乙商贸，CNY 71,000.00" in text
    assert "| 合成乙商贸 | 合成甲 | CNY | 2 | 71,000.00 |" in ask()(money=received, payer="合成乙商贸")
    assert "| 合成乙商贸 |" not in ask()(money=paid, payer="合成甲", payee="合成丁")
    # Conditions that contradict each other are not guessed at: both directions are shown.
    for given in ({"money": received, "payee": "合成乙商贸"}, {"money": paid, "payer": "合成乙商贸"}):
        text = ask()(**given)
        assert "| 合成甲 | 合成乙商贸 | CNY | 2 | 16,666.67 |" in text and "| 合成乙商贸 | 合成甲 | CNY | 2 | 71,000.00 |" in text
    for given in ({"money": "出"}, {"summary": "支出"}):
        assert ask().tools["summary"].run(given)[1]["numbers"] == {"refused": 1}, given


def test_a_follow_up_is_held_to_what_was_read_before(full):
    later = canvas_flows.Facts(earlier=full.facts)
    good = "**原件位置**：二月.csv 第 6 行\n\n合成丁付给他 700.00 USD。"
    assert canvas_answer.answer(later, good) == good
    text = canvas_answer.answer(later, "- 合成丁付给他 700.00 USD。\n- 他付给合成丁 700.00 USD。")
    assert text.startswith("- 合成丁付给他 700.00 USD。\n\n有的话") and "他付给合成丁" not in text
    assert canvas_answer.answer(canvas_flows.Facts(), " ") == canvas_answer.NOTHING


def test_the_cited_results_are_shown_first_and_the_marks_are_not(full):
    shown = full.answer("答案见 [[R3]]。合成乙商贸付给合成甲 71,000.00 元。")
    assert shown.count("| 付款方 | 收款方 |") == 1 and "R3" not in shown and shown.index("| 付款方") < shown.index("71,000.00 元")


@pytest.mark.parametrize("words, spans", [
    ("三月", ["2025-03-01 2025-03-31", "2026-03-01 2026-03-31"]), ("2026年3月份", ["2026-03-01 2026-03-31"]),
    ("2026-03-05", ["2026-03-05 2026-03-05"]), ("二〇二六年三月五日", ["2026-03-05 2026-03-05"]),
    ("2026年2月", ["2026-02-01 2026-02-28"]), ("2026 年 4 月 1 日到 4 月 15 日", ["2026-04-01 2026-04-15"]),
    ("2026年4月1日至15日", ["2026-04-01 2026-04-15"]), ("2025年12月到2月", ["2025-12-01 2026-02-28"]),
    ("2026-04-01 至 2026-04-15", ["2026-04-01 2026-04-15"]), ("2026年第一季度", ["2026-01-01 2026-03-31"]),
    ("2026年下半年", ["2026-07-01 2026-12-31"]), ("2026年三月底", ["2026-03-21 2026-03-31"]), ("2026", ["2026-01-01 2026-12-31"]),
    ("2026年2月以后", ["2026-02-01 2026-03-27"]), ("2026年2月之前", ["2025-06-01 2026-01-31"]),
    ("2026年2月3日之后", ["2026-02-04 2026-03-27"]), ("十一月十二日", ["2025-11-12 2025-11-12", "2026-11-12 2026-11-12"])])
def test_the_program_reads_dates(words, spans):
    found = canvas_dates.ranges(words, date(2025, 6, 1), date(2026, 3, 27))
    assert [f"{a} {b}" for a, b in found] == spans


@pytest.mark.parametrize("words, found", [
    ("22:00 到 23:59", ("", "22:00", "23:59")), ("晚上十点以后到凌晨一点之间", ("", "22:00", "01:00")),
    ("晚上七点到九点半", ("", "19:00", "21:30")), ("下午 3 点以后", ("", "15:00", "23:59")), ("早上八点之前", ("", "00:00", "08:00")),
    ("3月5日晚上十点", ("3月5日", "22:00", "22:59")), ("23:41:09", ("", "23:41", "23:41")), ("零点到凌晨5点", ("", "00:00", "05:00")),
    ("三月", ("三月", None, None)), ("2026年3月5日", ("2026年3月5日", None, None)), ("2026-03-05 至 2026-04-01", ("2026-03-05 至 2026-04-01", None, None))])
def test_a_time_of_day_is_read_apart_from_the_day(words, found):
    assert canvas_dates.clocks(words) == found


def test_returned_pairs_are_found_whichever_way_was_asked(ask):
    paid, received = canvas_flows.MONEY
    texts = {ask()(by="同额往返", **given) for given in ({}, {"money": paid}, {"money": received})}
    assert len(texts) == 1 and "8,000.00" in texts.pop()


def test_few_records_are_listed_and_the_other_way_is_named(ask):
    text = ask()(payer="合成戊咨询")
    assert "服务费" in text and "反过来看，合成甲 付给 合成戊咨询 CNY 36,650.25（2 笔）。" in text
    assert "反过来看" not in ask()(payee="合成丙物流")


@pytest.mark.parametrize("words", ["周二", "星期三", "上个月", "最近", "2026年2月30日", "2026年13月", "合成丁", "", "5"])
def test_what_is_no_date_is_refused(words):
    with pytest.raises(canvas_dates.Unread):
        canvas_dates.ranges(words, date(2025, 6, 1), date(2026, 3, 27))


def test_conditions_are_held_to_the_question(ask):
    paid, received = canvas_flows.MONEY
    asked = ask()
    asked.facts.question = "他一共借出去多少钱？"
    assert "方向选反了" in asked(money=received) and "| CNY | 4 | 87,000.00 |" in asked(money=received)
    asked = ask()
    asked.facts.question = "戊咨询的服务费付了吗，他还收过什么"
    assert "“合成戊咨询”是本案的对方" in asked(money=received)
    asked = ask()
    asked.facts.question = "咨询费一共付出多少？"
    assert "36,500.00" in asked(money=paid, summary="咨询费")
    asked = ask()
    asked.facts.question = "收他钱最多的是谁？"
    assert "方向选反了" in asked(money=received, by="对方") and "合成戊咨询" in asked(money=paid, by="对方")


def test_an_answer_is_handed_back_only_when_it_answers_nothing(full):
    again = canvas_answer.again
    assert again(full.facts, "") and again(full.facts, "合成丁付给他 3,000.00 USD。")
    assert not again(full.facts, "合成丁付给他 700.00 USD。") and not again(full.facts, "可以看上面的表。")
    none = canvas_flows.Facts()
    assert not again(none, "你好") and not again(none, "") and again(none, "请问是哪个账户？", True) and again(none, "", True)
    missed = canvas_flows.Facts(used=True, empties=1, parties=["合成丁"])
    assert "合成丁" in again(missed, "请问您指的是谁？") and not again(missed, "没有查到。")


def test_an_answer_without_the_case_is_left_alone(ask):
    asked = ask()
    assert asked.answer("你好，可以问我流水。") == "你好，可以问我流水。"
    assert "没有与本案流水核对" in asked.answer("大约 5,000 元。")


def test_a_free_query_lists_what_it_found_with_both_sides(ask):
    asked = ask()
    asked.query("select flow_no, amount, currency from ledger_rows where summary='借款'")
    shown = asked.answer("合成丁付给合成甲 8,000 元。")
    assert "| 2026-01-09 | 合成甲 | 合成丁 | CNY | 8,000.00 |" in shown and "合成丁付给合成甲" not in shown


@pytest.mark.skipif(not os.environ.get("FT_OLD_ANSWERS"), reason="Answers of earlier local runs, kept outside the repository")
def test_old_answers(full):
    for name, text in json.load(open(os.environ["FT_OLD_ANSWERS"])).items():
        print("\n=====", name, "\n" + canvas_answer._Reader(full.facts).kept(text))
