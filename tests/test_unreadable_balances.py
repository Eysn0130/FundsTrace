"""Balances such as "-100.-45", as a program writes them that takes an amount below zero apart: they are unread, never a number."""
from test_folder_evidence import accepted

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号,币种,摘要\n"
ONE, OTHER = "6230000000000100", "6230000000000101"


def book(own, rows):
    return HEAD + "".join(f"{time},{own},合成甲,{other},{name},{side},{amount},{balance},{number},CNY,往来\n"
                          for time, other, name, side, amount, balance, number in rows)


def shown(client, cid):
    page = client.get(f"/api/v1/cases/{cid}/flows", params={"sort": "time_asc"}).json()
    return page, {row["trade_no"]: row for row in page["items"]}


def test_an_unreadable_balance_stays_empty_and_its_cell_is_told(client, make_case):
    cid = make_case("Synthetic balances")
    balances = ("100.45", "0.00", "-100.-45", "-200.90", "-301.-35", "-0.-5")
    text = book(ONE, [(f"2026-01-0{n} 10:00:00", f"62170000000000{n:02}", f"合成乙{n}", "借", "100.45", balance, f"SYN{n:04}")
                      for n, balance in enumerate(balances, 1)])
    _, result = accepted(client, cid, [("a.csv", text)], scope_bank=None)
    page, rows = shown(client, cid)
    assert result["ok"] == len(rows) == 6
    assert [rows[f"SYN{n:04}"]["balance"] for n in range(1, 7)] == ["100.45", "0.00", None, "-200.90", None, None]
    # Its amount counts all the same.
    assert page["amount_totals"] == [{"currency": "CNY", "amount": "602.70"}]
    for n, balance in enumerate(balances, 1):
        source, = client.get(f"/api/v1/cases/{cid}/flows/{rows[f'SYN{n:04}']['id']}/sources").json()["items"]
        told = source["record_details"].get("balance_reading", "")
        assert (balance in told and "余额留空" in told) if ".-" in balance else "无法" not in told


def test_a_transfer_whose_two_balances_are_unreadable_is_asked_about(client, make_case):
    """Both books state it. Without a balance nothing proves that they mean one payment: both rows stay, as one question."""
    cid = make_case("Synthetic transfer")
    away = lambda day, balance, number: (f"2026-01-{day} 09:00:00", "6217000000000001", "合成乙", "借", "10.00", balance, number)
    one = [away("02", "-110.-45", "SYN0001"), ("2026-01-03 10:00:00", OTHER, "合成甲", "借", "70.55", "-181.-45", "SYN0002"), away("04", "-191.-45", "SYN0003")]
    other = [away("02", "-20.-45", "SYN1001"), ("2026-01-03 10:00:02", ONE, "合成甲", "贷", "70.55", "50.-10", "SYN1002"), away("04", "40.-10", "SYN1003")]
    accepted(client, cid, [("a.csv", book(ONE, one)), ("b.csv", book(OTHER, other))], scope_bank=None)
    _, rows = shown(client, cid)
    assert {"SYN0002", "SYN1002"} <= set(rows)
    flows = [rows["SYN0002"]["id"], rows["SYN1002"]["id"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    canvas = client.get("/api/graph", params={"case_id": cid}).json()
    question, = canvas["mirror_pending"]  # The yellow dot of the canvas is drawn from it.
    assert set(question["member_ids"]) == set(flows) and question["facts"]["amount"] == "70.55"
    assert sum(edge["cnt"] for edge in canvas["edges"]) == 2
