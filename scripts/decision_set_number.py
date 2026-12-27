"""One case of a number-question set, run through the product's own import, background questions and tracing.

A case names CSV files, the accounts whose books they are, and credits to trace from. Its answer names what the
program did by original places only, each ``[file, line]`` with the physical line counted from 1: whether a model was
asked, which rows it stored as one transfer because of the number question, and which payments it follows from each
credit. It judges nothing. A case whose questions did not all finish raises ``Unfinished`` and has no answer.
"""
from contextlib import contextmanager
import json
import time

from app import analysis_snapshot, db
from app.services.decisions import calibration, heading_meaning, number_question, queue, review

# How often a case is read again after an answer changed it. Each read asks what became open.
ROUNDS = 12


class Unfinished(Exception):
    """The case has no answer; the text is a code, never content of the case."""


def entry(runtime, *, first, reviewed, set_sha256):
    """The measuring entry of this type on this runtime, so that the program writes while the set is run."""
    return calibration.Entry(number_question.DOMAIN, number_question.CLAIM, number_question.WITNESSED, number_question.questions()[0],
                             calibration.model_revision(runtime, review.REVIEW_VERSION), first, reviewed,
                             calibration.HOLDOUT_MINIMUM, 0, set_sha256)


@contextmanager
def measuring(runtime):
    """While a set is run the program writes this type's answers as the product will after a passed run: with the least
    gate the held-out run may count at. The shipped table has no entry before that, and then nothing is asked."""
    kept, own = calibration.ENTRIES, entry(runtime, first=heading_meaning.GATE, reviewed=heading_meaning.GATE, set_sha256="0" * 64)
    calibration.ENTRIES = (*(one for one in kept if (one.domain, one.claim, one.path) != own[:3]), own)
    try:
        yield
    finally:
        calibration.ENTRIES = kept


def _ok(response, what):
    if response.status_code != 200:
        raise Unfinished(f"{what}_{response.status_code}")
    return response.json()


def _import(client, case_id, name, content, timeout):
    base = f"/api/v1/cases/{case_id}/imports"
    view = _ok(client.post(base + "/preview", files={"file": (name, content)}), "preview")
    if view["automatic"] is not True:
        raise Unfinished("import_not_automatic")
    base += "/" + view["import_id"]
    _ok(client.post(base + "/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
                                              "ready_revision": (view.get("ready_evidence") or view["layout_review"])["revision"]}), "commit")
    deadline = time.monotonic() + timeout
    while (job := _ok(client.get(base), "import"))["stage"] not in ("done", "error"):
        if time.monotonic() > deadline:
            raise Unfinished("import_timeout")
        time.sleep(.05)
    if job["stage"] != "done":
        raise Unfinished("import_error")


def _settle(client, case_id, timeout):
    """Read the canvas, as a user does, until its background questions change nothing more."""
    service, deadline = queue.for_app(client.app), time.monotonic() + timeout
    for _ in range(ROUNDS):
        revision = analysis_snapshot.revision(case_id)
        _ok(client.get("/api/graph", params={"case_id": case_id}), "graph")
        if not service.wait_idle(max(0, deadline - time.monotonic())):
            raise Unfinished("questions_timeout")
        if analysis_snapshot.revision(case_id) == revision:
            break
    else:
        raise Unfinished("questions_keep_changing")
    last = {row["position"]: row for row in db.q_raw(
        "select position,outcome,reason,counts_json from model_attempts where case_id=? and domain=? order by recorded_at,rowid",
        [case_id, number_question.DOMAIN])}
    for row in last.values():
        if row["outcome"] in ("failed", "stale"):
            raise Unfinished("question_" + (row["reason"] or row["outcome"]))
    waiting = set(number_question.pending(case_id)) - last.keys()
    if waiting:
        raise Unfinished("question_not_asked")
    counts = [json.loads(row["counts_json"] or "{}") for row in last.values()]
    if any(one.get("review_headings") for one in counts):
        return "review"
    return "first" if any(one.get("first_formed") for one in counts) else None


def _joined(case_id, places):
    """The pairs that stand as one transfer by this question's answer."""
    from app import mirror_pairs

    standing, pairs = mirror_pairs._decisions(case_id), {}
    for row in db.q_raw("""select d.decision_id,d.verdict,json_extract_string(try_cast(d.basis_json as json),'$.model_proof.claim') claim,
            m.source_id,m.source_row from mirror_decisions d join mirror_decision_members m
            on m.case_id=d.case_id and m.decision_id=d.decision_id where d.case_id=? and d.actor='model'""", [case_id]):
        if row["claim"] == number_question.CLAIM and row["verdict"] == "same" and row["decision_id"] in standing:
            pairs.setdefault(row["decision_id"], set()).add(places[row["source_id"], int(row["source_row"])])
    return sorted(sorted(pair) for pair in pairs.values())


def answer(client, case_id, case, contents, *, timeout=1800):
    """{"id", "asked", "path", "joined", "routes"} of one case. ``client`` calls the product's application in this process;
    ``case_id`` is a new, empty case; ``contents``: {file: bytes}. The case has its database for itself."""
    for name in case["files"]:
        _import(client, case_id, name, contents[name], timeout)
    for account in case["books"]:
        _ok(client.post("/api/main-accounts", json={"case_id": case_id, "account": account}), "main_account")
    names = {row["source_id"]: row["filename"] for row in db.q_raw(
        "select source_id,filename from import_sources where case_id=?", [case_id])}
    if sorted(names.values()) != sorted(case["files"]):
        raise Unfinished("files_not_imported")
    with measuring(client.app.state.model_runtime):
        path = _settle(client, case_id, timeout)
        return {"id": case["id"], "asked": path is not None, "path": path, **_places(client, case_id, case, names)}


def _places(client, case_id, case, names):
    # The physical line of each stored record, the heading line included.
    places = {(row["source_id"], int(row["record_no"])): (names[row["source_id"]], int(row["source_row"])) for row in db.q_raw(
        "select source_id,record_no,source_row from import_records where case_id=?", [case_id])}
    rows, origins = {}, {}
    for row in db.q_raw("select source_id,source_row,flow_id from flow_sources where case_id=?", [case_id]):
        place = places[row["source_id"], int(row["source_row"])]
        rows[place] = int(row["flow_id"])
        origins.setdefault(int(row["flow_id"]), []).append(place)
    routes = []
    for credit in case["credits"]:
        if tuple(credit) not in rows:
            raise Unfinished("credit_not_imported")
        [step] = _ok(client.post("/api/track/bulk", json={"case_id": case_id, "flow_ids": [rows[tuple(credit)]],
                                                          "direction": "target", "x": 5}), "trace")["detail"]
        # A payment is named by its own row in the payer's file: `picked_ids` are the payer's records.
        paid = sorted({place for flow_id in step.get("picked_ids") or () for place in origins[int(flow_id)]})
        routes.append([list(credit), [list(place) for place in paid]])
    return {"joined": [[list(place) for place in pair] for pair in _joined(case_id, places)], "routes": routes}
