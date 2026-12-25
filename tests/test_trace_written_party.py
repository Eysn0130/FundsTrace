"""An unread column headed as the other end names the party where its whole cell is a complete number or company name."""
import pytest

from app import db
from app.services.decisions import party_text
from test_proven_destinations import A, B, C, D, E, graph, imported, statement, trace
from test_trace_route import _reopen
from test_trace_settled_routes import _attempt, _case, _drawn, _ends, _step, _unnamed, _withdraw, local  # noqa: F401

NAME, OTHER, OWN = "虚构甲子商贸有限公司", "虚构乙丑材料有限责任公司", "虚构本户贸易有限公司"


@pytest.mark.parametrize("way,value,number,name", [
    ("out", C, C, None), ("out", "汇至" + C, C, None), ("out", "款入" + C, C, None), ("out", "收款账号：" + C, C, None),
    ("out", NAME, None, NAME), ("out", "收款单位：" + NAME, None, NAME), ("out", "付给" + NAME, None, NAME),
    ("out", f"收方{NAME}，户号{C}", C, NAME), ("out", f"{C}（{NAME}）", C, NAME), ("out", f"{NAME} {C}", C, NAME),
    ("in", "来自" + C, C, None), ("in", f"由{C}汇入", C, None), ("in", f"由{NAME}转来", None, NAME), ("in", "付款人：" + NAME, None, NAME)])
def test_a_cell_that_is_nothing_but_the_party(way, value, number, name):
    assert party_text.read("对方信息", value, way) == (number, name)


@pytest.mark.parametrize("way,value", [
    # Money received does not go to the payee it names, nor money paid come from a payer.
    ("in", "收款单位：" + NAME), ("in", "付给" + NAME), ("in", "汇至" + C), ("out", "来自" + C), ("out", "付款人：" + NAME),
    *(("out", value) for value in (
        "由" + NAME + "代办", NAME + "经手", NAME + "收银台", NAME + "门店消费", NAME + "、" + OTHER, NAME + "或" + OTHER,
        "虚构甲子商贸", "虚构甲子商贸工程进度款", "非" + C, "原收款户" + C + "已停用", "上次误付" + C + "，本次已改户", "代" + NAME, "替" + NAME,
        "货款" + NAME, "户主" + NAME, "本次货款已结给" + NAME, "退" + NAME, "欠" + NAME, "张三", "6222****0003", C + " " + D, "20260501" + NAME,
        NAME + "，合同H50428303"))])
def test_a_cell_that_says_anything_else_names_no_one_for_sure(way, value):
    assert party_text.read("对方信息", value, way) is None


@pytest.mark.parametrize("heading,ways", [
    ("对方信息", "in out"), ("往来单位及账户说明", "in out"), ("收付款对象", "in out"), ("收款单位", "out"), ("付款方信息", "in"), ("Counterparty", "in out"),
    ("对方备注", ""), ("商户名称", ""), ("对方标识", ""), ("对方开户行", ""), ("摘要", ""), ("本方往来户", ""), ("查询对方账号", ""), ("交易流水号", "")])
def test_the_heading_says_whose_the_column_is(heading, ways):
    assert " ".join(way for way in ("in", "out") if party_text.read(heading, NAME, way)) == ways


def _written(value, heading="对方信息", **changes):
    """The row of 20.01 names its payee in a column of its own; the account's holder is written beside it."""
    lines = [line.split(",") for line in _unnamed(extra=(heading, value), **changes).decode().splitlines()]
    return "".join(",".join([*line, "本方户名" if not number else OWN]) + "\n" for number, line in enumerate(lines)).encode()


@pytest.mark.parametrize("value", [NAME, C, f"{NAME} {C}"])
def test_the_step_is_settled_and_says_where_the_party_stands(client, make_case, local, value):  # noqa: F811
    cid, ids, job = _case(client, make_case, _written(value))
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


@pytest.mark.parametrize("value", [OWN, "由" + NAME + "代办", "张三", A[:-4] + "9999、" + C])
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
