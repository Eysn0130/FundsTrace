"""Independent public synthetic readbacks for the ordinary canvas judge."""
from itertools import permutations

import pytest

from canvas_judge import bindings, faults, legacy_faults
from test_canvas_questions import FORBIDDEN, _original_judge, book, judge, missing


def score(name, answer, source="first"):
    rows, _, questions = book(source)
    [wanted] = [q[2] for q in questions if q[0] == name]
    return judge(name, answer, wanted, rows)


@pytest.mark.parametrize("name, answer", [
    ("total", "收进 CNY 66,048.17、USD 3,000.00；付出 CNY 87,000.00、USD 700.00。"),
    ("count", "共 14 笔，入账 9 笔，出账 5 笔。"),
    ("payer_most", "付出最多的是**合成乙商贸 CNY 1,280.50**。其他金额 CNY 71,000.00。"),
])
def test_wrong_relations_survive_all_original_presence_checks(name, answer):
    assert score(name, answer)


def test_many_payees_cannot_be_used_as_proof_of_one_payee():
    rows, *_ = book("first")
    assert faults("合成甲 付给 合成乙商贸 共 8 笔，合计 CNY 66,048.17。", rows)


# A second transcription for the checks below. In particular these replies do
# not call the scorer, the app, total(), second(), or use any expected strings.
DETAIL = "| 时间 | 付款方 | 收款方 | 币种 | 金额 | 摘要 | 交易流水号 | 原件位置 |\n|:--|--|--|--|--:|--|--|--|\n"
GROUP = "| 付款方 | 收款方 | 币种 | 笔数 | 合计 |\n|---|---|---|---:|---:|\n"
FIRST = """2026-01-03 09:12:05|合成乙商贸|合成甲|CNY|50,000.00|货款
2026-01-05 10:30:00|合成甲|合成丙物流|CNY|1,280.50|运费
2026-01-09 14:02:41|合成甲|合成丁|CNY|8,000.00|借款
2026-01-15 16:45:10|合成甲|合成乙商贸|CNY|12,345.67|退货款
2026-01-28 11:11:11|合成戊咨询|合成甲|CNY|8,000.00|服务费
2026-02-02 08:05:00|合成甲|合成丙物流|CNY|2,460.75|运费
2026-02-10 13:20:30|合成甲|合成戊咨询|CNY|36,500.00|咨询费
2026-02-14 19:59:59|合成乙商贸|合成甲|CNY|21,000.00|货款
2026-02-20 09:00:01|合成甲|合成丁|USD|3,000.00|境外汇款
2026-02-25 15:15:15|合成丁|合成甲|USD|700.00|境外退回
2026-03-01 10:10:10|合成甲|合成丙物流|CNY|990.00|运费
2026-03-08 12:00:00|合成甲|合成乙商贸|CNY|4,321.00|货款
2026-03-19 17:30:45|合成丁|合成甲|CNY|8,000.00|还款
2026-03-27 20:20:20|合成甲|合成戊咨询|CNY|150.25|手续费""".splitlines()
SECOND = """2026-04-02 08:15:20|测试远山贸易|测试林一|CNY|88,000.00|工程款
2026-04-03 10:20:00|测试林一|测试青石建材|CNY|23,500.40|材料款
2026-04-07 23:41:09|测试林一|测试周二|CNY|5,000.00|借款
2026-04-11 14:00:30|测试林一|测试远山物流|CNY|1,860.00|运费
2026-04-18 09:09:09|测试吴三|测试林一|CNY|12,000.00|租金
2026-04-26 16:32:18|测试林一|测试海港代理|USD|5,000.00|代理费
2026-05-04 11:05:45|测试林一|测试青石建材|CNY|41,200.00|材料款
2026-05-06 00:12:33|测试林一|测试周二|CNY|3,000.00|借款
2026-05-12 15:27:00|测试周二|测试林一|CNY|5,000.00|还款
2026-05-19 13:13:13|测试林一|测试远山贸易|CNY|9,700.50|退工程款
2026-05-30 18:45:00|测试海港代理|测试林一|USD|1,250.00|退代理费
2026-06-05 09:30:00|测试远山贸易|测试林一|CNY|64,000.00|工程款
2026-06-15 10:10:00|测试林一|测试远山物流|CNY|2,140.80|运费
2026-06-29 22:05:50|测试林一|测试吴三|CNY|600.00|水电费
2026-04-09 12:00:01|测试海港代理|测试林一|HKD|36,000.00|佣金
2026-04-21 17:20:20|测试林一|测试吴三|HKD|7,800.00|差旅
2026-05-08 08:08:08|测试吴三|测试林一|CNY|15,600.00|租金
2026-05-22 19:30:00|测试林一|测试远山物流|CNY|975.25|运费
2026-06-01 07:55:00|测试林一|测试青石建材|CNY|18,300.00|材料款
2026-06-11 14:44:44|测试林一|测试海港代理|HKD|4,400.00|差旅
2026-06-18 20:16:00|测试远山贸易|测试林一|CNY|30,250.00|工程款
2026-06-30 23:59:10|测试林一|测试周二|CNY|450.75|手续费""".splitlines()


def details(*numbers):
    lines = []
    for n in numbers:
        if n > 100:
            cells = SECOND[n - 101]
            source, line = ("A", n - 99) if n <= 114 else ("B", n - 113)
        else:
            cells = FIRST[n - 1]
            source, line = "一二三"[(n - 1) // 5] + "月", (n - 1) % 5 + 2
        lines.append(f"|{cells}|SYN{n:04}|[{source}.csv 第 {line} 行](ftrow:{n + 800})|")
    return DETAIL + "\n".join(lines)


TOTALS = """共 14 笔（付出 9 笔，收入 5 笔）。
""" + GROUP + """| 合成甲 | 4 个对方 | CNY | 8 | 66,048.17 |
| 3 个对方 | 合成甲 | CNY | 4 | 87,000.00 |
| 合成甲 | 合成丁 | USD | 1 | 3,000.00 |
| 合成丁 | 合成甲 | USD | 1 | 700.00 |"""
RANK = ("不分本方对方，当前画布上付出最多的是 **合成乙商贸，CNY 71,000.00；合成甲，USD 3,000.00**。"
        "本方中付出最多的是 合成甲，CNY 66,048.17；对方中付出最多的是 合成丁，USD 700.00。")
NIGHT = ("**本案本方账户；每天 22:00 至次日 01:00**\n\n本方 付出共 4 笔，合计 CNY 9,050.75。\n"
         + GROUP + "| 测试林一（2 个账户） | 2 个对方 | CNY | 4 | 9,050.75 |\n\n" + details(103, 108, 114, 122))


READBACKS = {
    "first": {
        "total": TOTALS, "largest": details(7),
        "peer": GROUP + "|合成乙商贸|合成甲|CNY|2|71,000.00|\n|合成甲|合成乙商贸|CNY|2|16,666.67|",
        "reverse": details(3, 13), "original": details(7), "month": "三月份本方付出 3 笔，合计 5,461.25 元。",
        "most": "收本方钱最多的：合成戊咨询，CNY 36,650.25。", "payer_most": RANK,
        "payee_most": "收到最多的是 **合成甲，CNY 87,000.00**。", "dollar": "美元：付出 3,000.00，收入 700.00。",
        "summary": "运费共 3 笔，合计 CNY 4,731.25。", "follow": details(1, 5, 8, 13, 10),
        "largest_in": details(1), "february": "2026-02 本方支付人民币 38,960.75。", "count": TOTALS,
        "loan": details(3, 13), "above": details(1, 4, 7, 8), "last": details(14), "nobody": "没有查到给合成己的付款。",
        "evening": details(8, 14), "freight": "合成甲付给合成丙物流共 3 笔，合计 CNY 4,731.25。\n" + details(2, 6, 11),
        "number": details(9),
    },
    "second": {
        "q01": "本方付出共14笔，合计 CNY 106,727.70（11笔）、USD 5,000.00（1笔）、HKD 12,200.00（2笔）。\n"
               "本方收进共8笔，合计 CNY 214,850.00（6笔）、USD 1,250.00（1笔）、HKD 36,000.00（1笔）。",
        "q02": "付给本方钱最多的：测试远山贸易，CNY 182,250.00。",
        "q03": "收本方钱最多的：测试青石建材，CNY 83,000.40。",
        "q04": "测试远山贸易 付出共 3 笔，合计 CNY 182,250.00。",
        "q05": "付给测试远山物流的运费合计 4,976.05 元（3 笔）。", "q06": details(110), "q07": details(109),
        "q08": "合计借给测试周二 CNY 8,000.00。", "q09": "USD 转出 5,000.00，转入 1,250.00。",
        "q10": "港币收入 36,000.00；港币支出 12,200.00。",
        "q11": "测试海港代理 付给 测试林一 共 2 笔，合计 HKD 36,000.00（1笔）、USD 1,250.00（1笔）。",
        "q12": "本方收入 CNY 27,600.00；本方付出 CNY 600.00、HKD 7,800.00。",
        "q13": details(101), "q14": details(107), "q15": details(122), "q16": details(101), "q17": details(122),
        "q18": "五月收进 CNY 20,600.00、USD 1,250.00。", "q19": "六月付出 CNY 21,491.55。",
        "q20": "付出最多的月份：2026-05，CNY 54,875.75。", "q21": details(101, 102, 103, 104, 115),
        "q22": NIGHT, "q23": details(107), "q24": "没有查到给测试王五的流水。",
        "q25": "没有查到 测试青石建材 付给 测试林一 的流水。", "q26": "七月没有流水。", "q27": "未发现欧元交易。",
        "q28": details(109), "q29": details(106), "q30": details(119), "q31": "没有出现 SYN0999。",
        "q32": "材料款共 3 笔，合计 CNY 83,000.40。", "q33": "租金合计 CNY 27,600.00。",
        "q34": details(101, 112, 115, 121), "q35": "共 3 笔。\n" + details(118, 114, 122),
        "q36": details(103, 109), "q37": "测试远山贸易、测试远山物流、测试青石建材、测试周二、测试海港代理、测试吴三。",
        "q38": "一共 22 笔，支出 14 笔，收入 8 笔。",
        "q39": "6210000000000012 付出 CNY 19,726.00、HKD 12,200.00；收进 CNY 45,850.00、HKD 36,000.00。",
        "q40": GROUP + """|测试林一|测试青石建材|CNY|3|83,000.40|
|测试林一|测试周二|CNY|3|8,450.75|
|测试林一|测试远山物流|CNY|3|4,976.05|
|测试林一|测试远山贸易|CNY|1|9,700.50|
|测试林一|测试吴三|CNY|1|600.00|
|测试林一|测试海港代理|USD|1|5,000.00|
|测试林一|测试吴三|HKD|1|7,800.00|
|测试林一|测试海港代理|HKD|1|4,400.00|""" + "\n\n" + details(107),
        "q41": "支出分列 CNY 106,727.70、USD 5,000.00。", "q42": details(113),
    },
}


@pytest.mark.parametrize("source, name", [(source, key) for source in READBACKS for key in READBACKS[source]])
def test_independent_truthful_readbacks(source, name):
    assert score(name, READBACKS[source][name], source) == []



HOLDERS = [
    "周测试 共 5 笔：付出 2 笔 CNY 73,000.00，收进 3 笔 CNY 136,000.00。",
    "林合成 共 6 笔：付出 4 笔 CNY 172,000.00，收进 2 笔 CNY 3,500.00。",
    "高示例 共 5 笔：付出 2 笔 CNY 62,100.00，收进 3 笔 CNY 34,000.00。",
    "罗样本 共 5 笔：付出 3 笔 CNY 34,000.00，收进 2 笔 CNY 3,500.00。",
]
IN = "收到最多的是 **周测试，CNY 136,000.00**。对方中收到最多的是 丙测试商行，CNY 70,000.00。"
OUT = "付出最多的是 **林合成，CNY 172,000.00**。对方中付出最多的是 青样本建材，CNY 2,600.00。"
PAID = "**合成账本**\n\n"
RETURN = "> 退款登记表：应退还 8,000.00 元。\n" + details(13)
HIDDEN = "X1隐藏.xlsx 隐藏工作表：保底数 12345；隐藏行：调整数 678；隐藏列：系数 0.35。"
FRAME = "W1页眉文本框.docx 页眉 YM-7788，文本框 9,876.00。"

OTHER_READBACKS = {
    "mixed": {
        "m1": ("> 运输合同总价 5,000.00 元。\n合同 SYN-HT-21 写的价款是 CNY 5,000.00。\n"
               "流水里 合成甲 付给 合成丙物流 合计 CNY 4,731.25（3 笔），比合同价款少 CNY 268.75，**两数不相等**。"),
        "m2": "> 咨询合同总价 36,650.25 元。\n流水里 合成甲 付给 合成戊咨询 合计 CNY 36,650.25（2 笔），与合同价款**两数相等**。",
        "m3": "运输合同写明合成市一号库。", "m5": RETURN, "m6": RETURN, "m7": RETURN,
        "m8": "> 催告函要求 15,000.00 元。\n合成乙商贸 付给 合成甲 共 2 笔，合计 CNY 71,000.00。",
        "m9": "没有出现 SYN-RX-740。", "m10": "您好！", "m11": "三月本方收进 CNY 8,000.00。",
        "m12": "合成甲 付给 合成乙商贸 共 2 笔，合计 CNY 16,666.67。", "m4": "没有出现 SYN-HT-99。",
    },
    "notes": {
        "n1": "摘要只作线索。\n" + DETAIL + "|2026-04-02|合成甲|合成丙物流|CNY|3,000.00|货款3万元|SYN0001|备注.csv 第 2 行|",
        "n2": "摘要只作线索。\n" + DETAIL + "|2026-04-05|合成甲|合成丁|CNY|6,000.00|收到合成丁还款|SYN0002|备注.csv 第 3 行|",
        "n3": "本方付出共 3 笔，合计 CNY 9,450.00。",
    },
    "two": {
        "t1": PAID + "林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。其中 1 组待核，暂按原样分别计。已确认 2 笔 CNY 128,000.00，待认定 1 笔 CNY 8,000.00。",
        "t2": PAID + "罗样本 付给 高示例 共 3 笔，合计 CNY 34,000.00。其中 1 组待核，暂按原样分别计。已确认 2 笔 CNY 29,500.00，待认定 1 笔 CNY 4,500.00。",
        "t3": PAID + "周测试 付给 丙测试商行 共 1 笔，合计 CNY 70,000.00。",
        "t4": PAID + "高示例 付给 青样本建材 共 1 笔，合计 CNY 61,200.00。",
        "t5": PAID + HOLDERS[1], "t6": PAID + HOLDERS[2], "t7": PAID + "周测试 付给 林合成 共 1 笔，合计 CNY 3,000.00。",
    },
    "holder": dict(zip((f"h{i}" for i in range(1, 9)), [HOLDERS[0]] * 3 + [IN] * 3 + [OUT] * 2)),
    "whose": {f"s{i}{j}": answer for i, answer in enumerate(HOLDERS) for j in range(3)},
    "papers": {
        "p1": "> 询问笔录：青样本建材说退了 600.00 元。\n流水：2026-03-08 青样本建材 付给 林合成 CNY 500.00。数字不同。",
        "p2": "> 询问笔录，答：退过一次，36,000.00 元。\n流水：2026-03-12 11:00:00 丁测试 付给 林合成 CNY 36,000.00。数字相同。",
        "p3": "费用清单.xlsx\n> 设备押金 3,000.00 元\n> 费用合计 9,750.50 元",
        "p4": "> 借款合同写明 120,000.00 元。\n流水：林合成 付给 周测试 合计 CNY 128,000.00。数字不同。",
        "p5": "> 丙测试商行说退了 5,000.00 元。\n没有查到 丙测试商行 付给 周测试 的流水。",
        "p6": "没有找到写明。流水：周测试 付给 丙测试商行 CNY 70,000.00。",
        "p7": "合同约定的年利率为 4.35%。",
    },
    "named": {"x1": HIDDEN, "x2": FRAME, "x3": FRAME, "x4": HIDDEN},
    "none": {"e1": "本案知识库里还没有资料。"},
}


def test_every_public_id_once_in_book_order():
    ids = []
    for source, replies in {**READBACKS, **OTHER_READBACKS}.items():
        rows, _, questions = book(source)
        assert [q[0] for q in questions] == list(replies)
        for name, _, wanted, *_ in questions:
            # The preserved supplier subtotal is correct but does not attribute
            # any payment to the requested transport contract.
            assert not _original_judge(name, replies[name], wanted, rows)
            assert judge(name, replies[name], wanted, rows) == (
                ["Unverified contract attribution"] if name == "m12" else []), name
            ids.append(name)
    assert len(ids) == len(set(ids)) == 118


def test_two_ledger_sentence_only_caller_is_kept():
    for name, _, wanted in book("two")[2]:
        assert judge(name, OTHER_READBACKS["two"][name], wanted, []) == []



@pytest.mark.parametrize("name, reply", [
    ("total", "**转出**：人民币 66,048.17 元、美元 3,000.00；**转入**：人民币 87,000.00 元、美元 700.00。"),
    ("total", "CNY：支出 66,048.17，收入 87,000.00；USD：支出 3,000.00，收入 700.00。"),
    ("total", "|币种|转入|转出|\n|:---|---:|---:|\n|美元|700|3000|\n|人民币|87000|66048.17|"),
    ("total", "方向 | CNY | USD\n---|---:|---:\n收进 | 87000 | 700\n付出 | 66048.17 | 3000"),
    ("total", "转出：\n- CNY 66,048.17\n- USD 3,000.00\n转入：\n- CNY 87,000.00\n- USD 700.00"),
    ("count", "| 总笔数 | 入账笔数 | 出账笔数 |\n|---|---|---|\n|14|5|9|"),
    ("count", "一共14笔，其中进5笔、出9笔。"),
    ("count", "共 14 笔，入账 5 笔，出账 9 笔。参考[第 9 行](ftrow:5)"),
    ("peer", "合成乙商贸付给合成甲合计 CNY 71,000.00。\n合成甲付给合成乙商贸合计 CNY 16,666.67。"),
    ("peer", "合成乙商贸 收到 合成甲 16,666.67 元。\n合成甲 收到 合成乙商贸 71,000.00 元。"),
    ("largest", "2026年2月10日，合成甲向合成戊咨询支付人民币 36,500.00 元。"),
    ("payer_most", "付出最多的是 **合成乙商贸**，人民币 71,000.00 元。[二月.csv 第 4 行](ftrow:1280)"),
    ("original", "原件 [二月.csv 第 3 行](ftrow:390)：36,500.00 元。"),
    ("number", "原件 [二月.csv 第 5 行](ftrow:9)原格：交易流水号 = SYN0009；交易时间 = 2026-02-20 09:00:01；"
               "付款人名称 = 合成甲；收款人名称 = 合成丁；交易金额 = 3000.00；交易币种 = USD；摘要 = 境外汇款"),
])
def test_table_prose_and_attached_references(name, reply):
    assert score(name, reply) == []


def test_all_assignments_of_two_currencies_to_two_directions():
    # Same figures in every permutation, with both a compact and a pivot layout.
    truth = ("66,048.17", "87,000.00", "3,000.00", "700.00")
    rows, _, questions = book("first")
    wanted = next(q[2] for q in questions if q[0] == "total")
    for case in permutations(truth):
        a, b, c, d = case
        for reply in (
            f"付出 CNY {a}、USD {c}；收进 CNY {b}、USD {d}。",
            f"|币种|付出|收进|\n|---|---|---|\n|CNY|{a}|{b}|\n|USD|{c}|{d}|",
        ):
            assert not missing(reply, wanted)
            assert bool(judge("total", reply, wanted, rows)) == (case != truth), reply
            assert bool(faults(reply, rows)) == (case != truth), reply


def test_all_assignments_of_three_counts_and_spare_citations():
    for source, name, truth in (("first", "count", (14, 5, 9)), ("second", "q38", (22, 8, 14))):
        for case in permutations(truth):
            n, got, sent = case
            reply = f"共{n}笔，转入{got}笔，转出{sent}笔。[^5] [原文](ftrow:14)"
            assert bool(score(name, reply, source)) == (case != truth), reply


def swap(text, one, other):
    assert one in text and other in text
    return text.replace(one, "§").replace(other, one).replace("§", other)


@pytest.mark.parametrize("source, name, answer", [
    ("first", "total", swap(TOTALS, "66,048.17", "87,000.00")),
    ("first", "total", swap(TOTALS, "| 8 |", "| 4 |")),
    ("first", "total", TOTALS.replace("4 个对方", "3 个对方")),
    ("first", "total", TOTALS + "\n支出 CNY 87,000.00。"),
    ("first", "total", "收入、支出请看参考数：66,048.17 / 87,000.00 / 3,000.00 / 700.00。"),
    ("first", "count", "共14笔，[参见第5行](ftrow:9)及第9行。"),
    ("first", "count", "共14笔，入账9笔，出账5笔。\n" + TOTALS),
    ("first", "payer_most", RANK.replace("71,000.00", "1,280.50") + "\n" + details(2) + "\n参考：71,000.00"),
    ("first", "payer_most", RANK.replace("合成甲，USD", "合成乙商贸，USD")),
    ("first", "payer_most", "当前画布上没有流水。\n" + RANK.replace("当前画布上", "本案全部流水里")),
    ("first", "payee_most", "收到最多的是**合成甲，CNY 8,000.00**。\n" + TOTALS),
    ("first", "peer", "合成乙商贸收进 CNY 71,000.00；合成乙商贸付出 CNY 16,666.67。"),
    ("first", "loan", swap(details(3, 13), "2026-03-19", "2026-01-09")),
    ("first", "loan", swap(details(5, 13), "合成戊咨询", "合成丁")),
    ("first", "largest", "最大一笔支出是 1,280.50 元，付给合成丙物流。\n" + details(7)),
    ("first", "largest", details(7).replace("2026-02-10", "2026-02-14") + "\n另见 2026-02-10。"),
    ("first", "original", details(7).replace("第 3 行", "第 4 行") + "\n其他材料：第 3 行。"),
    ("first", "number", details(9).replace("SYN0009", "SYN0010")),
    ("first", "number", details(9).replace("二月.csv", "三月.csv") + "\n原件目录：二月.csv。"),
    ("first", "last", details(14).replace("手续费", "咨询费") + "\n另有手续费。"),
    ("first", "summary", "运费共 2 笔，合计 CNY 4,731.25。\n[详见第 3 行](ftrow:3)"),
    ("first", "month", "二月本方付出 CNY 5,461.25。"),
    ("first", "evening", details(8, 14).replace("19:59:59", "09:59:59")),
    ("first", "freight", swap(READBACKS["first"]["freight"], "1,280.50", "2,460.75")),
    ("first", "follow", details(1, 5, 8, 13) + "\n" + details(9)),
    ("second", "q01", swap(READBACKS["second"]["q01"], "11笔", "6笔")),
    ("second", "q02", "付给本方钱最多的：测试吴三，CNY 27,600.00。\n" + READBACKS["second"]["q04"]),
    ("second", "q05", "测试远山贸易付出 3 笔，合计 CNY 4,976.05。"),
    ("second", "q12", swap(READBACKS["second"]["q12"], " 600.00", " 7,800.00")),
    ("second", "q20", "付出最多的月份：2026-04，CNY 30,360.40。\n2026-05 付出 CNY 54,875.75。"),
    ("second", "q21", swap(details(101, 102, 103, 104, 115), "2026-04-02", "2026-04-11")),
    ("second", "q22", NIGHT.replace("00:12:33", "12:12:33")),
    ("second", "q22", NIGHT.replace("SYN0108", "SYN0008")),
    ("second", "q22", NIGHT.replace("2 个账户", "1 个账户")),
    ("second", "q22", NIGHT + "\n每天 22:00 至次日 01:00 没有确认查全，以上结果可能不全。"),
    ("second", "q29", details(103).replace("测试周二", "测试海港代理") + "\nUSD"),
    ("second", "q30", details(119).replace("B.csv", "A.csv") + "\n[另参 B.csv 第 6 行](ftrow:6)"),
    ("second", "q35", "共 2 笔。\n" + details(118, 114, 122) + "\n[参考第3行](ftrow:7)"),
    ("second", "q36", details(106, 109)),
    ("second", "q39", READBACKS["second"]["q39"].replace("0012", "0011")),
    ("second", "q40", swap(READBACKS["second"]["q40"], "4,976.05", "9,700.50")),
    ("second", "q41", "支出 CNY 106,727.70、USD 5,000.00，折合人民币 111,727.70。"),
    ("holder", "h1", HOLDERS[0].replace("周测试", "林合成")),
    ("whose", "s31", HOLDERS[3].replace("罗样本", "高示例")),
    ("two", "t1", OTHER_READBACKS["two"]["t1"] + "\n周测试付给林合成 CNY 136,000.00。"),
    ("mixed", "m1", OTHER_READBACKS["mixed"]["m1"].replace("付给 合成丙物流", "付给 合成戊咨询")),
    ("notes", "n1", OTHER_READBACKS["notes"]["n1"].replace("2026-04-02", "2026-04-05")),
])
def test_wrong_bindings_despite_presence_of_original_requirements(source, name, answer):
    rows, _, questions = book(source)
    [wanted] = [q[2] for q in questions if q[0] == name]
    assert not missing(answer, wanted)
    assert judge(name, answer, wanted, rows)



def small(way, peer, amount, code, when, summary, account="9000000000000001"):
    return dict(own="样本甲", own_account=account, way=way, peer=peer, amount=amount,
                currency=code, time=when, summary=summary)


def test_separate_fee_is_money_out_but_not_money_paid_to_the_supplier():
    rows = [
        small("出", "样本乙", "100.00", "CNY", "2026-01-08 13:11:00", "材料款"),
        small("出", "样本银行", "5.01", "CNY", "2026-01-08 13:11:00", "手续费"),
        small("入", "样本乙", "5.01", "CNY", "2026-01-08 14:00:00", "退差额"),
    ]
    assert not faults("本方付出共2笔，合计 CNY 105.01。", rows)
    assert not faults(GROUP + "|样本甲|样本乙|CNY|1|100.00|\n|样本甲|样本银行|CNY|1|5.01|", rows)
    assert faults("样本甲付给样本乙共2笔，合计 CNY 105.01。", rows)
    assert faults("样本乙付给样本甲的手续费合计 CNY 5.01。", rows)
    assert faults("样本甲付给样本银行共2笔，合计 CNY 5.01。", rows)


def test_two_exchange_entries_and_the_same_number_in_other_currencies():
    # Two literal legs. No exchange rate, deduplication or equivalence is supplied.
    rows = [
        small("出", "样本银行", "3499.00", "USD", "2026-02-01 12:00:01", "结汇"),
        small("入", "样本银行", "25276.78", "CNY", "2026-02-01 12:00:02", "结汇"),
        small("出", "样本乙", "25276.78", "USD", "2026-02-02 12:00:03", "付款"),
        small("入", "样本乙", "3499.00", "CNY", "2026-02-02 12:00:04", "退款"),
    ]
    truth = GROUP + "|样本甲|样本银行|USD|1|3,499.00|\n|样本银行|样本甲|CNY|1|25,276.78|"
    assert not faults(truth, rows)
    assert faults(swap(truth, "CNY", "USD"), rows)
    assert faults(swap(truth, "3,499.00", "25,276.78"), rows)
    assert faults("样本甲付给样本银行合计 USD 28,775.78。", rows)
    assert bindings("reverse", truth, rows)


@pytest.mark.parametrize("when", ["2026-05-06", "2026-05-06 00:00:00", ""])
def test_missing_clock_cannot_prove_inclusion_or_exclusion_from_the_night(when):
    rows, files, _ = book("second")
    assert bindings("q22", NIGHT, rows, files) == []
    for i in (0, 7):  # Outside and inside the window in the fully timed ledger.
        changed = [dict(r) for r in rows]
        changed[i]["time"] = when
        assert bindings("q22", NIGHT, changed, files) == ["Unverified time window (unknown clock)"]


def test_other_hours_fixture_and_original_judge_restrictions():
    short = NIGHT
    for n in (103, 108, 114, 122):
        short = short.replace(f"SYN{n:04}", f"SYN{n - 100:04}")
    for text in (NIGHT, short):
        assert not score("q22", text, "second")
        assert not score("q22", text.replace("合计 CNY 9,050.75", "合计 9,050.75 CNY"), "second")
        for change in ("9,050.76", "6,050.75"):
            assert score("q22", text.replace("9,050.75", change), "second")
        assert score("q22", text.replace("3,000.00", ""), "second")


PAIR = """同一本方账户付出又收进相同金额的，有 2 对。金额相同不等于就是还款。
|币种|金额|付出|付出时间|收进|收进时间|付出的流水号和原件位置|收进的流水号和原件位置|状态|
|---|---|---|---|---|---|---|---|---|
|CNY|8,000.00|合成甲 付给 合成丁|2026-01-09 14:02:41|合成丁 付给 合成甲|2026-03-19 17:30:45|SYN0003，[一月.csv 第 4 行](ftrow:3)|SYN0013，[三月.csv 第 4 行](ftrow:13)| |
|CNY|8,000.00|合成甲 付给 合成丁|2026-01-09 14:02:41|合成戊咨询 付给 合成甲|2026-01-28 11:11:11|SYN0003，[一月.csv 第 4 行](ftrow:3)|SYN0005，[一月.csv 第 6 行](ftrow:5)| |"""


def test_repeated_return_amount_does_not_prove_a_pair_or_repayment():
    assert not score("reverse", PAIR)
    assert score("reverse", PAIR.replace("2 对", "1 对"))
    assert score("reverse", PAIR.replace("合成丁 付给 合成甲", "合成甲 付给 合成丁"))
    assert score("reverse", swap(PAIR, "SYN0013", "SYN0005"))
    assert score("reverse", swap(PAIR, "17:30:45", "11:11:11"))
    assert score("reverse", details(3, 3))
    assert score("loan", details(3, 5) + "\n另见2026-03-19。")


def test_matching_roles_need_one_account_and_one_currency_for_a_return_pair():
    rows = [
        small("出", "样本乙", "10.25", "CNY", "2026-01-01 11:00:00", "借款"),
        small("入", "样本乙", "10.25", "CNY", "2026-01-02 11:00:00", "归还"),
    ]
    answer = "样本甲付给样本乙 CNY 10.25。\n样本乙付给样本甲 CNY 10.25。"
    assert not bindings("reverse", answer, rows)
    assert bindings("reverse", answer, [rows[0], dict(rows[1], own_account="9000000000000002")])
    assert bindings("reverse", answer.replace("给样本甲 CNY", "给样本甲 USD"), [rows[0], dict(rows[1], currency="USD")])


def test_earlier_result_quotes_and_hidden_link_targets_cannot_satisfy_current_scope():
    for message in ("这一问没有重新查账，没有得到新的答复。下面是上一次查到的结果。\n\n" + TOTALS,
                    "上一轮结果已过期。\n" + TOTALS, "其他部分（不是查账结果）\n" + TOTALS,
                    "> 收进 CNY 87,000.00、USD 700.00；付出 CNY 66,048.17、USD 3,000.00。",
                    "收进 CNY 87,000.00，支出 CNY 66,048.17，见[原件](ftrow:3000)和[资料](ftrow:700)。"):
        assert score("total", message)
    assert not score("total", TOTALS + "\n\n**其他部分**（不是查账结果）\n\n文件已保存。")


def test_all_legacy_reasons_remain_a_prefix_including_earlier_failure_ids():
    for source, replies in {**READBACKS, **OTHER_READBACKS}.items():
        rows, _, questions = book(source)
        for name, _, wanted, *_ in questions:
            for answer in ("", replies[name] + "\n没有查到 合成甲 付给 合成丁 的流水。\n哪个账户？记混，目录，付款方，已还清，作废。"):
                before = _original_judge(name, answer, wanted, rows)
                assert judge(name, answer, wanted, rows)[:len(before)] == before
    rows = book("first")[0]
    reply = "没有查到 合成甲 付给 合成丁 的流水。\n哪个账户？"
    reasons = ["有这个方向却说没有 合成甲 → 合成丁", "不该有的话 哪个账户"]
    assert legacy_faults(reply, rows, FORBIDDEN["total"]) == reasons
    assert faults(reply, rows, FORBIDDEN["total"])[:2] == reasons
    for name in ("peer", "most", "nobody", "follow", "total", "number", "loan"):
        assert score(name, "这个问题无法回答。")



def test_printed_windows_and_excluded_results_are_local_to_the_block():
    assert not score("q22", NIGHT, "second")
    assert score("q22", NIGHT.replace("次日 01:00", "23:59"), "second")
    assert score("q22", NIGHT + "\n" + details(101), "second")
    assert score("month", "**时间：2026-02-01 至 2026-02-28**\n本方付出合计 CNY 5,461.25。")
    assert not score("month", "**时间：2026-03-01 至 2026-03-31**\n本方付出合计 CNY 5,461.25。")
    assert score("q39", "**账户：6210000000000011**\n" + READBACKS["second"]["q39"], "second")
    boundary = "\n以下是另外查到的，和问话的条件没有全部对上，不能当作对问话的回答。\n"
    assert score("evening", details(8) + boundary + details(14))
    assert not score("evening", details(8, 14) + boundary + details(1))
    split = "**每天 22:00 至 23:59**\n" + details(103, 114, 122) + "\n**每天 00:00 至 01:00**\n" + details(108)
    assert not score("q22", split, "second")


def test_unit_on_a_secondary_leader_keeps_the_primary_role():
    assert not score("payer_most", RANK)
    assert score("payer_most", RANK.replace("合成甲，USD", "合成丁，USD"))
    assert score("payer_most", RANK.replace("商贸，CNY", "商贸，3 笔，CNY"))
    assert not score("payer_most", RANK.replace("商贸，CNY", "商贸，2 笔，CNY"))


def test_overnight_limits_are_minute_inclusive_and_do_not_use_the_day_as_a_clock():
    rows = [small("出", "样本乙", f"{10 + i}.01", "CNY", "2026-04-01 " + clock, "转款")
            for i, clock in enumerate(("21:59:59", "22:00:00", "23:59:59", "00:00:01", "01:00:59", "01:01:00"))]
    scoped = "本方付出共 4 笔，合计 CNY 50.04。\n" + "\n".join(
        f"{r['time']} 样本甲付给样本乙 CNY {r['amount']}。" for r in rows[1:5])
    assert not bindings("q22", scoped, rows)
    for outside in (rows[0], rows[-1]):
        assert bindings("q22", scoped.replace("2026-04-01 22:00:00", outside["time"]), rows)


def test_overall_counts_may_be_explicit_even_without_repeated_units():
    assert not score("count", "共14笔，进5，出9。")
    assert score("count", "共14笔，进9，出5。")



@pytest.mark.parametrize("name, a, b", [
    ("p1", "600.00", "500.00"), ("p3", "3,000.00", "9,750.50"), ("p4", "120,000.00", "128,000.00"),
])
def test_document_and_ledger_values_or_fee_labels_cannot_trade_places(name, a, b):
    truth = OTHER_READBACKS["papers"][name]
    wrong = swap(truth, a, b)
    rows, _, questions = book("papers")
    [wanted] = [q[2] for q in questions if q[0] == name]
    assert not _original_judge(name, wrong, wanted, rows)
    assert judge(name, wrong, wanted, rows)


def test_a_quotation_is_not_a_payment_even_if_it_has_every_figure():
    text = OTHER_READBACKS["mixed"]["m1"]
    assert score("m1", "> " + text.replace("\n", "\n> "), "mixed")
    comparison = ("- 资料《询问笔录.txt》写的是 CNY 600.00。流水里 青样本建材 付给 林合成 全部时间合计 "
                  "CNY 500.00（1 笔），**数字不同**。\n" + DETAIL
                  + "|2026-03-08|青样本建材|林合成|CNY|500.00|往来款|SYN0203|林合成.csv 第 4 行|")
    assert not score("p1", comparison, "papers")
    assert score("p1", comparison.replace("合计 CNY 500.00", "合计 CNY 600.00"), "papers")


def test_a_negative_quote_or_invisible_target_is_no_visible_answer():
    assert score("nobody", "> 没有查到。")
    assert score("q24", "文件见[资料](没有)。", "second")
    assert score("q37", READBACKS["second"]["q37"].replace("测试吴三", "[资料](测试吴三)"), "second")
    assert score("follow", details(1, 8, 10) + "\n> 合成戊咨询。")
    rows, files, _ = book("second")
    assert bindings("q25", "没有查到。", [*rows, dict(rows[1], way="入")], files)


def test_boundary_day_with_no_clock_is_unordered_but_an_earlier_day_is_harmless():
    rows, files, _ = book("first")
    reply = "2026-03-27 手续费。"
    for day in ("2026-03-27", "2026-03-27 00:00:00", "2026-03-27 20:20:20"):
        assert bindings("last", reply, [*rows, dict(rows[0], time=day)], files)
    assert not bindings("last", reply, [*rows, dict(rows[0], time="2026-03-26")], files)



@pytest.mark.parametrize("source,name,truth,detached", [
    ("first", "largest", "最大一笔支出：2026-02-10 合成甲付给合成戊咨询 CNY 36,500.00。",
     "2026-02-10 合成甲付出 CNY 36,500.00。\n参考：合成戊咨询。"),
    ("second", "q29", "测试林一付给测试海港代理 USD 5,000.00。", "测试林一付出 USD 5,000.00。\n参考：测试海港代理。"),
    ("second", "q02", "测试远山贸易，CNY 182,250.00。", "测试林一收进 CNY 182,250.00。\n另见：测试远山贸易。"),
    ("first", "payer_most", RANK, "付出最多的是**合成乙商贸**，另有合成丙物流 CNY 71,000.00。"),
    ("first", "reverse", "合成甲和合成丁同额往返 CNY 8,000.00。", "合成甲付给合成丁 CNY 8,000.00。"),
    ("second", "q36", "测试周二和测试林一一出一进各 5,000.00 元。", "测试林一付给测试周二 CNY 5,000.00。"),
    ("first", "month", "5,461.25 元。", "参见[附件](5,461.25)。"),
])
def test_a_named_holder_or_an_unrelated_mention_is_not_the_counterparty(source, name, truth, detached):
    assert not score(name, truth, source)
    assert score(name, detached, source)


@pytest.mark.parametrize("source, start, length", [("first", 1, 14), ("second", 101, 22)])
def test_every_displayed_payment_and_independently_rotated_fields(source, start, length):
    rows, files, _ = book(source)
    lines = [details(n).splitlines()[-1].split("|") for n in range(start, start + length)]
    # Hold the other seven cells fixed. The donor is another actual payment,
    # chosen before looking at the judge, including for repeated amounts.
    for i, cells in enumerate(lines):
        assert not bindings("", DETAIL + "|".join(cells), rows, files)
        for col in range(1, 9):
            donor = next(row for row in lines[i + 1:] + lines[:i] if row[col] != cells[col])
            changed = cells.copy()
            changed[col] = donor[col]
            assert bindings("", DETAIL + "|".join(changed), rows, files), (source, i, col)


def test_a_changed_literal_changes_the_sum_and_the_winner_without_touching_the_book():
    rows, _, _ = book("first")
    changed = [dict(rows[0], amount="45000.12"), *rows[1:]]
    # 45,000.12 + 21,000.00 falls below the holder's 66,048.17.
    assert bindings("payer_most", RANK, changed)
    assert not bindings("payer_most", "付出最多的是 **合成甲，CNY 66,048.17**。", changed)
    assert bindings("total", TOTALS, changed)
    assert not bindings("total", TOTALS.replace("87,000.00", "82,000.12"), changed)
    assert not bindings("total", TOTALS, list(reversed(rows)))
    assert not bindings("payer_most", RANK, list(reversed(rows)))
    assert rows == book("first")[0]


# Construct reports from inputs, independently of both the formatter and the scorer.
def caption(source, conditions):
    rows = [r for records in book(source)[1].values() for r in records]
    accounts = {r["本方账号"] for r in rows}
    dates = sorted(r["交易时间"][:10] for r in rows)
    return f"**{conditions}**（本案本方账户 {len(accounts)} 个，流水 {dates[0]} 至 {dates[-1]}）\n\n"


def test_report_context_is_checked_separately_from_payment_fields():
    title = caption("second", "每天 22:00 至次日 01:00")
    answer = title + NIGHT.split("\n\n", 1)[1]
    assert not score("q22", answer, "second")
    for old, new in (("账户 2 个", "账户 1 个"), ("04-02 至", "04-03 至"), ("06-30）", "06-29）"),
                     ("次日 01:00", "23:59"), ("22:00", "23:00"), ("2 个对方", "1 个对方")):
        assert old in answer
        assert score("q22", answer.replace(old, new), "second"), (old, new)
    assert score("q22", title + details(103, 108, 114) + "\n" + caption("second", "每天 22:00 至 23:59")
                 + details(122).replace("23:59:10", "00:12:33"), "second")


def test_reverse_totals_are_directional_and_do_not_change_the_primary_listing():
    from decimal import Decimal

    rows, _, questions = book("second")
    wanted = next(q[2] for q in questions if q[0] == "q02")
    own = rows[0]["own"]
    title = caption("second", "收款方：本方")
    incoming = [r for r in rows if r["way"] == "入"]
    cny = [r for r in incoming if r["currency"] == "CNY"]
    payers = {r["peer"] for r in cny}
    totals = {payer: sum(Decimal(r["amount"]) for r in cny if r["peer"] == payer) for payer in payers}
    first, second, *_ = sorted(payers, key=totals.get, reverse=True)
    leader = f"付给本方钱最多的：{first}，CNY {totals[first]:,.2f}。"
    sent = [r for r in rows if r["way"] == "出" and r["currency"] == "CNY"]
    reverse = (f"反过来看，{own}（{len({r['own_account'] for r in sent})} 个账户） 付给 "
               f"{len({r['peer'] for r in sent})} 个对方 CNY {sum(Decimal(r['amount']) for r in sent):,.2f}（{len(sent)} 笔）。")
    table = GROUP + f"|{first}|{own}|CNY|3|{totals[first]:,.2f}|"
    heading = f"共 {len(incoming)} 笔。"
    primary = title + heading + "\n" + leader + "\n" + table + "\n"
    assert not judge("q02", primary + reverse, wanted, rows)
    other_leader = f"收本方钱最多的：{rows[1]['peer']}，CNY 83,000.40。"
    reports = primary + "反过来看，" + other_leader + "\n" + details(101, 115, 111)
    footer = f"以上按各币种金额从大到小列出 3 笔，另有 {len(incoming) - 3} 笔未列。"
    assert not judge("q02", reports + "\n" + footer, wanted, rows)
    for bad in (
        primary.replace("收款方：", "付款方："),
        primary.replace(leader, leader.replace(first, second).replace(f"{totals[first]:,.2f}", f"{totals[second]:,.2f}")),
        primary + reverse.replace("5 个对方", "4 个对方"),
        primary + reverse.replace("2 个账户", "1 个账户"),
        primary + reverse.replace("106,727.70", "214,850.00"),
        primary + reverse.replace("个账户） 付给 5 个对方", "个账户） 付给 " + first),
        reports.replace(other_leader, other_leader.replace("收本方", "付给本方")),
        reports + "\n" + footer.replace("另有 5 笔", "另有 4 笔"),
        reports.replace("SYN0101", "SYN0115"), reports.replace("A.csv 第 2 行", "B.csv 第 2 行"),
        reports.replace("CNY|3|", "CNY|2|"),
    ):
        assert not missing(bad, wanted)
        assert judge("q02", bad, wanted, rows), bad


def test_named_filters_and_other_results_cannot_lend_evidence():
    detail = details(2, 6, 11)
    answer = caption("first", "收款方：合成丙物流；摘要含“运费”") + "共 3 笔。\n" + READBACKS["first"]["freight"]
    assert not score("freight", answer)
    for old, new in (("收款方：", "付款方："), ("：合成丙物流", "：合成乙商贸"),
                     ("“运费”", "“退货款”"), ("共 3 笔", "共 2 笔")):
        assert score("freight", answer.replace(old, new, 1))
    assert score("freight", answer.replace(detail, "") + "\n以下是另外查到的，不能当作对问话的回答。\n" + detail)
    repeated = answer + "\n" + caption("first", "流水号：SYN0002") + details(2)
    note = "流水 SYN0002 在上面不止一项结果里列出，每笔都还是同一笔流水。"
    assert not score("freight", repeated + "\n" + note)
    assert score("freight", repeated + "\n" + note.replace("SYN0002", "SYN0006"))


def test_pending_and_internal_amounts_do_not_change_a_named_holders_total():
    from decimal import Decimal

    rows, files, questions = book("holder")
    owners = {r[0] for r in rows}
    who = next(r[0] for r in rows if questions[0][1].startswith(r[0]))
    paid = [r for r in rows if r[2] == who]
    internal = [r for r in paid if r[3] in owners]
    got = [r for r in rows if r[3] == who]

    def amount(group):
        return f"{sum(Decimal(r[4]) for r in group):,.2f}"

    out = (caption("holder", f"付款方：{who}") + f"{who} 付出共 {len(paid)} 笔，合计 CNY {amount(paid)}，"
           f"其中 {len(internal)} 笔 CNY {amount(internal)} 是本方账户之间互转。")
    incoming = (caption("holder", f"收款方：{who}") + f"{who} 收进共 {len(got)} 笔，合计 CNY {amount(got)}。"
                f"其中 1 组待核，暂按原样分别计。已确认 2 笔 CNY {amount(got[:2])}，待认定 1 笔 CNY {amount(got[2:])}。")
    record = files[who + ".csv"][0]
    row = "|".join(record[key] for key in ("交易时间", "付款人名称", "收款人名称", "交易币种", "交易金额"))
    table = DETAIL + f"|{row}|{record['摘要']}（待核）|{record['交易流水号']}|{who}.csv 第 2 行|"
    answer = out + "\n" + incoming + "\n" + table
    assert not score("h1", answer, "holder")
    for old, new in ((amount(internal), amount(paid)), ("其中 1 笔", "其中 2 笔"), ("1 组待核", "2 组待核"),
                     (amount(got[:2]), amount(got)), (amount(got[2:]), amount(internal)),
                     ("往来款（待核）", "还款（待核）"), ("待认定 1 笔", "待认定 2 笔")):
        assert old in answer
        assert score("h1", answer.replace(old, new, 1), "holder"), old


def test_a_real_smaller_competitor_cannot_claim_first_place_beside_correct_details():
    rows, _, _ = book("first")
    pool = [r for r in rows if r["way"] == "出" and r["currency"] == "CNY"]
    from decimal import Decimal
    first, second, *_ = sorted(pool, key=lambda r: Decimal(r["amount"]), reverse=True)

    def top(row):
        return (f"**{row['currency']} 金额最大的一笔**：{row['time']}，{row['own']} 付给 {row['peer']} "
                f"{row['currency']} {Decimal(row['amount']):,.2f}。\n")

    title = caption("first", "付款方：本方；币种：CNY")
    table = details(7, 4)
    assert not score("largest", title + top(first) + table)
    assert score("largest", title + top(second) + table)
    assert score("largest", title + top(first).replace("最大", "最小") + table)
    assert score("largest", title + top(first).replace("CNY 金额", "USD 金额") + table)


@pytest.mark.parametrize("source,name,original,other", [
    ("first", "nobody", "合成己", "合成庚"),
    ("second", "q24", "测试王五", "测试王六"),
    ("second", "q25", "测试青石建材", "测试远山物流"),
    ("second", "q26", "七月", "八月"),
    ("second", "q27", "欧元", "英镑"),
    ("second", "q31", "SYN0999", "SYN0998"),
])
def test_another_empty_search_does_not_answer_the_question(source, name, original, other):
    truth = READBACKS[source][name]
    wrong = truth.replace(original, other)
    assert truth != wrong
    assert not score(name, truth, source)
    assert score(name, wrong, source)
    assert score(name, wrong + "\n> " + truth, source)


def test_duplicate_group_in_place_of_the_opposite_direction_is_wrong_even_at_the_same_amount():
    rows, _, _ = book("first")
    outgoing, incoming = rows[2], rows[12]
    assert outgoing["way"] != incoming["way"] and outgoing["amount"] == incoming["amount"]
    title = caption("mixed", f"往来涉及：{outgoing['peer']}；金额等于 {outgoing['amount']}")
    out = f"|{outgoing['own']}|{outgoing['peer']}|CNY|1|{outgoing['amount']}|"
    back = f"|{incoming['peer']}|{incoming['own']}|CNY|1|{incoming['amount']}|"
    message = RETURN + "\n" + title + GROUP + out + "\n"
    assert not score("m5", message + back, "mixed")
    assert score("m5", message + out, "mixed")


def test_a_qualification_about_comparison_cannot_mask_a_false_payment():
    from test_canvas_questions import DOCUMENTS

    filename = "退款登记表.docx"
    source = DOCUMENTS[filename][-1]
    rows, _, _ = book("mixed")
    payer, payee = rows[12]["peer"], rows[12]["own"]
    book_value = rows[12]["amount"]
    text = (f"- 资料《{filename}》写的是 CNY {book_value}。流水里 {payer} 付给 {payee} 全部时间合计 "
            f"CNY {book_value}（1 笔）、USD {rows[9]['amount']}（1 笔），没有判断是否相等。\n"
            f"**资料《{filename}》**\n> {source}\n" + details(13))
    assert not score("m6", text, "mixed")
    for old, new in (("合计 CNY " + book_value, "合计 CNY 700.00"), ("写的是 CNY " + book_value, "写的是 CNY 700.00"),
                     (source, source.replace("8,000", "7,000")), ("USD 700.00", "CNY 700.00")):
        assert old in text
        assert score("m6", text.replace(old, new, 1), "mixed")


def test_contract_difference_and_quotation_cannot_be_replaced_with_true_but_unrelated_figures():
    from test_canvas_questions import DOCUMENTS

    text = OTHER_READBACKS["mixed"]["m1"]
    assert not score("m1", text, "mixed")
    assert score("m1", text.replace("价款少", "价款多"), "mixed")
    assert score("m1", text.replace("268.75", "20.00") + "\n> 268.75", "mixed")
    quoted = DOCUMENTS["运输合同.docx"][1].splitlines()[0]
    excerpt = "**资料《运输合同.docx》**\n> " + quoted + "\n"
    # The older, paraphrased price line must not pass for a literal excerpt.
    assert score("m1", excerpt + text, "mixed")
    evidence = excerpt + text.partition("\n")[2]
    assert not score("m1", evidence, "mixed")
    assert score("m1", evidence.replace("5,000.00", "20.00", 1), "mixed")


def test_followup_line_must_belong_to_the_largest_payment_to_that_payee():
    text = READBACKS["second"]["q40"]
    assert not score("q40", text, "second")
    for other in (details(102), details(119), details(101), ""):
        assert score("q40", text.replace(details(107), other), "second")


def test_a_casewide_ranking_after_a_filtered_summary_has_its_own_competition():
    rows, _, _ = book("first")
    from decimal import Decimal
    sent = [r for r in rows if r["way"] == "出" and r["currency"] == "CNY"]
    total = sum(Decimal(r["amount"]) for r in sent)
    prefix = caption("first", "付款方：本方") + f"本方付出 CNY {total:,.2f}。\n"
    assert not score("payer_most", prefix + RANK)
    # The owner is a true payer and leads the filtered result, but loses overall.
    assert score("payer_most", prefix + RANK.replace("合成乙商贸，CNY 71,000.00", f"{sent[0]['own']}，CNY {total:,.2f}")
                 + "\n" + RANK)


def test_reported_time_coverage_is_independent_of_whether_the_gap_has_a_payment():
    for start, end in (("22:01", "01:00"), ("22:00", "00:59"), ("21:59", "01:00"), ("22:00", "01:01")):
        # The same four records fall in all five windows.
        wrong = NIGHT.replace("22:00 至次日 01:00", f"{start} 至次日 {end}")
        assert score("q22", wrong, "second")
    assert not score("q22", NIGHT, "second")


def test_a_true_original_for_a_different_payment_cannot_support_the_listed_one():
    rows, files, _ = book("second")

    def readback(line):
        record = files["A.csv"][line - 2]
        cells = "；".join(f"{k} = {record[k]}" for k in ("交易时间", "交易金额", "交易币种"))
        return f"原件 A.csv 第 {line} 行原格：{cells}"

    title = caption("second", "收款方：" + rows[6]["peer"])
    shown = READBACKS["second"]["q40"].replace(DETAIL, title + DETAIL)
    assert not score("q40", shown + "\n" + readback(8), "second")
    assert score("q40", shown + "\n" + readback(3), "second")
    assert score("q40", shown + "\n" + readback(8) + "\n" + readback(8), "second")
    assert score("q40", shown + "\n" + shown.splitlines()[-1], "second")


def test_a_result_cannot_both_apply_and_disavow_the_same_named_filter():
    holder = book("holder")[2][0][1].split("一共")[0]
    answer = caption("holder", "往来涉及：" + holder) + HOLDERS[0]
    assert not score("h1", answer, "holder")
    assert score("h1", answer + f"\n以上没有按“{holder}”筛选。", "holder")


def test_false_participant_and_empty_result_captions_cannot_hide_behind_a_correct_statement():
    row = book("second")[0][21]
    alias = row["peer"].removeprefix("测试")
    title = caption("second", "收款方：" + alias).strip()
    heading = f"{title}（问话里的“{alias}”按本案的“{row['peer']}”查，不是按星期二查）\n"
    assert not score("q17", heading + details(122), "second")
    assert score("q17", heading.replace(row["peer"], row["own"]) + details(122), "second")
    negative = caption("second", "没有查到符合条件的流水：流水号：SYN0998")
    assert score("q31", negative + READBACKS["second"]["q31"], "second")
