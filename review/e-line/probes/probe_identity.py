"""E 线探针：账号/卡号主体认定现状（全部合成数据）。放进 tests/ 运行：pytest -s。"""
import json
import pytest
from test_cross_source_support import register
from test_ledger_mirror_pairs import track_all

A1, A2 = "6230000000000101", "6230000000000202"
K1, K2 = "6222000011110001", "6222000011110002"
Z = "6217000000000009"  # 对手
W = "6217000000000008"


def show(client, cid, label, results):
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    nodes = sorted((n["account"], n.get("display_account") or n.get("label"), n.get("name")) for n in graph["nodes"])
    edges = sorted((e["source"], e["target"], e["cnt"], e["total"]) for e in graph["edges"])
    held = []
    for r in results:
        held.append({row: (item.get("disposition"), item.get("reason_code")) for row, item in r["rows"].items()})
    print(f"\n=== {label}\n  nodes={len(nodes)} {nodes}\n  edges={edges}\n  pending={len(graph['mirror_pending'])} funds={stats['funds']['count']}\n  rows={held}")
    return nodes, edges


HEAD_BOTH = "交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
HEAD_ACC = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
HEAD_CARD = "交易时间,本方卡号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"


def rows(specs, both=True):
    out, bal = [], 1000
    for i, (acc, card, dc, amt, cp) in enumerate(specs):
        bal += amt if dc == "贷" else -amt
        ident = f"{acc},{card}" if both else (acc if both is None else card)
        out.append(f"2026-01-{2+i:02d} 10:00:00,{ident},李四,{cp},张三,{dc},{amt}.00,{bal}.00\n")
    return "".join(out)


def case(client, make_case, label, *books):
    cid = make_case("E probe " + label)
    results = [register(client, cid, (name, blob.encode())) for name, blob in books]
    track_all(client, cid)
    return show(client, cid, label, results)


def test_s1_same_account_new_card(client, make_case):
    case(client, make_case, "S1 账号同、卡号换（同表两列都有）", ("li.csv", HEAD_BOTH + rows(
        [(A1, K1, "贷", 100, Z), (A1, K1, "借", 30, Z), (A1, K2, "贷", 50, Z), (A1, K2, "借", 20, Z)])))


def test_s2_account_rows_then_card_only_rows(client, make_case):
    case(client, make_case, "S2 缺口A 前几行只账号、后几行只卡（卡从未与账号同行）", ("li.csv", HEAD_BOTH + rows(
        [(A1, "", "贷", 100, Z), (A1, "", "借", 30, Z), ("", K1, "贷", 50, Z), ("", K1, "借", 20, Z)])))


def test_s3_account_changes_card_same(client, make_case):
    case(client, make_case, "S3 缺口B 账号换号、卡号不变、余额连续", ("li.csv", HEAD_BOTH + rows(
        [(A1, K1, "贷", 100, Z), (A1, K1, "借", 30, Z), (A2, K1, "贷", 50, Z), (A2, K1, "借", 20, Z)])))


def test_s4_card_only_table_card_changes(client, make_case):
    case(client, make_case, "S4 只有卡号列，换卡，余额连续", ("li.csv", HEAD_CARD + rows(
        [("", K1, "贷", 100, Z), ("", K1, "借", 30, Z), ("", K2, "贷", 50, Z), ("", K2, "借", 20, Z)], both=False)))


def test_s5_both_change(client, make_case):
    case(client, make_case, "S5 账号卡号都换、余额连续（同表）", ("li.csv", HEAD_BOTH + rows(
        [(A1, K1, "贷", 100, Z), (A1, K1, "借", 30, Z), (A2, K2, "贷", 50, Z), (A2, K2, "借", 20, Z)])))


def test_s6_counter_side_card_and_account(client, make_case):
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
    body = (f"2026-01-02 10:00:00,{Z},张三,{A1},李四,借,100.00,900.00\n"
            f"2026-01-03 10:00:00,{Z},张三,{K1},李四,借,50.00,850.00\n"
            f"2026-01-04 10:00:00,{Z},张三,{A1},李四,贷,20.00,870.00\n")
    case(client, make_case, "S6 缺口C 对方侧只见卡号/只见账号、同名、对方账本不在案", ("zhang.csv", head + body))


def test_s7_two_files_account_vs_card(client, make_case):
    specs = [(A1, K1, "贷", 100, Z), (A1, K1, "借", 30, Z), (A1, K1, "贷", 50, W), (A1, K1, "借", 20, Z)]
    case(client, make_case, "S7 两份明细：一份只账号、一份只卡号，逐笔相同",
         ("acc.csv", HEAD_ACC + rows(specs, both=None)), ("card.csv", HEAD_CARD + rows(specs, both=False)))


def test_s7b_two_files_card1_vs_card2_overlap(client, make_case):
    s1 = [("", K1, "贷", 100, Z), ("", K1, "借", 30, Z), ("", K1, "贷", 50, W), ("", K1, "借", 20, Z)]
    s2 = [("", K2, "贷", 100, Z), ("", K2, "借", 30, Z), ("", K2, "贷", 50, W), ("", K2, "借", 20, Z)]
    case(client, make_case, "S7b 两份明细：卡号不同，逐笔相同",
         ("k1.csv", HEAD_CARD + rows(s1, both=False)), ("k2.csv", HEAD_CARD + rows(s2, both=False)))


def test_s8_blank_cell_in_account_only_table(client, make_case):
    case(client, make_case, "S8 只有账号列，个别行账号格空", ("li.csv", HEAD_ACC + rows(
        [(A1, "", "贷", 100, Z), ("", "", "借", 30, Z), (A1, "", "贷", 50, Z), (A1, "", "借", 20, Z)], both=None)))


def test_s8b_blank_account_cell_card_present(client, make_case):
    case(client, make_case, "S8b 两列都有，个别行账号格空、卡在别行与账号同行", ("li.csv", HEAD_BOTH + rows(
        [(A1, K1, "贷", 100, Z), ("", K1, "借", 30, Z), (A1, "", "贷", 50, Z), (A1, K1, "借", 20, Z)])))


def test_s9_counter_pays_card_then_ledger_arrives(client, make_case):
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
    zhang = (f"2026-01-02 09:59:40,{Z},张三,{K2},李四,借,100.00,900.00\n")
    li = HEAD_BOTH + rows([(A1, K1, "贷", 100, Z), (A1, K1, "借", 30, Z), (A1, K2, "贷", 50, Z)])
    case(client, make_case, "S9 对方写新卡K2、李四账本里 K2 与账号同行", ("zhang.csv", head + zhang), ("li.csv", li))
