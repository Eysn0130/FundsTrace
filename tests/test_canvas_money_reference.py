"""Every count and amount a canvas shows, against an independent sum of its rows (canvas_money_reference).

One rule everywhere (docs/canvas-money.md): counted as currently identified. A payment both ledgers
state counts once, each currency stands alone, and no summary or note is ever read as money.
"""
import csv
import io
import json
import random
import re
import subprocess
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest

import canvas_money_reference as reference
from app import canvas_totals, counterparty, main
from test_canvas_investigation import seed as insert
from test_cross_source_support import register, withdraw
from test_graph_view_export import export_data
from test_mirror_pending_groups import name_pairs
from test_same_pair_reversal_marks import _whole_books
from test_same_side_split_edges import KEPT, _build, _judge

ROOT = Path(__file__).resolve().parents[1]
HEAD = "交易时间,本方账号,本方户名,本方卡号,对方账号,对方户名,借贷标志,交易金额,余额,交易币种,摘要,交易流水号"
# The reference columns by which two ledgers prove one payment; without them its two records wait for a decision.
PROOF = ",参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"
# Two holders whose names read like a product's terms.
OWN = [("6222000011110001", "三一"), ("6222000022220002", "天一"), ("6222000033330003", "李四")]
OTHER = [("6228000011110001", "外一"), ("6228000022220002", "外二")]
# Notes that speak of money, units and currencies: none of them may change a figure.
NOTES = ["货款", "", "还款100万元", "冲抵USD 5000", "ATM取现", "手续费", "结息", "退款3.5万"]


def generate(seed, *, proof, size):
    """One synthetic case: transfers both ways and inside one account, cash, fees, name-only parties, currencies, cards."""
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
        kind = ("both", "both", "both", "one", "outside", "inside", "nobody", "inside", "name", "name")[index % 10]
        way = rng.choice("借贷")
        if kind == "both":
            record(*own, when, peer, way, amount, currency, note, f"R{index:04}" if proof else "")
            record(*peer, later, own, "贷" if way == "借" else "借", amount, currency, note, f"R{index:04}" if proof else "")
        else:
            # A line that states no holder, or his product in his name's place, parts no payment the two ledgers prove.
            unsaid = rng.choice(["", "定期一本通"])
            other = {"one": (peer[0], rng.choice([peer[1], unsaid, f"理财产品（{peer[1]}）"])), "outside": outside, "nobody": rng.choice([("", ""), ("--", "")]), "name": ("", outside[1]),
                     "inside": (own[0], rng.choice([own[1], unsaid, "理财产品（李四）"]))}[kind]
            record(*own, when, other, way, amount, currency, note)
    return rng, [(f"{account}.csv", ("\n".join([head, *(",".join(line) for line in sorted(lines))]) + "\n").encode())
                 for account, lines in books.items() if lines]


def track(database, case_id, flow_ids, canvas_id=0):
    database.x("insert into tracked_flows(case_id,flow_id,canvas_id) select ?,unnest(?::bigint[]),?", [case_id, flow_ids, canvas_id])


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


def assert_reviews(client, case_id, graph, edges, rows, shown=None, canvas_id=0):
    """Opened for review, both directions of a relation state what is drawn on them, their sum and their difference.

    ``shown`` is the filtered drawing the relations were opened in, ``graph`` the whole canvas it was read from."""
    drawn = {(edge["source"], edge["target"]): edge for edge in (shown or graph)["edges"]}
    for edge in edges:
        there, back = edge, drawn.get((edge["target"], edge["source"]))
        opened = post(client, "/api/context/edge", case_id, canvas_id=canvas_id, source=edge["source"], target=edge["target"],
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
        # A filter inside the review counts the payments of its own records, and none that is counted elsewhere.
        chosen = [int(key) for side in (there, back) if side for key in side["ids"]][::2]
        held = reference.expected([row for row in rows if row["id"] in chosen and not any(
            row["id"] in map(int, side.get("elsewhere_ids", [])) for side in (there, back) if side)])["relations"]
        part = client.post("/api/context/summary", json={"case_id": case_id, "canvas_id": canvas_id,
                                                          "flow_ids": list(map(str, chosen))},
                           headers={"X-FundsTrace-Review": opened["review"]["token"]}).raise_for_status().json()["booked"]
        ends = reference.names(graph)
        for way, side in (("forward", (edge["source"], edge["target"])), ("reverse", (edge["target"], edge["source"]))):
            assert (part[way]["cnt"], reference.money(part[way]["amount_totals"])) == held.get(tuple(map(ends.get, side)), (0, {}))


def assert_paths(client, case_id, graph, rows, **window):
    """A step of a path states, one currency at a time, the payments with a record on its relation.

    So does a relation whose record is counted on another one: a step names what connects the two accounts and is
    never added to another step."""
    ends, sums = reference.names(graph), defaultdict(reference.Sum)
    payments = defaultdict(list)
    for row in rows:
        payments[row["fact"]].append(row)
    for fact, records in payments.items():
        shown = reference.standing(fact, records)
        for pair in {(row["payer_end"], row["payee_end"]) for row in records}:
            sums[*pair, shown["currency"]].add(shown)
    for edge in graph["edges"]:
        payer, payee = ends[edge["source"]], ends[edge["target"]]
        if isinstance(payer, tuple) or isinstance(payee, tuple):
            continue  # a party known by name only is no account to look a path up from
        found = post(client, "/api/canvas/investigation/paths", case_id, start_account=payer, end_account=payee, max_hops=1, **window)
        steps = [step for path in found["paths"] for step in path["steps"]]
        assert found["complete"] and {(step["source"], step["target"]) for step in steps} == {(payer, payee)}
        stated = {step["currency"] or "": (step["count"], reference.cents(step["amount"])) for step in steps}
        assert len(stated) == len(steps)
        assert stated == {currency: (value.count, value.money[currency]) for (*pair, currency), value in sums.items()
                          if pair == [payer, payee]}


# The canvas's own writers of the text on a relation and under an account, with the switches a new canvas has.
_LABELS = """
const fs=require('fs'),vm=require('vm'),app=fs.readFileSync('static/app.js','utf8');
require('./static/money.js');
const take=name=>app.match(new RegExp('^function '+name+'\\\\([\\\\s\\\\S]*?^}','m'))[0];
const context=vm.createContext({FundsMoney,state:{edgeLabels:new Set(['money']),showIds:false},
  fmtCount:FundsMoney.count,totalLabel:FundsMoney.totals});
vm.runInContext(['fundsCount','fmtEdgeSpan','edgeLabel','nodeLabel'].map(take).join('\\n'),context);
const graph=JSON.parse(fs.readFileSync(0,'utf8'));
console.log(JSON.stringify({edges:graph.edges.map(context.edgeLabel),nodes:graph.nodes.map(context.nodeLabel)}));
"""


def written(lines):
    """What a label says in whole cents, ``{currency: cents}``; every line of it must be an amount."""
    found = {}
    for line in lines:
        currency, _, amount = ("CNY", "", line[1:]) if line.startswith("¥") else line.rpartition(" ")
        currency = "" if currency == "未标注币种" else currency
        assert currency not in found, lines
        found[currency] = None if amount == "金额待定" else reference.cents(amount.replace(",", ""))
    return dict(sorted(found.items()))


def assert_labels(client, case_id, graph, rows):
    """What a relation and an account say in words, on the canvas and on the page it is exported to, is the reference's money."""
    want, ends = reference.expected(rows), reference.names(graph)
    shown = json.loads(subprocess.run(["node", "-e", _LABELS], input=json.dumps(graph), cwd=ROOT, capture_output=True,
                                      text=True, timeout=60, check=True).stdout)
    for edge, label in zip(graph["edges"], shown["edges"], strict=True):
        *amounts, count = label.split("\n")
        cnt, money = want["edges"][ends[edge["source"]], ends[edge["target"]]]
        if cnt == 0:
            assert (label, want["elsewhere"][ends[edge["source"]], ends[edge["target"]]] > 0) == ("已计入另一连线", True)
        else:
            assert (count, written(amounts)) == (f"{cnt:,}笔", money)
    for node, label in zip(graph["nodes"], shown["nodes"], strict=True):
        subtotals = {way: reference.Sum() for way in ("in", "out", "unknown")}
        _, *lines = re.split(r"\n(?=\S+ [0-9,]+笔·)", label)
        for line, stated in zip(lines, node.get("terminal_subtotals") or [], strict=True):
            count, amounts = re.fullmatch(r"\S+ ([0-9,]+)笔·(.*)", line, re.S).groups()
            total = subtotals[stated["direction"]]
            total.count += int(count.replace(",", ""))
            for currency, cents in written(amounts.split("\n")).items():
                before = total.money.get(currency, 0)
                total.money[currency] = None if None in (before, cents) else before + cents
        assert {way: total.value for way, total in subtotals.items() if total.count} == want["nodes"][ends[node["account"]]]["alone"]
    counts = {way + "_" + what: len(graph[what]) for way in ("total", "visible") for what in ("nodes", "edges")}
    page = client.post("/api/export/graph.html", json={
        "case_id": case_id, "canvas_id": 0, "nodes": graph["nodes"], "edges": graph["edges"],
        "view": {"scope": "all", "mode": "overview", "label_mode": "all", "statistics_policy": graph["statistics_policy"],
                 "transaction_count": graph["transaction_count"], "analysis_revision": graph["analysis_revision"], **counts}})
    assert page.status_code == 200, page.text
    data = export_data(page.text)
    assert {part: [item.get("label") for item in data[part]] for part in shown} == shown
    assert f"追踪选择 {want['total'][0]} 笔" in page.text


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
    assert_reviews(client, case_id, graph, [*named[:2], *split[:3], *graph["edges"][:3]], rows)
    everything = reference.rows(database, case_id, whole_case=True)
    leaves = [account for account, end in ends.items() if isinstance(end, tuple)]
    for account in [*leaves[:2], *(account for account in ends if account not in leaves)][:5]:
        panel = client.get(f"/api/accounts/{account}/profile", params={"case_id": case_id}).json()
        own = reference.expected([row for row in everything if ends[account] in (row["payer_end"], row["payee_end"])])
        node = own["nodes"][ends[account]]
        assert reference.directions(panel) == {"in": node["in"], "out": node["out"]}, account


def key(end):
    """An end of the reference as the product keys it."""
    return counterparty.leaf_key(*end[1:]) if isinstance(end, tuple) else end


def figures(row):
    reference._single(row["total"], row["amount_totals"])
    return row["cnt"], reference.money(row["amount_totals"])


def assert_relation_totals(case_id, rows, *, one_by_one=1, **selection):
    """The sum other places state for a relation (canvas_totals) is the one the canvas draws, all at once and one alone."""
    want = {(key(payer), key(payee)): value for (payer, payee), value in reference.expected(rows)["relations"].items()}
    stated = canvas_totals.all_relation_totals(case_id, **selection)
    assert {(row["payer"], row["payee"]): figures(row) for row in stated} == want and len(stated) == len(want), selection
    whole = {(row["payer"], row["payee"]): row for row in stated}
    for payer, payee in [pair for pair in whole if None not in pair][:one_by_one]:
        there = canvas_totals.relation_totals(case_id, payer, payee, "out", **selection)
        assert there == {name: whole[payer, payee][name] for name in there}
        assert canvas_totals.relation_totals(case_id, payee, payer, "in", **selection) == there
        back = canvas_totals.relation_totals(case_id, payer, payee, "in", **selection)
        assert figures(back) == want.get((payee, payer), (0, {}))
    return stated


def test_a_move_inside_an_account_with_no_way_stated_is_in_the_canvas_total_and_on_neither_side(client, database, make_case):
    case_id = make_case("SYN inside, no way")
    (own, name), (peer, party) = OWN[:2]
    register(client, case_id, ("two.csv", ("交易时间,付款账号,付款户名,收款账号,收款户名,交易金额,币种\n"
                                            f"2026-01-05 10:00:00,{peer},{party},{own},{name},1000.00,CNY\n"
                                            f"2026-01-06 10:00:00,{own},{name},{own},{name},300.00,CNY\n").encode()))
    track(database, case_id, effective(database, case_id))
    rows = reference.rows(database, case_id)
    want = reference.expected(rows)
    assert (want["total"], want["nodes"][own]) == ((2, {"CNY": 130000}), {
        "in": (1, {"CNY": 100000}), "out": (0, {}), "alone": {"unknown": (1, {"CNY": 30000})}})
    graph = client.get("/api/graph", params={"case_id": case_id}).json()
    assert reference.differences(want, reference.drawn(graph)) == []
    assert_windows(client, case_id, rows)
    assert_windows(client, case_id, rows, start="2026-01-06", end="2026-01-06")
    assert_labels(client, case_id, graph, rows)
    assert_workbook(client, case_id, rows)


def paid(files):
    """Each payment once, counted off the files: a clearing reference two ledgers share is one, any other line its own."""
    seen, total, ways, edges = set(), Kept(), defaultdict(Kept), defaultdict(Kept)
    for _, content in files:
        for line in csv.DictReader(io.StringIO(content.decode())):
            number = line["跨账簿事件参考号"]
            if number and number in seen:
                continue
            seen.add(number)
            own, other, out = line["本方账号"], line["对方账号"].strip("-"), line["借贷标志"] == "借"
            amount = 1, {line["交易币种"]: reference.cents(line["交易金额"])}
            total.add(amount)
            ways[own, "out" if out else "in"].add(amount)
            if other and other != own:
                ways[other, "in" if out else "out"].add(amount)
                edges[(own, other) if out else (other, own)].add(amount)
    return total.value, {key: kept.value for key, kept in ways.items()}, {key: kept.value for key, kept in edges.items()}


class Kept:
    """A count and its amounts by currency."""

    def __init__(self):
        self.count, self.amounts = 0, defaultdict(int)

    def add(self, value):
        self.count += value[0]
        for currency, amount in value[1].items():
            self.amounts[currency] += amount

    @property
    def value(self):
        return self.count, dict(self.amounts)


def stated(client, case_id):
    """What the canvas and the case state, in the shape of ``paid``: by account number, whichever node stands for it."""
    graph, stats = (client.get("/api/" + path, params={"case_id": case_id}).json() for path in ("graph", "stats"))
    assert graph["transaction_count"] == stats["flows"]
    drawn, ways, edges = reference.drawn(graph), defaultdict(Kept), defaultdict(Kept)
    number = {node["account"]: node["display_account"] or node["account"] for node in graph["nodes"] if not node.get("name_leaf")}
    for account, node in drawn["nodes"].items():
        for way in ("in", "out"):
            if account in number and node[way][0]:
                ways[number[account], way].add(node[way])
    for ends, value in drawn["edges"].items():
        if number.keys() >= set(ends):
            edges[tuple(number[end] for end in ends)].add(value)
    return ((stats["flows"], reference.money(stats["amount_totals"])),
            {key: kept.value for key, kept in ways.items()}, {key: kept.value for key, kept in edges.items()})


@pytest.mark.parametrize("seed", [4, 5])
def test_a_canvas_states_each_payment_its_files_hold_once(client, database, make_case, seed):
    """Against the files, so what the import and the folding made of them is checked too, before and after a withdrawal."""
    rng, files = generate(seed, proof=True, size=40)
    rng.shuffle(files)
    case_id = make_case(f"SYN payments {seed}")
    first, *_ = [register(client, case_id, file) for file in files]
    track(database, case_id, effective(database, case_id))
    assert stated(client, case_id) == paid(files)
    # Without one ledger, the other still states the payments they shared.
    assert withdraw(client, case_id, first) == 200
    assert stated(client, case_id) == paid(files[1:])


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
    assert any(isinstance(end, tuple) for end in want["nodes"]) and any(row["own_transfer"] for row in rows)

    assert_windows(client, case_id, rows)  # a window over everything changes nothing
    cuts = reference.moments(rows)
    start, end = sorted(rng.sample(cuts, 2))
    frame = assert_windows(client, case_id, rows, start=start, end=end)
    assert_reviews(client, case_id, graph, frame["edges"][:2], rows, frame)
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
                                 or None in (row["payer_end"], row["payee_end"])
                                 and shown & {row["payer_end"], row["payee_end"], row["inside"]}])
    assert reference.differences(inside, reference.drawn(scoped)) == []

    assert_workbook(client, case_id, rows)
    assert_details(client, database, case_id, graph, rows)
    assert_labels(client, case_id, graph, rows)
    assert_paths(client, case_id, graph, rows)

    # The same sum asked for elsewhere: the canvas, the whole case, a window, one currency, chosen records.
    assert_relation_totals(case_id, rows, one_by_one=4, canvas_id=0)
    whole = reference.rows(database, case_id, whole_case=True)
    assert_relation_totals(case_id, whole)
    assert_relation_totals(case_id, [row for row in whole if reference.within(row, start, end)], start=start, end=end)
    chosen = [row for row in whole if row["cents"] > 10 ** 6]
    assert_relation_totals(case_id, chosen, flow_ids=[row["id"] for row in chosen])
    for currency in want["total"][1]:
        assert_relation_totals(case_id, [row for row in rows if row["currency"] == currency], canvas_id=0, currency=currency)


@pytest.mark.parametrize("serial,counted,waiting", [("SYN-PA1", (5, "48.00"), 0), ("SYN-RB1", (6, "68.00"), 1)])
def test_a_payment_marked_as_a_doubtful_reversal_counts_as_its_two_books_prove(
        client, database, make_case, serial, counted, waiting):
    """A pays B 20.00 and B's book words the receipt 转账冲正, reversing nothing it holds. A number both books write
    makes it that payment, once on every surface; without one it stays booked twice and waits. 28.00 lies around it."""
    books = _whole_books([("08:00:00", "SYN-PA1", "转账", "")], [("08:00:06", serial, "转账冲正", "")])
    case_id = make_case(f"SYN doubtful {serial}")
    first, _ = [register(client, case_id, book) for book in books]
    track(database, case_id, effective(database, case_id))
    rows = reference.rows(database, case_id)
    graph = client.get("/api/graph", params={"case_id": case_id}).json()
    assert reference.differences(reference.expected(rows), reference.drawn(graph)) == []
    stats = client.get("/api/stats", params={"case_id": case_id}).json()
    assert (stats["flows"], stats["amount_totals"][0]["amount"], len(graph["mirror_pending"])) == (*counted, waiting)
    assert graph["transaction_count"] == counted[0]
    ends = reference.names(graph)
    relations = {(row["payer_end"], row["payee_end"]) for row in rows if row["cents"] == 2000}
    # Each book names the other without its bank, so the two ends are drawn apart: the money stands on one line only.
    lines = [edge for edge in graph["edges"] if (ends[edge["source"]], ends[edge["target"]]) in relations]
    assert sorted((edge["cnt"], edge["total"]) for edge in lines) == [(waiting, f"{20 * waiting}.00"), (1, "20.00")]
    frame = assert_windows(client, case_id, rows)
    assert_windows(client, case_id, rows, start="2041-03-02 07:00:00", end="2041-03-02 09:00:00")
    assert_windows(client, case_id, rows, until=frame["timeline"][-1]["time"], include_undated=False)
    assert_reviews(client, case_id, graph, lines, rows)
    assert_workbook(client, case_id, rows)
    # Without A's book the receipt still states the payment, once.
    assert withdraw(client, case_id, first) == 200
    stats = client.get("/api/stats", params={"case_id": case_id}).json()
    assert (stats["flows"], stats["amount_totals"][0]["amount"]) == (3, "34.00")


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
            # Only the summary names cash, and the payer wrote it: it groups nothing.
            assert [(line["label"], line["cnt"], line["total"]) for line in node["terminal_subtotals"]] == [("无对手方支出", 1, "30.00")]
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


@pytest.mark.parametrize("part", (600_000, 2))
def test_a_leafs_listing_holds_its_own_records_and_nobody_elses(client, database, make_case, monkeypatch, part):
    """Opened from its panel, the listing is the leaf's records: not a like-named party's, not another own account's.
    A large case is searched for them part by part."""
    monkeypatch.setattr("app.scoped_flows.LARGEST_PART", part)
    case_id = make_case("SYN leaf listing")
    ids = insert(database, case_id, [{"payee_account": "", "payee_name": "外一"},
                                     {"payer_account": "", "payer_name": " 外一", "payee_account": "SYN-A"},
                                     {"payee_account": "", "payee_name": "外一公司"},
                                     {"payee_account": "SYN-X", "payee_name": "外一"},
                                     {"payer_account": "SYN-C", "payee_account": "", "payee_name": "外一"}])
    listed = client.get("/api/flows", params={"case_id": case_id, "account": counterparty.leaf_key("SYN-A", "外一"),
                                              "account_exact": 1}).json()
    assert (sorted(row["id"] for row in listed["rows"]), listed["total"]) == (ids[:2], 2)


def test_an_unread_amount_among_the_undrawn_is_unknown_not_left_out(client, database, make_case):
    case_id = make_case("SYN undrawn unknown")
    nobody = {"payer_account": "", "payer_name": "", "payee_account": "", "payee_name": ""}
    insert(database, case_id, [{}, {**nobody, "amount": Decimal("3.00")}, {**nobody, "amount": None},
                               {**nobody, "amount": None, "currency": "USD"}, {**nobody, "amount": Decimal("7.00"), "currency": "HKD"}])
    rows = reference.rows(database, case_id)
    want = reference.expected(rows)
    assert want["undrawn"] == (4, {"CNY": None, "HKD": 700, "USD": None})
    assert reference.differences(want, reference.drawn(client.get("/api/graph", params={"case_id": case_id}).json())) == []
    assert_windows(client, case_id, rows)


def test_a_leaf_kept_without_its_relation_states_nothing(client, database, make_case):
    """A relation filter can leave a name-only counterparty standing alone: its totals are the view's, not the whole canvas's."""
    case_id = make_case("SYN lone leaf")
    insert(database, case_id, [{}, {"payee_account": "", "payee_name": "外一"}])
    leaf = counterparty.leaf_key("SYN-A", "外一")
    shown = post(client, "/api/graph/view", case_id, scope="visible", visible_accounts=["SYN-A", "SYN-B", leaf],
                 visible_edges=[{"source": "SYN-A", "target": "SYN-B"}])
    [node] = [node for node in shown["nodes"] if node["account"] == leaf]
    assert (node["name"], node["name_leaf"]) == ("外一", {"own_account": "SYN-A"})
    assert reference.directions(node) == {"in": (0, {}), "out": (0, {})}


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_a_payment_of_three_records_counts_once_in_every_part_of_it(client, database, make_case, kept):
    """An evidence record, the payer's row and the payee's row state one payment on two relations (test_same_side_split_edges).

    Whichever of them the canvas lacks or the window leaves out, the others still state it once."""
    case_id = _build(client, make_case, "EPQC", "canvas parts", kept)
    # Undecided, its records stand on two relations: neither alone holds what is to be decided, both together do.
    stated = canvas_totals.all_relation_totals(case_id)
    assert {row["undecided_groups"] for row in stated} == {0}
    payers, payees = ({row[side] for row in stated} - {None} for side in ("payer", "payee"))
    assert canvas_totals.relation_totals(case_id, payers, payees, "out")["undecided_groups"] == 1
    _judge(client, case_id)
    tracked = [row["flow_id"] for row in database.q_raw("select flow_id from tracked_flows where case_id=? and canvas_id=0", [case_id])]
    for absent in (None, *tracked):
        [canvas] = database.q_raw("insert into canvases(case_id,name,snapshot) values (?,'part','{}') returning id", [case_id])
        track(database, case_id, [flow_id for flow_id in tracked if flow_id != absent], canvas["id"])
        rows = reference.rows(database, case_id, canvas["id"])
        graph = client.get("/api/graph", params={"case_id": case_id, "canvas_id": canvas["id"]}).json()
        assert reference.differences(reference.expected(rows), reference.drawn(graph)) == [], absent
        for window in ({"end": "2026-01-02 10:00:00"}, {"start": "2026-01-02 10:00:01"}):
            frame = assert_windows(client, case_id, rows, canvas_id=canvas["id"], **window)
            assert_reviews(client, case_id, graph, frame["edges"], rows, frame, canvas["id"])
        assert_relation_totals(case_id, rows, canvas_id=canvas["id"])


def test_a_record_whose_clock_cannot_be_placed_is_counted_and_said_to_miss_the_frames(client, database, make_case):
    """Two accounts' records carry no zone. A name-only party's record states one: in the window's sum, in no frame."""
    case_id = make_case("SYN two clocks")
    insert(database, case_id, [{}, {"payee_account": "", "payee_name": "外一", "trade_time": "2026-01-01 10:00:00",
                                    "trade_time_utc": "2026-01-01 02:00:00"}])
    shown = post(client, "/api/canvas/investigation/time", case_id)
    assert (shown["summary"]["transactions"]["cnt"], shown["summary"]["other_clock_count"]) == (2, 1)
    [point] = shown["timeline"]
    frame = post(client, "/api/canvas/investigation/time", case_id, until=point["time"], include_undated=False)
    assert [(edge["target"], edge["cnt"]) for edge in frame["edges"]] == [("SYN-B", 1)]


def test_paths_read_a_date_only_end_as_the_canvas_window_does(client, database, make_case):
    case_id = make_case("SYN path window")
    insert(database, case_id, [{"trade_time": when, "amount": Decimal(amount)} for when, amount in (
        ("2026-01-05 00:00:00", "2.00"), ("2026-01-05 23:59:59.999999", "4.00"), ("2026-01-06 00:00:00", "8.00"))])
    rows, window = reference.rows(database, case_id), {"start": "2026-01-05", "end": "2026-01-05"}
    drawn = assert_windows(client, case_id, rows, **window)
    found = post(client, "/api/canvas/investigation/paths", case_id, start_account="SYN-A", end_account="SYN-B", **window)
    assert found["summary"]["amount_totals"] == drawn["summary"]["transactions"]["amount_totals"] == [{"currency": "CNY", "amount": "6.00"}]


def test_a_relations_sum_takes_several_accounts_and_the_callers_own_choice_of_records(client, database, make_case):
    case_id = make_case("SYN relation sums")
    ids = insert(database, case_id, [
        {"payee_account": "SYN-B1", "amount": Decimal("1.00")}, {"payee_account": "SYN-B2", "amount": Decimal("20000.00")},
        {"payee_account": "SYN-B2", "amount": Decimal("5.00"), "currency": "USD"},
        {"payer_account": "SYN-B1", "payee_account": "SYN-A", "amount": Decimal("300.00")},
        {"payee_account": "SYN-X", "amount": Decimal("9.00")}, {"payee_account": "SYN-B1", "amount": None, "currency": "HKD"}])
    both = ["SYN-B1", "SYN-B2"]
    paid = canvas_totals.relation_totals(case_id, "SYN-A", both, "out")
    assert paid == {"cnt": 4, "total": None, "undecided_groups": 0, "amount_totals": [
        {"currency": "CNY", "amount": "20001.00"}, {"currency": "HKD", "amount": None}, {"currency": "USD", "amount": "5.00"}]}
    # What came back is its own answer: the two directions are never added or set off.
    assert canvas_totals.relation_totals(case_id, "SYN-A", both, "in") == {
        "cnt": 1, "total": "300.00", "undecided_groups": 0, "amount_totals": [{"currency": "CNY", "amount": "300.00"}]}
    large = canvas_totals.relation_totals(case_id, "SYN-A", both, "out", flow_ids=[ids[1], ids[4]])
    assert (large["cnt"], large["total"]) == (1, "20000.00")
    nothing = {"cnt": 0, "total": "0.00", "amount_totals": [], "undecided_groups": 0}
    assert canvas_totals.relation_totals(case_id, "SYN-A", both, "out", flow_ids=[]) == nothing
    assert canvas_totals.relation_totals(case_id, "SYN-A", "SYN-B1", "out", currency="EUR") == nothing
    assert canvas_totals.all_relation_totals(case_id, flow_ids=[]) == []
    assert canvas_totals.relation_totals(make_case("SYN other case"), "SYN-A", both, "out", flow_ids=ids) == nothing
    with pytest.raises(ValueError, match="time_basis_incomparable"):
        canvas_totals.all_relation_totals(case_id, start="2026-01-01T00:00:00Z")
    with pytest.raises(ValueError, match="direction"):
        canvas_totals.relation_totals(case_id, "SYN-A", both, "both")


def test_a_relation_states_how_many_of_its_payments_wait_for_a_decision(client, database, make_case):
    """Both ledgers state one transfer without proving it: two payments until decided, and the relation says so."""
    case_id = make_case("SYN undecided relation")
    (own, name), (peer, party) = OWN[:2]
    register(client, case_id, ledger("a.csv", own, [("2026-01-05 10:00:00", peer, party, "借", "500.00", "CNY", "货款"),
                                                    ("2026-01-06 10:00:00", *OTHER[0], "借", "8.00", "CNY", "货款")]))
    register(client, case_id, ledger("b.csv", peer, [("2026-01-05 10:00:05", own, name, "贷", "500.00", "CNY", "收款")]))
    track(database, case_id, effective(database, case_id))

    def assert_states(cnt, total, groups):
        stated = canvas_totals.relation_totals(case_id, own, peer, "out")
        assert (stated["cnt"], stated["total"], stated["undecided_groups"]) == (cnt, total, groups)
        assert [(row["payee"], row["undecided_groups"]) for row in canvas_totals.all_relation_totals(case_id)] == [
            (peer, groups), (OTHER[0][0], 0)]

    assert_states(2, "1000.00", 1)
    # With one of the two records left out there is nothing on the relation to decide.
    assert canvas_totals.relation_totals(case_id, own, peer, "out", end="2026-01-05 10:00:00")["undecided_groups"] == 0
    [group] = client.get("/api/graph", params={"case_id": case_id}).json()["mirror_pending"]
    pair = {"kept": group["member_ids"][0], "folded": group["member_ids"][1]}
    name_pairs(client, case_id, [pair])
    assert_states(1, "500.00", 0)
    name_pairs(client, case_id, [pair], "separate")
    assert_states(2, "1000.00", 0)


def test_an_exported_page_writes_money_as_the_canvas_does():
    """The page's own writer (static/money.js) and the exports' two word every amount alike, an unread one included."""
    shown = [("1234567.80", "CNY"), ("-0.01", "USD"), ("0.00", ""), (None, "CNY"), (None, "HKD"), (None, "")]
    script = ("require('./static/money.js');const rows=JSON.parse(process.argv[1]);"
              "console.log(JSON.stringify(rows.map(([amount,currency])=>FundsMoney.currency(amount,currency))))")
    page = json.loads(subprocess.run(["node", "-e", script, json.dumps(shown)], cwd=ROOT,
                                     capture_output=True, text=True, timeout=60, check=True).stdout)
    assert page[3:] == ["CNY 金额待定", "HKD 金额待定", "未标注币种 金额待定"]
    assert [main._html_money(amount, currency) for amount, currency in shown] == page
    assert [main._frame_totals([SimpleNamespace(amount=amount, currency=currency)]) for amount, currency in shown] == page
