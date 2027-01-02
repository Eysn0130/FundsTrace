"""Complete answers at the synthetic canvas sidecar, including mistaken and omitted lookups."""
import re
from decimal import Decimal

import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_asked, canvas_flows, canvas_hours, case_database
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_questions import PAPERS, _file, _question_canvas, book, judge
from test_event_import import csv_rows
from test_folder_evidence import accepted


@pytest.fixture
def issue(client, make_case, desktop, monkeypatch):  # noqa: F811
    cases = []

    def load(source, change=None):
        rows, files, questions = book(source)
        if change:
            change(files)
        cid = make_case("Synthetic answer coverage")
        cases.append(cid)
        _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
        assert result["ok"] == sum(map(len, files.values()))
        if source == "papers":
            _file(monkeypatch, PAPERS)
        canvas = _question_canvas(client, cid, questions, len(rows))
        scope = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}

        def ask(question, *searches):
            grant = register(desktop, binding(client, scope, canvas))

            def call(name, args):
                return send(desktop, {"method": "tools/call", "grant": grant, "params": {
                    "name": name, "arguments": args, "question": question}})

            try:
                for search in searches:
                    name = "case_library_search" if "query" in search else "case_db_summary"
                    if call(name, search)["content"][0]["text"].startswith("核对条件"):
                        call(name, search)
                end = {"text": "[[R1]] 模型猜测为 88,888.88 元。"}
                reply = call("case_db_answer", end)
                if "again" in reply:
                    assert reply["content"][0]["text"] == ""
                    reply = call("case_db_answer", end)
                assert "again" not in reply
                text = reply["content"][0]["text"]
                assert "88,888.88" not in text
                return text
            finally:
                send(desktop, {"method": "revoke", "grant": grant})

        return ask

    yield load
    for cid in cases:
        case_database.release(cid)


def public(source, key):
    rows, _, questions = book(source)
    _, question, wanted = next(q for q in questions if q[0] == key)
    return rows, question, wanted


def test_memo_is_the_locator_and_only_the_ledger_reports_money(issue):
    ask = issue("notes")
    rows, question, wanted = public("notes", "n1")
    for searches in (({"summary": "3万元"}, {"query": "货款"}), (),
                     ({"at_least": "30000", "at_most": "30000", "payer": "本方"}, {"payee": "合成丁"})):
        text = ask(question, *searches)
        assert judge("n1", text, wanted, rows) == [], text
        assert "不能直接当作答案" not in text and canvas_answer.OTHER not in text and "30,000" not in text
        assert "| 合成甲 | 合成丙物流 | CNY | 3,000.00 | 货款3万元 | SYN0001 |" in text
        assert "备注.csv 第 2 行](ftrow:" in text and "交易金额 = 3000.00；交易币种 = CNY" in text
        assert "SYN0002" not in text and "知识库" not in text and "不能证明钱的实际用途" in text

    missing = ask(question.replace("3万元", "8万元"))
    assert "没有查到符合条件的流水" in missing and "单独的备注列未检索" in missing and "80,000" not in missing


def test_holder_is_not_a_missing_period_and_both_sides_stand_on_their_own(issue):
    ask = issue("holder")
    rows, question, wanted = public("holder", "h3")
    for searches in (({"when": "周测试"}, {"payer": "周测试"}, {"payee": "周测试"}),
                     ({"payee": "周测试"},), ({"payer": "林合成"},), ()):
        text = ask(question, *searches)
        assert judge("h3", text, wanted, rows) == [], text
        primary = text.partition(canvas_answer.OTHER)[0]
        assert "没有按" not in text and "不能直接当作答案" not in primary
        for index, way in ((2, "付出"), (3, "收进")):
            amounts = [Decimal(r[4]) for r in rows if r[index] == "周测试"]
            assert f"周测试 {way}共 {len(amounts)} 笔，合计 CNY {sum(amounts):,.2f}" in primary
        assert "1 组待核，暂按原样分别计" in primary
        assert "已确认 2 笔 CNY 128,000.00，待认定 1 笔 CNY 8,000.00" in primary
        assert "其中 1 笔 CNY 3,000.00 是本方账户之间互转" in primary
        assert set(re.findall(r"SYN[0-9]+", primary)) == {"SYN0201", "SYN0202", "SYN0203", "SYN0206", "SYN0207"}
        assert "SYN0204" not in text and "172,000.00" not in text


def test_only_the_selected_lines_answer_the_two_prices(issue):
    ask = issue("papers")
    rows, question, wanted = public("papers", "p3")
    for searches in (({"payer": "本方"},), (), ({"payee": "周测试"}, {"payer": "林合成", "payee": "周测试"}),
                     ({"summary": "往来款"}, {}), ({"query": "费用清单"}, {"payer": "本方"}),
                     ({"query": "借款合同"}, {"payer": "本方"})):
        text = ask(question, *searches)
        assert judge("p3", text, wanted, rows) == [], text
        assert text == "**资料《费用清单.xlsx》**\n\n> 设备押金 3,000.00 元\n>\n> 费用合计 9,750.50 元"


def test_competing_memos_keep_each_direction_currency_and_original(issue):
    def competing(files):
        entries = files["备注.csv"]
        entries[1]["交易金额"] = "30000.00"  # A real payment of the quoted amount with a different memo.
        entries[2].update(摘要="货款3万元", 交易币种="USD")

    text = issue("notes", competing)(public("notes", "n1")[1], {"at_least": "30000", "at_most": "30000"},
                                     {"summary": "货款", "currency": "CNY"})
    assert text.startswith("仅凭摘要不能确定") and "只作线索" in text
    assert "| 合成甲 | 合成丙物流 | CNY | 3,000.00 | 货款3万元 | SYN0001 |" in text
    assert "| 合成乙商贸 | 合成甲 | USD | 1,200.50 | 货款3万元 | SYN0003 |" in text
    assert all(f"备注.csv 第 {n} 行](ftrow:" in text for n in (2, 4))
    assert "4,200.50" not in text and "30,000" not in text and "SYN0002" not in text


def test_a_removed_memo_result_cannot_be_republished():
    facts = canvas_flows.Facts(question=public("notes", "n1")[1], used=True)
    facts.settled.add("已撤下的结果 CNY 20.00")
    assert "20.00" not in canvas_answer.answer(facts, "")


def test_memo_substring_does_not_prove_a_payment_or_reverse_its_direction(issue):
    def misleading(files):
        entries = files["备注.csv"]
        entries[0]["摘要"] = "货款13万元"
        entries[2]["摘要"] = "运费5万元"

    ask = issue("notes", misleading)
    text = ask(public("notes", "n1")[1])
    assert text.startswith("仅凭摘要不能确定") and "货款13万元" in text and "只作线索" in text
    other = ask("附言写着5万元的那笔运费，实际付了多少钱？", {"payer": "本方"})
    assert "| 合成乙商贸 | 合成甲 | CNY | 1,200.50 | 运费5万元 | SYN0003 |" in other
    assert "50,000" not in other and "本方 付出" not in other and "只作线索" in other


def test_matching_description_or_mixed_questions_keep_the_ledger(issue):
    def described(files):
        files["林合成.csv"][1]["摘要"] = "设备押金"

    ask = issue("papers", described)
    text = ask(public("papers", "p3")[1], {"summary": "设备押金"}, {"payer": "本方"})
    assert "费用清单.xlsx" in text and "3,000.00" in text and "9,750.50" in text
    assert "| 8,000.00 | 设备押金 | SYN0202 |" in text and "只作线索" in text
    assert "结果没有列出：付款方：本方" not in text
    rows, question, wanted = public("papers", "p1")
    mixed = ask(question, {"payer": "青样本建材", "payee": "林合成"})
    assert judge("p1", mixed, wanted, rows) == [], mixed
    assert "600.00" in mixed and "500.00" in mixed and "数字不同" in mixed and "SYN0203" in mixed


def test_an_unproven_schedule_is_not_an_exclusive_selection(issue, monkeypatch):
    ask = issue("papers")
    question = public("papers", "p3")[1]
    _file(monkeypatch, {**PAPERS, "另一份清单.xlsx": ["设备押金 1,000.00 元\n费用合计 4,321.00 元"]})
    competing = ask(question, {"query": "设备押金"}, {"payer": "本方"})
    assert "费用清单.xlsx" in competing and "另一份清单.xlsx" in competing
    assert "3,000.00" in competing and "1,000.00" in competing and "没有列出：付款方：本方" in competing
    _file(monkeypatch, {**PAPERS, "改变标准的通知.docx": ["《费用清单.xlsx》已作废。"]})
    superseded = ask(question, {"summary": "设备押金"})
    assert "3,000.00" not in superseded and "9,750.50" not in superseded


def test_genuine_unread_period_stays_before_the_figures(issue):
    text = issue("holder")("周测试第一个周二付了多少？", {"when": "第一个周二"}, {"payer": "周测试"})
    assert "第一个周二" in text.splitlines()[0] and "不能直接当作答案" in text.splitlines()[0], text
    assert "没有按“第一个周二”筛选" in text


def test_a_holder_name_without_a_matching_filter_is_still_unapplied():
    facts = canvas_flows.Facts(question="郑示例付出多少？", alone="郑示例", undated="郑示例", holders={"郑示例"})
    facts.searches.append(canvas_hours.search({"payer": "另一个人"}, ()))
    assert canvas_asked.unapplied(facts) == "郑示例"
    facts.searches.append(canvas_hours.search({"payer": "郑示例"}, ()))
    assert not canvas_asked.unapplied(facts)
    facts.question = "郑示例第一个周二付出多少？"
    assert canvas_asked.unapplied(facts) == "第一个周二"


@pytest.mark.parametrize("question", [
    "3月备注写着3万元的那笔货款，实际付了多少？", "备注写着3万元的那笔货款，实际付了多少？还有哪笔超过3万元？",
    "备注写着3万元的那笔货款，合成丁实际付了多少？", "备注写着3万元的那笔货款，实际付了多少美元？",
    "备注.csv 里备注写着3万元的那笔货款，实际付了多少？", "不算备注写着3万元的那笔货款，实际付了多少？",
])
def test_memo_alone_cannot_settle_another_filter(question):
    facts = canvas_flows.Facts()
    facts.ask(question)
    assert not canvas_asked.memo(facts)
