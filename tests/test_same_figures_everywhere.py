"""One small case, and the same figures in every place that shows them, after everything a user does to it.

Each step states by hand how many payments are confirmed and how many are pending, and their amounts. The stored rows, the
case page and the case list, the accounts, the transaction list, the full analysis with its report, the canvas, a traced
canvas and the workbook must each say exactly that. A new page that shows totals belongs in ``everywhere``. All values are synthetic.

Not compared here: the counterparties of an account page, the figures of the playback, the report of one file, the totals written beside
a path, and payments folded within one side (``test_same_side_pending``, ``table_workspace_harness.mjs``).
"""
import io
import re
import time
from decimal import Decimal

import openpyxl

from app import account_identity
from app.services import case_database
from test_cross_source_support import withdraw
from test_mirror_pending_groups import decide
from test_ordinary_role_headers import cold_reopen

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种,交易流水号,摘要"
A, B, C, D, E = ("6222000000000018", "合成甲"), ("6222000000000026", "合成乙"), ("6222000000000034", "合成丙"), ("6222000000000042", "合成丁"), ("6222000000000059", "合成戊")


def book(own, *rows, head=HEAD):
    return "\n".join((head, *(f"2026-03-{day:02d} 10:00:00,{','.join(own)},{','.join(other)},{way},{amount},{balance},CNY,SYN{own[0][-2:]}{day:02d},转账{more}"
                              for day, other, way, amount, balance, *rest in rows for more in ["".join("," + cell for cell in rest)]), "")).encode()


# A pays B 300 on the 5th, and B's book shows 300 from A on the 10th: one payment or two is asked. The way of the 50 is open.
FIRST = book(A, (1, C, "进", "100.00", "1100.00"), (2, C, "", "50.00", ""), (5, B, "出", "300.00", "800.00"), (20, C, "出", "20.00", "780.00"))
SECOND = book(B, (10, A, "进", "300.00", "900.00"), (11, D, "出", "70.00", "830.00"))
THIRD = book(E, (15, D, "出", "10.00", "490.00", "12.00"), (16, D, "出", "5.00", "485.00", "6.00"), head=HEAD.replace("交易金额", "数值一") + ",数值二")

# The payments each step must leave, written by hand: who paid whom how much, and whether that payment is pending.
ORDINARY = [(C, A, "100.00", False), (A, C, "20.00", False), (B, D, "70.00", False), (A, B, "300.00", False)]
OUTSIDE = [(E, D, "10.00", False), (E, D, "5.00", False)]
ASKED = [(A, B, "300.00", True)]  # B's print of the 300, until the two books are said to hold one payment.
ANSWERED = [(A, C, "50.00", False)]
CHANGED = [(E, D, "12.00", False), (E, D, "6.00", False)]


def figure(payments):
    """((confirmed payments, amount), (pending payments, amount))"""
    return tuple((len(chosen), sum(map(Decimal, chosen), Decimal(0)))
                 for chosen in ([amount for _, _, amount, pending in payments if pending is state] for state in (False, True)))


def whole(figures):
    """A place that shows the total alone: (payments, amount)."""
    return tuple(map(sum, zip(*figures)))


def shown(certainty):
    """What a page reads from ``certainty``, which every page with totals gets."""
    assert certainty["state"] == "settled"
    return tuple((certainty[side]["cnt"], sum((Decimal(entry["amount"]) for entry in certainty[side]["amount_totals"]), Decimal(0)))
                 for side in ("confirmed", "open"))


def total(totals):
    return sum((Decimal(entry["amount"]) for entry in totals), Decimal(0))


def load(client, case, name, blob, **mapping):
    url = f"/api/v1/cases/{case}/imports"
    view = client.post(url + "/preview", files={"file": (name, blob)}).raise_for_status().json()
    job = f"{url}/{view['import_id']}"
    if mapping:
        view = client.post(job + "/preview", json={"mode": view["mode"], "mapping": {**view["mapping"], **mapping}}).raise_for_status().json()
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    client.post(job + "/commit", json=body).raise_for_status()
    return finished(client, job)


def finished(client, job):
    end = time.monotonic() + 180
    while (state := client.get(job).raise_for_status().json())["stage"] not in ("done", "error"):
        assert time.monotonic() < end
        time.sleep(0.05)
    assert state["stage"] == "done", state
    return state["result"]


def everywhere(client, database, case, payments, *, drawn=False):
    """Every difference between what a place shows and ``payments``: {} is right.

    ``drawn``: the step brought no new row, so the canvas must show it as it stands. Else its payments are put on it again."""
    def read(path, **query):
        return client.get(path, params={"case_id": case, **query}).raise_for_status().json()

    def post(path, **body):
        return client.post(path, json={"case_id": case, **body}).raise_for_status()

    expected, found, v1 = {}, {}, f"/api/v1/cases/{case}"

    def compare(place, shows, right):
        found[place], expected[place] = shows, right

    # A page says 尚未确认 until the books are compared, and reads again. So does this test.
    end = time.monotonic() + 60
    while read(v1 + "/stats")["certainty"]["state"] != "settled":
        assert time.monotonic() < end
        time.sleep(0.05)
    right = figure(payments)
    stored = database.q_raw("select id,amount from effective_flows where case_id=? order by id", [case])
    page = read(v1 + "/stats")
    compare("case page", (page["flows"], total(page["amount_totals"]), shown(page["certainty"])), (*whole(right), right))
    [listed] = [item for item in read("/api/v1/cases", with_counts=True)["items"] if item["id"] == str(case)]
    compare("case list", (listed["flow_count"], shown(listed["certainty"])), (whole(right)[0], right))

    rows = read(v1 + "/flows", page_size=100)
    compare("transaction list", (rows["cnt"], total(rows["amount_totals"]), shown(rows["certainty"])), (*whole(right), right))
    # A print folded into another stays stored and listed, and no total counts it.
    folded = {int(row["id"]) for row in rows["items"] if row["mirror_role"] == "folded"}
    compare("listed rows", sorted(int(row["id"]) for row in rows["items"]), [row["id"] for row in stored])
    compare("stored rows", (len(stored) - len(folded), sum(row["amount"] for row in stored if row["id"] not in folded)), whole(right))
    compare("transaction rows", sorted((row["payer_account"], row["payee_account"], row["amount"]) for row in rows["items"] if row["mirror_role"] != "folded"),
            sorted((payer[0], payee[0], amount) for payer, payee, amount, _ in payments))

    # Each account on its page, in the register and on the canvas.
    numbers = [row["id"] for row in stored]
    if not drawn:
        client.request("DELETE", "/api/graph", params={"case_id": case, "canvas_id": 0}).raise_for_status()
        post("/api/track", canvas_id=0, flow_ids=numbers)
    graph = read("/api/graph", canvas_id=0)
    nodes = {node["account"]: node for node in graph["nodes"]}
    register = {row["account"]: row for row in read("/api/account-registry", with_activity=True, page_size=100)["items"] if row["cnt"]}
    parties = {party[0] for payment in payments for party in payment[:2]}
    compare("accounts", (sorted(register), sorted(nodes)), (sorted(parties), sorted(parties)))
    for account in parties & set(register) & set(nodes):
        ways = {"in": figure([payment for payment in payments if payment[1][0] == account]),
                "out": figure([payment for payment in payments if payment[0][0] == account])}
        every = figure([payment for payment in payments if account in (payment[0][0], payment[1][0])])
        for place, row in (("register", register[account]), ("account page", read(f"/api/accounts/{account}/profile"))):
            compare(f"{place} {account}", (row["cnt"], shown(row["certainty"])), (whole(every)[0], every))
            for way, figures in ways.items():
                compare(f"{place} {account} {way}", (row[way + "_cnt"], total(row[way + "_totals"]), shown(row[way + "_certainty"])), (*whole(figures), figures))
        compare(f"canvas account {account}", [(nodes[account][way + "_cnt"], total(nodes[account][way + "_totals"])) for way in ways], [*map(whole, ways.values())])
        for way, figures in ways.items():
            # The drawing names the parts of an account only where a question is open.
            split = nodes[account].get(way + "_certainty")
            compare(f"canvas account {account} {way} parts", shown(split) if split else (whole(figures), (0, Decimal(0))), figures)

    pairs = {(payer[0], payee[0]): whole(figure([other for other in payments if other[:2] == (payer, payee)])) for payer, payee, *_ in payments}
    compare("canvas lines", {(edge["source"], edge["target"]): (edge["cnt"], total(edge["amount_totals"])) for edge in graph["edges"]}, pairs)
    compare("canvas question", bool(graph["mirror_pending"]), right[1][0] > 0)

    # Tracing from A to D: every payment of A to B and of B to D takes part, each once, in the analysis and on the canvas.
    for place, path, ends in (("traced paths", "/api/analysis/paths", ("src", "dst")), ("canvas paths", "/api/canvas/investigation/paths", ("start_account", "end_account"))):
        legs = {}
        for start, end in ((A, B), (B, D)):
            answer = post(path, **dict(zip(ends, (start[0], end[0]))), max_hops=1).json()["paths"]
            if place == "traced paths":
                steps = {str(step["id"]): Decimal(step["amount"]) for item in answer for step in item["path"]}
                leg = (len(steps), sum(steps.values()))
            else:
                leg = (sum(step["count"] for item in answer for step in item["steps"]), sum(Decimal(step["amount"]) for item in answer for step in item["steps"]))
            if answer:
                legs[start[0], end[0]] = leg
        compare(place, legs, {pair: shows for pair, shows in pairs.items() if pair in ((A[0], B[0]), (B[0], D[0]))})

    snapshot = post("/api/analysis/run", params={}).json()["source_snapshot"]
    compare("full analysis", (snapshot["flows"], total(snapshot["amount_totals"]), shown(snapshot["certainty"])), (*whole(right), right))
    report = post("/api/analysis/report", params={}).text
    # Without an open question the report states one figure, the confirmed one.
    words = re.search(("已确认 " if right[1][0] else "") + r"(\d+) 笔\s*CNY ([\d.,]+)(?:\s*另待认定 (\d+) 笔\s*CNY ([\d.,]+))?", report).groups()
    compare("report", tuple((int(count or 0), Decimal((amount or "0").replace(",", ""))) for count, amount in (words[:2], words[2:])), right)

    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case, "canvas_id": 0}).raise_for_status().content), read_only=True)
    sheets = {name: [dict(zip(head, row)) for row in rest] for name in book.sheetnames for head, *rest in [list(book[name].iter_rows(values_only=True))]}
    [sums] = sheets["资金统计"]
    compare("workbook sums", tuple((int(sums[side + "笔数"]), Decimal(sums[side + "金额"])) for side in ("已确认", "待认定", "交易")), (*right, whole(right)))
    compare("workbook rows", (len(sheets["追踪流水"]), sum(Decimal(row["交易金额"]) for row in sheets["追踪流水"])), whole(right))
    for row in sheets["待调取账号"]:
        mine = [payment for payment in payments if row["账号"] in (payment[0][0], payment[1][0])]
        (_, confirmed), waiting = figure(mine)
        compare(f"workbook account {row['账号']}", (Decimal(row["交易总额"]), Decimal(row["已确认总额"]), (int(row["待认定转出笔数"]) + int(row["待认定转入笔数"]),
                 Decimal(row["待认定转出金额"]) + Decimal(row["待认定转入金额"]))), (whole(figure(mine))[1], confirmed, waiting))
    return {place: {"shows": found[place], "right": expected[place]} for place in expected if found[place] != expected[place]}


def silent(client, case):
    """The places that give figures without a word while the books are still to be compared. {} is right.

    Two prints of one payment may both be in them then. The assistant gives none at all then, and says why."""
    def read(path, **query):
        return client.get(path, params={"case_id": case, **query}).raise_for_status().json()

    def post(path, **body):
        return client.post(path, json={"case_id": case, **body}).raise_for_status().json()

    v1 = f"/api/v1/cases/{case}"
    register = read("/api/account-registry", with_activity=True, page_size=100)["items"]
    states = {
        "case page": read(v1 + "/stats")["certainty"],
        "case list": next(item for item in read("/api/v1/cases", with_counts=True)["items"] if item["id"] == str(case))["certainty"],
        "transaction list": read(v1 + "/flows")["certainty"],
        "account page": read(f"/api/accounts/{A[0]}/profile")["certainty"],
        "full analysis": client.post("/api/analysis/run", json={"case_id": case, "params": {}}).raise_for_status().json()["source_snapshot"]["certainty"],
        **{f"register {row['account']}": row["certainty"] for row in register if row["cnt"]}}
    told = {place: certainty["state"] == "pending" and not certainty["confirmed"] and not certainty["open"] for place, certainty in states.items()}
    told["canvas"] = read("/api/graph", canvas_id=0)["ledgers_unread"] == "pending"
    told["report"] = "笔数和金额尚未确认" in client.post("/api/analysis/report", json={"case_id": case, "params": {}}).raise_for_status().text
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case, "canvas_id": 0}).raise_for_status().content), read_only=True)
    for sheet, column in (("资金统计", "已确认金额"), ("待调取账号", "已确认总额")):
        head, *rows = book[sheet].iter_rows(values_only=True)
        told["workbook " + sheet] = bool(rows) and {dict(zip(head, row))[column] for row in rows} == {"比对未完成"}
    told["traced paths"] = "笔数和金额尚未确认" in post("/api/analysis/paths", src=A[0], dst=B[0], max_hops=1).get("notice", "")
    told["canvas paths"] = "笔数和金额尚未确认" in post("/api/canvas/investigation/paths", start_account=A[0], end_account=B[0], max_hops=1).get("trace_status", "")
    playback = post("/api/canvas/investigation/playback", canvas_id=0)
    last = playback["timeline"][-1]["time"]
    told["playback"] = playback["ledgers_unread"] == "pending"
    told["playback frame"] = post("/api/canvas/investigation/frame", canvas_id=0, until=last)["ledgers_unread"] == "pending"
    told["playback frame of a part"] = post("/api/canvas/investigation/frame", canvas_id=0, until=last, scope="visible", visible_accounts=[A[0], B[0]],
                                            visible_edges=[{"source": A[0], "target": B[0]}])["ledgers_unread"] == "pending"
    try:
        case_database.release(case)
        told["assistant"] = not case_database.snapshot(case)
    except case_database.SnapshotError as refused:
        told["assistant"] = "后台正在核对流水" in str(refused)
    return {place for place, said in told.items() if not said}


def test_every_place_shows_the_same_figures_after_every_step(client, database, make_case, monkeypatch):
    case = int(make_case("SYN figures"))
    wrong = {}

    def check(step, payments, **given):
        if differences := everywhere(client, database, case, payments, **given):
            wrong[step] = differences

    def group():
        return client.get("/api/graph", params={"case_id": case, "canvas_id": 0}).json()["mirror_pending"]

    def direction(value):
        [row] = client.get(f"/api/v1/cases/{case}/row-directions").raise_for_status().json()["items"]
        source = row["source_id"]
        started = client.post(f"/api/v1/cases/{case}/imports/{source}/row-directions", json={"rows": [
            {"member_path": row["member_path"], "source_row": row["source_row"], "direction": value}]}).raise_for_status().json()
        finished(client, f"/api/v1/cases/{case}/imports/{started['import_id']}")

    load(client, case, "a.csv", FIRST)
    second, third = load(client, case, "b.csv", SECOND), load(client, case, "c.csv", THIRD, amount="数值一")
    check("import", ORDINARY + OUTSIDE + ASKED)
    with monkeypatch.context() as patch:
        patch.setattr(account_identity, "unread", lambda case_id: "pending")
        assert not silent(client, case)

    [asked] = group()
    decide(client, case, asked, "same").raise_for_status()
    check("said to be one payment", ORDINARY + OUTSIDE, drawn=True)
    decide(client, case, asked, "open").raise_for_status()
    check("that answer taken back", ORDINARY + OUTSIDE + ASKED, drawn=True)

    direction("out")
    check("direction said", ORDINARY + OUTSIDE + ASKED + ANSWERED)

    assert withdraw(client, case, third) == 200
    load(client, case, "c.csv", THIRD, amount="数值二")
    check("another amount column", ORDINARY + CHANGED + ASKED + ANSWERED)

    assert withdraw(client, case, second) == 200
    alone = [payment for payment in ORDINARY if payment[0] != B]
    check("B's book withdrawn", alone + CHANGED + ANSWERED)
    load(client, case, "b.csv", SECOND)
    check("B's book added again", ORDINARY + CHANGED + ASKED + ANSWERED)

    [asked] = group()
    decide(client, case, asked, "same").raise_for_status()
    cold_reopen(database)
    check("said to be one payment, restarted", ORDINARY + CHANGED + ANSWERED, drawn=True)
    package = client.get(f"/api/cases/{case}/export").raise_for_status().content
    case = client.post("/api/cases/import", files={"file": ("SYN.fundcase", package)}).raise_for_status().json()["case_id"]
    check("restored from its package", ORDINARY + CHANGED + ANSWERED, drawn=True)
    assert not wrong, "\n".join(f"{step} | {place} | {both}" for step, places in wrong.items() for place, both in places.items())
