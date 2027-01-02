"""One judged same-side payment is one fact observed through several records (ruling on 4e3a1a2).

E is the payer's record in an evidence folder: its endpoints resolve to typed
entities. P is the payer's plain-table record of the same payment, on the raw
accounts; E and P are a same-side pending pair (numbers SYN-1-23 and SYN123
may be one; E writes neither the transaction number nor the balance, which would fold them
without an answer). Both numbers are short, so the folder keeps nodes of its own: a full number would be one
account in both files. Q is the payee's ledger record 20 seconds later; C is a plain
onward payment SYN-B-02 → SYN-C-0003. With only the local numbers all four
records count. Once the two ledgers close: E alone, P and Q one transfer by
the two-ledger rule, C: 300 on the canvas. After the user judges
E≡P: one payment of 100 (200 with C), met by Q through either record of the class, counted on
one edge whichever record came first, the other edge still a connection, and
the path SYN-A-01 → SYN-C-0003 still found. Expected values are worked by
hand from these rows.
"""
import pytest

from test_cross_source_support import register
from test_folder_evidence import accepted
from test_identity_dedup_p0 import _flows, _sources
from test_ledger_mirror_pairs import track_all
from test_mirror_pending_groups import export_import
from test_same_side_pending import _group

HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号,交易流水号\n"
FILES = {
    "E": ("ledger.csv", (HEAD + "2026-01-02 10:00:00,SYN-A-01,SYN-B-02,借,100.00,SYN-1-23,\n").encode()),
    "P": ("payer.csv", (HEAD + "2026-01-02 10:00:00,SYN-A-01,SYN-B-02,借,100.00,SYN123,SYN-XFER-01\n").encode()),
    "Q": ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额,交易流水号\n"
                        "2026-01-02 10:00:20,SYN-B-02,SYN-A-01,贷,100.00,600.00,SYN-XFER-01\n").encode()),
    "C": ("onward.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额\n"
                         "2026-01-02 11:00:00,SYN-B-02,SYN-C-0003,借,100.00\n").encode()),
}
# Evidence first (E has the smaller ID) and plain first (P has).
ORDERS = ["EPQC", "PEQC"]
# Blank lines change the member digest without changing its rows. These two
# forms keep P and E respectively, regardless of the order of imports.
KEPT = {"plain": b"", "evidence": b"\n\n"}
TOTAL = lambda count: [{"currency": "CNY", "amount": f"{count}00.00"}]


def short(member):
    """A member file whose two accounts are short numbers: every folder keeps nodes of its own for them."""
    name, blob = member
    return name, blob.replace(b"SYN-A-0001", b"SYN-A-01").replace(b"SYN-B-0002", b"SYN-B-02")


def _with_balance(blob):
    header, payment = blob.decode().splitlines()
    return f"{header},余额\n{payment},900.00\n".encode()


def _close_payment(client, cid):
    """Prove P–Q independently of the serial, without putting the witnesses on the canvas."""
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    assert (stats["flows"], stats["amount_totals"]) == (4, TOTAL(4))
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    named = _named(client, cid)
    assert sorted(named[str(key)] for key in group["member_ids"]) == ["payee.csv", "payer.csv"]
    register(client, cid, ("witnesses.csv", (
        "交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
        "2026-01-02 09:30:00,SYN-A-01,SYN-Z-0009,借,1.00,1000.00\n"
        "2026-01-02 10:30:00,SYN-A-01,SYN-Z-0009,借,1.00,899.00\n"
        "2026-01-02 09:30:00,SYN-B-02,SYN-Z-0009,借,1.00,500.00\n"
        "2026-01-02 10:30:00,SYN-B-02,SYN-Z-0009,借,1.00,599.00\n").encode()))
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    assert (stats["flows"], stats["amount_total"]) == (7, "304.00")


def _build(client, make_case, order, label, kept="plain"):
    cid = make_case(f"Synthetic split payment {label} {kept} {order}")
    for name in order:
        if name == "E":
            accepted(client, cid, [FILES["E"]], scope_bank=None)
        elif name == "P":
            payer = _with_balance(FILES["P"][1])
            register(client, cid, (FILES["P"][0], payer + _keeping(payer, kept)))
        else:
            register(client, cid, FILES[name])
    track_all(client, cid)
    _close_payment(client, cid)
    return cid


def _named(client, cid):
    """{flow id: its original file} (each file holds one row)."""
    name = lambda source: source["member_path"] if source["filename"].endswith(".zip") else source["filename"]
    return {str(item["id"]): "+".join(sorted(name(source) for source in _sources(client, cid, item["id"])))
            for item in _flows(client, cid)}


def _view(client, cid):
    """Money, edges, dots and paths as the user sees them, records named by original file."""
    named = _named(client, cid)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    nodes = {node["account"]: node for node in graph["nodes"]}

    def end(account):
        kind = "entity" if account.startswith("fte_") else "raw"
        return f"{nodes[account].get('display_account') or account}/{kind}"

    edges = sorted((end(edge["source"]), end(edge["target"]), edge["cnt"], edge["total"],
                    sorted(named[str(value)] for value in edge["ids"]), edge.get("counted_elsewhere", 0))
                   for edge in graph["edges"])
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    same_side = sorted(sorted(sorted(named[str(value)] for value in pair) for pair in group["open_pairs"])
                       for group in graph["same_side_pending"])
    mirror = sorted(sorted(named[str(value)] for value in group["member_ids"]) for group in graph["mirror_pending"])
    paths = client.post("/api/analysis/paths", json={"case_id": cid, "src": "SYN-A-01", "dst": "SYN-C-0003"})
    canvas = client.post("/api/canvas/investigation/paths", json={
        "case_id": cid, "start_account": "SYN-A-01", "end_account": "SYN-C-0003"})
    assert paths.status_code == 200 and canvas.status_code == 200, paths.text + canvas.text
    # Four independent 1.00 postings are in the case only. Verify both scopes.
    count = graph["transaction_count"]
    case_count, case_total = {2: (6, "204.00"), 3: (7, "304.00")}[count]
    assert (stats["funds"]["count"]["upper"], stats["amount_totals"]) == (
        case_count, [{"currency": "CNY", "amount": case_total}])
    window = client.post("/api/canvas/investigation/time", json={"case_id": cid}).raise_for_status().json()
    assert window["transaction_count"] == graph["funds"]["count"]["upper"] == count
    return {"count": count, "totals": window["summary"]["amount_totals"], "edges": edges,
            "same_side_dots": same_side, "mirror_dots": mirror,
            "paths": paths.json()["count"], "canvas_paths": len(canvas.json()["paths"])}


def _judge(client, cid, verdict="same", members=None):
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    if members is None:
        [group] = graph["same_side_pending"]
        members = group["member_ids"]
    response = client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
        "group_key": _group(client, cid, members[0])["group_key"], "verdict": verdict,
        "analysis_revision": graph["analysis_revision"], "member_ids": members})
    assert response.status_code == 200, response.text
    return members


def _answer_rule_pair(client, cid, verdict):
    """The user's answer about the pair the two-ledger rule folded (P with Q)."""
    from app import mirror_pairs
    named = {name: flow for flow, name in _named(client, cid).items()}
    [group] = mirror_pairs.rule_groups(cid, [int(named["payee.csv"])])
    assert set(group["member_ids"]) == {named["payer.csv"], named["payee.csv"]}
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": [named["payer.csv"], named["payee.csv"]], "verdict": verdict,
        "analysis_revision": revision, "scope": "pair"})
    assert response.status_code == 200, response.text


def _before(view):
    """E alone, P≡Q by the rule and C: 300, the same-side dot on E–P, the path found."""
    assert (view["count"], view["totals"]) == (3, TOTAL(3)), view
    assert (view["same_side_dots"], view["mirror_dots"]) == ([[["ledger.csv", "payer.csv"]]], []), view
    assert (view["paths"], view["canvas_paths"]) == (1, 1), view


def _judged(view, kept):
    """After E≡P: one payment of 100 on the kept record's edge, the other edge counted elsewhere, no dot,
    the path kept."""
    assert (view["count"], view["totals"]) == (2, TOTAL(2)), view
    assert (view["same_side_dots"], view["mirror_dots"]) == ([], []), view
    payment = {edge[0].split("/")[1]: edge for edge in view["edges"] if "SYN-C-0003" not in edge[1]}
    other = "raw" if kept == "evidence" else "entity"
    assert ((payment["entity" if kept == "evidence" else "raw"][2:4], payment[other][2:4])
            == ((1, "100.00"), (0, "0.00"))), view
    assert payment[other][5] == len(payment[other][4]), view
    assert (view["paths"], view["canvas_paths"]) == (1, 1), view


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_a_same_side_verdict_does_not_prove_the_opposite_local_serial(client, database, make_case, kept):
    cid = make_case("Synthetic uncorroborated two-edge payment")
    accepted(client, cid, [FILES["E"]], scope_bank=None)
    register(client, cid, (FILES["P"][0], FILES["P"][1] + _keeping(FILES["P"][1], kept)))
    for key in ("Q", "C"):
        register(client, cid, FILES[key])
    track_all(client, cid)
    assert _two_state(client, database, cid) == {
        "count": 4, "totals": TOTAL(4), "paired": [],
        "mirror_dots": [["payee.csv#2", "payer.csv#2"]], "same_side_dots": [[["ledger.csv#2", "payer.csv#2"]]]}
    _judge(client, cid)
    assert _kept(client, database, cid, kept)
    assert _two_state(client, database, cid) == {
        "count": 3, "totals": TOTAL(3), "paired": [],
        "mirror_dots": [["payee.csv#2", "payer.csv#2"]], "same_side_dots": []}


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_a_payment_on_two_edges_meets_the_payees_record_through_either_record_in_either_order(client, make_case, kept):
    """On 4e3a1a2, evidence first kept E, which shares no key with Q: 300, no pair, no dot, no path."""
    views = {}
    for order in ORDERS:
        cid = _build(client, make_case, order, "rule", kept)
        _before(_view(client, cid))
        _judge(client, cid)
        views[order] = _view(client, cid)
        _judged(views[order], kept)
    # The same edge carries the money and the label in every import order.
    assert views["EPQC"]["edges"] == views["PEQC"]["edges"]


@pytest.mark.parametrize("kept", sorted(KEPT))
@pytest.mark.parametrize("verdict,count,paths", [("same", 2, 1), ("separate", 3, 2)])
def test_the_users_answer_about_the_payees_record_holds_whichever_record_is_kept(client, make_case, verdict, count, paths,
                                                                                  kept):
    """The user answers P–Q before judging E≡P: the answer is about the payment, so it holds through E.

    "separate": the payment and Q are two transfers, each a path to SYN-C (one relation on the canvas)."""
    views = {}
    for order in ORDERS:
        cid = _build(client, make_case, order, verdict, kept)
        _answer_rule_pair(client, cid, verdict)
        _judge(client, cid)
        views[order] = _view(client, cid)
        assert (views[order]["count"], views[order]["totals"]) == (count, TOTAL(count)), (order, views[order])
        assert (views[order]["same_side_dots"], views[order]["mirror_dots"]) == ([], []), (order, views[order])
        assert (views[order]["paths"], views[order]["canvas_paths"]) == (paths, 1), (order, views[order])
    assert views["EPQC"]["edges"] == views["PEQC"]["edges"]


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_withdrawing_the_same_side_answer_and_a_package_round_trip_keep_each_state(client, make_case, kept):
    """Withdrawal of E≡P restores the state before it; a package of either state reads alike."""
    for order in ORDERS:
        cid = _build(client, make_case, order, "withdraw", kept)
        before = _view(client, cid)
        _before(before)
        members = _judge(client, cid)
        judged = _view(client, cid)
        _judged(judged, kept)
        _, restored = export_import(client, cid)
        assert _view(client, restored) == judged, order
        _judge(client, cid, "open", members)
        assert _view(client, cid) == before, order
        _, restored = export_import(client, cid)
        assert _view(client, restored) == before, order


# Ruling on 479c9dd, Q2: the payment may meet the payee's ledger on both of its
# relations. R2 is the payee's record in the same evidence member as E (one
# source: the same typed entities, so R2 meets E); Q1 is the payee's plain
# ledger row (it meets P). The pairing must be the unique optimum by the rule's
# ranking (most pairs, shared numbers, least squared seconds, uncrossed) or be
# left for the user; never the first relation in some fixed order.
LEDGER = "交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"


def _two_payees(r2, q1):
    """The folder holding E and R2, and the payee's plain row Q1; each payee record as (time, number)."""
    folder = ("ledger.csv", (LEDGER + "2026-01-02 10:00:00,SYN-A-01,SYN-B-02,借,100.00,SYN-1-23\n"
                             f"2026-01-02 {r2[0]},SYN-B-02,SYN-A-01,贷,100.00,{r2[1]}\n").encode())
    return {"F": folder, "Q": ("payee.csv", (LEDGER + f"2026-01-02 {q1[0]},SYN-B-02,SYN-A-01,贷,100.00,{q1[1]}\n").encode()),
            "P": ("payer.csv", (LEDGER + "2026-01-02 10:00:00,SYN-A-01,SYN-B-02,借,100.00,SYN123\n").encode())}


TWO_ORDERS = ["FPQ", "QPF"]


def _every_flow(client, cid):
    """Every record of the case, page by page (a listing page holds at most 200)."""
    items, page = [], 1
    while True:
        response = client.get(f"/api/v1/cases/{cid}/flows",
                              params={"page": page, "page_size": 200, "granularity": "observations"})
        assert response.status_code == 200, response.text
        found = response.json()["items"]
        items += found
        if len(found) < 200:
            return items
        page += 1


def _build_two(client, make_case, files, order, kept, tail=None):
    cid = make_case(f"Synthetic two payees {order} {kept}")
    tail = KEPT[kept] if tail is None else tail
    for name in order:
        if name == "F":
            accepted(client, cid, [files["F"]], scope_bank=None)
        else:
            register(client, cid, (files[name][0], files[name][1] + (tail if name == "P" else b"")))
    ids = sorted({int(item["id"]) for item in _every_flow(client, cid)})
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return cid


def _rows(client, cid):
    """{flow id: "file#row"}; the folder's two rows share one file."""
    def name(source):
        base = source["member_path"] if source["filename"].endswith(".zip") else source["filename"]
        return f"{base}#{source['member_row']}"
    return {str(item["id"]): "+".join(sorted(name(source) for source in _sources(client, cid, item["id"])))
            for item in {str(item["id"]): item for item in _every_flow(client, cid)}.values()}


PAYER = {"ledger.csv#2", "payer.csv#2"}


def _paying(name):
    """Whether a record is the payer's: the payer's ledger, or an even row of the evidence member
    (each payment's payer record precedes its payee record there)."""
    return name.startswith("payer.csv") or name.startswith("ledger.csv#") and int(name.split("#")[1]) % 2 == 0


def _two_state(client, database, cid):
    """Money, the payee records paired with the payer's payment, the open same-pair and same-side groups."""
    named = _rows(client, cid)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    paired = sorted(named[str(row["peer_id"] if _paying(named[str(row["kept_id"])]) else row["kept_id"])]
                    for row in database.q_raw("select kept_id,peer_id from mirror_pairs where case_id=? and flow_id=kept_id",
                                              [cid]))
    return {"count": stats["funds"]["count"]["upper"], "totals": stats["amount_totals"], "paired": paired,
            "mirror_dots": sorted(sorted(named[str(value)] for value in group["member_ids"]) for group in graph["mirror_pending"]),
            "same_side_dots": sorted(sorted(sorted(named[str(value)] for value in pair) for pair in group["open_pairs"])
                                     for group in graph["same_side_pending"])}


def _pending_pair(client, cid, names):
    """Answer "same" for the open same-pair group holding these two records."""
    named = {name: flow for flow, name in _rows(client, cid).items()}
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [group] = [group for group in graph["mirror_pending"] if set(map(str, group["member_ids"])) == {named[name] for name in names}]
    response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": [named[name] for name in names], "verdict": "same",
        "analysis_revision": graph["analysis_revision"], "scope": "pair"})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_a_payment_meeting_payee_records_on_two_relations_waits_with_both(client, database, make_case, kept):
    """R2 10 seconds after the payment, Q1 40: one payment (its two records judged one) against two payee
    records across its relations. The payment counts once, the payee records twice: unequal counts fold
    nothing (P0-M, v19), so both pairs wait, 300. Through v18 the least squared seconds paired it with R2
    (Q1 alone, 200); on 479c9dd the raw relation came first in a fixed order and took Q1."""
    files = _two_payees(("10:00:10", "SYN-Q-2"), ("10:00:40", "SYN-Q-1"))
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, files, order, kept)
        _judge(client, cid)
        assert _two_state(client, database, cid) == {
            "count": 3, "totals": TOTAL(3), "paired": [],
            "mirror_dots": [["ledger.csv#2", "ledger.csv#3"], ["payee.csv#2", "payer.csv#2"]], "same_side_dots": []}, (order, kept)


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_a_payment_meeting_payee_records_on_two_relations_alike_is_left_for_the_user(client, database, make_case, kept):
    """R2 and Q1 both 20 seconds after it, numbers unlike: no unique optimum, so no fold; both pairs pending, 300."""
    files = _two_payees(("10:00:20", "SYN-Q-2"), ("10:00:20", "SYN-Q-1"))
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, files, order, kept)
        _judge(client, cid)
        assert _two_state(client, database, cid) == {
            "count": 3, "totals": TOTAL(3), "paired": [],
            "mirror_dots": [["ledger.csv#2", "ledger.csv#3"], ["payee.csv#2", "payer.csv#2"]], "same_side_dots": []}, (order, kept)


@pytest.mark.parametrize("kept", sorted(KEPT))
@pytest.mark.parametrize("answer,payee", [(("ledger.csv#2", "ledger.csv#3"), "ledger.csv#3"),
                                          (("payer.csv#2", "payee.csv#2"), "payee.csv#2")])
def test_the_users_answer_on_one_pending_pair_decides_which_payee_record_it_is(client, database, make_case, kept, answer, payee):
    """In the tie the user answers one specific pair "same": that pair holds, the other payee record stands alone, 200."""
    files = _two_payees(("10:00:20", "SYN-Q-2"), ("10:00:20", "SYN-Q-1"))
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, files, order, kept)
        _judge(client, cid)
        _pending_pair(client, cid, answer)
        assert _two_state(client, database, cid) == {
            "count": 2, "totals": TOTAL(2), "paired": [payee], "mirror_dots": [], "same_side_dots": []}, (order, kept)


def _payee_pair_files():
    """R2 and Q1 may be one receipt (SYN-9-87 and SYN987): the payee's own same-side pair."""
    return _two_payees(("10:00:20", "SYN-9-87"), ("10:00:20", "SYN987"))


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_the_payees_two_records_judged_one_as_well_end_at_one_payment_paired(client, database, make_case, kept):
    """E≡P, then R2≡Q1. Through v19 one transfer of 100, paired. From v20 both payments are judged one
    across two relations (joint payments), and no rule folds a window holding one: two records, 200, each
    relation's window waits for the user."""
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, _payee_pair_files(), order, kept)
        _judge_rows(client, cid, PAYER)
        assert _two_state(client, database, cid)["count"] == 3, (order, kept)
        _judge_rows(client, cid, {"ledger.csv#3", "payee.csv#2"})
        state = _two_state(client, database, cid)
        assert (state["count"], state["totals"], state["paired"], state["same_side_dots"]) == (2, TOTAL(2), [], []), state
        assert state["mirror_dots"] == [["ledger.csv#2", "ledger.csv#3"], ["payee.csv#2", "payer.csv#2"]], state


def _judge_rows(client, cid, names):
    """Judge "same" the open same-side group of exactly these records."""
    named = {name: flow for flow, name in _rows(client, cid).items()}
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [group] = [group for group in graph["same_side_pending"]
               if set(map(str, group["member_ids"])) == {named[name] for name in names}]
    _judge(client, cid, members=group["member_ids"])


def _review_mirror(client, cid, flow):
    """The 同笔 groups the trace review lists for this record."""
    response = client.get(f"/api/context/{flow}", params={"case_id": cid, "review": True})
    assert response.status_code == 200, response.text
    return response.json()["mirror_groups"]


def test_an_answer_the_payment_cannot_hold_with_another_is_marked_dormant_until_the_payees_pair_is_judged(
        client, database, make_case):
    """Ruling on 479c9dd, Q4, reached through the API.

    The user identifies P–Q1 and E–R2 in their two pending groups ("same"), then judges E≡P. Q1 and R2 are
    an open same-side pair (they may be one receipt), so B2 lets it through; until they are judged
    one, the payment can be the same transfer as one of them only: the later answer (E–R2) holds and
    the earlier one says it does not apply now. Judging Q1≡R2 makes both answers say the same."""
    from app import mirror_pairs
    cid = _build_two(client, make_case, _payee_pair_files(), "FPQ", "plain")
    named = {name: flow for flow, name in _rows(client, cid).items()}
    for payer, payee in (("payer.csv#2", "payee.csv#2"), ("ledger.csv#2", "ledger.csv#3")):
        [group] = mirror_pairs.groups_for_rows(cid, [int(named[payee])])
        assert set(group["member_ids"]) == {named[payer], named[payee]}
        revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
        response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": [named[payer], named[payee]], "verdict": "same",
            "analysis_revision": revision, "scope": "pair"})
        assert response.status_code == 200, response.text
    _judge_rows(client, cid, PAYER)
    assert _two_state(client, database, cid)["count"] == 2
    earlier = [group for group in _review_mirror(client, cid, named["payee.csv#2"]) if group["facts"].get("decided")]
    assert [group["facts"].get("dormant") for group in earlier] == [mirror_pairs.SAME_SIDE_DORMANT]
    later = [group for group in _review_mirror(client, cid, named["ledger.csv#3"]) if group["facts"].get("decided")]
    assert all(not group["facts"].get("dormant") for group in later)
    _judge_rows(client, cid, {"ledger.csv#3", "payee.csv#2"})
    assert _two_state(client, database, cid)["count"] == 1
    for flow in (named["payee.csv#2"], named["ledger.csv#3"]):
        assert all(not group["facts"].get("dormant") for group in _review_mirror(client, cid, flow))


# Review of 4ef2fc7: the relations a payment spans were settled whole, over all
# dates, against GROUP_LIMIT; past it nothing folded in either relation, so one
# verdict unfolded every recurring transfer. Only the payment's own component
# (its 120-second window, or its day for date-only records) is settled jointly;
# every other component settles per relation exactly as before.
#
# Day d (every 25th day): E_d the payer's evidence record and R_d the payee's,
# in one evidence member (shared typed endpoints); R_d is booked 12 days later,
# more than 10 days from any E (the same-pair window, F35), so E_d and R_d
# neither fold nor wait. P_d and Q_d are the plain ledgers' rows, 20 seconds
# apart: the rule folds them. Each day: E_d, R_d and P_d≡Q_d, three payments.
# Numbers: E_d SYNP{d}, P_d SYN-P-{d} (may be one: a same-side pair), Q_d SYN-Q-{d},
# R_d SYN-R-{d}. E_d writes no transaction number, or it and P_d would be one without an answer.
def _recurring(days, tie=None):
    """The evidence member, the payer's and the payee's plain ledgers for ``days`` days; on day ``tie`` R
    is booked 20 seconds after E, as Q is, instead of 12 days later."""
    import datetime
    base = datetime.date(2026, 1, 1)
    head = LEDGER.rstrip() + ",交易流水号\n"
    evidence, payer, payee = [head], [head], [head]
    for day in range(days):
        date = base + datetime.timedelta(days=25 * day)
        later = (date, "10:00:20") if day == tie else (date + datetime.timedelta(days=12), "11:00:00")
        receipt_serial = f"SYN-XFER-{day:03d}" if day == tie else f"SYN-OTHER-{day:03d}"
        evidence.append(f"{date} 10:00:00,SYN-A-01,SYN-B-02,借,100.00,SYNP{day:03d},\n")
        evidence.append(f"{later[0]} {later[1]},SYN-B-02,SYN-A-01,贷,100.00,SYN-R-{day:03d},{receipt_serial}\n")
        payer.append(f"{date} 10:00:00,SYN-A-01,SYN-B-02,借,100.00,SYN-P-{day:03d},SYN-XFER-{day:03d}\n")
        payee.append(f"{date} 10:00:20,SYN-B-02,SYN-A-01,贷,100.00,SYN-Q-{day:03d},SYN-XFER-{day:03d}\n")
    return {"F": ("ledger.csv", "".join(evidence).encode()), "P": ("payer.csv", "".join(payer).encode()),
            "Q": ("payee.csv", "".join(payee).encode())}


def _clearing_orders(files, *, tie=None):
    """Independent clearing orders for the P–Q series and the extra E–R receipt.

    In a declared table account identities are source-local. P names its
    bank and account; Q's counterparty column can name an account or card,
    resolved here by P's explicit account. The folder does not name A's
    bank: its relation stays distinct. No economic event is confirmed.
    """
    result = {}
    for key, (name, blob) in files.items():
        header, *rows = blob.decode().splitlines()
        if key == "Q":
            header = header.replace("对方账号", "交易对手账卡号")
        lines = [header + ",本方开户银行,对手开户银行,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"]
        for index, row in enumerate(rows):
            if key == "F":
                banks = "SYN-BANK-B," if index % 2 else ",SYN-BANK-B"
                # Both statements quote the same order for the disputed
                # receipt. Different orders would already distinguish E and P.
                order = f"SYN-PAYMENT-{1000 + index // 2}" if index // 2 == tie else ""
            else:
                banks = "SYN-BANK-A,SYN-BANK-B" if key == "P" else "SYN-BANK-B,SYN-BANK-A"
                order = f"SYN-PAYMENT-{1000 + index}"
            reference = f"SYN-ISSUER,SYN-CLEAR,SYN-PAY,{order}" if order else ",,,"
            lines.append(f"{row},{banks},{reference}")
        result[key] = name, ("\n".join(lines) + "\n").encode()
    return result


def _keeping(blob, kept):
    """Trailing blank lines for the payer's plain file whose digest sorts first ("plain": its record is
    kept) or last ("evidence"): the record kept follows the original rows' member digests, not the import
    order nor the container. Two leading hex digits keep it clear of the evidence member's digest.
    ``_kept`` checks the outcome, so a digest that does not sort as meant fails loudly."""
    import hashlib
    for count in range(4096):
        tail = b"\n" * (count % 64) + b"\r\n" * (count // 64)
        digest = hashlib.sha256(blob + tail).hexdigest()
        if digest < "01" if kept == "plain" else digest > "ff":
            return tail
    raise AssertionError("no tail found")


def _kept(client, database, cid, kept):
    """Whether the record kept for the judged payment is the one meant."""
    [row] = database.q_raw("select distinct kept_id from same_side_folds where case_id=?", [cid])
    return _rows(client, cid)[str(row["kept_id"])].startswith("payer.csv" if kept == "plain" else "ledger.csv")


def _judge_day(client, cid, day):
    """Judge one day's payer pair (E_day ≡ P_day) "same"."""
    named = {name: flow for flow, name in _rows(client, cid).items()}
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    evidence = named[f"ledger.csv#{2 + 2 * day}"]
    [group] = [group for group in graph["same_side_pending"] if evidence in map(str, group["member_ids"])]
    [pair] = [pair for pair in group["open_pairs"] if evidence in map(str, pair)]
    _judge(client, cid, members=[str(value) for value in pair])


def _recurring_state(client, database, cid):
    state = _two_state(client, database, cid)
    return {**state, "same_side_dots": len(state["same_side_dots"])}


@pytest.mark.parametrize("kept", sorted(KEPT))
# 20 days (80 records over two relations) already exceeds the 64-record
# component limit; a longer run adds time, not coverage.
@pytest.mark.parametrize("days", [20])
def test_one_verdict_among_recurring_transfers_changes_only_its_own_day(client, database, make_case, days, kept):
    """On 4ef2fc7, 20 days: 60 → 79 (the rule's 20 folds gone, two groups pending); v19 60 → 59. From v20
    day 7's payment, judged one across two relations, leaves only day 7's window waiting: 60 → 60, the
    other 19 days stay folded."""
    files = _clearing_orders(_recurring(days))
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, files, order, kept, _keeping(files["P"][1], kept))
        before = _recurring_state(client, database, cid)
        assert before == {"count": 3 * days, "totals": TOTAL(3 * days),
                          "paired": sorted(f"payee.csv#{2 + day}" for day in range(days)), "mirror_dots": [],
                          "same_side_dots": days}, (order, kept)
        _judge_day(client, cid, 7)
        assert _kept(client, database, cid, kept), (order, kept)
        after = _recurring_state(client, database, cid)
        assert (after["count"], after["totals"], after["same_side_dots"]) == (3 * days, TOTAL(3 * days), days - 1), (order, kept)
        assert after["paired"] == [name for name in before["paired"] if name != "payee.csv#9"], (order, kept)
        assert len(after["mirror_dots"]) >= 1 and all("payee.csv#9" in dot or "ledger.csv#16" in dot or "ledger.csv#17" in dot
                                                       or "payer.csv#9" in dot for dot in after["mirror_dots"]), (order, kept)


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_a_tie_in_the_payments_own_window_among_recurring_transfers_still_waits(client, database, make_case, kept):
    """Day 7's R is booked 20 seconds after E, as Q is: the rule folds E≡R and P≡Q (59 in all). After
    E≡P the payment could be either receipt: that day's two pairs wait (60), every other day stays folded."""
    files = _clearing_orders(_recurring(20, tie=7), tie=7)
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, files, order, kept, _keeping(files["P"][1], kept))
        before = _recurring_state(client, database, cid)
        assert (before["count"], before["mirror_dots"]) == (59, []), (order, kept)
        _judge_day(client, cid, 7)
        assert _kept(client, database, cid, kept), (order, kept)
        after = _recurring_state(client, database, cid)
        assert after == {"count": 60, "totals": TOTAL(60), "same_side_dots": 19,
                         "paired": sorted(f"payee.csv#{2 + day}" for day in range(20) if day != 7),
                         "mirror_dots": [["ledger.csv#16", "ledger.csv#17"], ["payee.csv#9", "payer.csv#9"]]}, (order, kept)


def _crowded(count):
    """``count`` payments at one second, their receipts 20 seconds later, each ledger's balances chaining
    (so the posting order is known): one plain 120-second component of 2 × count records. E is the
    payer's evidence record of the first payment, R the payee's evidence record of it, booked 13 days later
    (beyond the 10-day same-pair window, F35)."""
    head = LEDGER.replace("\n", ",余额,交易流水号\n")
    payer, payee = [head], [head]
    for index in range(count):
        payer.append(f"2026-01-02 10:00:00,SYN-A-01,SYN-B-02,借,100.00,SYN-P-{index:03d},{9000 - 100 * index}.00,SYN-XFER-{index:03d}\n")
        payee.append(f"2026-01-02 10:00:20,SYN-B-02,SYN-A-01,贷,100.00,SYN-Q-{index:03d},{1000 + 100 * index}.00,SYN-XFER-{index:03d}\n")
    # E states neither the transaction number nor the balance P_0 states: two, asked (decision table row 10).
    evidence = (head + "2026-01-02 10:00:00,SYN-A-01,SYN-B-02,借,100.00,SYNP000,,\n"
                "2026-01-15 11:00:00,SYN-B-02,SYN-A-01,贷,100.00,SYN-R-000,500.00,SYN-OTHER-000\n")
    return {"F": ("ledger.csv", evidence.encode()), "P": ("payer.csv", "".join(payer).encode()),
            "Q": ("payee.csv", "".join(payee).encode())}


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_an_oversized_component_in_the_payments_own_window_settles_as_an_ordinary_one(client, database, make_case, kept):
    """40 payments and 40 receipts at one second (80 records): the rule folds them by their shared
    clearing orders. Through v19, after E≡P_0 the component held the payment instead of P_0 and folded the same 40
    pairs (42 → 41). From v20 the payment judged one across two relations leaves its whole window waiting
    (no rule folds a joint payment): 42 → 81, as on 4ef2fc7; a cost to measure, the user answers it."""
    files = _clearing_orders(_crowded(40))
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, files, order, kept, _keeping(files["P"][1], kept))
        before = _recurring_state(client, database, cid)
        assert (before["count"], len(before["paired"]), before["mirror_dots"]) == (42, 40, []), (order, kept)
        _judge_day(client, cid, 0)
        assert _kept(client, database, cid, kept), (order, kept)
        after = _recurring_state(client, database, cid)
        assert (after["count"], after["paired"]) == (81, []) and after["mirror_dots"], (order, kept)


@pytest.mark.parametrize("series", ["recurring", "tie", "crowded"])
def test_local_numbers_alone_do_not_pair_recurring_or_simultaneous_postings(client, database, make_case, series):
    files = _crowded(40) if series == "crowded" else _recurring(20, tie=7 if series == "tie" else None)
    cid = _build_two(client, make_case, files, "FPQ", "plain")
    def check(expected):
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (expected, TOTAL(expected))
        assert not database.q_raw("select * from mirror_pairs where case_id=?", [cid])

    count = 82 if series == "crowded" else 80
    check(count)
    graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
    assert len(graph["mirror_pending"]) == {"recurring": 20, "tie": 21, "crowded": 1}[series]
    _judge_day(client, cid, 0 if series == "crowded" else 7)
    check(count - 1)
