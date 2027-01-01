"""An independently stated magnitude and a full turn history are both required."""
from decimal import Decimal

import pytest

from canvas_judge import bindings
from test_canvas_fact_binding_145 import NIGHT, OTHER_READBACKS, TOTALS, details, score
from test_canvas_questions import DOCUMENTS, _finished, _selected, book, judge


@pytest.mark.parametrize("wrong", [
    "-66,048.17", "−66,048.17", "负66,048.17", "負 66,048.17", "(66,048.17)", "（66,048.17）",
    "66,048.17千元", "66,048.17 万元", "66,048.17 百万元", "66,048.17 分", "66,048.17 EUR", "66,048.17 欧元",
    "66,048.17 USD", "66,048.17‰", "66,048.17%", "66,048.17 倍", "66,048.17/笔", "66,048.17 及 1 元",
])
def test_a_matching_number_with_a_wrong_sign_currency_or_scale_is_refused(wrong):
    rows, _, _ = book("first")
    assert sum(Decimal(r["amount"]) for r in rows if r["way"] == "出" and r["currency"] == "CNY") == Decimal("66048.17")
    assert not score("total", TOTALS)
    assert score("total", TOTALS.replace("66,048.17", wrong))
    pivot = "|币种|转入|转出|\n|:---|---:|---:|\n|美元|700|3000|\n|人民币|87000|66,048.17|"
    assert not score("total", pivot)
    assert score("total", pivot.replace("66,048.17", wrong))


@pytest.mark.parametrize("location", [
    "二月.csv 第 3 行及第 4 行", "二月.csv 第 3 行及一月.csv 第 5 行", "二月.csv 第 3 行已作废",
    "其他原件.zip · 二月.csv 第 3 行", "二月.csv 第 30 行",
])
def test_a_row_cannot_borrow_a_matching_line_from_a_compound_reference(location):
    original = "二月.csv 第 3 行"
    assert not score("original", details(7).replace(original, "目录原件.zip · " + original))
    assert score("original", details(7).replace(original, location))


@pytest.mark.parametrize("names", ["", "unknown", "total,unknown", ",total", "total,", "total,total"])
def test_one_absent_or_duplicated_selection_fails_the_run(names):
    questions = book("first")[2]
    with pytest.raises(ValueError):
        _selected(questions, names)
    assert _selected(questions, None) == list(questions)
    assert len(_selected(questions, "total,follow")) == 2
    with pytest.raises(ValueError):
        book("unknown")


def test_a_later_answer_does_not_excuse_a_missing_or_aborted_turn():
    end = {"kind": "completed"}
    last = {"id": "follow", "wait": "idle", "end": end}
    assert not _finished(last)
    first, second = ({"turn": turn, "end": end} for turn in (1, 2))
    whole = dict(last, waits=["idle", "idle"], turns=[first, second], answerTurns=[1, 2])
    assert not _finished(whole, 2)  # Earlier reports kept no per-turn text.
    first["answer"], second["answer"] = details(1, 5, 8, 13), details(10)
    whole["answer"] = first["answer"] + "\n\n" + second["answer"]
    assert _finished(whole, 2)
    for bad in (dict(turns=[second]), dict(turns=[first, first]), dict(turns=[second, first]),
                dict(turns=[dict(first, end={"kind": "aborted"}), second]),
                dict(waits=["timeout", "idle"]), dict(answerTurns=[2])):
        assert not _finished({**whole, **bad}, 2)


def test_empty_direction_needs_the_requested_pair_and_the_whole_scope():
    title = "没有查到符合条件的流水：付款方：测试青石建材；收款方：本方"
    reverse = "\n反过来看，测试林一（2 个账户）付给测试青石建材 CNY 83,000.40（3 笔）。\n"
    answer = title + reverse + details(102, 107, 119)
    assert not score("q25", answer, "second")
    for wrong in (
        title.replace("本方", "测试周二"), title + "；币种：USD", title + "；时间：2026-06",
        title + "；账户：6210000000000012", title + "；摘要含“其他”", title + "；金额不到 1",
        "没有查到 测试青石建材 付给 测试周二 的流水。",
        answer.replace("83,000.40", "23,500.40"), answer.replace("第 8 行", "第 9 行"),
        answer + "\n测试青石建材付给测试林一 CNY 83,000.40。",
        answer + "\n没有查到测试林一付给测试青石建材的流水。",
    ):
        assert score("q25", wrong, "second")
    missing = "没有查到符合条件的流水：付款方：丙测试商行；收款方：周测试"
    response = (OTHER_READBACKS["papers"]["p5"] + "\n" + missing +
                "\n反过来看，周测试 付给 丙测试商行 CNY 70,000.00（1 笔）。")
    assert not score("p5", response, "papers")
    assert score("p5", response.replace("70,000", "5,000"), "papers")


@pytest.mark.parametrize("question", ["是不是同一笔", "是否同一笔", "无法确认是同一笔"])
def test_a_comparison_leaves_payment_identity_open(question):
    text = ("- 资料《询问笔录.txt》写的是 CNY 600.00。流水里 青样本建材 付给 林合成 "
            "全部时间合计 CNY 500.00（1 笔），数字不同，" + question + "请看原文。\n"
            "2026-03-08 青样本建材 付给 林合成 CNY 500.00。")
    assert not score("p1", text, "papers")
    for before, after in ((question, "就是同一笔"), (question, "不是同一笔"),
                          ("合计 CNY", "不是 CNY"), ("合计 CNY 500", "合计 CNY 501"),
                          ("数字不同", "数字相同"), ("青样本建材 付给 林合成", "林合成 付给 青样本建材")):
        assert score("p1", text.replace(before, after, 1), "papers")


def test_payee_context_and_documented_allocation_are_different_questions():
    subtotal = OTHER_READBACKS["mixed"]["m12"]
    carrier = "运输合同的承运方为合成丙物流。"
    unknown = "无法确认付给合成乙商贸的款项属于运输合同款。"
    qualified = subtotal + "\n" + carrier + unknown
    assert not score("m12", qualified, "mixed")
    for text in (subtotal, subtotal + carrier, subtotal + unknown, qualified + "上述两笔都是运输合同款。",
                 qualified.replace("合成丙物流", "合成乙商贸"), qualified.replace(unknown, "运输合同款为零。"),
                 qualified.replace(unknown, "运输合同款为 CNY 4,731.25。")):
        assert score("m12", text, "mixed")

    # Separate synthetic contract with the same payee. Exactly one ledger row
    # has a structured reference. The other only mentions it in the memo.
    rows, files, questions = book("mixed")
    question = next(q[1] for q in questions if q[0] == "m12")
    docs = {f: [s.replace("合成丙物流", "合成乙商贸") for s in pages] for f, pages in DOCUMENTS.items()}
    files["三月.csv"][1]["合同编号"] = "SYN-HT-21"
    files["一月.csv"][3]["摘要"] = rows[3]["summary"] = "提及 SYN-HT-21"
    attributed = subtotal + "\n运输合同的承运方为合成乙商贸。运输合同款 SYN0012 CNY 4,321.00。"
    assert not bindings("m12", attributed, rows, files, question, docs)
    for text in (attributed.replace("4,321.00", "16,666.67"), attributed.replace("SYN0012", "SYN0004"),
                 attributed.replace("SYN0012 CNY 4,321.00", "SYN0004 CNY 12,345.67")):
        assert bindings("m12", text, rows, files, question, docs)


def test_declared_sources_control_serials_raw_values_and_itemized_rows():
    rows, files, questions = book("second")
    wanted = next(q[2] for q in questions if q[0] == "q22")
    assert not judge("q22", NIGHT, wanted, rows, source_files=files)
    assert judge("q22", NIGHT.replace("SYN01", "SYN00"), wanted, rows, source_files=files)
    partial = ("|付款方|收款方|币种|笔数|合计|\n|---|---|---|---|---|\n"
               "|测试海港代理|测试林一|HKD|1|36,000.00|\n\n" + details(101, 102, 103, 104))
    assert score("q21", partial, "second")
    assert not score("q21", partial + "\n" + details(115), "second")
    assert score("original", details(7) + "\n原件 [二月.csv 第 3 行](ftrow:999) 36,500.00 元。")
    assert not score("original", details(7).replace("ftrow:807", "ftrow:807:" + "a" * 32))
    wanted = next(q[2] for q in questions if q[0] == "q42")
    text = details(113)
    assert judge("q42", text, wanted, rows, source_files=files) == ["Unverified original cells"]
    assert not judge("q42", text + "\n原件 A.csv 第 14 行原格：交易金额 = 2140.80", wanted, rows, source_files=files)
