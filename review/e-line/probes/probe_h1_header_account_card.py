"""H1 复现（合成）：表头上方同时写明账号和卡号、表内没有本方账号列和卡号列。

工作分支 38fee582（基于 main 15602bd）上：只写账号或只写卡号时两行都入账；账号和卡号都写时
整张表 0 行入账（“表头上方写有多个或遮蔽的本方账号、卡号，本方账号待选定”），flow_source_cards 也没有行。
复制进 tests/ 改名 test_*.py 后 `.venv/bin/python scripts/test.py tests/test_xxx.py -q -s` 运行，看打印。

期望（E 线建议，归 D2 写区）：上方恰好一个账号类标签的号码加一个卡号类标签的号码时，账号作每行的本方账号，
卡号作每行的本方卡号（进 flow_source_cards，引用上方那一格），于是这张卡经现有“同行并现”读成该账号；
同一类标签下有两个不同号码、有遮蔽号、或标签是“账号/卡号”合写的，仍留待选定。
"""
from test_cross_source_support import register

A1, K1, Z = "6230000000000101", "6222000011110001", "6217000000000009"
HEAD = "交易时间,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
BODY = (f"2026-01-02 10:00:00,{Z},张三,贷,100.00,900.00,S1\n"
        f"2026-01-03 10:00:00,{Z},张三,借,50.00,850.00,S2\n")
ABOVE = {
    "账号+卡号 同一行": f"账号：{A1},卡号：{K1},户名：李四\n",
    "账号+卡号 分两行": f"账号：{A1}\n卡号：{K1}\n户名：李四\n",
    "只有账号": f"账号：{A1},户名：李四\n",
    "只有卡号": f"卡号：{K1},户名：李四\n",
}


def test_account_and_card_above_the_header(client, make_case, database):
    for label, above in ABOVE.items():
        cid = make_case("H1 " + label)
        register(client, cid, ("li.csv", (above + HEAD + BODY).encode()))
        flows = database.q_raw("select self_account,amount from flows where case_id=? order by trade_time", [cid])
        cards = database.q_raw("select own_account,own_card from flow_source_cards where case_id=?", [cid])
        print(f"\n=== {label}\n flows={[tuple(map(str, flow.values())) for flow in flows]}\n cards={cards}")
