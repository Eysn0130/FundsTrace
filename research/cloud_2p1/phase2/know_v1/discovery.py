"""Per-source investigation and negative checks on the open discovery split only."""
import argparse
import json

from ..engine import require
from ..fresh import binary, digest
from . import data, interchange as ix


def inspect(packet):
    baseline = ix.baseline(packet)
    require(baseline["status"] == "withheld" and baseline["reason"] == "template",
            "raw exact-rule baseline eligible")
    projection = ix.investigate(packet)
    proof = json.loads(projection.witness)
    audit = dict(domain=packet["kind"], source=projection.packet, coverage=json.loads(projection.ledger),
                 baseline=baseline["reason"], proof=digest(projection.witness), binding=projection.binding)
    if packet["kind"] == "direction":
        physical, = packet["documents"]
        record, = audit["coverage"]
        a,b = (ix.column_evidence(physical, record[k]) for k in ("amount", "alternative"))
        require(a["eligible"] and not b["eligible"] and b["contradictions"] == [b["rows"]+1]
                and a["values"] != b["values"] and a["rows"] == b["rows"], "wrong physical column")
        audit.update(columns=[a, b], partitions=len(proof["chains"]))
    elif packet["kind"] == "issuer":
        audit.update(positions=proof["positions"], exclusions=len(proof["excluded"]))
    else:
        audit.update(targets=len(proof["targets"]), disposition=proof["kind"], prior=bool(proof["opening"]))
    return audit


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", action="store_true")
    write = parser.parse_args().record
    entries = list(map(inspect, data.packets("discovery").values()))
    raw = binary(entries)
    path = data.HERE/"discovery.json"
    if write:
        with path.open("xb") as file:
            file.write(raw)
    require(path.read_bytes() == raw, "changed discovery observations")
    print(len(entries), "rule investigations only", digest(raw))


if __name__ == "__main__":
    run()
