"""Which way the money in a file went is read from the request by the program, never left to the model."""
import json
from time import monotonic
from decimal import Decimal

import pytest

from app import analysis_snapshot
from app.services import canvas_flows, canvas_pairs, canvas_paths, case_database
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_sums import asker, load

LIN = ("6200000000000101", "林合成")
ZHOU, BING, WU, QIAN = (("6200000000000201", "周测试"), ("6200000000000202", "丙测试商行"),
                        ("6200000000000203", "戊样例"), ("6200000000000204", "钱样例"))
ROWS = [(LIN, f"2025-03-0{day} 10:00:00", payer, payee, amount, "CNY") for day, (payer, payee, amount) in enumerate([
    (LIN, ZHOU, "100000.00"), (LIN, ZHOU, "28000.00"), (LIN, BING, "30000.00"), (LIN, BING, "20000.00"), (LIN, WU, "6000.00"),
    (QIAN, LIN, "200000.00")], 1)]
PAID, GOT = Decimal(184000), Decimal(200000)

EACH = "给林合成、周测试各做一个 Excel，列出付款"
OUT = [
    "把林合成的付款按收款方汇总，做成 Excel 表，保存为 付款汇总.xlsx，最后一行是合计。",
    "用 office 技能新建 付款明细.xlsx，列出林合成的每笔付款：时间、收款方、金额，最后一行合计，保存到本案文件夹。",
    "把林合成的付款情况写成一份 Word 报告，保存为 付款报告.docx", "把林合成的付款做成两页 PowerPoint，保存为 付款汇报.pptx",
    "林合成付给别人的钱按收款人汇总成表", "林合成一共付出了多少？做成 Excel", "导出林合成2025年3月支付的全部款项",
    "林合成都付给了谁，列个表", "把林合成的支出按月汇总成表", "林合成花了多少钱，整理成 Word", "列出林合成对外付款的明细表",
    "林合成付款明细表，要时间、收款方、金额", "林合成的付款，不要把收款算进去，做成表", "付款方是林合成的流水做成表", "林合成把钱转给了哪些人，做成表",
    "本方付出的钱按收款方汇总成表"]
IN = [
    "把林合成的收款按付款方汇总，做成 Excel 表，最后一行合计", "列出林合成收到的每笔钱：时间、付款方、金额", "把付给林合成的钱做成表",
    "谁付给林合成钱，做成 Excel", "把林合成的收入做成 Word 报告", "林合成的进账按月汇总", "别人给林合成的钱列成表",
    "收款方为林合成的流水做成表", "谁给了林合成钱，列成表", "给林合成转过钱的人列个表", "林合成收款明细做成两页 PPT", "把本方收到的钱做成表"]
OPEN = ["把林合成的付款和收款各做一张表", "把林合成的流水做成 Excel", "列出林合成的付款方和金额", "林合成付了多少、收了多少，做成表",
        "给林合成的付款做一张表", "林合成的转账做成表", "林合成的收支情况做成表"]
# What a model may fill in for any of them.
TRIED = [{"payee": "林合成"}, {"payer": "林合成"}, {"party": "林合成"}, {}, {"payer": "本方"}, {"payee": "本方", "by": "对方"},
         *({"money": one} for one in canvas_flows.MONEY), {"payer": "周测试"}, {"payee": "林合成", "party": "周测试"}]


@pytest.fixture
def case(client, make_case):
    cid = load(client, make_case, ROWS)
    yield {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
    case_database.release(cid)


def export(desktop, grant, question, **arguments):  # noqa: F811
    result = send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": "case_db_export", "arguments": arguments, "question": question}})
    return json.loads(result["content"][0]["text"])


def total(found):
    return sum(Decimal(row[6]) for row in found["rows"])


LISTED = [("把林合成转给周测试的每一笔做成表格", {"payer": ["林合成"], "payee": ["周测试"]}), ("钱样例转给林合成的款项做成表", {"payer": ["钱样例"], "payee": ["林合成"]}),
          ("林合成给周测试付款的明细，做成 Excel", {"payer": ["林合成"], "payee": ["周测试"]}),
          ("林合成从钱样例那里收到的钱做成 Excel", {"payer": ["钱样例"], "payee": ["林合成"]}),
          ("把林合成付给周测试和丙测试商行的钱列成表", {"payer": ["林合成"], "payee": ["周测试", "丙测试商行"]}), ("收到林合成的每笔钱做成表", {"payer": ["林合成"]}),
          ("把由林合成收取的货款做成 Excel", {"payee": ["林合成"]}), ("由林合成付款的流水做成表", {"payer": ["林合成"]}), ("把林合成的美元付款做成表", {"payer": ["林合成"]}),
          ("把林合成和周测试的付款做成 Excel", {"payer": ["林合成", "周测试"]}), ("周测试和丙测试商行收到的钱做成 Excel", {"payee": ["周测试", "丙测试商行"]}),
          ("林合成5万元以上的付款做成表", {"payer": ["林合成"]}), ("周测试是谁？一共付给他多少钱？", {"payee": ["周测试"]}), ("周测试，一共从他那里收了多少钱？", {"payer": ["周测试"]}),
          ("林合成和周测试是谁？一共付给他多少钱？", None),
          # A file made for somebody, and one direction said by itself: it is theirs.
          *((one, {"payer": ["林合成", "周测试"]}) for one in (
              "给林合成、周测试各做一个 Excel，列出付款", "给林合成和周测试各做一份 Excel，列出每笔付款的时间、收款方、金额，最后一行合计", "林合成、周测试各做一个 Excel，内容是付款明细，表头用斜体",
              "为林合成、周测试分别生成 Word 报告，写明付出的钱", "给林合成、周测试各做一个 Excel 列出付款", "给林合成、周测试各做一个 Excel，只要转出，按收款方汇总",
              "给林合成、周测试各做一个 Excel，列出付款，分别保存为 林合成付款.xlsx 和 周测试付款.xlsx", "请给林合成、周测试各导出一个 Excel：列出2025年3月5万元以上的付款",
              "给林合成、周测试各做一个 Excel，只要付款不要收款", "给林合成、周测试各做一个 Excel，列出付款，不要收款", "给林合成、周测试各做一个 Excel，列出付款，按对方汇总，写明时间、收款方、金额，另存一份到桌面",
              "给林合成、周测试各做一个 Excel，列出付款，按收款方分组，每组小计，保存到本案文件夹",
              *("给林合成、周测试各做一个 Excel，列出付款，" + rest for rest in ("分别命名为 林合成付款明细 和 周测试付款明细", "另存一份到桌面", "保存为 付款.xlsx", "分别保存为 林合成.xlsx 和 周测试.xlsx", "放在一张表里", "按月汇总", "单笔5万元以上", "金额保留两位小数", "按时间排序，最后3行加粗")), "给林合成、周测试各做一个 Excel，列出付款明细和合计，按时间从早到晚排序，表头加粗，不要公式，保存到本案文件夹")),
          *((one, {"payee": ["林合成", "周测试"]}) for one in ("给林合成、周测试各做一个 Excel，列出收款", "给林合成、周测试各做一份 Word，写明收到的钱和付款方")),
          ("给林合成做一个 Excel，列出他的收款", {"payee": ["林合成"]}),
          # Both, neither, another's, or no more than doubtful: as before.
          *((one, None) for one in (
              "给林合成做一张付款表", "给林合成、周测试各做一个付款表", "给林合成、周测试各做一个 Excel，列出收付款", "给林合成、周测试各做一个 Excel，列出收付款明细", "列出林合成的收付款，做成 Excel",
              "给林合成、周测试各做一个 Excel，列出付给林合成的款", "给林合成、周测试各做一个 Excel，列出林合成收到的付款", "给林合成、周测试各做一个 Excel，列出收到的付款", "给林合成、周测试各做一个 Excel，列出付款和收款", "给林合成、周测试各做一个 Excel，列出付款，再列出收款", "给林合成、周测试各做一个 Excel", "给林合成、周测试各做一个 Excel，列出付款方",
              "给林合成、周测试各做一个 Excel，列出谁付款", "给林合成、周测试各做一个 Excel，列出客户付款", "给林合成、周测试各做一个 Excel，列出付款给他们的人", "给林合成、周测试各做一个 Excel，列出付给丙测试商行的钱",
              "给林合成、周测试各做一个 Excel，列出付款，包括付给丙测试商行的", "给林合成、周测试各做一个 Excel，列出付款，也要别人给的钱", "给林合成做一个付款 Excel，给周测试做一个收款 Excel",
              "给林合成做一个 Excel，要流水，收款不列", "给林合成、周测试各做一个 Excel，一张表列全部流水，一张表列付款", "给林合成做一个 Excel，列出全部流水，再汇总付款",
              *("给林合成、周测试各做一个 Excel，" + rest for rest in (
                  "列出流水，收款不要", "收款不用列", "列出全部流水，收款不算", "列出流水明细，付款不要", "不要只列付款，收款也要", "不要只列付款，也列出收款", "不要只列收款，付款也要列", "列出付款，不要漏掉收款", "列出付款，不要把收款漏了",
                  "列出流水，不要收款", "列出付款，回款也要", "列出付款，另附回款情况", "列出付款，到账也列出", "列出付款，来款也要", "列出付款，进来的钱也要", "列出付款，打进来的也要", "列出付款，两边都要", "列出付款，另附全部流水",
                  "列出付款，再加一张全部流水明细", "列出所有流水，按收款方汇总付款", "列出付款和全部流水", "列出流水和付款", "列出和他们的付款", "列出付款，保存为 Excel 并附全部流水",
                  "列出付款，不要去掉收款", "列出付款，不要剔除收款", "列出收款，不要去掉付款", "列出付款，保存为 Excel 并列出全部交易", "列出付款，保存到本案文件夹并列出进来的钱", "列出付款，保存为 Excel 并把打进来的钱也写上",
                  "列出付款（包括全部流水）", "列出流水明细（付款合计）", "列出付款，别人的也要",
                  "列出付款，分别存为付款和进项两张表", "列出付款，存成付款和对方打来的两张表", "列出付款，保存为付款和其他两张表", "列出付款，保存为付款、贷方两张表", "列出付款，全部也要", "列出付款，保存为 林合成收付款.xlsx", "列出付款，保存为 往来明细.xlsx", "列出付款，保存为 进项.xlsx", "列出付款，保存为 收款.xlsx", "列出付款，保存为 进项.xlsx 和 付款.xlsx", "列出付款以及全部", "列出付款（包括全部内容）")),
              "给林合成、周测试各做一个 Excel，列出付款，不要周测试的", "给林合成、周测试各做一个 Excel，列出付款往来")),
          *((one, None) for one in ("林合成和周测试的往来做成表", "把全部流水做成 Excel", "把付款做成表", "把林合成的付款和周测试的收款做成 Excel",
                                    "替林合成付款的记录做成表", "把林合成的付款跟周测试的收款做成 Excel",
                                    "林合成付给周测试、周测试付给丙测试商行的钱做成表", "林合成付给周测试、丙测试商行付给戊样例的钱", "周测试有没有给他打过钱？", "把林合成的付款做成 Excel，除了付给周测试的",
                                    "除付给周测试的以外，林合成的付款做成表", "林合成付给周测试以外的人的钱", "林合成的付款，付给周测试的不要", "林合成除了周测试以外的付款", "林合成的付款，周测试的除外", "林合成的付款被退回的流水", "林合成代周测试付款的记录",
                                    "林合成被付款的记录", "林合成的支付宝收款做成表", "林合成没有付款的合同", "其他人的付款做成表"))]


def test_the_request_is_read_or_left_open(case):
    """Read rightly or not at all. What is not read is shown both ways."""
    own = lambda question, side: {side: [None if "本方" in question else "林合成"]}  # noqa: E731
    wanted = [*((one, own(one, "payer")) for one in OUT), *((one, own(one, "payee")) for one in IN), *((one, None) for one in OPEN), *LISTED]
    snap = case_database.snapshot(case["case_id"])
    with case_database.checked_read(snap, "select flow_no from ledger_rows"):
        read = {one: canvas_pairs.ways(snap.connection, canvas_paths.split(one)[0], None, one) for one, _ in wanted}
        assert read == dict(wanted)
        before = {"payer": ["林合成"]}
        # Many names, and a last word that is not known: read at once all the same.
        many = "、".join(["林合成付款表", "周测试付款表"] * 40)
        begun = monotonic()
        for end in ("", "这几个文件"):
            canvas_pairs.ways(snap.connection, EACH + "，分别保存为 " + many + end)
        assert monotonic() - begun < 2
        after = lambda question: canvas_pairs.ways(snap.connection, question, before)  # noqa: E731
        assert after("把上面的付款做成 Excel") == after("把他的付款列成表") == before and after("把他的收款做成表") == {"payee": ["林合成"]}
        assert after("周测试付给他的钱做成表") is None
        assert canvas_pairs.left_out(snap.connection, "林合成的付款，不要漏掉付给周测试的") == []
        assert after("把所有流水做成表") is after("把上面的收款做成表") is None


@pytest.mark.parametrize("question,way", [(OUT[0], "payer"), (OUT[1], "payer"), (OUT[-1], "payer"), (IN[0], "payee"), (IN[2], "payee"), (IN[-1], "payee")])
def test_a_file_never_shows_the_other_direction(question, way, case, client, desktop):  # noqa: F811
    """Whatever the model fills in, the rows are of the direction asked for, all of them, or there are none."""
    for conditions in TRIED:
        grant = register(desktop, binding(client, case))
        found = export(desktop, grant, question, conditions=conditions)
        if "right" in found:
            assert "split" not in found and found["right"][way] in ("林合成", "本方"), (conditions, found)
            conditions = found["right"]
            found = export(desktop, grant, question, conditions=conditions)
        if conditions == {"payee": "林合成", "party": "周测试"} and way == "payee":
            assert found["refused"].startswith("没有查到")  # The side asked for, and of that only what 周测试 paid.
            continue
        # 周测试 stands in no such request: filled in by the model alone, that name is no limit of what is put right.
        assert total(found) == (PAID if way == "payer" else GOT), (conditions, found)


@pytest.mark.parametrize("question", OPEN[:3])
def test_a_file_without_a_direction_names_both(question, case, client, desktop):  # noqa: F811
    for conditions in TRIED[:4]:  # Even where it named nobody.
        grant = register(desktop, binding(client, case))
        found = export(desktop, grant, question, conditions=conditions)
        assert [one["name"] for one in found["split"]] == ["林合成付出", "林合成收进"], (conditions, found)
        assert [total(export(desktop, grant, question, conditions=one["conditions"], each=True)) for one in found["split"]] == [PAID, GOT]


def test_what_the_sums_are_by_is_read_from_the_request(case, client, desktop):  # noqa: F811
    grant = register(desktop, binding(client, case))
    found = export(desktop, grant, OUT[0], conditions={"payer": "林合成"})
    assert [(line[1], line[3], line[4]) for line in found["sums"]] == [
        ("周测试", "2", "128000.00"), ("丙测试商行", "2", "50000.00"), ("戊样例", "1", "6000.00")]


def test_amounts_of_the_other_direction_are_found_in_words(case, client, desktop):  # noqa: F811
    grant = register(desktop, binding(client, case))
    amounts = ["184000.00", "200000", "128000", "200000.00"]
    assert export(desktop, grant, OUT[2], against=amounts) == {"against": ["200000", "200000.00"]}
    grant = register(desktop, binding(client, case))
    assert export(desktop, grant, IN[4], against=amounts) == {"against": ["184000.00", "128000"]}
    grant = register(desktop, binding(client, case))
    assert export(desktop, grant, OPEN[0], against=amounts) == {"against": []}


@pytest.mark.parametrize("question,said", [
    *((one, "林合成 付出共 5 笔，合计 CNY 184,000.00") for one in ("林合成的付款按收款方汇总", "林合成付款一共多少", "林合成的支出有多少", "谁收了林合成的钱")),
    *((one, "林合成 收进共 1 笔，合计 CNY 200,000.00") for one in ("林合成的收款按付款方汇总", "林合成收款一共多少", "谁付给林合成钱", "付给林合成的钱有多少"))])
def test_an_answer_is_put_right_once(question, said, case):
    for conditions in ({"payee": "林合成", "by": "对方"}, {"payer": "林合成"}, {"party": "林合成"}, {}):
        assert said in asker(case["case_id"], question)(**conditions), conditions


@pytest.mark.parametrize("question,way,count,amount", [
    ("把周测试的付款做成 Excel，最后一行合计", "payer", 2, "73000.00"), ("把周测试的收款做成 Excel，最后一行合计", "payee", 3, "136000.00")])
def test_one_of_several_own_holders_keeps_the_direction(question, way, count, amount, client, make_case, desktop):  # noqa: F811
    cid = load(client, make_case)
    try:
        for conditions in ({"payer": "周测试"}, {"payee": "周测试"}, {"party": "周测试"}, {"payer": "本方"}, {},
                           *({"party": "周测试", "money": one} for one in canvas_flows.MONEY)):
            grant = register(desktop, binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}))
            found = export(desktop, grant, question, conditions=conditions)
            if "right" in found:
                assert found["right"][way] == "周测试", (conditions, found)
                found = export(desktop, grant, question, conditions=found["right"])
            assert (len(found["rows"]), total(found)) == (count, Decimal(amount)), (conditions, found)
    finally:
        case_database.release(cid)


def parts(desktop, grant, question, conditions):  # noqa: F811
    found = export(desktop, grant, question, conditions=conditions)
    return {one["name"]: (len(rows["rows"]), total(rows)) for one in found["split"]
            for rows in [export(desktop, grant, question, conditions=one["conditions"], each=True)]}


@pytest.mark.parametrize("question", ["把周测试的流水做成 Excel", "把周测试的付款和收款各做一张表"])
def test_one_of_several_own_holders_is_shown_both_ways_alone(question, client, make_case, desktop):  # noqa: F811
    cid = load(client, make_case)
    try:
        for conditions in ({"party": "周测试"}, {"payer": "本方"}, {"payee": "本方"}, {}, *({"party": "周测试", "money": one} for one in canvas_flows.MONEY), {"party": "林合成"}, {"payer": "林合成", "payee": "周测试"}):
            grant = register(desktop, binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}))
            assert parts(desktop, grant, question, conditions) == {
                "周测试付出": (2, Decimal(73000)), "周测试收进": (3, Decimal(136000))}, conditions
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("question,wanted", [
    ("把林合成付给周测试和丙测试商行的钱做成 Excel", {"林合成付给周测试": (2, 128000), "林合成付给丙测试商行": (2, 50000)}),
    ("把周测试和丙测试商行收到的钱做成 Excel", {"周测试收进": (2, 128000), "丙测试商行收进": (2, 50000)})])
def test_nobody_of_several_named_is_left_out(question, wanted, case, client, desktop):  # noqa: F811
    for conditions in ({"payer": "林合成"}, {"payee": "周测试"}, {"payer": "林合成", "payee": "周测试"}, {}):
        assert parts(desktop, register(desktop, binding(client, case)), question, conditions) == wanted, conditions


def test_what_is_not_there_and_what_was_not_left_out_is_said(case, client, desktop):  # noqa: F811
    grant = register(desktop, binding(client, case))
    assert export(desktop, grant, IN[0], conditions={"payee": "林合成", "payer": "周测试"})["empty"] is True
    grant = register(desktop, binding(client, case))
    question = "把林合成的付款做成 Excel，不含付给周测试的"
    split = export(desktop, grant, question, conditions={"payer": "林合成"})["split"]
    found = export(desktop, grant, question, conditions=split[0]["conditions"], each=True)
    # Physical source rows 2 and 3 paid Zhou. The other three debits remain.
    assert "不含：周测试" in found["title"] and not any("没有去掉" in line for line in found["notes"])
    assert sorted((row[3], Decimal(row[6])) for row in found["rows"]) == [
        (BING[1], Decimal("20000.00")), (BING[1], Decimal("30000.00")), (WU[1], Decimal("6000.00"))]
    assert total(found) == PAID - Decimal("128000.00")


@pytest.mark.parametrize("question", ["把林合成的付款和周测试的收款做成 Excel", "把林合成的付款做成 Excel，除了付给周测试的", "林合成付给周测试、周测试付给丙测试商行的钱做成表，另加本方的付款"])
def test_what_is_not_surely_read_shows_everyone_named_both_ways(question, case, client, desktop):  # noqa: F811
    for conditions in ({"payer": "林合成"}, {"payee": "周测试"}, {"payer": "本方"}, {}, {"payer": "林合成", "payee": "周测试"}, {"payer": "林合成", "party": "周测试"}):
        found = export(desktop, register(desktop, binding(client, case)), question, conditions=conditions)
        assert {"林合成付出", "林合成收进"} <= {one["name"] for one in found["split"]}, (conditions, found)
        assert {"周测试付出", "周测试收进"} <= {one["name"] for one in found["split"]}, (conditions, found)
        assert "周测试付给丙" not in question or "丙测试商行收进" in {one["name"] for one in found["split"]}


@pytest.mark.parametrize("question", ["把全部流水做成 Excel，不要周测试的", "把所有付款做成 Excel，除了付给周测试的", "把本方的付款做成 Excel，不含付给周测试的", "把他的付款做成 Excel，除了付给周测试的",
                                      "林合成除了周测试以外的付款做成表", "把所有付款做成 Excel，除了付给周测试的，还要最后一行合计", "把全部流水做成 Excel，剔除周测试的，也要按月汇总",
                                      "把所有付款做成 Excel，除了付给周测试的，还要去掉付给丙测试商行的"])
def test_whom_the_request_leaves_out_is_never_all_that_is_shown(question, case, client, desktop):  # noqa: F811
    # Keep the original broad control and compute the requested subset from the independent input.
    assert sum(Decimal(v) for _, _, payer, _, v, _ in ROWS if payer == LIN) == PAID == Decimal("184000")
    omitted = {ZHOU, BING} if "去掉付给丙测试商行" in question else {ZHOU}
    kept = [Decimal(v) for _, _, payer, payee, v, _ in ROWS if payer == LIN and payee not in omitted]
    assert sum(kept) == (Decimal("6000") if BING in omitted else Decimal("56000"))
    for conditions in ({}, {"payer": "林合成"}, {"payer": "林合成", "payee": "周测试"}, {"payer": "林合成", "party": "周测试"}):
        assert parts(desktop, register(desktop, binding(client, case)), question, conditions) == {
            "本方付出": (len(kept), sum(kept)), "本方收进": (1, GOT)}, conditions


def test_what_went_between_two_is_shown_both_ways(case, client, desktop):  # noqa: F811
    for conditions in ({}, {"payer": "林合成"}, {"party": "周测试"}):
        found = export(desktop, register(desktop, binding(client, case)), "林合成和周测试的往来做成表", conditions=conditions)
        assert [one["name"] for one in found["split"]] == ["林合成付给周测试", "周测试付给林合成"], conditions


def test_a_direction_that_is_empty_stays_empty_when_it_was_looked_up_before(case, client, desktop):  # noqa: F811
    grant = register(desktop, binding(client, case))
    for _ in range(3):
        assert export(desktop, grant, "把周测试的流水做成 Excel", conditions={"payer": "周测试"}, each=True).get("empty") is True


def test_an_own_holder_who_is_left_out_is_not_all_that_is_shown(client, make_case, desktop):  # noqa: F811
    cid = load(client, make_case)
    try:
        grant = register(desktop, binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}))
        found = parts(desktop, grant, "把全部流水做成 Excel，不要周测试的", {"payer": "本方"})
        assert found == {"本方付出": (7, Decimal(257000)), "本方收进": (5, Decimal(139500))}
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("question,names", [("把林合成和周测试的收支做成 Excel", ("林合成", "周测试")), ("把周测试和丙测试商行的收支做成 Excel", ("周测试", "丙测试商行")),
                                            ("除了周测试的流水，还要丙测试商行的流水，做成 Excel", ("周测试", "丙测试商行"))])
def test_what_each_of_two_moved_is_not_only_what_went_between_them(question, names, case, client, desktop):  # noqa: F811
    for conditions in ({}, {"payer": "本方"}, {"payer": names[0], "payee": names[1]}):
        found = export(desktop, register(desktop, binding(client, case)), question, conditions=conditions)
        assert [one["name"] for one in found["split"]] == [name + way for name in names for way in ("付出", "收进")], conditions


def test_beside_the_file_an_answer_has_no_sums_that_were_read_for_it(case, client, desktop):  # noqa: F811
    grant = register(desktop, binding(client, case))

    def said(**arguments):
        return send(desktop, {"method": "tools/call", "grant": grant, "params": {
            "name": "case_db_answer", "arguments": arguments, "question": OUT[1]}})["content"][0]["text"]
    export(desktop, grant, OUT[1], conditions={"payer": "林合成"})
    told = said(text="主要付给周测试。", other=True, holds="文件里的内容")
    assert told.startswith("文件里的内容\n\n") and "主要付给周测试" in told and "184,000.00" not in told
    assert said(text="", late=True, holds="文件里的内容") == "文件里的内容"
    assert "184,000.00" in said(text="", late=True)  # Without a file it is still an answer.
    # What was read for the person, and not for the file, stands beside it, whatever the model says or leaves out.
    both = "把林合成的付款做成 Excel，并告诉我钱样例一共付出多少"
    export(desktop, grant, both, conditions={"payer": "林合成"})
    for text in ("", "主要付给周测试。"):
        for name, arguments in (("case_db_summary", {"payer": "钱样例"}), ("case_db_answer", {"text": text, "other": True, "holds": "文件里的内容"})):
            told = send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": both}})["content"][0]["text"]
        assert told.startswith("文件里的内容\n\n**付款方：钱样例**") and "200,000.00" in told and text in told


def test_of_one_own_person_named_the_answer_has_that_persons_sums(client, make_case):
    cid = load(client, make_case, [*ROWS, (ZHOU, "2025-03-07 10:00:00", ZHOU, WU, "5000.00", "CNY"), (ZHOU, "2025-03-08 10:00:00", QIAN, ZHOU, "7000.00", "CNY")])
    for given, name in (({"payer": "本方"}, "付款方：周测试"), ({"payee": "本方"}, "收款方：周测试")):
        assert f"**{name}**" in asker(cid, "把周测试的付款和收款各做一张表")(**given)
    case_database.release(cid)


@pytest.mark.parametrize("question,conditions,names,others", [
    ("给林合成、周测试各做一个 Excel，列出付款", {"payer": "林合成"}, ["林合成付出"], ["周测试"]),
    ("给林合成、周测试各做一个 Excel，列出付款", {"party": "周测试"}, ["周测试付出"], ["林合成"]),
    ("给林合成、周测试各做一个 Excel，列出付款", {"payee": "周测试"}, ["周测试付出"], ["林合成"]),
    ("给林合成、周测试各做一个 Excel，列出收款", {"payer": "周测试"}, ["周测试收进"], ["林合成"]),
    ("给林合成、周测试各做一个 Excel，列出付款和收款", {"payer": "林合成"}, ["林合成付出", "林合成收进"], ["周测试"]),
    ("把林合成付给周测试、丙测试商行的钱各做一个 Excel", {"payer": "林合成", "payee": "周测试"}, ["林合成付给周测试"], ["丙测试商行"]),
    ("给林合成、周测试各做一个 Excel，列出付给丙测试商行的钱", {"payer": "林合成"}, ["林合成付出", "林合成收进"], ["周测试"]),
    # One file for all of them.
    ("把林合成、周测试的付款分别导出到一个 Excel", {"payer": "林合成"}, ["林合成付出", "周测试付出"], None),
    ("把林合成和周测试的付款分别列出，做成一个 Excel", {"payer": "林合成"}, ["林合成付出", "周测试付出"], None),
    ("林合成付给周测试、周测试付给丙测试商行的钱做成 Excel，列出每笔时间和金额，最后一行合计", {"payer": "林合成"}, ["林合成付给周测试", "周测试付给丙测试商行"], None),
    # Nobody in particular filled in, or sheets that may be of one file: everybody is in it.
    ("给林合成、周测试各做一个 Excel，列出付款", {}, ["林合成付出", "周测试付出"], None),
    ("给林合成、周测试各做一个 Excel", {}, ["林合成付出", "林合成收进", "周测试付出", "周测试收进"], None),
    ("把林合成和周测试的付款各做一张表", {"payer": "林合成"}, ["林合成付出", "周测试付出"], None),
    *(("林合成付给周测试、周测试付给丙测试商行的钱做成表", conditions, ["林合成付给周测试", "周测试付给丙测试商行"], None)
      for conditions in ({"payer": "林合成"}, {"payee": "周测试"}, {"payer": "本方"}, {}, {"payer": "林合成", "payee": "周测试"}, {"payer": "林合成", "party": "周测试"}))])
def test_each_file_holds_whom_it_is_for_and_each_payment_put_whole(question, conditions, names, others, case, client, desktop):  # noqa: F811
    split = export(desktop, register(desktop, binding(client, case)), question, conditions=conditions)["split"]
    assert [one["name"] for one in split] == names and all(one.get("others") == others for one in split)


@pytest.mark.parametrize("further", ["，另加一张本方付款汇总表", "，同时列出本方的全部付款", "，以及全案的付款明细", "，另外把全部支出按月汇总"])
def test_a_second_wish_is_not_lost_behind_payments_put_whole(further, case, client, desktop):  # noqa: F811
    split = export(desktop, register(desktop, binding(client, case)), "林合成付给周测试、周测试付给丙测试商行的钱做成 Excel" + further, conditions={"payer": "本方"})["split"]
    assert {"林合成付出", "周测试付出"} <= {one["name"] for one in split}


@pytest.mark.parametrize("question,whole", [
    ("林合成付给周测试、周测试付给丙测试商行的钱做成表", True), ("林合成付给周测试和钱样例付给林合成的钱各多少", True),
    # A time or a limit belongs to the sum, and the program does not leave it out.
    ("3月林合成付给周测试、周测试付给丙测试商行的钱做成表", False), ("林合成付给周测试、周测试付给丙测试商行超过1万元的钱", False)])
def test_an_answer_on_payments_put_whole_has_each_of_them(question, whole, case, client, desktop):  # noqa: F811
    grant = register(desktop, binding(client, case))
    for name, arguments in (("case_db_summary", {"payer": "林合成"}), ("case_db_answer", {"text": ""})):
        told = send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": question}})["content"][0]["text"]
    assert ("林合成 付给 周测试 共 2 笔，合计 CNY 128,000.00" in told) == whole
    if "丙测试商行" in question and whole:
        assert "**没有查到符合条件的流水**：付款方：周测试；收款方：丙测试商行" in told


@pytest.mark.parametrize("question,conditions,named,names,misnamed", [
    # What the file is called says whose it is, whoever is filled in.
    ("给林合成、周测试各做一个 Excel，列出付款", {"payer": "林合成"}, {"file": "周测试付款表"}, ["周测试付出"], None),
    ("给林合成、周测试各做一个 Excel，列出付款", {}, {"heading": "林合成付款记录"}, ["林合成付出"], None),
    ("把付款做成 Excel", {"payer": "林合成"}, {"file": "周测试付款表"}, None, ["周测试"]),
    ("把付款做成 Excel", {}, {"heading": "周测试付款"}, None, ["周测试"]),
    ("把付款做成 Excel", {"payer": "林合成"}, {"heading": "林合成付给周测试"}, None, ["周测试"]),
    # Truthfully named after both, or after nobody.
    ("林合成付给周测试的钱做成 Excel", {"payer": "林合成", "payee": "周测试"}, {"heading": "林合成付给周测试"}, None, None),
    ("把付款做成 Excel", {"payer": "林合成"}, {"heading": "林合成付款明细（含周测试）"}, None, None),
    ("把付款做成 Excel", {"payer": "林合成"}, {"heading": "林合成付款明细（不含周测试）"}, None, ["周测试"]),
    ("把付款做成 Excel", {"payer": "林合成"}, {"heading": "林合成（{account}）付款明细"}, None, None),
    ("把付款做成 Excel", {"payer": "林合成"}, {"file": "付款表", "heading": "明细"}, None, None)])
def test_nobodys_payments_stand_under_the_name_of_another(question, conditions, named, names, misnamed, case, client, desktop):  # noqa: F811
    named = {key: value.replace("{account}", LIN[0]) for key, value in named.items()}
    found = export(desktop, register(desktop, binding(client, case)), question, conditions=conditions, named=named)
    assert found.get("misnamed") == misnamed, found
    if names:
        assert [one["name"] for one in found["split"]] == names


def test_a_file_named_after_two_says_whom_a_section_leaves_out(case, client, desktop):  # noqa: F811
    grant = register(desktop, binding(client, case))
    found = export(desktop, grant, "林合成付给周测试的钱做成 Excel", conditions={"payer": "林合成", "payee": "周测试"}, named={"file": "林合成和丙测试商行"})
    assert found["absent"] == ["丙测试商行"] and "misnamed" not in found and found["stated"] is True


@pytest.mark.parametrize("question,named,turned", [
    (EACH, {"file": "周测试收款表"}, ["周测试收款表", "付款"]), (EACH, {"file": "周测试 收款明细"}, ["收款明细", "付款"]), (EACH, {"file": "周测试付款表", "heading": "收到的钱"}, ["收到的钱", "付款"]),
    (EACH, {"file": "周测试_收款"}, ["周测试_收款", "付款"]), (OUT[0], {"heading": "林合成进账"}, ["林合成进账", "付款"]), (IN[0], {"heading": "付款明细"}, ["付款明细", "收款"]),
    *((question, {"heading": heading}, None) for question, heading in (
        (EACH, "周测试付款表"), (EACH, "周测试收款方汇总"), (EACH, "周测试"), (EACH, "收款对象明细"), (EACH, "按收款方汇总"), (EACH, "周测试收付款明细"), (EACH, "资金流入方"), (EACH, "周测试转入丙测试商行"), (EACH, "丙测试商行收款"), (IN[0], "客户付款"), (IN[0], "支付方式"), ("林合成和周测试收到的钱各做一个 Excel", "林合成付给周测试"), (IN[0], "林合成收付款"), (IN[0], "林合成收到的付款"), ("把付给周测试的钱做成 Excel", "付款明细"), ("把付给周测试的钱做成 Excel", "周测试收款明细"),
        ("把付给周测试的钱做成 Excel", "林合成付给周测试"), ("把周测试的付款和收款各做一张表", "周测试收款"), ("把周测试的流水做成 Excel", "周测试收款"), ("把林合成付给周测试的钱做成 Excel", "周测试收款")))])
def test_a_file_is_not_called_by_the_direction_nobody_asked_for(question, named, turned, case, client, desktop):  # noqa: F811
    for conditions in ({"payer": "周测试"}, {"payee": "周测试"}) if question == EACH else ({"payer": "林合成"}, {"payee": "林合成"}):
        assert export(desktop, register(desktop, binding(client, case)), question, conditions=conditions, named=named).get("turned") == turned, conditions


def test_on_the_way_to_a_file_only_the_direction_asked_for_is_read(client, make_case):
    """The receipts of the two were read, and told as the result, where their payments were asked for."""
    cid = load(client, make_case)
    try:
        ask = asker(cid, EACH)
        assert "周测试 付出共 2 笔，合计 CNY 73,000.00" in ask(payee="周测试")
        assert "林合成 付出共 5 笔，合计 CNY 184,000.00" in ask(party="林合成")
        for one in ("周测试", "林合成"):
            assert "收进共" not in ask(payee=one)  # However often it is asked for.
        # Without a file, what the model asks after the first is its own next step.
        ask = asker(cid, "周测试的付款一共多少")
        told = [ask(payee="周测试") for _ in range(3)]  # The second time it is asked back.
        assert "周测试 付出共 2 笔" in told[0] and "周测试 收进共 3 笔" in told[2]
    finally:
        case_database.release(cid)
