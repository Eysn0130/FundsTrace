"""Run generated cells through the ordinary import and read folds back against the truth."""
from __future__ import annotations

import random
import time
from collections import Counter

import adversarial_world as world


def _import(client, cid, name, blob, timeout=600):
    base = f"/api/v1/cases/{cid}"
    view = client.post(base + "/imports/preview", files={"file": (name, blob)})
    assert view.status_code == 200, view.text
    view = view.json()
    url = f"{base}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    response = client.post(url + "/commit", json=body)
    assert response.status_code == 200, response.text
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(url).json()
        if job["stage"] in {"done", "error"}:
            break
        time.sleep(.02)
    assert job["stage"] == "done", job


def origins(database, cid):
    """flow id -> (filename, physical row)."""
    rows = database.q("""
        select fs.flow_id, s.filename, r.source_row from flow_sources fs
        join import_records r on r.case_id = fs.case_id and r.source_id = fs.source_id and r.record_no = fs.source_row
        join import_sources s on s.source_id = fs.source_id
        where fs.case_id = ?""", [cid])
    return {row["flow_id"]: (row["filename"], row["source_row"]) for row in rows}


def folds(database, cid):
    return [(row["flow_id"], row["peer_id"], row["rule"]) for row in
            database.q("select flow_id, peer_id, rule from mirror_pairs where case_id = ? and flow_id <> peer_id", [cid])]


def same_pair(client, database, make_case, specs, *, label="gate"):
    """Import the cells of `specs` [(number, values)] and return (violations, statistics)."""
    cells = [world.build(number, values, random.Random(number)) for number, values in specs]
    by_number = {cell.number: cell for cell in cells}
    violations, stats = [], Counter()
    for balance in (True, False):
        group = [cell for cell in cells if (cell.values["balance"] == "yes") == balance]
        if not group:
            continue
        cid = make_case(f"SYN adversarial {label} {'bal' if balance else 'nobal'}")
        files, manifest = world.render(group, balance)
        for name, blob in files.items():
            _import(client, cid, name, blob)
        where = origins(database, cid)
        for flow, peer, rule in folds(database, cid):
            one, two = manifest.get(where.get(flow)), manifest.get(where.get(peer))
            stats["folds"] += 1
            if one is None or two is None or one[0] != two[0]:
                violations.append({"kind": "foreign", "flow": one, "peer": two, "rule": rule})
                continue
            cell = by_number[one[0]]
            if one[1] is None or one[1] != two[1]:
                bucket = sorted(cell.outside) or ["in_axiom"]
                stats["wrong:" + "+".join(bucket)] += 1
                violations.append({"kind": "merge", "cell": cell.number, "values": cell.values, "outside": sorted(cell.outside),
                                   "rule": rule, "rows": [one, two]})
            else:
                stats["right"] += 1
    return violations, stats
