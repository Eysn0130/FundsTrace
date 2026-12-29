"""Three controlled pairs on the same positions. No identity column is lent to a judge."""
from hashlib import sha256
import json
from dataclasses import replace

from . import examples, synthetic
from .lifecycle import check
from .verify import require


def controls():
    # Disentangle account and currency. The last ownership change breaks
    # both three-entry books without changing any visible value, even at
    # full row coverage. The currency control isolates a single other key.
    same_currency = replace(examples.MIX, rows=tuple(
        (*row[:5], "CNY", row[6]) for row in examples.MIX.rows))
    same_owner = replace(examples.MIX, rows=tuple(
        (*row[:4], "000071", *row[5:]) for row in examples.MIX.rows))
    return {"tail_marker": (examples.MIX, examples.MIX.edit(7, 3, "贷"), 3),
            "protected_owner": (same_currency, same_currency.edit(7, 5, "000071"), 5),
            "currency": (same_owner, same_owner.edit(7, 6, "CNY"), 6)}


def capture(statement):
    from . import mapping, wire
    votes = (("NEW", .9131), ("NONE", .8321))
    raw = synthetic.statement_bytes(statement)
    packets = (mapping.material(statement), mapping.full_packet(statement))
    sample, complete = [wire.probe(p, votes, "direction") for p in packets]
    require(json.loads(sample["wire"])["questions"] == json.loads(complete["wire"])["questions"],
            "answer schema changed")
    for item in (sample, complete):
        require("R1C5" not in item["wire"] and "000071" not in item["wire"]
                and "000072" not in item["wire"], "identity leaked")
    return {"source": sha256(raw).hexdigest(), "sample": sample["sha256"], "complete": complete["sha256"],
            "baseline": mapping.baseline(statement), "candidate": mapping.verify(statement)["choice"]}


def plan(client, statement, name):
    from app.services.decisions import import_queue, import_proofs
    from test_decisions_import_proofs import _proof_binding
    from . import mapping, wire
    case = check(client.post("/api/cases", json={"name": name}))["id"]
    view = check(client.post(f"/api/v1/cases/{case}/imports/preview",
                             files={"file": ("deposit.csv", synthetic.statement_bytes(statement))}))
    jobs, _ = import_queue.plan(case, view["import_id"], view)
    (position, key, columns, scope, _), = jobs
    require(key[-1] == "C3" and position.endswith(":c3"), "position changed")
    packet = import_queue._question(3, columns, scope["fields"], scope["header_row"], scope["sample_rows"],
                                    region_fields=scope["region_fields"] if
                                    scope["fields"] != scope["region_fields"] else None)
    require(packet.review_columns == {3} and 5 not in packet.shown_columns, "unexpected identity grant")
    received = wire.probe(packet, (("NEW", .9131), ("NONE", .8321)))
    binding = _proof_binding(view)
    proposed = mapping.bound(case, binding)
    original = import_proofs.prove(case, binding, "direction", 3)
    require(original.admission == "confirm_required", "admission changed")
    return dict(source=binding["source_sha256"], sample=received["sha256"],
                candidate=proposed["choice"], baseline="direction" if original.kind == "balance_sign_agreement" else None)


def run(client=None):
    measurements = {}
    for name, (good, bad, column) in controls().items():
        diff = [(i, j) for i, (row, other) in enumerate(zip(good.rows, bad.rows, strict=True), 2)
                for j, (a, b) in enumerate(zip(row, other, strict=True), 1) if a != b]
        require(diff == [(7, column)], "multiple changed cells")
        left, right = (capture(s) for s in (good, bad))
        require(left["source"] != right["source"] and left["sample"] == right["sample"], "first isolation")
        require((left["complete"] == right["complete"]) == (column == 5), "unexpected full packet")
        require(left["baseline"] is right["baseline"] is None and
                left["candidate"] == "direction" and right["candidate"] is None, "wrong ledger proof")
        if client is not None:
            for index, (source, row) in enumerate(((good, left), (bad, right))):
                actual = plan(client, source, f"synthetic-{name}-{index}")
                require(all(row[k] == value for k, value in actual.items()), "registered CSV differed "+name)
        measurements[name] = {"cell": f"R7C{column}", "intact": left, "changed": right,
                              "real_preview": client is not None}
    return measurements


if __name__ == "__main__":
    with synthetic.fresh_client() as client:
        print(json.dumps(run(client), indent=2))
