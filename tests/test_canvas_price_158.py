"""One published contract price against a synthetic transfer, including the issued sidecar answer."""
from decimal import Decimal, localcontext
from types import SimpleNamespace

import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_flows, canvas_library, case_database
from app.services.knowledge import library, lookup
from test_canvas_query import binding, desktop, register as grant, send  # noqa: F401
from test_canvas_questions import _file
from test_canvas_scoped_sources_104 import TEN
from test_cross_source_support import register
from test_knowledge_service import kb  # noqa: F401
from test_wiki_reread_50 import change_source, comparison, publish, QUESTION as ORIGINAL_QUESTION

QUESTION = "合同 HT-0050 价款与合成甲付给合成乙的流水一致吗？"
PARTIES = "甲方：合成甲\n乙方：合成乙\n"
CONTRACT = "合成合同.txt"
LABEL = "合同 HT-0050 价款为"
PAYMENT = {"payer": "合成甲", "payee": "合成乙"}


def issue(monkeypatch, body, *, parties=PARTIES, extra=None, question=QUESTION, ahead=False):
    """Both quote paths use the same published edition. Fix the ledger independently at ten yuan."""
    _file(monkeypatch, {CONTRACT: [parties + body], **(extra or {})})
    facts = canvas_flows.Facts(question=question)
    if ahead:
        canvas_library.ahead(7, canvas_library.documents(7), facts, ["HT-0050"], [], [], [])
    else:
        quote = canvas_library.look(7, "HT-0050 价款", facts)
        facts.documents.append(quote)
        facts.blocks.append(quote)
    total = canvas_flows.Total("合成甲", "合成乙", None, "CNY", Decimal("10.00"), 1)
    facts.paid[total.payer, total.payee] = [total]
    facts.blocks.append("合成甲付给合成乙 CNY 10.00。")
    return canvas_answer.answer(facts, "金额肯定一致。[[R1]]")


@pytest.mark.parametrize("written, price, result", [
    ("人民币 -10.00 元。", "CNY -10.00", "多 CNY 20.00"),
    ("人民币负10元。", "CNY -10.00", "多 CNY 20.00"),
    ("-￥10元", "CNY -10.00", "多 CNY 20.00"),
    ("CNY-10.00", "CNY -10.00", "多 CNY 20.00"),
    ("−10.00人民币", "CNY -10.00", "多 CNY 20.00"),
    ("人民币＋10.00元整。", "CNY 10.00", "**两数相等**"),
    ("CNY10.00", "CNY 10.00", "**两数相等**"),
    ("10.00cny", "CNY 10.00", "**两数相等**"),
    ("rmb 10.000000 元，含税。", "CNY 10.00", "**两数相等**"),
    ("10.00元人民币；", "CNY 10.00", "**两数相等**"),
    ("人民币10,000.01元。", "CNY 10,000.01", "少 CNY 9,990.01"),
    ("10.00 百万元。", "CNY 10,000,000.00", "少 CNY 9,999,990.00"),
    ("人民币 0.000001 千万元", "CNY 10.00", "**两数相等**"),
    ("人民币 0.001001 万元", "CNY 10.01", "少 CNY 0.01"),
    ("人民币 0.000999 万元", "CNY 9.99", "多 CNY 0.01"),
    ("人民币 10.00 万元", "CNY 100,000.00", "少 CNY 99,990.00"),
    ("人民币 0.0000001 亿元", "CNY 10.00", "**两数相等**"),
    ("10.0000000000000000000000000000000000 元", "CNY 10.00", "**两数相等**"),
    ("CNY 9999999999999999.99", "CNY 9,999,999,999,999,999.99", "少 CNY 9,999,999,999,999,989.99"),
    ("人民币999999999999999999999999999999.99元", "CNY 999,999,999,999,999,999,999,999,999,999.99",
     "少 CNY 999,999,999,999,999,999,999,999,999,989.99"),
    ("USD10.00", "USD 10.00", "与合同币种不同，没有比对"),
    ("10.00 万美元", "USD 100,000.00", "与合同币种不同，没有比对"),
])
def test_exact_expression_issued_as_written(monkeypatch, written, price, result):
    answer = issue(monkeypatch, LABEL + written)
    assert f"写的价款是 {price}。" in answer and result in answer, answer
    assert ("**两数不相等**" in answer) == result.startswith(("多", "少")), answer
    assert ("**两数相等**" in answer) == (result == "**两数相等**"), answer
    assert "金额肯定一致" not in answer and "少 CNY 0.00" not in answer and "多 CNY 0.00" not in answer


def test_scale_before_cents_even_under_low_decimal_precision():
    # Divide integer cents by the independent size of each printed unit.
    for unit, power in (("", 0), ("百", 2), ("千", 3), ("万", 4), ("十万", 5), ("百万", 6), ("千万", 7),
                        ("亿", 8), ("十亿", 9), ("百亿", 10), ("千亿", 11), ("万亿", 12)):
        for sign in ("", "+", "-"):
            for cents in (0, 1, 999, 1000, 1001, 999999999999999999):
                whole, fraction = divmod(cents, 10 ** (power + 2))
                digits = f"{whole}.{fraction:0{power + 2}d}"
                expected = Decimal(f"{sign}{cents // 100}.{cents % 100:02d}")
                with localcontext() as context:
                    context.prec = 6
                    assert canvas_answer.price_of(f"人民币{sign}{digits}{unit}元") == (expected, "CNY")
                    assert canvas_answer.price_of(f"人民币{sign}{digits}0000000000000000000000001{unit}元") is None


@pytest.mark.parametrize("written", [
    "人民币 10.004 元", "人民币 9.999 元", "10.000000000000000000000000000000000001 元", "0.0010001 万元",
    "人民币 10.00 美元", "USD 10.00 元", "CNY10.00USD", "人民币10.00元USD", "USD 10.00 EUR",
    "人民币 10.00 元港币", "人民币 10.00 万万元", "人民币 10.00 万元/件", "人民币 10.00 万余元",
    "人民币 10.00 美分", "人民币 10.00 盎司", "人民币 10.00%", "10.00", "XYZ10.00元", "10.00CNYX",
    "人民币 10.00.4 元", "人民币 10,00 元", "1,0,010.00 元", "人民币 10.00e3 元", "人民币 10.00-元",
    "人民币 --10.00 元", "人民币 10.00 元以上", "人民币 10.00 元左右", "人民币 10.00 元至 20 元",
    "10.00 元，另收 10.004 元", "10.00 元、10.00 元", "10.00 元，另有五百元", "10.00 元，另付 CNY10.004",
    "10.00 元。另有人民币 10.004 元", "10.00 元。合同价款 10.00 元", "10.00 元。合同总价 USD10.00",
    "10.00 元。合同价款人民币壹佰元整", "10.00 元。合同价款更正为 10.01 元",
    "10.02 元。另付 10.004 元", "10.02 元。另付 1 千万元/件",
])
def test_no_comparison_from_a_fragment_or_one_of_several_amounts(monkeypatch, written):
    answer = issue(monkeypatch, LABEL + written + "。")
    assert "没有比对合同" in answer and "两数" not in answer and "写的价款是" not in answer, answer


@pytest.mark.parametrize("body", [
    "合同 HT-0050，押金总额为人民币 10.00 元。",
    "合同 HT-0050 价款未定，运费人民币 10.00 元。",
    "合同 HT-0050 价款见附件，已收押金 10.00 元。",
    "合同 HT-0050。合同价款 10.00 元。\n合同价款 10.00 元。",
    "合同 HT-0050。另一个合同价款为人民币 10.00 元。",
    "合同 HT-0050。合同 HT-0051 价款 10.00 元。",
    "合同 HT-0050。合同价款 10.00 元。\n更正通知：上述价款不再执行。",
])
def test_the_fact_must_belong_to_the_number_and_price_item(monkeypatch, body):
    answer = issue(monkeypatch, body)
    assert "没有比对合同" in answer and "两数" not in answer, answer


@pytest.mark.parametrize("parties", [
    "甲方：另一合成甲\n乙方：合成乙\n", "甲方：合成甲\n乙方：合成乙分公司\n",
    "甲方：合成丙\n乙方：合成乙\n经办人：合成甲\n", "甲方：合成甲\n乙方：合成丙\n见证人：合成乙\n",
    "见证人：合成甲\n联系人：合成乙\n",
])
def test_another_partys_name_or_a_witness_cannot_prove_either_party(monkeypatch, parties):
    answer = issue(monkeypatch, LABEL + "人民币10.00元。", parties=parties)
    assert "没有比对合同" in answer and "两数" not in answer, answer


@pytest.mark.parametrize("ahead", [False, True])
@pytest.mark.parametrize("name, notice, valid", [
    ("同号副本.txt", [PARTIES + LABEL + "人民币10.00元。"], False),
    ("合同新版本.txt", [PARTIES + LABEL + "人民币13.00元。"], False),
    ("补充通知.txt", ["《合成合同.txt》已作废。"], False),
    ("通知.txt", ["《合 成 合", "同．ＴＸＴ》", "不再执行。"], False),
    ("更正通知.txt", ["原价款调整为 11 元。涉及《合成合同》。"], False),
    ("通知.txt", ["《旧合成合同.txt》已作废。"], True),
    ("通知.txt", ["《合成合同2021.txt》已作废。"], True),
    ("通知.txt", ["《合成合同.pdf》已作废。"], True),
    ("通知.txt", ["合成合同．ＴＸＴ", "不再适用。"], False),
    ("撤销通知.txt", ["关于合成合同.txt的撤销通知。"], False),
    ("目录.txt", ["归档文件《合成合同.txt》。"], True),
])
def test_both_price_paths_check_exact_separate_notices(monkeypatch, ahead, name, notice, valid):
    answer = issue(monkeypatch, LABEL + "人民币 10.00 元。", ahead=ahead, extra={name: notice})
    assert ("**两数相等**" in answer) is valid, answer
    assert ("没有比对合同" in answer) is not valid, answer


@pytest.mark.parametrize("headers", [
    "甲方：合成甲 乙方：合成乙\n", "合成甲与合成乙\n", "买方：合成甲\n卖方：合成乙\n",
    PARTIES + "币种：人民币。\n", PARTIES + "单位：元。\n",
])
def test_compatible_party_and_currency_declarations(monkeypatch, headers):
    assert "**两数相等**" in issue(monkeypatch, LABEL + "CNY10.00元。", parties=headers)


@pytest.mark.parametrize("hidden", ["-", "人民币", "百", "."])
def test_a_hidden_sign_currency_scale_or_decimal_point_is_not_a_visible_price(monkeypatch, hidden):
    line = LABEL + "人民币 -10.00 百万元。"
    _file(monkeypatch, {CONTRACT: [PARTIES + line]})
    start = line.rindex(hidden)
    library.snapshot("", "")["documents"][0]["locations"] = [
        {"text": line, "veiled": [[start, start + len(hidden)]]}]
    facts = canvas_flows.Facts(question=QUESTION)
    canvas_library.ahead(7, canvas_library.documents(7), facts, ["HT-0050"], [], [], [])
    assert "隐藏" in facts.agreed.open and facts.agreed.amount is None


def test_a_separate_notice_original_cannot_disappear_from_the_proof(kb):
    _, _, folder, docs = publish(kb, extra=("《合成合同1.txt》作废。",))
    facts = canvas_flows.Facts(question=ORIGINAL_QUESTION)
    canvas_library.ahead(7, canvas_library.documents(7), facts, ["HT-0050"], [], [], [])
    assert "其他资料" in facts.agreed.open and "两数" not in comparison(facts)
    change_source(folder, docs[1], "删除")
    assert comparison(facts) == canvas_answer.LIBRARY_CHANGED
    fresh = canvas_flows.Facts(question=ORIGINAL_QUESTION)
    canvas_library.ahead(7, canvas_library.documents(7), fresh, ["HT-0050"], [], [], [])
    assert "原件已损坏或缺失" in fresh.agreed.open and "两数" not in comparison(fresh)


@pytest.mark.parametrize("body", [
    "合同编号：HT-0050，合同价款为人民币10元。",
    "合同HT-0050：总价是 ¥10.00；",
    "合同编号 HT-0050。第三条 本合同约定价款人民币 10.00 元。",
    "协议 HT-0050 的含税总价：10.00 元，分两次付清。",
    "HT-0050 合同金额为 10.00 元。逾期每笔赔偿 100.00 元。",
    "合同 HT-0050 价款为人民币10.00元（含税）。",
    "合同 HT-0050 价款为人民币10.00元, 含税.",
])
def test_whole_price_with_numbering_and_punctuation(monkeypatch, body):
    answer = issue(monkeypatch, body)
    assert "写的价款是 CNY 10.00。" in answer and "**两数相等**" in answer, answer


@pytest.mark.parametrize("other", [
    "另收人民币10.004元。", "另收USD10.004。", "另加壹拾元整。", "费用10.00元。", "另收0.001美元。",
    "单位：万元。", "计价币种：USD。", "实际为人民币9元。", "更正后为CNY10.0001。",
    "合同币别：美元。", "本合同所有金额均为美元。", "原文金额须乘以10000。", "以下金额均以万元计。",
    "原文金额须×100。", "合同币别：USD。\n单位：元。", "本合同所列金额采用港币。",
    "本合同不再适用。", "原合同被替代。", "总价以附件为准。", "逾期条款修改，原合同作废。",
    "价款 10.00 元。", "合同编号：HT-0050.1。", "该条作\n废。", "因违约本合同已作废。",
])
def test_a_separate_amount_or_qualification_cannot_be_lost(monkeypatch, other):
    answer = issue(monkeypatch, LABEL + "人民币 10.00 元。" + other)
    assert "两数" not in answer and "没有比对合同" in answer, answer


@pytest.mark.parametrize("terms", ["合同币别：人民币。", "本合同所有金额均为元。", "金额以人民币计价。"])
def test_an_equivalent_currency_does_not_undo_a_supported_price(monkeypatch, terms):
    assert "**两数相等**" in issue(monkeypatch, terms + "\n" + LABEL + "10.00元。")


@pytest.mark.parametrize("different", ["押金", "违约金", "定金", "运费总额", "运费", "尾款"])
def test_a_price_does_not_answer_a_question_about_a_different_item(monkeypatch, different):
    answer = issue(monkeypatch, LABEL + "人民币 10.00 元。", question=QUESTION.replace("价款", different))
    assert "两数" not in answer and "写的价款是" not in answer, answer


@pytest.mark.parametrize("notice, valid", [
    ("旧合成合同.txt 已作废。", True),
    ("《合成合同.txt》记载的价款为人民币12.00元。", False),
    ("《合成合同.txt》计价单位为万元。", False),
    ("《合成合同.txt》合同编号请参阅存档。", True),
])
def test_qualifications_are_about_the_exact_file(monkeypatch, notice, valid):
    answer = issue(monkeypatch, LABEL + "人民币 10.00 元。", extra={"公告.txt": [notice]})
    assert ("**两数相等**" in answer) is valid, answer
    assert ("没有比对合同" in answer) is not valid, answer


def test_historical_discrepancy_is_flagged_and_never_a_current_match(monkeypatch):
    text = issue(monkeypatch, LABEL + "人民币 10.01 元。此合同已作废。")
    assert "还写有“作废”" in text and "少 CNY 0.01" in text and "**两数不相等**" in text, text
    assert "原文" in text and "现行价款" in text, text
    same = issue(monkeypatch, LABEL + "人民币 10.00 元。此合同已作废。")
    assert "作废" in same and "没有比对合同" in same and "两数" not in same, same


@pytest.mark.parametrize("uncertain", [None, Decimal("10.004")])
def test_rendering_does_not_round_or_ignore_an_uncertain_payment(monkeypatch, uncertain):
    _file(monkeypatch, {CONTRACT: [PARTIES + LABEL + "10.00 元。"]})
    facts = canvas_flows.Facts(question=QUESTION)
    canvas_library.ahead(7, canvas_library.documents(7), facts, ["HT-0050"], [], [], [])
    facts.blocks.append("合成甲付给合成乙。")
    total = canvas_flows.Total("合成甲", "合成乙", None, "CNY", uncertain or Decimal("10.00"), 1)
    facts.paid[total.payer, total.payee] = [total, None] if uncertain is None else [total]
    answer = canvas_answer.answer(facts, "")
    assert "没有与合同比对" in answer and "两数" not in answer and "多 CNY 0.00" not in answer, answer


@pytest.fixture
def sidecar(client, desktop, make_case, monkeypatch):
    case = make_case()
    register(client, case, ("products.csv", TEN))
    scope = {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}

    def ask(body, *, question=QUESTION, notice=None, withdraw=False):
        _file(monkeypatch, {CONTRACT: [PARTIES + body], **(notice or {})})
        key = grant(desktop, binding(client, scope))

        def call(name, arguments, status=200):
            return send(desktop, {"method": "tools/call", "grant": key, "params": {
                "name": name, "question": question, "arguments": arguments}}, status)
        try:
            call("case_db_summary", PAYMENT)
            if notice:
                call("case_library_search", {"query": "HT-0050 价款"})
            if withdraw:
                original = lookup.bind(case)
                monkeypatch.setattr(lookup, "bind", lambda _: SimpleNamespace(root=original.root, head="withdrawn"))
                assert "content" not in call("case_db_answer", {"text": "[[R1]]"}, 409)
                return
            result = call("case_db_answer", {"text": "[[R1]]"})
            if "again" in result:
                result = call("case_db_answer", {"text": "[[R1]]"})
            answer = result["content"][0]["text"]
            assert CONTRACT in answer and "products.csv" in answer, (question, answer)
            return answer
        finally:
            send(desktop, {"method": "revoke", "grant": key})

    try:
        yield ask
    finally:
        case_database.release(case)


def test_desktop_price_and_withdrawal(sidecar):
    for written, expected in (
        ("人民币10.000元。", "**两数相等**"), ("人民币 -10.00 元。", "多 CNY 20.00"),
        ("人民币 10.01 元。", "少 CNY 0.01"), ("人民币 10.00 百万元。", "少 CNY 9,999,990.00"),
        ("人民币 10.004 元。", "没有比对合同"), ("人民币10元，另有 1.234 元。", "没有比对合同"),
        ("人民币 10.00 元。此合同已作废。", "作废"),
    ):
        answer = sidecar(LABEL + written)
        assert expected in answer, answer
        assert ("**两数相等**" in answer) == (expected == "**两数相等**"), answer
        assert ("**两数不相等**" in answer) == expected.startswith(("少", "多")), answer
        assert "少 CNY 0.00" not in answer and "多 CNY 0.00" not in answer
    sidecar(LABEL + "人民币 10.00 元。", withdraw=True)


def test_sidecar_never_substitutes_a_payment_for_the_asked_price(sidecar):
    price = LABEL + "人民币 10.00 元。"
    reported = "合成甲付给合成乙 10.00 元。"
    for question, other, notice in (
        (QUESTION, reported, {}),
        (QUESTION, "", {"撤销通知.txt": ["《合成合同.txt》已作废。"]}),
        (QUESTION.replace("价款", "设备押金"), "", {}),
        (QUESTION.replace("合成甲付给合成乙", "合成乙付给合成甲"), "", {}),
        (QUESTION.replace("合成甲付给合成乙", "合成甲付给合成丙"), "", {}),
        (QUESTION.replace("合成甲付给合成乙", "合成丙付给合成乙"), "", {}),
    ):
        answer = sidecar(price + other, question=question, notice=notice)
        assert price in answer and "products.csv" in answer, (question, answer)
        assert "两数" not in answer and "数字相同" not in answer and "数字不同" not in answer, (question, answer)
        if other:
            assert reported in answer and "没有比对合同" in answer, answer
        if notice:
            assert "其他资料" in answer and "没有比对合同" in answer, answer
