"""An unread column headed as the other end names the party where its whole cell is a complete number or company name."""
import pytest

from app import db
from app.services import tracing
from app.services.decisions import party_text
from test_proven_destinations import A, B, C, D, E, graph, imported, statement, trace
from test_trace_route import _reopen
from test_trace_settled_routes import _attempt, _case, _drawn, _ends, _step, _unnamed, _withdraw, local  # noqa: F401

CARD = "4111111111111111"  # the published test number: a whole card by its check digit
NAME, OTHER, OWN = "虚构甲子商贸有限公司", "虚构乙丑材料有限责任公司", "虚构本户贸易有限公司"


@pytest.mark.parametrize("way,value,number,name", [
    ("out", C, C, None), ("out", "6222 0212 3456 7890 128", "6222 0212 3456 7890 128", None),
    ("out", "收款单位：张三" + NAME, None, "张三" + NAME), ("out", "金源建材有限公司", None, "金源建材有限公司"), ("out", "王朝虚酒业有限公司", None, "王朝虚酒业有限公司"), ("out", "安徽虚构建材有限公司", None, "安徽虚构建材有限公司"), ("out", "山东虚泰建材有限公司", None, "山东虚泰建材有限公司"),
    ("out", "汇至" + C, C, None), ("out", "款入" + C, C, None), ("out", "收款账号：" + C, C, None),
    ("out", NAME, None, NAME), ("out", "收款单位：" + NAME, None, NAME), ("out", "付给：" + NAME, None, NAME), ("out", "付给" + C, C, None),
    ("out", f"收方：{NAME}，户号{C}", C, NAME), ("out", f"{C}（{NAME}）", C, NAME), ("out", f"{NAME} {C}", C, NAME),
    ("in", "来自" + C, C, None), ("in", f"由{C}汇入", C, None), ("in", "付款人：" + NAME, None, NAME)])
def test_a_cell_that_is_nothing_but_the_party(way, value, number, name):
    assert party_text.read("对方信息", value, way) == (number, name)


@pytest.mark.parametrize("way,value", [
    # Money received does not go to the payee it names, nor money paid come from a payer.
    ("in", "收款单位：" + NAME), ("in", "付给：" + NAME), ("in", "汇至" + C), ("out", "来自" + C), ("out", "付款人：" + NAME),
    *(("out", value) for value in (
        "由" + NAME + "代办", NAME + "经手", NAME + "收银台", NAME + "门店消费", NAME + "、" + OTHER, NAME + "或" + OTHER,
        "虚构甲子商贸", "虚构甲子商贸工程进度款", "非" + C, "原收款户" + C + "已停用", "上次误付" + C + "，本次已改户", "代" + NAME, "替" + NAME,
        "货款" + NAME, "户主" + NAME, "本次货款已结给" + NAME, "退" + NAME, "欠" + NAME, "张三", "6222****0003", C + " " + D, "20260501" + NAME,
        NAME + "，合同H50428303",
        # Somebody between, a former name, somebody behind the party, a house money only passes through, no name at all.
        *(word + NAME for word in ("经", "通过", "居间", "中介", "挂靠", "平台", "指定", "via", "前", "旧", "曾用名", "更名", "法人", "股东",
                                   "实际控制", "工资", "利息", "同", "即")),
        # Where the name begins or ends is not shown: 付给+排水… or 付+给排水…, 对方+圆… or 对+方圆….
        "付给" + NAME, "收方" + NAME, "付给排水工程有限公司", "对方圆虚科技有限公司", "收款方圆虚科技有限公司", "转入海虚贸易有限公司", "收获农资有限公司", "付通贸易有限公司",
        "汇丰虚贸易有限公司", "由达虚贸易有限公司", "给力虚建材有限公司", "转角虚家具有限公司", f"{C} 360安全虚拟有限公司", f"{C} {NAME}", "虚构 甲子商贸有限公司，",
        "6222021234567890 5000", f"{NAME} 6222021234567890 5000", "6222 0212 3456 7890 5000", "6222 0212 3456 7890 500", "6222 0212 3456 7890 5", "6222 0212 3456 7890-500", "1234 5678 9012 500", "6222-0212 3456 7890",
        *(CARD[:4] + " " + CARD[4:8] + " " + CARD[8:12] + " " + CARD[12:] + tail for tail in (" 123",)),
        "张三泰和建材有限公司", "张三新泰贸易有限公司", "王伟同创科技有限公司", "李仿练大成建材有限公司", "老张泰和建材有限公司", "张三前海贸易有限公司",
        "张三" + NAME, "李仿练" + NAME, "欧阳试" + NAME, f"张三{NAME} {C}",
        NAME + "第二分公司", NAME + " 第二分公司", NAME + "工会", NAME + "收", NAME + "付", "甲方" + NAME, "撤销" + NAME, "（假冒）" + NAME,
        "合成清算有限公司", "合成保理有限公司", "合成人力资源有限公司", "某某有限公司", "贸易有限公司",
        # A telephone, a bank's own number, a number that begins with a day.
        "13800138000", "010-88886666", "400 800 8888", "102100099996", "202605190001")),
    ("in", "来自贡虚盐业有限公司"), ("in", f"由{NAME}转来"), ("in", "由达虚贸易有限公司汇入"), ("in", "收自" + NAME), ("in", "付款人和虚贸易有限公司")])
def test_a_cell_that_says_anything_else_names_no_one_for_sure(way, value):
    assert party_text.read("对方信息", value, way) is None


@pytest.mark.parametrize("heading,ways", [
    ("对方信息", "in out"), ("往来单位及账户说明", "in out"), ("收付款对象", "in out"), ("收款单位", "out"), ("付款方信息", "in"), ("Counterparty", "in out"),
    ("对方备注", ""), ("商户名称", ""), ("对方标识", ""), ("对方开户行", ""), ("摘要", ""), ("本方往来户", ""), ("查询对方账号", ""), ("交易流水号", ""),
    ("对方户名/账号", "in out"), ("交易对手名称", "in out"), ("Payee Name", "out"),
    *((heading, "") for heading in ("对方代理人 对方经办单位 收款经办人 对方联系人 收款代理单位 代理收款单位 委托收款单位 对方中介 中转收款方 收款平台 对方清算行名称 "
                                    "对方结算单位 原收款单位 原对方户名 对方曾用名 对方担保人 对方法人 对方上级单位 收款人上级公司 对方编号 往来单位编号 对方代码 "
                                    "对方税号 对方信用代码 对方证号 收款人身份证号").split())])
def test_the_heading_says_whose_the_column_is(heading, ways):
    assert " ".join(way for way in ("in", "out") if party_text.read(heading, NAME, way)) == ways


def _written(value, heading="对方信息", **changes):
    """The row of 20.01 names its payee in a column of its own; the account's holder is a company."""
    return _unnamed(extra=(heading, value), **changes).decode().replace(",甲,", f",{OWN},").encode()


def _elsewhere(client, cid, name=NAME, file="names.csv"):
    """Another ledger of the case pays a stranger whom its name column calls so."""
    paid = statement(E, ("2026-01-05 10:00:00", "6217000010000009", "出", "7.00")).decode()
    return imported(client, cid, paid.replace(",6217000010000009,,", f",6217000010000009,{name},").encode(), file)["result"]


@pytest.mark.parametrize("value", [NAME, C, f"{NAME} {C}", f"收款人：{NAME}"])
def test_the_step_is_settled_and_says_where_the_party_stands(client, make_case, local, value):  # noqa: F811
    cid, ids, job = _case(client, make_case, _written(value))
    _elsewhere(client, cid)
    runtime = local()
    anchor = ids[B, A, "100.03"]
    out, drawn = _ends(ids, anchor)
    before = db.q_raw("select * exclude(id) from effective_flows where case_id=? order by id", [cid])
    assert trace(client, cid, anchor, x=1)["picked_ids"] == out
    for cold in (False, True):
        if cold:
            _reopen()
        step = _step(client, cid, anchor)
        assert (step["status"], step["proof"]["score"], step["proof"]["lower"]) == ("proven", 100, "50.03")
        assert f"列写明对方：{value}。" in step["proof"]["sentence"] and "未写对方" not in step["proof"]["sentence"]
        assert _drawn(client, cid) == drawn and not graph(client, cid)["trace_pending"]
    assert db.q_raw("select * exclude(id) from effective_flows where case_id=? order by id", [cid]) == before
    assert not runtime.seen and _attempt(client, cid, anchor) == []
    _withdraw(client, cid, job)
    assert not graph(client, cid)["tracked_ids"]


@pytest.mark.parametrize("value", [
    OWN, "虚构本户贸易有限责任公司", "虚构本户贸易股份有限公司", "虚构本户贸易有限公司上海有限公司", "虚构本户貿易有限公司", "由" + NAME + "代办", "张三", A[:-4] + "9999、" + C])
def test_a_party_not_told_for_sure_stays_open(client, make_case, value):
    cid, ids, _ = _case(client, make_case, _written(value))
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    assert graph(client, cid)["trace_pending"] and "尚待识别" in _step(client, cid, anchor)["proof"]["sentence"]


def test_the_number_of_another_ledger_of_the_case_has_to_show_its_side(client, make_case):
    cid, ids, _ = _case(client, make_case, _written(C))
    anchor = ids[B, A, "100.03"]
    assert len(trace(client, cid, anchor, x=1)["picked_ids"]) == 2
    other = imported(client, cid, statement(C, ("2026-05-20 11:00:00", E, "进", "7.00")), "other.csv")["result"]
    assert _step(client, cid, anchor)["status"] == "pending" and graph(client, cid)["trace_pending"]
    _withdraw(client, cid, other)
    assert _step(client, cid, anchor)["status"] == "proven" and not graph(client, cid)["trace_pending"]


def test_the_name_of_another_ledger_of_the_case_has_to_show_its_side(client, make_case):
    cid, ids, _ = _case(client, make_case, _written(NAME))
    _elsewhere(client, cid)
    anchor = ids[B, A, "100.03"]
    assert len(trace(client, cid, anchor, x=1)["picked_ids"]) == 2
    for holder in (NAME, "虚构甲子商贸有限责任公司"):
        book = statement(C, ("2026-05-20 11:00:00", E, "进", "7.00")).decode().replace(",丙,", f",{holder},").encode()
        other = imported(client, cid, book, "other.csv")["result"]
        assert _step(client, cid, anchor)["status"] == "pending" and graph(client, cid)["trace_pending"]
        _withdraw(client, cid, other)
        assert _step(client, cid, anchor)["status"] == "proven" and not graph(client, cid)["trace_pending"]


def test_another_holder_beside_the_number_opens_the_step_and_its_dot(client, make_case):
    cid, ids, _ = _case(client, make_case, _written(f"{NAME} {C}"))
    anchor = ids[B, A, "100.03"]
    assert len(trace(client, cid, anchor, x=1)["picked_ids"]) == 2
    # An unrelated payment, on another day, by the same number under another name.
    book = statement(E, ("2026-01-05 10:00:00", C, "进", "7.00")).decode().replace(",丙,", f",{OTHER},").encode()
    imported(client, cid, book, "other.csv")
    assert _step(client, cid, anchor)["status"] == "pending" and graph(client, cid)["trace_pending"]


@pytest.mark.parametrize("value", [NAME, f"收款人：{NAME}", f"收款人：急办{NAME}", f"急办{NAME}"])
def test_a_companys_name_in_a_text_counts_while_a_name_column_of_the_case_writes_it(client, make_case, value):
    """A remark may have grown together with the name; the text does not show it."""
    cid, ids, _ = _case(client, make_case, _written(value))
    anchor = ids[B, A, "100.03"]
    out, _ = _ends(ids, anchor)
    is_open = lambda: _step(client, cid, anchor)["status"] == "pending" and bool(graph(client, cid)["trace_pending"])
    assert trace(client, cid, anchor, x=1)["picked_ids"] == [] and is_open()
    known = _elsewhere(client, cid)
    if "急办" in value:
        assert is_open()
        return
    step = _step(client, cid, anchor)
    assert step["status"] == "proven" and f"列写明对方：{value}。" in step["proof"]["sentence"] and not graph(client, cid)["trace_pending"]
    again = _elsewhere(client, cid, NAME.replace("甲子", " 甲子 "), "again.csv")
    _withdraw(client, cid, known)
    tracing.refresh(int(cid))  # The other file is judged again without it, and the case's steps after that.
    assert _step(client, cid, anchor)["status"] == "proven"  # Spaces aside, the other file writes the same name.
    _withdraw(client, cid, again)
    assert is_open()
    _reopen()
    assert is_open()


def test_of_two_columns_that_say_the_same_the_one_that_asks_for_a_name_speaks(client, make_case):
    lines = _written(NAME).decode().splitlines()
    raw = "".join(f"{line},{'收款单位' if not n else NAME if NAME in line else ''}\n" for n, line in enumerate(lines)).encode()
    cid, ids, _ = _case(client, make_case, raw)
    anchor = ids[B, A, "100.03"]
    assert len(trace(client, cid, anchor, x=1)["picked_ids"]) == 2
    assert f"“收款单位”列写明对方：{NAME}。" in _step(client, cid, anchor)["proof"]["sentence"]


@pytest.mark.parametrize("value", [f"急办{NAME} {C}", f"{C}（{NAME}）"])
def test_beside_a_complete_number_the_step_rests_on_the_number_and_claims_no_name(client, make_case, value):
    cid, ids, _ = _case(client, make_case, _written(value))
    anchor = ids[B, A, "100.03"]
    out, _ = _ends(ids, anchor)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == out
    said = _step(client, cid, anchor)["proof"]["sentence"]
    assert f"列写着：{value}。按其中的账号认定对方，名称未经核实。" in said and "写明对方" not in said


@pytest.mark.parametrize("heading,value,fixed", [
    ("收款单位", NAME, True), ("对方名称", f" {NAME}", True), ("往来单位", NAME, True), ("Payee Name", NAME, True), ("对方信息", NAME, False),
    ("收付款对象", NAME, False), ("对方说明及单位", NAME, False), ("收款信息和名称", NAME, False), ("往来单位及账户说明", NAME, False), ("收款单位", f"收款人：{NAME}", False), ("收款单位", f"{NAME} {C}", False)])
def test_a_heading_that_asks_for_a_name_says_what_a_cell_holds_that_is_nothing_but_the_name(heading, value, fixed):
    assert party_text.read(heading, value, "out").name == NAME and party_text.is_whole_cell(heading, value, NAME) == fixed


@pytest.mark.parametrize("value,settled", [
    (f"货款，收款账号：{C}", True), (f"设备款，账号:{C}", True), (f"合同D69912528，货款，卡号：{C}。", True), (f"收款账号：{C}，货款", True),
    # A blank separates nothing: "付 账号" may be one phrase, so the words before it would belong to the label.
    (f"设备款 账号:{C}", False), (f"付 账号:{C}", False),
    # Whose account it is does not fit the row, or something is said that is no payment word.
    (f"货款，付款账号：{C}", False), (f"货款，经办人账号：{C}", False), (f"货款，原收款账号：{C}", False), (f"货款，本人账号：{C}", False),
    (f"货款，收款账号：{C}，已停用", False), (f"急办，收款账号：{C}", False), (f"货款，收款账号：{C}，{D}", False), (f"货款，{C}", False),
    (f"货款，收款账号：{A}", False), (f"货款，收款账号：{C[:-3]}***", False), (f"货款，退款账号：{C}", False)])
def test_a_labelled_account_number_beside_what_was_paid_settles_the_step_by_rule(client, make_case, value, settled):
    cid, ids, _ = _case(client, make_case, _written(value))
    anchor = ids[B, A, "100.03"]
    out, _ = _ends(ids, anchor)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == (out if settled else [])
    step = _step(client, cid, anchor)
    assert step["status"] == ("proven" if settled else "pending")
    if settled:
        assert f"列写明对方：{value}。" in step["proof"]["sentence"] and not graph(client, cid)["trace_pending"]


@pytest.mark.parametrize("value,name,settled", [
    (f"收款单位：{NAME}，货款", NAME, True), (f"货款，{NAME}，合同D69912528", NAME, True), (f"{NAME}，设备款", NAME, True),
    ("收款人：李仿练，货款", "李仿练", True), ("货款，收款人：李仿练", "李仿练", True),
    # Something stands directly at the name, or it is another one.
    (f"货款，急办{NAME}", NAME, False), (f"货款，新{NAME}", NAME, False), (f"货款，{NAME}第二分公司", NAME, False),
    ("收款人：高李仿，货款", "李仿", False), ("收款人：李仿练，货款", "李仿", False), ("货款，李仿练", "李仿练", False),
    # Money that may go to somebody else, somebody between, the other direction, or a word that is not listed.
    (f"收款单位：{NAME}，房租", NAME, False), (f"收款单位：{NAME}，维修费", NAME, False), (f"收款单位：{NAME}，工资", NAME, False),
    ("收款人：李仿练，代付货款", "李仿练", False), (f"付款单位：{NAME}，货款", NAME, False), (f"收款单位：{NAME}，货款，加急", NAME, False)])
def test_a_name_the_case_knows_settles_the_step_where_it_stands_whole_beside_what_was_paid(client, make_case, value, name, settled):
    cid, ids, _ = _case(client, make_case, _written(value))
    anchor = ids[B, A, "100.03"]
    out, _ = _ends(ids, anchor)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    known = _elsewhere(client, cid, name)
    step = _step(client, cid, anchor)
    assert step["status"] == ("proven" if settled else "pending")
    if settled:
        assert f"列写明对方：{value}。" in step["proof"]["sentence"]
        _withdraw(client, cid, known)
        assert _step(client, cid, anchor)["status"] == "pending"


def test_a_number_a_bank_uses_for_itself_counts_only_where_the_original_calls_it_an_account():
    assert party_text.read("对方信息", "收款账号：102100099996", "out") == party_text.read("对方账号", "102100099996", "out") == ("102100099996", None)
