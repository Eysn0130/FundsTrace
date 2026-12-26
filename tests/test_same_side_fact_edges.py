"""A payment judged one across two relations counts on one edge, and a path through it is timed on the
node it passes (recheck of 99d0198, items 7 and 8).

E is the payer's record in an evidence folder: its endpoints, short numbers, resolve to typed entities. P is the
payer's plain-table record of the same payment on the raw accounts; the user judges E≡P. Q is the
payee's plain ledger row, C a plain onward payment SYN-B-02 → SYN-C-0003. Every amount is 100.

Item 7: the record kept for E≡P follows the original rows' content (member digest, physical row),
never the import order nor the container a member came in; the fact's money sits on that record's
relation however the two-ledger rule pairs Q with it, and a verdict on a row follows the same member
bytes into another container (follow-up C). Item 8: a path SYN-A-01 → SYN-B-02 →
SYN-C-0003 passes the raw account SYN-B-02, so the hop there is timed by that account's own rows
only, never by the evidence entity's. Expected values are worked by hand from these rows.
"""
import io
import zipfile

import openpyxl
import pytest

from test_cross_source_support import register
from test_folder_evidence import accepted
from test_ledger_mirror_pairs import track_all
from test_same_side_split_edges import (
    FILES, TOTAL, _answer_rule_pair, _close_payment, _judge, _keeping, _kept, _rows, _view, _with_balance,
)

PAYER = FILES["P"][1]


def _files(q_time="10:00:00", c_time="11:00:00", receipt=None, *, scoped=True):
    """E in the folder (with the payee's evidence receipt R at ``receipt``, if given), Q at ``q_time``
    (none when None) and C at ``c_time``; _build adds P."""
    folder = FILES["E"][1].decode()
    if receipt is not None:
        folder += f"2026-01-02 {receipt},SYN-B-02,SYN-A-01,贷,100.00,SYN-R-1,SYN-XFER-01\n"
        if scoped:
            # E and R are posted by one source. P and C remain on the raw accounts.
            header, payment, credit = folder.splitlines()
            ref = ",SYN-BANK,SYN-CLEAR,SYN-PAY,SYN-ORDER-563"
            folder = (f"{header},参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号\n"
                      f"{payment}{ref}\n{credit}{ref}\n")
    files = {"E": ("ledger.csv", folder.encode()),
             "C": ("onward.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额\n"
                                  f"2026-01-02 {c_time},SYN-B-02,SYN-C-0003,借,100.00\n").encode())}
    if q_time is not None:
        # P's number at P's second would prove the transfer before the balances do (money contract v44).
        number = "SYN-RECEIPT-02" if q_time == "10:00:00" else "SYN-XFER-01"
        files["Q"] = ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额,交易流水号\n"
                                    f"2026-01-02 {q_time},SYN-B-02,SYN-A-01,贷,100.00,600.00,{number}\n").encode())
    return files


def _zipped(name, blob, stamp):
    """``blob`` as the one member ``name`` of a ZIP whose member time is ``stamp``."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(zipfile.ZipInfo(name, date_time=stamp), blob)
    return out.getvalue()


def _build(client, make_case, files, order, label, kept, carrier=None, answer=None):
    """One case importing ``files`` in ``order``; P carries the tail that keeps ``kept`` for E≡P, as a plain
    table or (``carrier``, a ZIP member time) the one member of a ZIP. The user gives ``answer`` about the
    pair the two-ledger rule folds (P with Q), if any, then judges E≡P "same"."""
    cid = make_case(f"Synthetic fact edge {label} {kept} {order} {carrier}")
    payer = _with_balance(PAYER) if "Q" in files else PAYER
    payer += _keeping(payer, kept)
    for name in order:
        if name == "E":
            accepted(client, cid, [files["E"]], scope_bank=None)
        elif name == "P":
            register(client, cid, ("payer.csv", payer) if carrier is None
                     else ("payer.zip", _zipped("payer.csv", payer, carrier)))
        else:
            register(client, cid, files[name])
    track_all(client, cid)
    if "Q" in files:
        _close_payment(client, cid)
    if answer is not None:
        _answer_rule_pair(client, cid, answer)
    _judge(client, cid)
    return cid


def _kind(account):
    return "entity" if str(account).startswith("fte_") else "raw"


def _edges(graph):
    """(source kind, target, count, total, records counted elsewhere) of each edge."""
    return sorted((_kind(edge["source"]), edge["target"] if _kind(edge["target"]) == "raw" else "entity",
                   edge["cnt"], edge["total"], edge.get("counted_elsewhere", 0)) for edge in graph["edges"])


def _window(client, cid):
    """The business view's edges over the whole canvas, as the time window reads them."""
    response = client.post("/api/graph/view", json={"case_id": cid})
    assert response.status_code == 200, response.text
    return _edges(response.json())


def _workbook(client, cid):
    """The tracked export's rows: (payer entity kind, payee entity id kind, amount)."""
    response = client.get("/api/export/tracked.xlsx", params={"case_id": cid})
    assert response.status_code == 200, response.text
    book = openpyxl.load_workbook(io.BytesIO(response.content))
    try:
        values = list(book["追踪流水"].values)
    finally:
        book.close()
    rows = [dict(zip(values[0], row)) for row in values[1:]]
    return sorted((_kind(row["付款实体ID"]), _kind(row["收款实体ID"]), row["交易金额"]) for row in rows)


def _state(client, database, cid, kept):
    """Everything item 7 compares across import orders and carriers."""
    assert _kept(client, database, cid, kept), kept
    view = _view(client, cid)
    return {"view": view, "window": _window(client, cid), "workbook": _workbook(client, cid)}


def _counted_on(kept):
    """The payment's money on the kept record's relation; the other relation counted elsewhere."""
    side = "entity" if kept == "evidence" else "raw"
    return side, "raw" if side == "entity" else "entity"


def _assert_counted(state, kept):
    side, other = _counted_on(kept)
    view = state["view"]
    assert (view["count"], view["totals"], view["same_side_dots"], view["mirror_dots"]) == (2, TOTAL(2), [], []), view
    payment = {edge[0].split("/")[1]: edge for edge in view["edges"] if "SYN-C-0003" not in edge[1]}
    assert (payment[side][2:4], payment[other][2:4]) == ((1, "100.00"), (0, "0.00")), view
    assert payment[other][5] == len(payment[other][4]) > 0, view
    # The raw relation holds P and Q, the entity one E.
    target, held = {"raw": "SYN-B-02", "entity": "entity"}, {"raw": 2, "entity": 1}
    assert state["window"] == sorted([(side, target[side], 1, "100.00", 0), (other, target[other], 0, "0.00", held[other]),
                                      ("raw", "SYN-C-0003", 1, "100.00", 0)]), state["window"]
    assert state["workbook"] == sorted([(side, side, "100.00"), ("raw", "raw", "100.00")]), state["workbook"]


@pytest.mark.parametrize("kept", ["plain", "evidence"])
@pytest.mark.parametrize("q_time", ["10:00:00", "09:59:50"])
def test_the_payment_counts_on_the_kept_records_relation_in_every_import_order(client, database, make_case, kept, q_time):
    """Q in the same second as E and P, or 10 seconds earlier: the two-ledger rule pairs Q with the payment,
    and the money stays on the kept record's relation.

    On 99d0198 the pair kept the earlier record, then the lower internal ID: E,P,Q,C counted on the
    entity edge, Q,P,E,C on the raw one; Q 10 seconds earlier took it to Q's raw edge in both orders."""
    files = _files(q_time=q_time)
    states = {}
    for order in ("EPQC", "QPEC", "PQEC"):
        cid = _build(client, make_case, files, order, q_time, kept)
        states[order] = _state(client, database, cid, kept)
        _assert_counted(states[order], kept)
    assert states["EPQC"] == states["QPEC"] == states["PQEC"]


@pytest.mark.parametrize("kept", ["plain", "evidence"])
def test_an_answer_about_the_payees_record_counts_on_the_kept_records_relation(client, database, make_case, kept):
    """The user confirms the rule's P–Q (same second) as one transfer, then judges E≡P: the answer holds
    through the payment and the money stays on the kept record's relation in every order.

    On 99d0198 the answered pair kept the earlier record, then the lower ID: Q,P,E,C counted on Q's raw edge."""
    files = _files()
    states = {}
    for order in ("EPQC", "QPEC"):
        cid = _build(client, make_case, files, order, "answered", kept, answer="same")
        states[order] = _state(client, database, cid, kept)
        _assert_counted(states[order], kept)
    assert states["EPQC"] == states["QPEC"]


def test_a_case_stored_under_the_previous_policies_is_recomputed_on_start(client, database, make_case):
    """Q,P,E,C stored by 99d0198: the same-side fold may have kept P (outer digest first) and the pair Q
    (the lower ID), so the money sat on the raw edge. The first start under these policies recomputes
    both and moves it to E's edge, with a new analysis revision; a second start changes nothing."""
    from app import analysis_snapshot, mirror_pairs, same_side_pairs
    cid = _build(client, make_case, _files(), "QPEC", "stored", "evidence")
    expected = _state(client, database, cid, "evidence")
    named = {name: int(flow) for flow, name in _rows(client, cid).items()}
    evidence, payer, payee = named["ledger.csv#2"], named["payer.csv#2"], named["payee.csv#2"]
    database.x("delete from same_side_folds where case_id=?", [cid])
    database.x("insert into same_side_folds(case_id,flow_id,kept_id) values (?,?,?),(?,?,?)",
               [cid, evidence, payer, cid, payer, payer])
    database.x("delete from mirror_pairs where case_id=?", [cid])
    database.x("insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,'120s'),(?,?,?,?,'120s')",
               [cid, payer, payee, payee, cid, payee, payee, payer])
    database.x("update same_side_state set policy='same-side-pending-v4' where case_id=?", [cid])
    database.x("update mirror_state set policy='ledger-mirror-pairs-v14' where case_id=?", [cid])
    stored = client.get("/api/graph", params={"case_id": cid}).json()
    assert [edge["cnt"] for edge in stored["edges"] if _kind(edge["source"]) == "entity"] == [0]
    before = analysis_snapshot.revision(cid)
    same_side_pairs.ensure()
    mirror_pairs.ensure()
    assert _state(client, database, cid, "evidence") == expected
    after = analysis_snapshot.revision(cid)
    assert after != before
    same_side_pairs.ensure()
    mirror_pairs.ensure()
    assert analysis_snapshot.revision(cid) == after


@pytest.mark.parametrize("kept", ["plain", "evidence"])
def test_the_kept_record_ignores_the_container_a_member_came_in(client, database, make_case, kept):
    """E and P only, P as a plain table or as the one member of a ZIP whose member time differs: the same
    record is kept and counts in each case.

    On 99d0198 the key compared the outer source digest first: the member time alone moved the money."""
    files = {"E": _files(q_time=None)["E"]}
    states = []
    for carrier in (None, (2026, 1, 28, 9, 0, 0), (2026, 1, 6, 9, 0, 0)):
        for order in ("EP", "PE"):
            cid = _build(client, make_case, files, order, "carrier", kept, carrier)
            assert _kept(client, database, cid, kept), (carrier, order)
            edges = _edges(client.get("/api/graph", params={"case_id": cid}).json())
            side, other = _counted_on(kept)
            target = {"raw": "SYN-B-02", "entity": "entity"}
            assert edges == sorted([(side, target[side], 1, "100.00", 0), (other, target[other], 0, "0.00", 1)]), (
                carrier, order, edges)
            assert _window(client, cid) == edges, (carrier, order)
            states.append((edges, _window(client, cid), _workbook(client, cid)))
    assert all(state == states[0] for state in states), states


def _case_paths(client, cid):
    response = client.post("/api/analysis/paths", json={"case_id": cid, "src": "SYN-A-01", "dst": "SYN-C-0003"})
    assert response.status_code == 200, response.text
    return response.json()["paths"]


def _strict_paths(client, cid):
    response = client.post("/api/canvas/investigation/paths", json={
        "case_id": cid, "start_account": "SYN-A-01", "end_account": "SYN-C-0003", "mode": "chronological"})
    assert response.status_code == 200, response.text
    return response.json()


def _hop(check):
    return {key: check[key] for key in ("account", "credit_time", "credit_time_source", "debit_time", "order")}


def test_the_entity_receipt_needs_more_than_its_local_serial(client, database, make_case):
    from test_same_side_split_edges import _two_state
    files = _files(q_time=None, receipt="10:00:20", scoped=False)
    cid = _build(client, make_case, files, "EPC", "local", "evidence")
    assert _two_state(client, database, cid) == {
        "count": 3, "totals": TOTAL(3), "paired": [],
        "mirror_dots": [["ledger.csv#2", "ledger.csv#3"]], "same_side_dots": []}


@pytest.mark.parametrize("kept", ["evidence", "plain"])
def test_a_path_through_the_raw_account_is_timed_by_its_own_receipt(client, database, make_case, kept):
    """Q (10:00:20) and C (11:00:00) are SYN-B-02's own rows: it received before it paid.

    On 99d0198, with E kept, the case-wide path read the entity's ledger: no time, ``unknown``; the strict
    canvas kept the path but showed no receipt time for the hop."""
    files = _files(q_time="10:00:20")
    for order in ("EPQC", "QPEC"):
        cid = _build(client, make_case, files, order, "timed", kept)
        assert _kept(client, database, cid, kept), order
        expected = {"account": "SYN-B-02", "credit_time": "2026-01-02 10:00:20", "credit_time_source": "own_ledger",
                    "debit_time": "2026-01-02 11:00:00", "order": "credit_first"}
        [path] = _case_paths(client, cid)
        assert [step["to"] for step in path["path"]] == ["SYN-B-02", "SYN-C-0003"], path
        assert (path["temporal_status"], [_hop(check) for check in path["hop_checks"]]) == ("continuous", [expected]), path
        strict = _strict_paths(client, cid)
        [path] = strict["paths"]
        assert [_hop(check) for check in path["hop_checks"]] == [expected], path


@pytest.mark.parametrize("c_time", ["11:00:00", "10:00:12"])
def test_a_receipt_on_the_entity_does_not_time_the_raw_account(client, database, make_case, c_time):
    """No row of SYN-B-02's own records the receipt; the evidence receipt R (10:00:20) is the entity's.
    The path passes the raw account, so its order is not proved either way, as on the strict canvas.

    On 99d0198 the case-wide path read R: ``continuous`` with C at 11:00:00, ``reversed`` at 10:00:12."""
    files = _files(q_time=None, c_time=c_time, receipt="10:00:20")
    for order in ("EPC", "CPE"):
        cid = _build(client, make_case, files, order, "receipt " + c_time, "evidence")
        assert _kept(client, database, cid, "evidence"), order
        [path] = _case_paths(client, cid)
        assert [step["to"] for step in path["path"]] == ["SYN-B-02", "SYN-C-0003"], path
        assert (path["temporal_status"], [(check["account"], check["order"]) for check in path["hop_checks"]]) == (
            "unknown", [("SYN-B-02", "unknown")]), path
        strict = _strict_paths(client, cid)
        assert (strict["paths"], strict["summary"]["excluded_unproved_order_step_count"],
                strict["summary"]["excluded_reversed_order_step_count"]) == ([], 1, 0), strict


@pytest.mark.parametrize("carrier", ["zip", "directory"])
def test_a_verdict_on_a_table_applies_to_the_same_bytes_in_another_container(client, database, make_case, carrier):
    """E≡P judged with P a plain table; P withdrawn and its bytes added again as the one member of a ZIP
    (or by the directory entry): the verdict still holds for that row, one payment and no dot.

    On 99d0198 a verdict matched rows by the outer source digest too: dormant, two payments and a dot."""
    from test_cross_source_support import withdraw
    cid = make_case(f"Synthetic verdict carrier {carrier}")
    accepted(client, cid, [_files(q_time=None)["E"]], scope_bank=None)
    upload = register(client, cid, ("payer.csv", PAYER))
    track_all(client, cid)
    _judge(client, cid)
    assert withdraw(client, cid, upload) == 200
    if carrier == "zip":
        register(client, cid, ("payer.zip", _zipped("payer.csv", PAYER, (2026, 1, 28, 9, 0, 0))))
    else:
        accepted(client, cid, [("payer.csv", PAYER)], scope_bank=None)
    track_all(client, cid)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (stats["funds"]["count"]["upper"], stats["amount_totals"], graph["same_side_pending"]) == (1, TOTAL(1), []), (
        stats, graph["same_side_pending"])
    named = _rows(client, cid)
    folds = database.q_raw("select flow_id,kept_id from same_side_folds where case_id=? and flow_id<>kept_id", [cid])
    assert sorted(named[str(value)] for row in folds for value in (row["flow_id"], row["kept_id"])) == [
        "ledger.csv#2", "payer.csv#2"], folds


# Review of e1ad329, follow-up C blocker: one ZIP holds byte-identical SYN-A.csv and SYN-B.csv, each with
# two rows that differ only in their ordinals 1 and 2. Before ruling D3 these were four payments of 100 in
# one group of six pairs, and a verdict had to name its rows, never their byte copies in the other member.
# Merged into ft-cx1 (ruling D3 and the Codex recheck of 99d0198, item 3): one number of the record's own
# makes each member's two rows one payment, and a member byte-identical to another member of the upload is
# that original uploaded again, replaying its physical rows. So the ZIP is one payment, no pending group:
# no verdict can be asked of the copies, and the blocker's state cannot form.
def test_byte_copies_of_one_archive_are_one_payment_and_ask_no_verdict(client, make_case):
    from test_identity_dedup_p0 import _import
    from test_same_side_pending import _listed, _state
    blob = _listed([("SYN-P1", "1"), ("SYN-P1", "2")])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("SYN-A.csv", blob)
        archive.writestr("SYN-B.csv", blob)
    cid = make_case("Synthetic byte copies")
    _import(client, cid, "both.zip", out.getvalue())
    count, total, rows, pending = _state(client, cid)
    assert (count, total, pending) == (1, "100.00", [])
    # The one flow states all four original rows (two physical rows of each member).
    assert [len(names) for names in rows] == [4]


# Review of ad0732e, M2: the e1ad329 blocker's coverage under ruling D3. One ZIP holds byte-identical
# SYN-A.csv and SYN-B.csv, each with two rows of one payment's facts numbered SYN-1-23 and SYN123 (which
# may be one number): two payments of 100 and one pending pair, the members being copies of one original.
# An answer names the rows it was given on; the copies' rows are those rows again, so a second answer on
# them is the same pair: refused, and the first stands, before and after a package round trip.
def _copies_of_two_numbers(client, make_case, label):
    from test_identity_dedup_p0 import _import
    from test_same_side_pending import _numbered, _state
    blob = _numbered(("SYN-1-23", "SYN123"))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("SYN-A.csv", blob)
        archive.writestr("SYN-B.csv", blob)
    cid = make_case(f"Synthetic byte copies of two numbers {label}")
    _import(client, cid, "both.zip", out.getvalue())
    count, total, _, pending = _state(client, cid)
    assert (count, total, [len(group) for group in pending]) == (2, "200.00", [1])
    return cid


def _answer_rows(client, cid, member, verdict):
    from test_same_side_pending import _flow_of, _group
    left, right = (_flow_of(client, cid, (f"both.zip/{member}", row)) for row in (2, 3))
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    return client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
        "group_key": _group(client, cid, left)["group_key"], "verdict": verdict,
        "analysis_revision": graph["analysis_revision"], "member_ids": [left, right]})


@pytest.mark.parametrize("first,second,code,total", [
    ("separate", "same", "same_side_conflict", "200.00"),
    ("same", "same", "same_side_pair_already_judged", "100.00"),
    ("separate", "separate", "same_side_pair_already_judged", "200.00"),
], ids=["a-apart-then-b-one", "a-one-then-b-one", "a-apart-then-b-apart"])
def test_an_answer_on_byte_copies_is_the_answer_on_their_rows(client, make_case, first, second, code, total):
    from test_mirror_pending_groups import export_import
    from test_same_side_pending import _state
    cid = _copies_of_two_numbers(client, make_case, f"{first}-{second}")
    assert _answer_rows(client, cid, "SYN-A.csv", first).status_code == 200
    refused = _answer_rows(client, cid, "SYN-B.csv", second)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, code), refused.text
    assert _state(client, cid)[1] == total
    _, restored = export_import(client, cid)
    assert _state(client, restored)[1] == total
