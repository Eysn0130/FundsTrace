"""P1 复现（合成）：对方账号格空、对方卡号格有值的行，对手为空，不上图。

main 15602bd 上三种表头都落在 funds-trace-table-v158，映射里有 counter_card，
但第 3 行入库的 payee_account 为空串。复制进 tests/ 改名 test_*.py 后
`.venv/bin/python scripts/test.py tests/test_xxx.py -q -s` 运行，看打印。
"""
from test_cross_source_support import register

A1, K1, Z = "6230000000000101", "6222000011110001", "6217000000000009"
BODY = (f"2026-01-02 10:00:00,{Z},张三,{A1},{K1},李四,借,100.00,900.00\n"
        f"2026-01-03 10:00:00,{Z},张三,,{K1},李四,借,50.00,850.00\n"      # 对方账号空、对方卡号有值
        f"2026-01-04 10:00:00,{Z},张三,{A1},,李四,贷,20.00,870.00\n")
HEADS = {
    "本方账号 + 对方账号/对方卡号": "交易时间,本方账号,本方户名,对方账号,对方卡号,对方户名,借贷标志,交易金额,余额\n",
    "交易账号 + 对手账号/对手卡号": "交易时间,交易账号,交易户名,对手账号,对手卡号,对手户名,借贷标志,交易金额,交易余额\n",
}


def test_counter_card_stands_in(client, make_case, database):
    for label, head in HEADS.items():
        cid = make_case("P1 " + label)
        blob = (head + BODY).encode()
        view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("zhang.csv", blob)}).json()
        result = register(client, cid, ("zhang.csv", blob))
        flows = database.q_raw("select payer_account,payee_account,amount from flows where case_id=? order by trade_time", [cid])
        print(f"\n=== {label}\n profile={result['profile']}\n counter_card={view['mapping'].get('counter_card')}"
              f"\n flows={[tuple(map(str, flow.values())) for flow in flows]}")
        # 现状：第 2 条流水的 payee_account 是空串；应当是 K1（卡号顶替），并与同表同行出现的 A1 归到一个节点。
