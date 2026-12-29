"""Real preview of the original export. No authorization to commit an unproved mapping."""
import json

from .. import composition, intake
from ..engine import require
from ..fresh import binary, digest


def evidence(case, entry, raw):
    """Re-read via the product's digest-checked FD. Automatic is not accepted rows."""
    from app.services import imports
    require(int(entry["case_id"]) == case and entry["stage"] == "ready" and
            entry["sha256"] == digest(raw) and entry["suffix"] == ".csv", "raw preview replaced")
    with imports._source(entry, snapshot=True) as stream:
        require(stream.read() == raw, "different raw source")
    proof = json.loads(entry["request_json"])["_ready_evidence_v1"]
    layout, = proof["layout_members"]
    extent = len(raw.decode().splitlines())
    require(proof["layout_source_rows"] == extent == layout["scope"]["source_rows"] and
            layout["scope"]["member_path"] == "table.csv" and layout["document"]["header_rows"] == []
            and proof["regions"] == [] and layout["document"]["columns"] == []
            and not json.loads(entry["mapping_json"]), "native layout needs separate admission")
    return dict(upload=entry["import_id"], sha256=entry["sha256"], revision=proof["revision"],
                ready=digest(binary(proof)), physical=extent, regions=0)


def verify(case, packet, links):
    from app.services import imports
    for link, text in zip(links, packet["documents"], strict=True):
        actual = evidence(case, imports._session(case, link["upload"]), text.encode())
        require(all(link[k] == v for k,v in actual.items()), "stale source evidence")
    return digest(binary(links))


def preview(client, case, packet):
    from app import db
    from app.services import imports
    results = []
    for n, text in enumerate(packet["documents"]):
        raw = text.encode()
        view = intake.preview(client, case, raw, f"raw{n}.csv")
        source = view["import_id"]
        entry = imports._session(case, source)
        meta = evidence(case, entry, raw)
        accepted = (view.get("table_summary") or {}).get("accepted", 0)
        require(not accepted, "unexpected automatic posting")
        results.append(dict(**meta, mode=view.get("mode"), accepted=accepted,
                            automatic=view.get("automatic") is True,
                            proposed=digest(binary(view.get("mapping")))))
    require(not db.q_raw("select 1 from flows where case_id=?", [case]), "raw preview booked rows")
    return results


def run():
    from . import data
    from ..fresh import save
    folder = composition.create()
    print("application", folder.name, flush=True)
    with composition.application(folder, policy="observe") as client:
        for tag, packet in data.packets("discovery").items():
            case = intake.new_case(client)
            results = preview(client, case, packet)
            save(folder/(tag+".json"), dict(case=case, entries=results))
            print(packet["kind"], [(e["mode"],e["automatic"]) for e in results], flush=True)


if __name__ == "__main__":
    run()
