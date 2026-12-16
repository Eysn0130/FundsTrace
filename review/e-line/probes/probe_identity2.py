"""E 线探针二：对方侧与两次导出（全部合成数据）。"""
from test_cross_source_support import register
from test_ledger_mirror_pairs import track_all

A1, K1 = "6230000000000101", "6222000011110001"
Z, W = "6217000000000009", "6217000000000008"


def show(client, cid, label, results):
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    nodes = sorted((n["account"], n.get("display_account"), n.get("name")) for n in graph["nodes"])
    edges = sorted((e["source"], e["target"], e["cnt"], e["total"]) for e in graph["edges"])
    held = [{row: (item.get("disposition"), item.get("reason_code")) for row, item in r["rows"].items()} for r in results]
    print(f"\n=== {label}\n  nodes={len(nodes)} {nodes}\n  edges={edges}\n  pending={len(graph['mirror_pending'])} funds={stats['funds']['count']}\n  rows={held}")


def case(client, make_case, label, *books):
    cid = make_case("E probe2 " + label)
    results = [register(client, cid, (name, blob.encode())) for name, blob in books]
    track_all(client, cid)
    show(client, cid, label, results)


def test_p1_counter_account_and_card_columns(client, make_case):
    head = "交易时间,本方账号,本方户名,对方账号,对方卡号,对方户名,借贷标志,交易金额,余额\n"
    body = (f"2026-01-02 10:00:00,{Z},张三,{A1},{K1},李四,借,100.00,900.00\n"
            f"2026-01-03 10:00:00,{Z},张三,,{K1},李四,借,50.00,850.00\n"
            f"2026-01-04 10:00:00,{Z},张三,{A1},,李四,贷,20.00,870.00\n")
    case(client, make_case, "P1 对方账号、对方卡号两列同行", ("zhang.csv", head + body))


def _li(ident_head, ident, serial=True):
    head = f"交易时间,{ident_head},本方户名,对方账号,对方户名,借贷标志,交易金额,余额" + (",交易流水号" if serial else "") + "\n"
    rows = [("2026-01-02 10:00:00", Z, "贷", "100.00", "1100.00", "SYN-L-001"),
            ("2026-01-03 10:00:00", Z, "借", "30.00", "1070.00", "SYN-L-002"),
            ("2026-01-04 10:00:00", W, "贷", "50.00", "1120.00", "SYN-L-003"),
            ("2026-01-05 10:00:00", Z, "借", "20.00", "1100.00", "SYN-L-004")]
    return head + "".join(f"{t},{ident},李四,{cp},张三,{dc},{amt},{bal}" + (f",{no}" if serial else "") + "\n"
                          for t, cp, dc, amt, bal, no in rows)


def test_p2_two_exports_with_serials(client, make_case):
    case(client, make_case, "P2 两份明细（账号版/卡号版），流水号逐行相同",
         ("acc.csv", _li("本方账号", A1)), ("card.csv", _li("本方卡号", K1)))


def test_p2b_same_account_two_exports(client, make_case):
    case(client, make_case, "P2b 对照：同一账号两份相同明细（不同文件名）",
         ("acc.csv", _li("本方账号", A1)), ("acc2.csv", _li("本方账号", A1) + ""))


def test_p3_own_ledger_twice_counter_differs(client, make_case):
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
    one = head + f"2026-01-02 10:00:00,{Z},张三,{A1},李四,借,100.00,900.00,SYN-Z-001\n" + f"2026-01-03 10:00:00,{Z},张三,{A1},李四,借,50.00,850.00,SYN-Z-002\n"
    two = head + f"2026-01-02 10:00:00,{Z},张三,{K1},李四,借,100.00,900.00,SYN-Z-001\n" + f"2026-01-03 10:00:00,{Z},张三,{K1},李四,借,50.00,850.00,SYN-Z-002\n"
    case(client, make_case, "P3 张三账本两次导出，对方一份写账号一份写卡号，流水号余额相同",
         ("z1.csv", one), ("z2.csv", two))


def test_p5_interleaved(client, make_case):
    head = "交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
    body = (f"2026-01-02 10:00:00,{A1},,李四,{Z},张三,贷,100.00,1100.00\n"
            f"2026-01-03 10:00:00,,{K1},李四,{Z},张三,借,30.00,1070.00\n"
            f"2026-01-04 10:00:00,{A1},,李四,{Z},张三,贷,50.00,1120.00\n"
            f"2026-01-05 10:00:00,,{K1},李四,{Z},张三,借,20.00,1100.00\n")
    case(client, make_case, "P5 账号行与卡号行交错、余额一条链", ("li.csv", head + body))
