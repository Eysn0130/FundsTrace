"""One account number is one account, whichever file states it (ruling of 12-03).

Ledgers carrying the cross-ledger reference columns (参考号机构, 参考号渠道, 参考号业务域, 跨账簿事件参考号)
but no bank column give the same account number a separate node for each file. All data is synthetic.
"""
from test_cross_source_support import register

HEAD = ("交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,交易币种,摘要,交易流水号,"
        "参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号")
A, B, C = ("6222000011110001", "甲"), ("6222000022220002", "乙"), ("6222000033330003", "丙")


def ledger(own, *lines):
    text = [",".join([when, *own, *other, way, amount, "CNY", "货款", number, *(["SYN-BANK", "CLR", "PAY", number] if number else [""] * 4)])
            for when, other, way, amount, number in lines]
    return f"{own[0]}.csv", ("\n".join([HEAD, *text]) + "\n").encode()


def test_an_account_named_in_three_files_is_one_node(client, database, make_case):
    case_id = make_case("SYN one account, three files")
    for file in (ledger(A, ("2026-01-05 10:00:00", B, "借", "100.00", "R0001"), ("2026-01-06 10:00:00", C, "借", "30.00", "R0002")),
                 ledger(B, ("2026-01-05 10:00:03", A, "贷", "100.00", "R0001"), ("2026-01-07 10:00:00", C, "借", "5.00", "R0003")),
                 ledger(C, ("2026-01-06 10:00:03", A, "贷", "30.00", "R0002"), ("2026-01-07 10:00:03", B, "贷", "5.00", "R0003"))):
        register(client, case_id, file)
    database.x("insert into tracked_flows(case_id,flow_id,canvas_id) select case_id,id,0 from effective_flows where case_id=?", [case_id])
    graph = client.get("/api/graph", params={"case_id": case_id}).json()
    # Three accounts and three payments, each stated by both of its ledgers.
    assert sorted(node["display_account"] or node["account"] for node in graph["nodes"]) == [A[0], B[0], C[0]]
    assert sorted((edge["cnt"], edge["total"]) for edge in graph["edges"]) == [(1, "100.00"), (1, "30.00"), (1, "5.00")]
    assert not any(edge.get("counted_elsewhere") for edge in graph["edges"])
