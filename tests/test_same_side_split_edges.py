"""One judged same-side payment is one fact observed through several records (ruling on 4e3a1a2).

E is the payer's record in an evidence folder: its endpoints resolve to typed
entities. P is the payer's plain-table record of the same payment, on the raw
accounts; E and P are a same-side pending pair (numbers SYN-1-23 and SYN123
may be one). Q is the payee's ledger record 20 seconds later; C is a plain
onward payment SYN-B-0002 → SYN-C-0003. Before any verdict: E alone, P and Q
one transfer by the two-ledger rule, C: 300 in all. After the user judges
E≡P: one payment of 100 (200 with C), met by Q through either record of the class, counted on
one edge whichever record came first, the other edge still a connection, and
the path SYN-A-0001 → SYN-C-0003 still found. Expected values are worked by
hand from these rows.
"""
import pytest

from test_cross_source_support import register
from test_folder_evidence import accepted
from test_identity_dedup_p0 import _flows, _sources
from test_ledger_mirror_pairs import track_all
from test_mirror_pending_groups import export_import
from test_same_side_pending import _group

HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
FILES = {
    "E": ("ledger.csv", (HEAD + "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN-1-23\n").encode()),
    "P": ("payer.csv", (HEAD + "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN123\n").encode()),
    "Q": ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
                        "2026-01-02 10:00:20,SYN-B-0002,SYN-A-0001,贷,100.00,600.00\n").encode()),
    "C": ("onward.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额\n"
                         "2026-01-02 11:00:00,SYN-B-0002,SYN-C-0003,借,100.00\n").encode()),
}
# Evidence first (E has the smaller ID) and plain first (P has).
ORDERS = ["EPQC", "PEQC"]
# The record kept for E≡P follows the original rows (source digest first), not
# the import order. These bytes of P keep P; with a blank CRLF line appended,
# E is kept, so both records carry the payment in one case each.
KEPT = {"plain": b"", "evidence": b"\r\n"}
TOTAL = lambda count: [{"currency": "CNY", "amount": f"{count}00.00"}]


def _build(client, make_case, order, label, kept="plain"):
    cid = make_case(f"Synthetic split payment {label} {kept} {order}")
    for name in order:
        if name == "E":
            accepted(client, cid, [FILES["E"]], scope_bank=None)
        elif name == "P":
            register(client, cid, (FILES["P"][0], FILES["P"][1] + KEPT[kept]))
        else:
            register(client, cid, FILES[name])
    track_all(client, cid)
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
    paths = client.post("/api/analysis/paths", json={"case_id": cid, "src": "SYN-A-0001", "dst": "SYN-C-0003"})
    canvas = client.post("/api/canvas/investigation/paths", json={
        "case_id": cid, "start_account": "SYN-A-0001", "end_account": "SYN-C-0003"})
    assert paths.status_code == 200 and canvas.status_code == 200, paths.text + canvas.text
    return {"count": stats["funds"]["count"]["upper"], "totals": stats["amount_totals"], "edges": edges,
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
    folder = ("ledger.csv", (LEDGER + "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN-1-23\n"
                             f"2026-01-02 {r2[0]},SYN-B-0002,SYN-A-0001,贷,100.00,{r2[1]}\n").encode())
    return {"F": folder, "Q": ("payee.csv", (LEDGER + f"2026-01-02 {q1[0]},SYN-B-0002,SYN-A-0001,贷,100.00,{q1[1]}\n").encode()),
            "P": ("payer.csv", (LEDGER + "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN123\n").encode())}


TWO_ORDERS = ["FPQ", "QPF"]


def _build_two(client, make_case, files, order, kept):
    cid = make_case(f"Synthetic two payees {order} {kept}")
    for name in order:
        if name == "F":
            accepted(client, cid, [files["F"]], scope_bank=None)
        else:
            register(client, cid, (files[name][0], files[name][1] + (KEPT[kept] if name == "P" else b"")))
    track_all(client, cid)
    return cid


def _rows(client, cid):
    """{flow id: "file#row"}; the folder's two rows share one file."""
    def name(source):
        base = source["member_path"] if source["filename"].endswith(".zip") else source["filename"]
        return f"{base}#{source['member_row']}"
    return {str(item["id"]): "+".join(sorted(name(source) for source in _sources(client, cid, item["id"])))
            for item in _flows(client, cid)}


PAYER = {"ledger.csv#2", "payer.csv#2"}


def _two_state(client, database, cid):
    """Money, the payee records paired with the payer's payment, the open same-pair and same-side groups."""
    named = _rows(client, cid)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    paired = sorted(named[str(row["peer_id"] if named[str(row["kept_id"])] in PAYER else row["kept_id"])]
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
def test_a_payment_meeting_payee_records_on_two_relations_pairs_the_one_the_ranking_prefers(client, database, make_case, kept):
    """R2 10 seconds after the payment, Q1 40: the least squared seconds pair it with R2 (Q1 alone), 200.

    On 479c9dd the raw relation came first in a fixed order and took Q1."""
    files = _two_payees(("10:00:10", "SYN-Q-2"), ("10:00:40", "SYN-Q-1"))
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, files, order, kept)
        _judge(client, cid)
        assert _two_state(client, database, cid) == {
            "count": 2, "totals": TOTAL(2), "paired": ["ledger.csv#3"], "mirror_dots": [], "same_side_dots": []}, (order, kept)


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
    """E≡P, then R2≡Q1: one transfer of 100, paired, nothing open."""
    for order in TWO_ORDERS:
        cid = _build_two(client, make_case, _payee_pair_files(), order, kept)
        _judge_rows(client, cid, PAYER)
        assert _two_state(client, database, cid)["count"] == 3, (order, kept)
        _judge_rows(client, cid, {"ledger.csv#3", "payee.csv#2"})
        state = _two_state(client, database, cid)
        assert (state["count"], state["totals"], state["mirror_dots"], state["same_side_dots"]) == (1, TOTAL(1), [], []), state
        assert len(state["paired"]) == 1 and state["paired"][0] in {"ledger.csv#3", "payee.csv#2"}, state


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

    The rule pairs P–Q1 and E–R2; the user confirms both ("same"), then judges E≡P. Q1 and R2 are
    an open same-side pair (they may be one receipt), so B2 lets it through; until they are judged
    one, the payment can be the same transfer as one of them only: the later answer (E–R2) holds and
    the earlier one says it does not apply now. Judging Q1≡R2 makes both answers say the same."""
    from app import mirror_pairs
    cid = _build_two(client, make_case, _payee_pair_files(), "FPQ", "plain")
    named = {name: flow for flow, name in _rows(client, cid).items()}
    for payer, payee in (("payer.csv#2", "payee.csv#2"), ("ledger.csv#2", "ledger.csv#3")):
        [group] = mirror_pairs.rule_groups(cid, [int(named[payee])])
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
