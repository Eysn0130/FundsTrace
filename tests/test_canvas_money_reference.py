"""Every count and amount a canvas shows, against an independent sum of its rows (canvas_money_reference).

One rule everywhere (docs/canvas-money.md): counted as currently identified. A payment both ledgers
state counts once, each currency stands alone, and no summary or note is ever read as money.
"""
import io
import random
from decimal import Decimal

import openpyxl
import pytest

import canvas_money_reference as reference
from test_canvas_investigation import seed as insert
from test_cross_source_support import register, withdraw
from test_mirror_pending_groups import name_pairs

HEAD = "交易时间,本方账号,本方户名,本方卡号,对方账号,对方户名,借贷标志,交易金额,余额,交易币种,摘要,交易流水号"
# The reference columns by which two ledgers prove one payment; without them its two records wait for a decision.
PROOF = ",参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"
OWN = [("6222000011110001", "甲"), ("6222000022220002", "乙"), ("6222000033330003", "丙")]
OTHER = [("6228000011110001", "外一"), ("6228000022220002", "外二")]
# Notes that speak of money, units and currencies: none of them may change a figure.
NOTES = ["货款", "", "还款100万元", "冲抵USD 5000", "ATM取现", "手续费", "结息", "退款3.5万"]


def generate(seed, *, proof, size):
    """One synthetic case: transfers both ways, cash, fees, name-only parties, several currencies and cards."""
    rng = random.Random(seed)
    books = {account: [] for account, _ in OWN}
    head = HEAD + (PROOF if proof else "")

    def record(account, name, when, other, way, amount, currency, note, reference_number=""):
        serial = f"S{sum(map(len, books.values())) + 1:05}"
        # One account with two cards; a stated card leaves a pair of the reference columns to a decision.
        card = "" if proof else rng.choice([f"62170000{account[-4:]}0001", f"62170000{account[-4:]}0002"])
        line = [when, account, name, card, *other, way, amount, "", currency, note, serial]
        books[account].append(line + (["SYN-BANK", "CLR", "PAY", reference_number] if reference_number else [""] * 4 if proof else []))

    for index in range(size):
        day, clock = rng.randint(1, 28), f"{rng.randint(1, 22):02}:{rng.randint(0, 59):02}"
        when, later = (f"2026-0{1 + index % 2}-{day:02} {clock}:{second:02}" for second in (10, 10 + rng.randint(0, 9)))
        amount = rng.choice(["0.01", "0.10", "0.29", "9999999999999.99", "100.00", "100.00",
                             f"{rng.randint(1, 10 ** 7)}.{rng.randint(0, 99):02}"])
        currency, note = rng.choice(["CNY", "CNY", "CNY", "USD", "HKD"]), rng.choice(NOTES)
        own, peer = rng.sample(OWN, 2)
        outside = rng.choice(OTHER)
        kind = ("both", "both", "both", "one", "outside", "outside", "nobody", "nobody", "name", "name")[index % 10]
        way = rng.choice("借贷")
        if kind == "both":
            record(*own, when, peer, way, amount, currency, note, f"R{index:04}" if proof else "")
            record(*peer, later, own, "贷" if way == "借" else "借", amount, currency, note, f"R{index:04}" if proof else "")
        else:
            other = {"one": peer, "outside": outside, "nobody": rng.choice([("", ""), ("--", "")]), "name": ("", outside[1])}[kind]
            record(*own, when, other, way, amount, currency, note)
    return rng, [(f"{account}.csv", ("\n".join([head, *(",".join(line) for line in sorted(lines))]) + "\n").encode())
                 for account, lines in books.items() if lines]


def track(database, case_id, flow_ids):
    database.x("insert into tracked_flows(case_id,flow_id,canvas_id) select ?,unnest(?::bigint[]),0", [case_id, flow_ids])


def effective(database, case_id):
    return [row["id"] for row in database.q_raw("select id from effective_flows where case_id=? order by id", [case_id])]


def post(client, path, case_id, **body):
    response = client.post(path, json={"case_id": case_id, **body})
    assert response.status_code == 200, response.text
    return response.json()


def assert_windows(client, case_id, rows, **window):
    """The filtered drawing and the time window's own answer both show exactly the window's records."""
    undated = window.get("include_undated", True)
    want = reference.expected([row for row in rows if reference.within(
        row, window.get("start"), window.get("end"), undated, window.get("until"))])
    view, frame = (post(client, path, case_id, **window) for path in ("/api/graph/view", "/api/canvas/investigation/time"))
    for name, shown in (("view", view), ("time", frame)):
        assert reference.differences(want, reference.drawn(shown)) == [], (name, window)
        assert shown["transaction_count"] == want["total"][0], (name, window)
    stated = frame["summary"]["transactions"]
    assert (stated["cnt"], reference.money(stated["amount_totals"])) == want["total"], window
    return frame


def sheet(book, name):
    head, *lines = book[name].iter_rows(values_only=True)
    return [dict(zip(head, line)) for line in lines]


def assert_workbook(client, case_id, rows):
    """The exported workbook states the whole canvas: its totals, its rows, and each account still to be obtained."""
    want = reference.expected(rows)
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case_id}).content))
    lines = sheet(book, "资金统计")
    currencies = {"" if line["币种"] == "币种待定" else line["币种"]: line for line in lines}
    assert len(currencies) == len(lines)
    assert (sum(line["交易笔数"] for line in lines),
            {currency: reference.cents(line["交易金额"]) for currency, line in sorted(currencies.items())}) == want["total"]
    listed = reference.Sum()
    for line in sheet(book, "追踪流水"):
        listed.add({"currency": line["币种"] or "", "cents": reference.cents(line["交易金额"])})
    assert listed.value == want["total"]
    for line in sheet(book, "待调取账号"):
        if line.get("账号"):
            node = want["nodes"][line.get("实体ID") or line["账号"]]
            for way, column in (("out", "转出金额"), ("in", "转入金额")):
                assert reference.cents(line[column]) == node[way][1].get(line["币种"] or "", 0), (line, node)


def assert_reviews(client, case_id, graph, edges):
    """Opened for review, both directions of a relation state what the canvas draws on them, and their sum and difference."""
    drawn = {(edge["source"], edge["target"]): edge for edge in graph["edges"]}
    for edge in edges:
        there, back = edge, drawn.get((edge["target"], edge["source"]))
        opened = post(client, "/api/context/edge", case_id, source=edge["source"], target=edge["target"],
                      forward_ids=there["ids"], reverse_ids=back["ids"] if back else [],
                      elsewhere_ids=[key for side in (there, back) if side for key in side.get("elsewhere_ids", [])],
                      analysis_revision=graph["analysis_revision"], membership_digest=graph["membership_digest"])
        lines = opened["review"]["directional_funds"]
        want = [(side["cnt"], reference.money(side["amount_totals"])) if side else (0, {}) for side in (there, back)]
        booked = [lines["booked"][way] for way in ("forward", "reverse")]
        assert [(line["cnt"], reference.money(line["amount_totals"])) for line in booked] == want
        everyone = {currency: tuple(money.get(currency, 0) for _, money in want) for _, money in want for currency in money}
        assert {item["currency"]: (reference.cents(item["total"]), reference.cents(item["net"]), item["direction"])
                for item in lines["totals"]} == {
            currency: (one + other, abs(one - other), "forward" if one > other else "reverse" if one < other else "balanced")
            for currency, (one, other) in everyone.items()}


def assert_details(client, database, case_id, graph, rows):
    """A relation's own records add up to it, and an account's panel to what its records say."""
    want, ends = reference.expected(rows), reference.names(graph)
    for edge in graph["edges"][:6]:
        if edge.get("counted_elsewhere"):
            continue  # its panel names the relation that counts the payment
        listed = client.get("/api/flows", params={"case_id": case_id, "ids": ",".join(map(str, edge["ids"])),
                                                  "size": 500, "granularity": "events"}).json()["rows"]
        total = reference.Sum()
        for row in listed:
            if "folded" not in (row.get("mirror_role"), row.get("same_side_role")):
                total.add({"currency": row["currency"] or "", "cents": reference.cents(row["amount"])})
        assert total.value == want["edges"][ends[edge["source"]], ends[edge["target"]]]
    named = [edge for edge in graph["edges"] if isinstance(ends[edge["target"]], tuple)]
    split = [edge for edge in graph["edges"] if edge.get("counted_elsewhere")]
    assert_reviews(client, case_id, graph, [*named[:2], *split[:3], *graph["edges"][:3]])
    everything = reference.rows(database, case_id, whole_case=True)
    leaves = [account for account, end in ends.items() if isinstance(end, tuple)]
    for account in [*leaves[:2], *(account for account in ends if account not in leaves)][:5]:
        panel = client.get(f"/api/accounts/{account}/profile", params={"case_id": case_id}).json()
        own = reference.expected([row for row in everything if ends[account] in (row["payer_end"], row["payee_end"])])
        node = own["nodes"][ends[account]]
        assert reference.directions(panel) == {"in": node["in"], "out": node["out"]}, account


@pytest.mark.parametrize("seed,proof", [(1, True), (2, False), (3, True)])
def test_every_surface_of_a_mixed_canvas_equals_the_sum_of_its_rows(client, database, make_case, seed, proof):
    rng, files = generate(seed, proof=proof, size=26)
    case_id = make_case(f"SYN canvas money {seed}")
    for file in files:
        register(client, case_id, file)
    flows = effective(database, case_id)
    # An odd case tracks a part, so one side of a payment can be missing from the canvas.
    track(database, case_id, flows if seed != 3 else rng.sample(flows, len(flows) * 2 // 3))
    rows = reference.rows(database, case_id)
    graph = client.get("/api/graph", params={"case_id": case_id}).json()
    want = reference.expected(rows)
    assert reference.differences(want, reference.drawn(graph)) == []
    assert graph["transaction_count"] == want["total"][0]
    # The case exercises what it is meant to: folds or undecided pairs, several currencies, one-sided records.
    assert (want["total"][0] < len(rows)) == proof and bool(graph["mirror_pending"]) != proof
    assert len(want["total"][1]) > 1 and any(node["alone"] for node in want["nodes"].values())
    assert any(isinstance(end, tuple) for end in want["nodes"])

    assert_windows(client, case_id, rows)  # a window over everything changes nothing
    cuts = reference.moments(rows)
    start, end = sorted(rng.sample(cuts, 2))
    frame = assert_windows(client, case_id, rows, start=start, end=end)
    assert_windows(client, case_id, rows, end=rng.choice([cut for cut in cuts if len(cut) == 10]))
    if frame["timeline"]:
        until = rng.choice(frame["timeline"])["time"]
        assert_windows(client, case_id, rows, start=start, end=end, until=until, include_undated=False)

    # A relation filter or neighborhood: only its relations, and the one-sided records of its accounts.
    ends = reference.names(graph)
    kept = rng.sample(graph["edges"], len(graph["edges"]) // 2)
    accounts = sorted({edge[side] for edge in kept for side in ("source", "target")})
    scoped = post(client, "/api/graph/view", case_id, scope="visible", visible_accounts=accounts,
                  visible_edges=[{"source": edge["source"], "target": edge["target"]} for edge in kept])
    pairs, shown = {(ends[edge["source"]], ends[edge["target"]]) for edge in kept}, {ends[account] for account in accounts}
    inside = reference.expected([row for row in rows if (row["payer_end"], row["payee_end"]) in pairs
                                 or None in (row["payer_end"], row["payee_end"]) and shown & {row["payer_end"], row["payee_end"]}])
    assert reference.differences(inside, reference.drawn(scoped)) == []

    assert_workbook(client, case_id, rows)
    assert_details(client, database, case_id, graph, rows)


def ledger(name, account, lines, amount="交易金额"):
    """A two-column-party ledger; ``lines`` are (time, counterparty account, name, direction, amount, currency, note)."""
    head = f"交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,{amount},交易币种,摘要,交易流水号"
    body = [f"{when},{account},{dict(OWN)[account]},{other},{party},{way},{value},{currency},{note},{account[-4:]}-{number}"
            for number, (when, other, party, way, value, currency, note) in enumerate(lines, 1)]
    return name, ("\n".join([head, *body]) + "\n").encode()


@pytest.mark.parametrize("column,cells,total", [
    # 123456.78, one cent, and the largest whole ledger amount a table in 万元 states to the cent.
    ("交易金额(万元)", ("12.345678", "0.000001", "999999999.999999"), "10000000123456.78"),
    ("交易金额(分)", ("29", "1", "999999999999999"), "10000000000000.29"),
    ("交易金额", ("0.1", "0.2", "1234567.89"), "1234568.19"),
])
def test_a_tables_own_unit_reaches_the_canvas_to_the_cent(client, database, make_case, column, cells, total):
    case_id = make_case("SYN units")
    # The notes state other units and currencies; only the amount column's own heading counts.
    notes = ("还款100万元", "冲抵USD 5000", "收分红3分")
    register(client, case_id, ledger("units.csv", OWN[0][0], [
        (f"2026-01-0{day} 10:00:00", *OTHER[0], "借", cell, "CNY", note)
        for day, (cell, note) in enumerate(zip(cells, notes), 1)], column))
    track(database, case_id, effective(database, case_id))
    for shown in (client.get("/api/graph", params={"case_id": case_id}).json(),
                  post(client, "/api/canvas/investigation/time", case_id, start="2026-01-01 00:00:00")):
        [edge] = shown["edges"]
        assert (edge["cnt"], edge["amount_totals"], edge["total"]) == (3, [{"currency": "CNY", "amount": total}], total)


def test_a_decision_and_its_source_withdrawn_change_every_figure_at_once(client, database, make_case):
    """Both ledgers state one transfer; the other way there is another. Counted twice until judged one, then once."""
    case_id = make_case("SYN judged and withdrawn")
    (own, name), (peer, party) = OWN[:2]
    register(client, case_id, ledger("a.csv", own, [
        ("2026-01-05 10:00:00", peer, party, "借", "500.00", "CNY", "货款"),
        ("2026-01-06 10:00:00", peer, party, "贷", "70.00", "CNY", "退款"),
        ("2026-01-07 10:00:00", "", "", "借", "30.00", "CNY", "ATM取现")]))
    source = register(client, case_id, ledger("b.csv", peer, [("2026-01-05 10:00:05", own, name, "贷", "500.00", "CNY", "收款")]))
    track(database, case_id, effective(database, case_id))

    def assert_everywhere(transfer, out):
        rows = reference.rows(database, case_id)
        graph = client.get("/api/graph", params={"case_id": case_id}).json()
        window = assert_windows(client, case_id, rows, start="2026-01-05 00:00:00", end="2026-01-07")
        for shown in (graph, window):
            assert {(edge["source"], edge["target"]): (edge["cnt"], edge["total"]) for edge in shown["edges"]} == {
                (own, peer): transfer, (peer, own): (1, "70.00")}
            [node] = [node for node in shown["nodes"] if node["account"] == own]
            assert (node["out_cnt"], node["out_amt"], node["in_cnt"], node["in_amt"]) == (*out, 1, "70.00")
            assert [(line["label"], line["cnt"], line["total"]) for line in node["terminal_subtotals"]] == [("取现", 1, "30.00")]
        assert_workbook(client, case_id, rows)
        return graph

    graph = assert_everywhere((2, "1000.00"), (3, "1030.00"))
    [group] = graph["mirror_pending"]
    pair = {"kept": group["member_ids"][0], "folded": group["member_ids"][1]}
    name_pairs(client, case_id, [pair])
    assert_everywhere((1, "500.00"), (2, "530.00"))
    name_pairs(client, case_id, [pair], "separate")
    assert_everywhere((2, "1000.00"), (3, "1030.00"))
    name_pairs(client, case_id, [pair])
    assert withdraw(client, case_id, source) == 200
    assert_everywhere((1, "500.00"), (2, "530.00"))


def test_an_amount_nobody_can_read_is_unknown_wherever_it_would_be_summed(client, database, make_case):
    case_id = make_case("SYN unreadable amount")
    insert(database, case_id, [
        {"payee_account": "SYN-X", "payee_name": "X"}, {"payee_account": "SYN-X", "payee_name": "X", "amount": None},
        {"payee_account": "SYN-X", "payee_name": "X", "currency": "USD", "amount": Decimal("5.00")}])
    rows = reference.rows(database, case_id)
    assert_windows(client, case_id, rows)
    assert_workbook(client, case_id, rows)
    [edge] = client.get("/api/graph", params={"case_id": case_id}).json()["edges"]
    assert (edge["cnt"], edge["amount_totals"]) == (3, [{"currency": "CNY", "amount": None}, {"currency": "USD", "amount": "5.00"}])


def test_a_window_holds_both_of_its_bounds_and_the_whole_of_an_end_date(client, database, make_case):
    case_id = make_case("SYN window bounds")
    insert(database, case_id, [{"trade_time": when, "amount": Decimal(amount)} for when, amount in (
        ("2026-01-04 23:59:59.999999", "1.00"), ("2026-01-05 00:00:00", "2.00"), ("2026-01-05 23:59:59.999999", "4.00"),
        ("2026-01-06 00:00:00", "8.00"), (None, "16.00"))])
    rows = reference.rows(database, case_id)
    for window, total in (({"start": "2026-01-05", "end": "2026-01-05"}, "22.00"),
                          ({"start": "2026-01-05 00:00:00", "end": "2026-01-06 00:00:00"}, "30.00"),
                          ({"end": "2026-01-04", "include_undated": False}, "1.00"),
                          ({"start": "2026-01-05 00:00:00.000001", "include_undated": False}, "12.00"),
                          ({"include_undated": False}, "15.00")):
        assert assert_windows(client, case_id, rows, **window)["edges"][0]["total"] == total
    listed = client.get("/api/flows", params={"case_id": case_id, "tfrom": "2026-01-05", "tto": "2026-01-05"}).json()
    assert listed["total"] == 2


def test_a_leaf_opened_on_the_canvas_states_what_the_canvas_draws(client, database, make_case):
    """A counterparty known by name only has no account, yet its panel must not state zero payments."""
    case_id = make_case("SYN leaf panel")
    insert(database, case_id, [{"payee_account": "", "payee_name": "外一"},
                               {"payee_account": "", "payee_name": "外一", "amount": Decimal("0.20")},
                               {"payer_account": "", "payer_name": "外一", "payee_account": "SYN-A", "currency": "USD"},
                               {"payer_account": "SYN-C", "payee_account": "", "payee_name": "外一"}])
    graph = client.get("/api/graph", params={"case_id": case_id}).json()
    [leaf] = [node for node in graph["nodes"] if (node.get("name_leaf") or {}).get("own_account") == "SYN-A"]
    panel = client.get(f"/api/accounts/{leaf['account']}/profile", params={"case_id": case_id}).json()
    assert reference.directions(panel) == reference.directions(leaf) == {"in": (2, {"CNY": 30}), "out": (1, {"USD": 10})}
    assert (panel["name"], panel["display_account"], panel["account_number"]) == ("外一", "", "")
    assert [(item["acct"], item["in_cnt"], item["out_cnt"]) for item in panel["top_counterparties"]] == [("SYN-A", 2, 1)]
