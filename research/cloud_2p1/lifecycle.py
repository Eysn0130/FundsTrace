"""Invoke real public APIs on a disposable DuckDB in separate processes."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from . import books


ROOT = Path(__file__).resolve().parent


def check(response):
    if response.status_code != 200:
        raise ValueError((response.status_code, response.text[:300]))
    return response.json()


def snapshot(client, case, *, clocks=False):
    base = f"/api/v1/cases/{case}"
    page = check(client.get(base + "/flows", params={"page_size": 100}))
    rows = {}
    for item in page["items"]:
        number = item["id"]
        sources = check(client.get(f"{base}/flows/{number}/sources", params={"page_size": 100}))
        rows[number] = {field: item[field] for field in ("id", "amount", "currency", "balance", "raw_self_account",
                         "raw_payer_account", "raw_payee_account", "mirror_peer_id", "mirror_role", "trade_no")}
        rows[number]["sources"] = [{field: s[field] for field in ("source_id", "source_row", "sha256",
                                   "source_available")} for s in sources["items"]]
    if clocks:
        from .chronology import attach
        attach(case, page["items"], rows)
    stats = check(client.get(base + "/stats"))
    return {"rows": rows, "count": page["total"], "amounts": stats["amount_totals"]}


def worker(folder, phase):
    # No caller-supplied database or service. Parent owns a fresh workspace.
    os.environ.update(FUND_DATA_DIR=str(folder / "data"), MPLCONFIGDIR=str(folder / "mpl"),
                      FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
    os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services import upgrade_reread
    sys.path.insert(0, str(ROOT.parents[1] / "tests"))
    from test_cross_source_support import register, withdraw
    inventory = folder / "cases.json"
    with TestClient(app) as client:
        upgrade_reread.wait_idle(30)
        if phase == "commit":
            cases = {}
            for key, files in books.pairs().items():
                case = check(client.post("/api/cases", json={"name": "synthetic-" + key}))["id"]
                receipts = []
                for index, rows in enumerate(files):
                    blob = books.csv(rows)
                    source = register(client, case, (f"book{index}.csv", blob), timeout=180)
                    receipts.append({"batch_id": source["batch_id"], "source_id": source["source_id"],
                                     "digest": sha256(blob).hexdigest(),
                                     "dispositions": {n: [item["disposition"], item.get("reason_code")] for n, item in source["rows"].items()},
                                     "links": {n: item["flow_id"] for n, item in source["rows"].items()}})
                cases[key] = {"case": case, "receipts": receipts, "snapshot": snapshot(client, case, clocks=True)}
                inventory.write_text(json.dumps(cases))
                print(key, cases[key]["snapshot"]["amounts"], flush=True)
            inventory.write_text(json.dumps(cases))
        else:
            cases = json.loads(inventory.read_text())
            for key, item in cases.items():
                case = item["case"]
                fresh = snapshot(client, case, clocks=True)
                if phase == "withdraw":
                    item["reopen"] = fresh
                    if withdraw(client, case, item["receipts"][0]) != 200:
                        raise RuntimeError("withdraw failed")
                    item["after"] = snapshot(client, case, clocks=True)
                else:
                    item["final"] = fresh
            inventory.write_text(json.dumps(cases))


def run():
    scratch = ROOT / ".local"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        for phase in ("commit", "withdraw", "verify"):
            subprocess.run([sys.executable, "-B", "-m", "research.cloud_2p1.lifecycle", directory, phase],
                           stdout=sys.stderr, check=True, timeout=2400)
        return json.loads((Path(directory) / "cases.json").read_text())


if __name__ == "__main__":
    if len(sys.argv) == 1:
        print(json.dumps(run(), ensure_ascii=False, indent=2))
    else:
        path = Path(sys.argv[1]).resolve()
        if path.parent != ROOT / ".local" or not path.name.startswith("tmp") or sys.argv[2] not in (
                "commit", "withdraw", "verify"):
            raise ValueError("private synthetic scratch required")
        worker(path, sys.argv[2])
