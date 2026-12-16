"""Conditional graph reads keep the legacy projection authoritative."""
from copy import deepcopy
import json

import pytest

from app import analysis_snapshot, graph_transfer, funds_projection as funds
from test_funds_projection import flow

HEADER = "X-FundsTrace-Graph"


def _canonical(graph):
    clean = deepcopy(graph)
    clean["nodes"].sort(key=lambda n: n["account"])
    clean["edges"].sort(key=lambda e: (e["source"], e["target"]))
    clean["tracked_ids"].sort()
    return clean


def _expand(current, prior):
    frame = current["_frame"]
    assert frame["base"] == prior["_frame"]["id"]
    for key in ("nodes", "edges"):
        current[key] = [prior[key][row] if type(row) is int else row for row in current[key]]
    return current


def test_graph_references_use_only_matching_version_and_scope(client, database, make_case, monkeypatch):
    monkeypatch.setattr(graph_transfer, "_MIN_NODES", 1)
    cid, other = make_case("Synthetic delta"), make_case("Other graph")
    for i in (1, 2, 3, 4):
        flow(database, cid, i, amount="9999999999999999.99" if i == 1 else "0.02",
             payer="000-A" if i <= 2 else "000-C", payee="000-B" if i <= 2 else "000-D")
    flow(database, other, 5, payer="000-A", payee="000-B")
    for c, ids in ((cid, [1, 3]), (other, [5])):
        assert client.post("/api/track", json={"case_id": c, "flow_ids": ids}).status_code == 200

    def load(case=cid, prior=None):
        headers = {HEADER:"rows-v1" + (":" + prior["_frame"]["id"] if prior else "")}
        response = client.get("/api/graph", params={"case_id":case}, headers=headers)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        return response.json()

    first = load()
    assert first["_frame"]["base"] is None
    second = load(prior=first)
    assert all(type(r) is int for r in second["nodes"] + second["edges"])
    assert load(other, first)["_frame"]["base"] is None
    assert graph_transfer.encode(first, cid, 2, first["_frame"]["id"])["_frame"]["base"] is None
    assert client.get("/api/graph?case_id=-1", headers={HEADER:"rows-v1:" + first["_frame"]["id"]}).status_code == 404
    assert client.post("/api/track", json={"case_id":cid, "flow_ids":[2]}).status_code == 200
    delta = load(prior=first)
    assert sum(type(r) is int for r in delta["edges"]) == 1
    expanded = _expand(delta, first)
    full = client.get("/api/graph", params={"case_id":cid}).json()
    assert "_frame" not in full
    assert _canonical({k:v for k,v in expanded.items() if k!="_frame"}) == _canonical(full)
    updated = next(e for e in full["edges"] if e["source"] == "000-A")
    assert updated["total"] == "10000000000000000.01" and updated["ids"] == [1,2]
    assert client.put("/api/track/state",json={"case_id":cid,"expected_ids":[1,3],"desired_ids":[]}).status_code == 409
    assert client.put("/api/track/state",json={"case_id":cid,"expected_ids":[1,2,3],"desired_ids":[3]}).status_code == 200
    removed = _expand(load(prior=expanded), expanded)
    assert len(removed["edges"]) == 1 and removed["edges"][0]["ids"] == [3]
    with database.transaction():
        analysis_snapshot.invalidate(cid)
    assert load(prior=removed)["_frame"]["base"] is None
    missing = {"_frame":{"id":"0"*32}}
    assert load(prior=missing)["_frame"]["base"] is None


def test_frame_eviction_and_changes_to_non_amount_fields(monkeypatch):
    monkeypatch.setattr(graph_transfer, "_frames", graph_transfer.OrderedDict())
    monkeypatch.setattr(graph_transfer, "_MIN_NODES", 1)
    monkeypatch.setattr(graph_transfer, "_MAX_ROWS", 4)
    graph = {"nodes":[{"account":"A","id_no":None}],"edges":[{"ids":[1],"summaries":["first"]}],
             "analysis_revision":"v1","resolution_revision":None}
    first = graph_transfer.encode(graph,1,0,None)
    graph["edges"][0]["summaries"]=["second"]
    graph["nodes"][0]["id_no"]="000123"
    update = graph_transfer.encode(graph,1,0,first["_frame"]["id"])
    assert update["edges"] == graph["edges"] and update["nodes"] == graph["nodes"]
    graph_transfer.encode(graph,1,0,None)
    assert graph_transfer.encode(graph,1,0,first["_frame"]["id"])["_frame"]["base"] is None
    assert len(graph_transfer._frames)==2
    graph["resolution_revision"]="changed"
    assert graph_transfer.encode(graph,1,0,update["_frame"]["id"])["_frame"]["base"] is None


@pytest.mark.parametrize("code", ["CNY","",None,"unregistered"])
def test_fused_projection_matches_both_independent_rollups(database,make_case,code):
    cid=make_case("Synthetic ledger comparison")
    flow(database,cid,1,"9999999999999999.99","CNY")
    flow(database,cid,2,"0.02","CNY")
    flow(database,cid,3,"0.05",code)
    flow(database,cid,4,None,"USD",payer="SYN-C")
    for where in (""," and 1=0"):
        sql="select * from flows where case_id=?"+where
        a,b=funds.graph_summaries(sql,[cid])
        assert a==funds.account_summaries(sql,[cid])
        assert b==funds.account_summaries(sql,[cid],selected=True)


def test_large_membership_still_rejects_foreign_rows_atomically(client,database,make_case):
    cid=make_case("Synthetic large membership")
    foreign=make_case("Other synthetic membership")
    database.x("""insert into flows(id,case_id,payer_account,payee_account,amount,currency)
                 select i,?, '000A','000B',0.01,'CNY' from range(1,514) t(i)""",[cid])
    flow(database,foreign,514)
    ids=list(range(1,514))
    def put(before,after):
        return client.put("/api/track/state",json={"case_id":cid,"expected_ids":before,"desired_ids":after})
    assert put([],ids+[514]).status_code==404
    assert put([],ids).json()["tracked_ids"]==ids
    assert put([],[]).status_code==409
    assert put(ids,ids+[514]).status_code==404
    assert put(ids,[]).json()["tracked_ids"]==[]

def test_local_graph_projection_matches_authoritative_read_on_every_edit(client, database, make_case, monkeypatch):
    from test_funds_projection import event
    monkeypatch.setattr(graph_transfer, "_MIN_NODES", 1)
    monkeypatch.setattr(graph_transfer, "_frames", graph_transfer.OrderedDict())
    case = make_case("Incremental synthetic graph")
    for i in range(1, 19):
        flow(database, case, i, "9999999999999999.99" if i == 1 else "0.05",
             payer="000-A" if i <= 4 else f"X{i}", payee=f"Y{i}")
    flow(database, case, 19, "0.02", payer="000-A", payee="Y1")
    flow(database, case, 20, "0.03", "EUR", payer="Y1", payee="000-A")
    flow(database, case, 21, "0.43", "USD", payer="000-A", payee="Y1")
    flow(database, case, 22, None, "", payer="NEW", payee="Y1")
    for i in (23, 24):
        flow(database, case, i)
    event(database, case, "confirmed-observations", [23, 24])
    flow(database, case, 25, payer="000-A", payee="")
    reached = []
    original = funds.graph_summaries

    def inspect(*args, **kw):
        reached.append(kw.get("accounts"))
        return original(*args, **kw)

    monkeypatch.setattr(funds, "graph_summaries", inspect)
    before, base = [], None
    initial = list(range(1, 19))
    for extra, partial in [([], False), ([], True), ([19], False), ([19,20,21], True), ([19,21,22], True),
                           ([], True), ([19,20,21], True), ([23,24], False), ([23], False), ([25], False)]:
        if extra == [19]:
            database.x("insert into main_accounts(case_id,account,name,source) values (?, 'X14','M','manual')",
                       [case])
        desired = initial + extra
        assert client.put("/api/track/state", json={"case_id":case, "expected_ids":before,
                                                    "desired_ids":desired}).status_code == 200
        before = desired
        response = client.get("/api/graph", params={"case_id":case}, headers={
            HEADER: "rows-v1" + (":" + base["_frame"]["id"] if base else "")})
        assert response.status_code == 200
        assert (reached[-1] is not None) == partial, extra
        if partial:
            assert len(reached[-1]) <= 3
        base = _expand(response.json(), base) if base else response.json()
        full = client.get("/api/graph", params={"case_id": case}).json()
        assert reached[-1] is None
        assert _canonical({k:v for k,v in base.items() if k != "_frame"}) == _canonical(full)


def test_packed_frame_keeps_offsets_after_disjoint_removals_and_reordering(monkeypatch):
    monkeypatch.setattr(graph_transfer, "_frames", graph_transfer.OrderedDict())
    monkeypatch.setattr(graph_transfer, "_MIN_NODES", 1)
    accounts = ["000", "B=>C", "B", "C", "D", "E", "Z"]
    pairs = [("000", "B=>C"), ("B", "C"), ("D", "B"), ("E", "C"), ("Z", "000")]
    graph = {"analysis_revision": "one", "resolution_revision": None,
             "nodes": [{"account": key, "id_no": None} for key in accounts],
             "edges": [{"source": a, "target": b, "total": "10000000000000000.01", "ids": [i]}
                       for i, (a,b) in enumerate(pairs)]}
    first = graph_transfer.encode(graph, 7, 0, None)
    token = first["_frame"]["id"]
    old = graph_transfer._frames[token]
    assert len(old.nodes) + len(old.edges) == 64 * old.size == 64 * 12
    original = old.nodes, old.edges
    delta = graph_transfer.Changes(old, [], {"000", "B", "D", "Z", "new"},
                                   {pairs[0], pairs[2], pairs[-1], ("new", "C")})
    changed = {**graph, "nodes": [graph["nodes"][0], {"account": "new", "id_no": "0001"},
                                   {"account": "B", "id_no": "0002"}],
               "edges": [{**graph["edges"][0], "total": "10000000000000000.02"},
                         {"source":"new","target":"C","total":None,"ids":[8]}]}
    diff = graph_transfer.encode(changed, 7, 0, token, delta=delta)
    assert diff["nodes"][:4] == [1, 3, 5, 0]
    assert diff["edges"][:2] == [1, 3]
    assert diff["edges"][2:] == changed["edges"]
    assert original == (old.nodes, old.edges)
    second = _expand(diff, first)
    next_graph = {**graph, "nodes": second["nodes"][::-1], "edges": second["edges"][::-1]}
    again = graph_transfer.encode(next_graph, 7, 0, second["_frame"]["id"])
    assert again["nodes"] == list(range(5,-1,-1))
    assert again["edges"] == [3,2,1,0]
    duplicated = {**graph, "nodes": graph["nodes"]*2}
    assert graph_transfer.encode(duplicated, 7, 0, token) is duplicated


@pytest.mark.parametrize("max_rows", [4, 750_000])
def test_complete_graph_stream_keeps_every_field_and_negotiates_deltas(
        client, database, make_case, monkeypatch, max_rows):
    monkeypatch.setattr(graph_transfer, "_MIN_NODES", 1)
    monkeypatch.setattr(graph_transfer, "_BATCH_SIZE", 2)
    monkeypatch.setattr(graph_transfer, "_MAX_ROWS", max_rows)
    monkeypatch.setattr(graph_transfer, "_frames", graph_transfer.OrderedDict())
    cid = make_case("Synthetic transport")
    for i in range(1, 13):
        flow(database, cid, i, None if i == 4 else "9999999999999999.99",
             ["CNY", "EUR", None][i % 3], payer=f"000{i}中🌊", payee=f"00B{i}")
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": list(range(1, 13))}).is_success
    path = f"/api/graph?case_id={cid}"
    headers = {"Accept": graph_transfer.STREAM_TYPE}
    full = client.get(path, headers=headers).json()
    assert "_frame" not in full and len(full["edges"]) == 12
    headers[HEADER] = "rows-v1"
    response = client.get(path, headers=headers)
    assert response.headers["content-type"] == graph_transfer.STREAM_TYPE
    assert response.headers["cache-control"] == "no-store"
    assert "Accept" in response.headers["vary"] and HEADER in response.headers["vary"]
    first, *parts, last = map(json.loads, response.iter_lines())
    assert first[:3] == ["graph-v1", len(full["nodes"]), len(full["edges"])]
    assert last == ["complete"]
    combined = dict(first[3], nodes=[], edges=[])
    for kind, offset, rows in parts:
        assert kind == ("nodes" if len(combined["nodes"]) < len(full["nodes"]) else "edges")
        assert offset == len(combined[kind]) and 0 < len(rows) <= 2
        combined[kind].extend(rows)
    frame = combined.pop("_frame", None)
    assert _canonical(combined) == _canonical(full)
    if max_rows == 4:
        assert frame is None
    else:
        assert frame["base"] is None
        headers[HEADER] += ":" + frame["id"]
        again = client.get(path, headers=headers).json()
        assert all(type(row) is int for row in again["nodes"] + again["edges"])
        expanded = _expand(again, dict(combined, _frame=frame))
        expanded.pop("_frame")
        assert _canonical(expanded) == _canonical(full)


def test_one_sided_members_keep_every_read_complete(client, database, make_case, monkeypatch):
    # A partial projection skips terminal subtotals. That is only sound while
    # a frame with a tracked one-sided record never offers a membership delta,
    # and a frame without one never admits a one-sided record as a delta.
    monkeypatch.setattr(graph_transfer, "_MIN_NODES", 1)
    monkeypatch.setattr(graph_transfer, "_frames", graph_transfer.OrderedDict())
    case = make_case("Incremental synthetic terminals")
    for i in range(1, 19):
        flow(database, case, i, "9999999999999999.99" if i == 1 else "0.05",
             payer="000-A" if i <= 4 else f"X{i}", payee=f"Y{i}")
    flow(database, case, 19, "0.02", payer="000-A", payee="Y1")
    flow(database, case, 25, "12.34", payer="000-A", payee="")
    reached = []
    original = funds.graph_summaries

    def inspect(*args, **kw):
        reached.append(kw.get("accounts"))
        return original(*args, **kw)

    monkeypatch.setattr(funds, "graph_summaries", inspect)
    before, base = [], None
    for desired, partial in [(list(range(1, 19)) + [25], False), (list(range(1, 20)) + [25], False),
                             (list(range(1, 20)), False), (list(range(1, 19)), True),
                             (list(range(1, 19)) + [25], False)]:
        assert client.put("/api/track/state", json={"case_id": case, "expected_ids": before,
                                                    "desired_ids": desired}).status_code == 200
        before = desired
        response = client.get("/api/graph", params={"case_id": case}, headers={
            HEADER: "rows-v1" + (":" + base["_frame"]["id"] if base else "")})
        assert (reached[-1] is not None) == partial
        base = _expand(response.json(), base) if base else response.json()
        full = client.get("/api/graph", params={"case_id": case}).json()
        node = next(n for n in full["nodes"] if n["account"] == "000-A")
        assert bool(node.get("terminal_subtotals")) == (25 in desired)
        assert _canonical({k: v for k, v in base.items() if k != "_frame"}) == _canonical(full)
