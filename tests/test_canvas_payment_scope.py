"""Payment scope and original evidence at the in-process synthetic canvas boundary."""
from contextlib import contextmanager
import re
from uuid import uuid4

import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_flows, canvas_scope, case_database
from app.services.knowledge import library, lookup, materials
from canvas_judge import bindings
from test_canvas_completeness_168 import issue  # noqa: F401
from test_canvas_management import create_canvas
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_questions import DOCUMENTS, _file, _question_canvas, accepted, book, csv_rows, judge


@pytest.fixture
def conversation(client, make_case, desktop):
    cases = []

    def load(source, change=None):
        rows, files, questions = book(source)
        if change:
            change(rows, files)
        case = make_case("Synthetic payment scope")
        cases.append(case)
        _, imported = accepted(client, case, [(f, csv_rows(items)) for f, items in files.items()], scope_bank=None)
        assert imported["ok"] == len(rows)
        canvas = _question_canvas(client, case, questions, len(rows))
        owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}, canvas)
        return owner, rows, files, questions

    yield load
    for case in cases:
        case_database.release(case)


@contextmanager
def turn(desktop, owner, number, question):
    grant = register(desktop, dict(owner, generation=number))

    def call(name, args, status=200):
        result = send(desktop, {"method": "tools/call", "grant": grant, "params": {
            "name": name, "arguments": args, "question": question}}, status)
        if status == 200:
            assert "again" not in result
            return result["content"][0]["text"]

    try:
        yield call
    finally:
        send(desktop, {"method": "revoke", "grant": grant})


def answer(desktop, owner, number, question, *searches):
    with turn(desktop, owner, number, question) as call:
        for args in searches:
            if call("case_db_summary", args).startswith("核对条件"):
                call("case_db_summary", args)
        return call("case_db_answer", {"text": "[[R1]]"})


def later_debit(rows, files):
    rows.append(dict(rows[8], time="2026-03-30 10:01:02", amount="778.89"))
    files["三月.csv"].append(dict(files["二月.csv"][3], 交易流水号="SYN0080",
                                 交易时间=rows[-1]["time"], 交易金额=rows[-1]["amount"]))


def test_latest_inbound_original_with_a_newer_debit(conversation, desktop, database):
    owner, rows, files, questions = conversation("first", later_debit)
    _, question, _, follow = next(q for q in questions if q[0] == "follow")
    first = answer(desktop, owner, 1, question, {"payee": "本方", "by": "对方"})
    second = answer(desktop, owner, 2, follow[0], {
        "payee": "本方", "currency": "USD", "order": "时间从晚到早", "limit": 1, "original": True})
    assert not bindings("follow", first, rows, files, question, follow=follow, turn=1)
    assert not bindings("follow", second, rows, files, question, follow=follow, turn=2)
    primary = second.partition(canvas_answer.OTHER)[0]
    assert "收款方：本方；币种：USD" in primary and "USD 700.00" in primary
    assert "SYN0010" in primary and "二月.csv 第 6 行](ftrow:" in primary
    assert "二月.csv 第 6 行原格：交易时间 = 2026-02-25 15:15:15；交易金额 = 700.00；交易币种 = USD" in primary
    assert "SYN0080" not in primary and "778.89" not in primary
    target, = set(re.findall(r"ftrow:(\d+)", primary))
    record, = database.q_raw("""select f.trade_no, r.member_path, r.source_row from flows f
        join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        where f.case_id=? and f.id=?""", [int(owner["caseKey"].split("-")[0]), int(target)])
    assert (record["trade_no"], record["member_path"], record["source_row"]) == ("SYN0010", "二月.csv", 6)
    # A different question in this session has no inherited direction.
    independent = answer(desktop, owner, 3, "最近的一笔美元，原件在哪？",
                         {"currency": "USD", "order": "时间从晚到早", "limit": 1, "original": True})
    assert "SYN0080" in independent and "三月.csv 第 6 行原格" in independent


def test_supplier_total_has_no_contract_attribution(issue, monkeypatch):
    ask = issue("mixed")
    _file(monkeypatch, DOCUMENTS)
    rows, files, questions = book("mixed")
    key, question, wanted = next(q for q in questions if q[0] == "m12")
    answers = [ask(question, {"query": query}, {"payee": "合成乙商贸"}) for query in ("运输合同", "SYN-HT-21")]
    for text in answers:
        assert judge(key, text, wanted, rows, source_files=files) == []
        assert "乙方（承运方）：合成丙物流" in text and "合同编号：SYN-HT-21" in text
        assert "合成乙商贸 收进共 2 笔，合计 CNY 16,666.67" in text
        assert "SYN0004" in text and "SYN0012" in text
        assert "催告函" not in text and "4,731.25" not in text
    for number, file, amount in (("SYN0004", "一月.csv 第 5 行", "12345.67"),
                                 ("SYN0012", "三月.csv 第 3 行", "4321.00")):
        shown = ask(f"流水号 {number} 那笔，原件上怎么写的？", {"trade_no": number, "original": True})
        assert f"{file}原格" in shown and f"交易金额 = {amount}；交易币种 = CNY" in shown


def test_another_currency_and_the_inverse_direction(conversation, desktop):
    owner, rows, files, questions = conversation("second")
    _, question, _, follow = next(q for q in questions if q[0] == "q40")
    wrong = {"payee": "本方", "currency": "USD", "order": "金额从小到大", "limit": 3}
    for words in ("其中最大的一笔港币，原件在哪？", follow[0]):
        selected = dict(owner, sessionId=str(uuid4()))
        first = answer(desktop, selected, 1, question, {"payer": "本方", "by": "对方"})
        text = answer(desktop, selected, 2, words, wrong, {"party": "测试周二"})
        assert not bindings("q40", first, rows, files, question, follow=follow, turn=1)
        if words == follow[0]:
            assert not bindings("q40", text, rows, files, question, follow=follow, turn=2)
            assert "SYN0107" in text and "A.csv 第 8 行原格" in text
            assert "交易金额 = 41200.00；交易币种 = CNY" in text
            assert "SYN0119" not in text and "SYN0102" not in text
        else:
            assert "付款方：本方；币种：HKD" in text and "HKD 7,800.00" in text
            assert "SYN0116" in text and "B.csv 第 3 行原格" in text
            assert "交易金额 = 7800.00；交易币种 = HKD" in text
            assert "SYN0115" not in text and "36,000.00" not in text and "USD" not in text


def test_only_a_delivered_current_direction_can_be_narrowed(conversation, desktop, client, monkeypatch):
    owner, _, _, questions = conversation("first")
    _, first, _, (follow,) = next(q for q in questions if q[0] == "follow")
    payers = {"payee": "本方", "by": "对方"}
    latest = {"currency": "USD", "order": "时间从晚到早", "original": True, "limit": 1}

    def new_session():
        selected = dict(owner, sessionId=str(uuid4()))
        answer(desktop, selected, 1, first, payers)
        return selected

    def denied(selected, number=2, words=follow):
        assert answer(desktop, selected, number, words, latest) == canvas_scope.PREVIOUS

    denied(owner)
    with turn(desktop, owner, 1, first) as call:
        assert "合成乙商贸" in call("case_db_summary", payers)  # No answer was published.
    denied(owner)
    denied(new_session(), 4)
    denied(new_session(), 1)
    denied(new_session(), words="其中最大的一笔支出，原件在哪？")
    with monkeypatch.context() as clipped:
        clipped.setattr(canvas_flows, "GROUP_ROWS", 2)
        limited = dict(owner, sessionId=str(uuid4()))
        assert "组未列" in answer(desktop, limited, 1, first, payers)
    denied(limited)
    restricted = dict(owner, sessionId=str(uuid4()))
    answer(desktop, restricted, 1, "只看人民币的收入有几笔？", {"payee": "本方", "currency": "CNY"})
    denied(restricted)
    other = create_canvas(client, int(owner["caseKey"].split("-")[0]), "Separate synthetic drawing")
    selected = new_session()
    denied(dict(selected, canvasId=str(other)))
    denied(selected)  # A → B → A
    latest_owner = new_session()
    with turn(desktop, latest_owner, 2, follow) as call:
        assert "SYN0010" in call("case_db_summary", latest)
        # Another registration displaces the live refinement before publication.
        with turn(desktop, latest_owner, 3, "你好"):
            call("case_db_answer", {"text": "[[R1]]"}, 409)


def test_agreement_context_is_per_currency_and_never_proved_by_a_memo(issue, monkeypatch):
    def mention(files):
        files["三月.csv"][1].update(交易币种="USD", 摘要="参考 WH-803")

    ask = issue("mixed", mention)
    question = "汇给合成乙商贸的仓储合同款一共多少？"
    for keeper in ("合成戊咨询", "合成乙商贸"):
        docs = {"仓储合同.docx": ["仓储合同\n合同编号：WH-803\n甲方（委托方）：合成甲",
                                f"乙方（保管方）：{keeper}", "合同价款为美元 4,321.00。保管方应妥善保管货物。"],
                "付款申请.txt": ["合成乙商贸申请付款 4,321.00 美元。"]}
        _file(monkeypatch, docs)
        text = ask(question, {"query": "付款申请"}, {"payer": "合成乙商贸"}, {"payee": "合成戊咨询"})
        assert f"> 乙方（保管方）：{keeper}" in text and "> 合同编号：WH-803" in text
        assert ("名称均不相同" in text) == (keeper == "合成戊咨询")
        assert "无法确认付给合成乙商贸的款项中有多少属于仓储合同款" in text
        assert "CNY 12,345.67" in text and "USD 4,321.00" in text and "16,666.67" not in text
        assert "SYN0004" in text and "SYN0012" in text and "付款申请" not in text
        assert "两数相等" not in text and "仓储合同款为" not in text


def test_only_independent_unambiguous_role_evidence_is_quoted(issue, monkeypatch):
    ask = issue("mixed")
    question = "付给乙商贸的运输合同款有多少？"
    contract = DOCUMENTS["运输合同.docx"]

    def check():
        text = ask(question, {"query": "SYN-HT-21"}, {"payee": "合成丙物流"})
        assert "无法确认" in text and "合成乙商贸 收进共 2 笔，合计 CNY 16,666.67" in text
        assert "承运方" not in text and "名称均不相同" not in text
        assert "4,731.25" not in text and "运输合同款为零" not in text
        return text

    for extra in ({"运输合同.pdf": ["运输合同\n合同编号：NT-305\n乙方（承运方）：合成乙商贸"]},
                  {"变更通知.docx": ["合同编号：SYN-HT-21\n乙方（承运方）：合成乙商贸"]},
                  {"变更通知.docx": ["《运输合同》的乙方变更为合成乙商贸。"]},
                  {"运输合同.docx": [*contract, "乙方（承运方）：合成乙商贸"]},
                  {"运输合同.docx": [*contract, "承运方：合成乙商贸"]},
                  {"运输合同.docx": ["运输合同"]}):
        _file(monkeypatch, {**DOCUMENTS, **extra})
        check()
    for flags in ({"scans": {"0": "ocr"}}, {"name": "已作废的运输合同.docx"},
                  {"locations": [{"text": "乙方（承运方）：合成丙物流", "aside": "hidden"}]}):
        _file(monkeypatch, DOCUMENTS)
        library.snapshot(None, None)["documents"][0].update(flags)
        check()
    _file(monkeypatch, DOCUMENTS)
    monkeypatch.setattr(materials, "lost", lambda folder, documents: {"运输合同.docx"})
    assert "原件已损坏或缺失" in check()
    _file(monkeypatch, {})
    assert "没有查到唯一对应的资料" in check()


def test_edition_rebound_before_display_cannot_lend_a_carrier(conversation, desktop, monkeypatch):
    from types import SimpleNamespace

    owner, _, _, questions = conversation("mixed")
    _file(monkeypatch, DOCUMENTS)
    question = next(q[1] for q in questions if q[0] == "m12")
    with turn(desktop, owner, 1, question) as call:
        assert "承运方" in call("case_library_search", {"query": "运输合同"})
        old = lookup.bind(None)
        monkeypatch.setattr(lookup, "bind", lambda case: SimpleNamespace(root=old.root, head="replacement"))
        call("case_db_answer", {"text": "[[R1]]"}, 409)


def test_an_ambiguous_payee_cannot_select_a_supplier(issue, monkeypatch):
    def competing(files):
        original = files["三月.csv"][1]
        files["三月.csv"].append(dict(original, 交易流水号="SYN0097", 收款账号="6200000000000097",
                                 收款人名称="另一乙商贸", 交易金额="88.01", 交易时间="2026-03-29 12:01:10"))

    ask = issue("mixed", competing)
    _file(monkeypatch, DOCUMENTS)
    text = ask("付给乙商贸的《运输合同》款有多少？", {"payee": "合成乙商贸"})
    assert "无法唯一核实所问收款方" in text and "不能确认运输合同款的金额" in text
    assert "16,666.67" not in text and "88.01" not in text and "ftrow:" not in text
