"""Run generated cells through the ordinary import and read folds back against the truth."""
from __future__ import annotations

import random
import time
from collections import Counter, defaultdict
from decimal import Decimal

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
    """All physical witnesses for each flow, including repeated observations."""
    rows = database.q("""
        select fs.flow_id, s.filename, r.source_row from flow_sources fs
        join import_records r on r.case_id = fs.case_id and r.source_id = fs.source_id and r.record_no = fs.source_row
        join import_sources s on s.source_id = fs.source_id
        where fs.case_id = ?""", [cid])
    places = defaultdict(set)
    for row in rows:
        places[row["flow_id"]].add((row["filename"], row["source_row"]))
    return places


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
        directions = Counter(folds(database, cid))
        for (flow, peer, rule), count in directions.items():
            assert count == directions[peer, flow, rule] == 1
            if flow > peer:
                continue
            stats["folds"] += 1
            sides = [{manifest.get(place) for place in where[key]} for key in (flow, peer)]
            if any(not side or None in side for side in sides) or len({r[0] for side in sides for r in side if r}) != 1:
                stats["wrong:foreign"] += 1
                violations.append({"kind": "foreign", "rows": sides, "rule": rule, "outside": []})
                continue
            cell = by_number[next(iter(sides[0]))[0]]
            rows = sides[0] | sides[1]
            if (any(len(side) != 1 for side in sides) or {r[2] for r in rows} != {"payer", "payee"}
                    or len({r[1] for r in rows}) != 1 or any(r[1] is None for r in rows)):
                bucket = sorted(cell.outside) or ["in_axiom"]
                stats["wrong:" + "+".join(bucket)] += 1
                violations.append({"kind": "merge", "cell": cell.number, "values": cell.values,
                                   "outside": sorted(cell.outside), "rule": rule, "rows": list(rows)})
            else:
                stats["right"] += 1
    return violations, stats


def trace(client, database, make_case, specs, *, label="gate"):
    """Import the trace cells of `specs` [(number, values)] and judge every step the rule proves against
    the truth. Returns (violations, statistics)."""
    import adversarial_trace as tworld
    from app import ledger_navigation
    from app.services import tracing
    cells = {number: tworld.build(number, values) for number, values in specs}
    cid = make_case(f"SYN adversarial trace {label}")
    files, manifest = tworld.render(list(cells.values()))
    for name in sorted(files):
        _import(client, cid, name, files[name])
    where = origins(database, cid)
    tags = {flow: {manifest[place] for place in places if place in manifest} for flow, places in where.items()}
    assert all(len(values) <= 1 for values in tags.values())
    tag_of = {flow: next(iter(values)) for flow, values in tags.items() if values}
    flow_of = {value: flow for flow, value in tag_of.items()}
    violations, stats = [], Counter()
    for number, cell in cells.items():
        directions = [("target", "anchor")] + ([("source", "out")] if cell.values["shape"] == "chain" else [])
        for direction, anchor_tag in directions:
            flow = flow_of.get((number, anchor_tag))
            if flow is None:
                stats["anchor_missing"] += 1
                continue
            [row] = database.q("select f.*,cast(trade_time as varchar) _precise_time from effective_flows f where f.case_id=? and f.id=?",
                               [cid, flow])
            row = tracing._anchor(row)
            account = row["payee_account" if direction == "target" else "payer_account"]
            decision = ledger_navigation.proven(cid, account, row, direction)
            # 甲's own book shows everything and prints its balances, and they leave no other money for the payment.
            whole = (cell.values["shape"] == "chain" and cell.values["balance"] == "yes"
                     and (cell.values["seen"] == "own" or cell.values["trip"] == "none")
                     and tworld.certain(cell, "anchor", "out") == Decimal("100.00"))
            stats[f"{direction}:provable"] += whole
            # These cells have one independent equal candidate and no printed balance.
            asks = (cell.values["shape"] == "chain" and cell.values["balance"] == "no"
                    and cell.values["seen"] == "own" and cell.values["trip"] in ("none", "before_anchor", "after_out", "far"))
            if asks:
                stats[f"{direction}:must_ask"] += 1
                if decision["status"] == "proven" or decision["rule"] != "equal_sum_alone":
                    violations.append({"kind": "missing question", "cell": number, "direction": direction,
                                       "outside": sorted(cell.outside)})
            if decision["status"] != "proven":
                stats[f"{direction}:{decision['status']}"] += 1
                if decision["rule"] == "equal_sum_alone":
                    # Without a balance the one equal amount is asked about, and the question names the right record.
                    named = [tag_of.get(int(item["id"])) for item in decision["candidates"]]
                    truth = tworld.unique(cell, anchor_tag, direction)
                    right = (cell.values["balance"] == "no" and not decision.get("rows")
                             and truth is not None and named == [(number, truth)])
                    stats[f"{direction}:asked"] += right
                    if not right:
                        violations.append({"kind": "asked", "cell": number, "values": cell.values, "direction": direction,
                                           "outside": sorted(cell.outside), "chosen": named})
                continue
            stats[f"{direction}:proved"] += whole
            proof = ledger_navigation.proof(cid, account, row, decision, direction) or {}
            chosen = [tag_of.get(int(item["id"])) for item in decision["rows"]]
            score = proof.get("score")
            bucket = "+".join(sorted(cell.outside)) or "in_axiom"
            stats[f"{direction}:{score}"] += 1
            truth = tworld.unique(cell, anchor_tag, direction)
            ok = score == 100 and truth is not None and chosen == [(number, truth)]
            if score in (70, 100) or "lower" in proof or "upper" in proof:
                minimum = tworld.certain(cell, "anchor", "out")
                maximum = tworld.possible(cell, "anchor", "out")
                truth = (minimum, maximum)
                expected = [(number, "out" if direction == "target" else "anchor")]
                total = next(event.amount for event in cell.events if event.tag == "out")
                ok = (ok and chosen == expected and minimum is not None and maximum is not None
                      and proof.get("lower") == format(minimum, ".2f") and proof.get("upper") == format(maximum, ".2f")
                      and proof.get("certain") == (format(minimum, ".2f") if minimum else None)
                      and score == (100 if minimum == total else 70 if minimum else 95))
            if not ok:
                stats[f"wrong:{bucket}"] += 1
                violations.append({"kind": "trace", "cell": number, "values": cell.values, "outside": sorted(cell.outside),
                                   "direction": direction, "score": score, "certain": proof.get("certain"),
                                   "chosen": chosen, "truth": str(truth)})
    return violations, stats
