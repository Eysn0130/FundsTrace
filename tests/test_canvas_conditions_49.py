"""用合成流水核对画布问话、导出与撤回。"""
from datetime import date
from decimal import Decimal
from io import BytesIO
import json

import pytest
from openpyxl import load_workbook

from app import analysis_snapshot
from app.services import canvas_dates, case_database
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_cross_source_support import register as upload, withdraw


BOOK = """交易流水号,交易时间,本方账号,本方户名,付款账号,付款人名称,收款账号,收款人名称,交易金额,交易币种,摘要
合成甲,2026-04-30T23:59:59.999999+08:00,6200000000004901,合成林甲,6200000000004901,合成林甲,6200000000004902,合成周乙,100.01,CNY,货款
合成乙,2026-05-01T00:00:00+08:00,6200000000004901,合成林甲,6200000000004901,合成林甲,6200000000004903,合成吴丙,0.10,CNY,往来
合成丙,2026-05-01,6200000000004901,合成林甲,6200000000004901,合成林甲,6200000000004903,合成吴丙,0.20,CNY,往来
合成丁,2026-05-02 08:00:00,6200000000004901,合成林甲,6200000000004901,合成林甲,6200000000004904,合成周乙商行,7.07,USD,货款
合成戊,2026-06-01 12:00:00,6200000000004901,合成林甲,6200000000004901,合成林甲,6200000000004902,合成周乙,9.99,CNY,往来
"""


@pytest.fixture
def book(client, make_case, monkeypatch):
    monkeypatch.setattr(canvas_dates, "today", lambda: date(2026, 6, 10))
    cid = make_case("合成条件核对")
    source = upload(client, cid, ("合成流水.csv", BOOK.encode()))
    owner = binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})
    try:
        yield cid, source, owner
    finally:
        case_database.release(cid)


def call(desktop, grant, question, tool, **args):
    return send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "question": question, "name": "case_db_" + tool, "arguments": args}})


def test_the_requested_month_and_exclusion_apply_in_the_answer_and_in_the_file(book, desktop):
    _, _, owner = book
    for question, labels in [
        ("除了合成周乙，本方一共付出多少？", ("不含：合成周乙",)),
        ("上个月本方付出多少？", ("2026-05-01 至 2026-05-31",)),
        ("上个月本方付出多少？不含合成周乙。", ("2026-05-01 至 2026-05-31", "不含：合成周乙")),
    ]:
        grant = register(desktop, owner)
        for _ in range(2):
            reply = call(desktop, grant, question, "summary", payer="本方")["content"][0]["text"]
            if not reply.startswith("核对条件"):
                break
        answer = call(desktop, grant, question, "answer", text="[[R1]]")
        if "again" in answer:
            answer = call(desktop, grant, question, "answer", text="[[R1]]")
        shown = answer["content"][0]["text"]
        for text in (reply, shown):
            assert all(label in text for label in labels)
            assert "CNY 0.30" in text and "USD 7.07" in text and "110.30" not in text
        raw = call(desktop, register(desktop, owner), question, "export", conditions={"payer": "本方"}, each=True)
        file = json.loads(raw["content"][0]["text"])
        assert all(label in file["title"] for label in labels) and "范围待核" not in file["title"]
        assert not any("没有去掉" in one for one in file["notes"])
        assert file["count"] == 3 and not file["more"]
        assert sorted((r[3], r[5], Decimal(r[6])) for r in file["rows"]) == [
            ("合成吴丙", "CNY", Decimal("0.10")), ("合成吴丙", "CNY", Decimal("0.20")), ("合成周乙商行", "USD", Decimal("7.07"))]
        assert [(r[-3], int(r[-2]), Decimal(r[-1])) for r in file["sums"]] == [
            ("CNY", 2, Decimal("0.30")), ("USD", 1, Decimal("7.07"))]


def test_an_unproved_scope_never_gives_a_whole_case_total(book, desktop):
    _, _, owner = book
    for question, markers in [
        ("本方在2026-04-30T16:00:00Z至2026-04-30T16:00:01Z付出多少？", ("时区",)),
        ("只算合成周乙，但不算合成周乙，付出多少？", ("包含", "排除")),
        ("本方付款" + "。" * 1996 + "不含合成周乙", ("截断",)),
        ("本方付款" + "🟡" * 998, ("截断",)),
    ]:
        grant = register(desktop, owner)
        reply = call(desktop, grant, question, "summary", payer="本方")["content"][0]["text"]
        answer = call(desktop, grant, question, "answer", text="[[R1]]")["content"][0]["text"]
        data = call(desktop, grant, question, "export", conditions={"payer": "本方"}, each=True)
        file = json.loads(data["content"][0]["text"])
        assert set(file) == {"refused"}
        for text in (reply, answer, file["refused"]):
            assert all(word in text for word in markers)
            assert not any(money in text for money in ("110.30", "7.07", "100.01"))


def test_the_file_states_remaining_limits_before_any_figures(book, desktop):
    _, _, owner = book
    q = "从2026年5月到6月，除了合成周乙商行，哪些付款超过5元？"
    raw = call(desktop, register(desktop, owner), q, "export", conditions={"payer": "本方"}, each=True)
    file = json.loads(raw["content"][0]["text"])
    assert "时间" in file["title"] and "金额" in file["title"] and file["title"].startswith("范围待核")
    assert "合成周乙商行" not in {r[3] for r in file["rows"]}


def test_rows_and_clocks(book, client, desktop):
    cid, source, owner = book
    ids = {n: row["flow_id"] for n, row in source["rows"].items()}
    assert set(ids) == {2, 3, 4, 5, 6} and len(set(ids.values())) == 5
    tracked = client.post("/api/track", json={"case_id": cid, "flow_ids": list(map(int, ids.values()))})
    assert tracked.json()["added"] == 5
    for start, end, basis, positions, totals in [
        ("2026-04-30T16:00:00Z", "2026-04-30T16:00:01Z", "utc", [3], {"CNY": Decimal("0.10")}),
        ("2026-05-01", "2026-05-31", "source_wall_clock", [3, 4, 5],
         {"CNY": Decimal("0.30"), "USD": Decimal("7.07")}),
    ]:
        view = client.post("/api/canvas/investigation/time", json={"case_id": cid, "start": start, "end": end}).json()
        assert view["summary"]["time_filter_basis"] == basis
        assert [row["id"] for row in view["flows"]] == [ids[n] for n in positions]
        assert {row["currency"]: Decimal(row["amount"]) for row in view["summary"]["amount_totals"]} == totals
    # 时间窗口不改变上图集合，追踪工作簿仍然列出五条。
    export = client.get("/api/export/tracked.xlsx", params={"case_id": cid, "canvas_id": 0})
    assert export.status_code == 200
    workbook = load_workbook(BytesIO(export.content), read_only=True)
    try:
        rows = workbook["资金统计"].values
        head = next(rows)
        assert sorted((r[head.index("币种")], int(r[head.index("交易笔数")]), Decimal(r[head.index("交易金额")]))
                      for r in rows) == [("CNY", 4, Decimal("110.30")), ("USD", 1, Decimal("7.07"))]
    finally:
        workbook.close()

    grant = register(desktop, owner)
    data = call(desktop, grant, "导出本方2026年5月付款", "export",
                conditions={"payer": "本方", "when": "2026年5月"}, each=True)
    file = json.loads(data["content"][0]["text"])
    assert file["title"].startswith("付款方：本方；时间：2026-05-01 至 2026-05-31")
    assert not file["more"] and file["count"] == 3
    assert [(r[0], r[3], r[4], r[5], Decimal(r[6]), r[9]) for r in file["rows"]] == [
        ("2026-05-01 00:00:00", "合成吴丙", "6200000000004903", "CNY", Decimal("0.10"), "合成流水.csv 第 3 行"),
        ("2026-05-01", "合成吴丙", "6200000000004903", "CNY", Decimal("0.20"), "合成流水.csv 第 4 行"),
        ("2026-05-02 08:00:00", "合成周乙商行", "6200000000004904", "USD", Decimal("7.07"), "合成流水.csv 第 5 行"),
    ]
    assert [(r[-3], int(r[-2]), Decimal(r[-1])) for r in file["sums"]] == [
        ("CNY", 2, Decimal("0.30")), ("USD", 1, Decimal("7.07"))]
    part = call(desktop, register(desktop, owner), "本方付出多少？只列最早一笔。", "summary",
                payer="本方", order="时间从早到晚", limit=1)["content"][0]["text"]
    assert "另有 4 笔未列" in part and "CNY 110.30" in part and "USD 7.07" in part
    assert "合成流水.csv 第 2 行" in part and "合成流水.csv 第 3 行" not in part
    assert withdraw(client, cid, source) == 200
    send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": "case_db_export", "arguments": {"conditions": {"payer": "本方"}}}}, 409)
