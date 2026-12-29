"""Live preview admissions and closed-input tests on the original open fixtures."""
from pathlib import Path
import json
import sys

from . import composition, fresh, intake
from .engine import require


def refused(action, expected):
    try:
        action()
    except ValueError as exc:
        require(str(exc) == expected, "unrelated exception")
    else:
        raise ValueError("unexpected authorization")


def check(client):
    from app import db
    from app.services import imports
    from .fixtures import inputs, carriers
    inputs_by_group = inputs()
    receipts = {}
    for group, cases in inputs_by_group.items():
        for key, item in cases.items():
            files = carriers(group, item)
            case = intake.new_case(client)
            for i, raw in enumerate(files.bodies):
                name = {"direction":"deposit.csv", "window":"matching.csv", "issuer":f"book{i}.csv"}[files.kind]
                view = intake.preview(client, case, raw, name)
                state = imports._session(case, view["import_id"])
                require(view.get("automatic") is True and state["sha256"] == fresh.digest(raw)
                        and state["stage"] == "ready" and state["mode"] == view["mode"]
                        and json.loads(state["mapping_json"]) == view["mapping"], "non-native intake")
                for value in [False, 1, None]:
                    refused(lambda: intake.commit(client, case, {**view,"automatic":value}, raw),
                            "native preview requires confirmation")
                receipts[f"{group}-{key}-{i}"] = state["sha256"]
        print("previews", group, len(cases), len(receipts), flush=True)
    for case in (True, 0, -1, "1", 2**31):
        refused(lambda: intake.preview(client, case, b"header", "table.csv"), "case identifier")
    for name in ["../original.csv", "a\\b.csv", "x.xls", "lost.csv\n", "a\x00.csv"]:
        refused(lambda: intake.preview(client, 1, b"header", name), "expected a CSV filename")
    require(sum(map(len, inputs_by_group.values())) == 127 and len(receipts) == 169, "incomplete census")
    for table in ("flows", "import_source_operations", "mirror_pairs", "trace_requests"):
        require(not db.q_raw(f"select 1 from {table} limit 1"), "preview submitted")
    print("all automatic", len(receipts), fresh.digest(fresh.binary(receipts)), flush=True)


if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd() / "tests"))
    folder = composition.create()
    print("previews", folder.name, flush=True)
    with composition.application(folder, policy="observe") as client:
        check(client)
