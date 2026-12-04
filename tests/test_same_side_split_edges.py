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
