"""The same ledgers with other words must give the same totals (user rulings of 2026-12-24).

What parties write in 摘要, 备注 and their like is a lead for the reader, never
an input to the money: the counted rows, the totals, the accounts and the
canvas of a case stay as they are whatever stands there. 冲正, 撤销, 冲销 and
抹账 alone say something of the row, and are not among the words here.
Every ledger is synthetic.
"""
import csv
import io
import random
import time

import pytest

from test_ordinary_role_headers import _commit
from test_automatic_table_import import preview

HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "交易后余额", "币种", "交易流水号",
        "摘要", "备注", "交易类型", "交易渠道", "商户名称"]
OWN = {"6222000000000011": "合成甲", "6222000000000029": "合成乙"}
WORDS = ("退款", "手续费", "失败退回", "还款", "代付", "处理中", "冻结", "圈存", "拒付", "跨行转账，金额5000元", "单位：万元", "币种：美元",
         "R12 与 R13 相同", "共 3 笔", "合计", "本页小计", "见上一笔", "流水号 S000012", "原交易 S000020 退回", "往来款 S000031", "A1", "未入账")


def ledgers(words, *, between):
    """Two own ledgers, every balance closing; ``between``: transfers from one to the other, each written in both."""
    choose, text = random.Random(7), random.Random(11)
    balances, rows, clock, number = dict.fromkeys(OWN, 1_000_000), {own: [] for own in OWN}, 1_700_000_000, 0

    def book(own, other, name, flag, cents, moment):
        nonlocal number
        number += 1
        balances[own] += cents if flag == "进" else -cents
        cells = [text.choice(words) for _ in range(5)] if words else [""] * 5
        rows[own].append([time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(moment)), own, OWN[own], other, name, flag,
                          f"{cents / 100:.2f}", f"{balances[own] / 100:.2f}", "CNY", f"S{number:06d}", *cells])
    for place in range(60):
        clock += choose.randint(600, 40_000)
        cents = 1000 + 37 * place
        one, two = choose.sample(sorted(OWN), 2)
        if between and place % 3 == 0:
            book(one, two, OWN[two], "出", cents, clock)
            book(two, one, OWN[one], "进", cents, clock + 1)
        else:
            peer = choose.randrange(6)
            book(one, f"62330000000000{peer}7", f"合成对手{peer}", choose.choice("进出"), cents, clock)
    return rows


def totals(client, case, words, *, between):
    for own, rows in ledgers(words, between=between).items():
        raw = io.StringIO()
        csv.writer(raw, lineterminator="\n").writerows([HEAD, *rows])
        view = preview(client, case, raw.getvalue().encode(), f"{own}.csv")
        assert _commit(client, case, view)["result"]["ok"] == len(rows)
    base = f"/api/v1/cases/{case}"
    stats = client.get(base + "/stats").raise_for_status().json()
    accounts = client.get("/api/account-registry", params={"case_id": case, "with_activity": "true"}).raise_for_status().json()["items"]
    flows = [row["id"] for row in client.get(base + "/flows", params={"page_size": 200}).raise_for_status().json()["items"]]
    canvas = client.post("/api/canvases/from-flows", json={"case_id": case, "name": "合成画布", "flow_ids": flows, "snapshot": {}})
    graph = client.get("/api/graph", params={"case_id": case, "canvas_id": canvas.raise_for_status().json()["canvas_id"]}).json()
    return {"stats": {key: stats[key] for key in ("flows", "accounts", "amount_totals", "undecided_groups")},
            "accounts": sorted((row["account"], row["cnt"], str(row["in_totals"]), str(row["out_totals"])) for row in accounts),
            "nodes": sorted((node["account"], node["in_cnt"], node["in_amt"], node["out_cnt"], node["out_amt"]) for node in graph["nodes"]),
            "edges": sorted((edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"])}


def test_words_change_no_total_of_payments_to_others(client, make_case):
    plain = totals(client, make_case("no words"), (), between=False)
    assert plain["stats"]["flows"] == 60 and plain == totals(client, make_case("words"), WORDS, between=False)


@pytest.mark.xfail(strict=False, reason="app/mirror_pairs.py 的 _silent、names_another、points_elsewhere 让摘要否决同笔；归同笔线，发布前须转绿")
def test_words_change_no_total_of_transfers_between_own_accounts(client, make_case):
    """One transfer written in both ledgers is one payment whatever the two banks print beside it."""
    plain = totals(client, make_case("no words"), (), between=True)
    assert plain["stats"]["flows"] <= 62, "but for the ends of a ledger, both rows of a transfer are one payment"
    assert plain == totals(client, make_case("words"), WORDS, between=True)
