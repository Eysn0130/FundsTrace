"""Exercise a manual mapping in synthetic data. Never a model adoption."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from . import examples
from .lifecycle import ROOT, check, snapshot


def confirmed_batch(client, case):
    from app.services.cases import ServiceError
    from app.services.decisions import import_proofs
    from test_decisions_import_proofs import _proof_binding
    from . import mapping

    original = examples.MIX
    blob = ("\n".join(",".join(row) for row in (original.header, *original.rows)) + "\n").encode()
    base = f"/api/v1/cases/{case}/imports"
    view = check(client.post(base+"/preview", files={"file": ("deposit.csv", blob)}))
    url = base + "/" + view["import_id"]
    binding = _proof_binding(view)
    bound = mapping.bound(case, binding)
    if bound["choice"] != "direction" or bound["rows"] != list(range(2, 8)):
        raise ValueError("ineligible")
    new = {**view["mapping"], "direction": original.header[bound["column"]-1]}
    after = check(client.post(url+"/preview", json={"mode": view["mode"], "mapping": new,
                        "ready_revision": view["ready_evidence"]["revision"]}))
    counts = [v["table_summary"]["accepted"] for v in (view, after)]
    print("manual", counts, after["table_summary"]["reason_counts"], file=sys.stderr, flush=True)
    if counts != [4, 6]:
        raise ValueError("wrong physical coverage")
    try:
        mapping.bound(case, binding)
    except (ServiceError, import_proofs.Stale):
        pass
    else:
        raise AssertionError("previous mapping grant still active")
    check(client.post(url+"/commit", json={"mode": after["mode"], "mapping": after["mapping"],
                                           "ready_revision": after["ready_evidence"]["revision"],
                                           "mark_accounts": []}))
    end = time.monotonic() + 180
    while time.monotonic() < end:
        job = check(client.get(url))
        if job["stage"] in ("error", "done"):
            break
        time.sleep(.1)
    if job["stage"] != "done" or job["result"]["ok"] != 6:
        raise ValueError((job["stage"], job["error_code"]))
    return job["result"], counts


def apply(client, case):
    from app import db
    from test_cross_source_support import cold_reopen
    original = examples.MIX
    result, counts = confirmed_batch(client, case)
    snapshot1 = snapshot(client, case)
    cold_reopen(db)
    if snapshot(client, case) != snapshot1:
        raise AssertionError("cold read changed")
    if snapshot1["amounts"] != [{"currency":"CNY", "amount":"1.06"}, {"currency":"USD", "amount":"12.46"}]:
        raise AssertionError(snapshot1["amounts"])
    by_row = {row["sources"][0]["source_row"]+1: row for row in snapshot1["rows"].values()}
    assert set(by_row) == set(range(2, 8))
    for n, (_, amount, direction, balance, own, currency, _) in enumerate(original.rows, 2):
        row = by_row[n]
        assert row["sources"][0]["source_id"] == result["source_id"]
        assert (row["amount"], row["currency"], row["balance"], row["raw_self_account"]) == (
            amount, currency, balance, own)
        assert row["raw_payer_account" if direction == "借" else "raw_payee_account"] == own
    check(client.delete(f"/api/batches/{result['batch_id']}", params={"case_id": case}))
    cold_reopen(db)
    assert snapshot(client, case)["count"] == 0
    return dict(basis="synthetic_manual_mapping", accepted=counts, amounts=snapshot1["amounts"],
                ids=[by_row[i]["id"] for i in range(2, 8)], stale_denied=True, reopened=True, withdrawn=True)


def run():
    scratch = ROOT / ".local"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        os.environ.update(FUND_DATA_DIR=str(Path(tmp)/"data"), MPLCONFIGDIR=str(Path(tmp)/"mpl"),
                          FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
        os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
        sys.path.insert(0, str(ROOT.parents[1] / "tests"))
        from fastapi.testclient import TestClient
        from app.main import app
        from app.services import upgrade_reread
        with TestClient(app) as client:
            upgrade_reread.wait_idle(30)
            case = check(client.post("/api/cases", json={"name": "Synthetic manual confirmation"}))["id"]
            return apply(client, case)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
