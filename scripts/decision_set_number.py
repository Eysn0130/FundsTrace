"""One case of a number-question set, run through the product's own import, background questions and tracing.

A case names CSV files, the accounts whose books they are, and credits to trace from. Its answer names what the
program did by original places only, each ``[file, line]`` with the physical line counted from 1: whether a model was
asked, which rows it stored as one transfer because of the number question, and which payments it follows from each
credit. It judges nothing. A case whose questions did not all finish raises ``Unfinished``, which says what the program had
given by then: an answer that is asked for again counts all the same where it is wrong.
"""
from contextlib import contextmanager
import json
import time

from app import analysis_snapshot, db
from app.services.decisions import calibration, heading_meaning, investigate, number_question, queue, review

from scripts.decision_set_evidence import FILE_SECONDS

# How often a case is read again after an answer changed it. Each read asks what became open.
ROUNDS = 12
# The reasons with which the review itself said no, as `decision_set_run.REVIEW_SAID_NO`.
SAID_NO = ("review_disagree", "review_abstained")


class Unfinished(Exception):
    """The case has no answer; the text is a code, never content of the case. ``reasons``: why each question did not end.
    ``unread``: they all ended because a tool could not be read (`left_unread`). ``found``: what the program had given by
    then, or None."""

    def __init__(self, code, *, reasons=(), unread=False, found=None):
        super().__init__(code)
        self.reasons, self.unread, self.found = tuple(reasons), unread, found


def left_unread(reason, counts):
    """Whether an attempt ended as `investigate.left_unread` says: the review could not tell, or its answer was not adopted,
    while a tool could not be read. The product asks such a question again, and only so often (`registry.UNREAD_ASKS`)."""
    return reason == investigate.UNREAD[0] and bool(counts.get("review_stage_" + investigate.UNREAD[1]))


def entry(runtime, *, first, set_sha256):
    """The measuring entry of this type on this runtime, so that the program writes while the set is run."""
    return calibration.Entry(number_question.DOMAIN, number_question.CLAIM, number_question.WITNESSED, number_question.questions()[0],
                             calibration.model_revision(runtime, review.REVIEW_VERSION), first, None,
                             calibration.HOLDOUT_MINIMUM, 0, set_sha256, review_measure=calibration.BOTH_ORDERS)


@contextmanager
def measuring(runtime):
    """While a set is run the program writes this type's answers as the product will after a passed run: with the least
    gate the held-out run may count at. The shipped table has no entry before that, and then nothing is asked."""
    kept, own = calibration.ENTRIES, entry(runtime, first=heading_meaning.GATE, set_sha256="0" * 64)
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
    deadline = time.monotonic() + min(timeout, FILE_SECONDS)
    while time.monotonic() < deadline:
        job = _ok(client.get(base), "import")
        left = deadline - time.monotonic()
        if left <= 0:
            break
        if job["stage"] == "done":
            return
        if job["stage"] == "error":
            raise Unfinished("import_error")
        time.sleep(min(.05, left))
    raise Unfinished("import_timeout")


def _settle(client, case_id, timeout):
    """Read the canvas, as a user does, until its background questions change nothing more: ({question: its last attempt},
    {payment: the question that asks about it}, the attempts a later one of the same question replaced, [(code, whether it was left
    unread) of what did not end])."""
    service, deadline, payments, broken = queue.for_app(client.app), time.monotonic() + timeout, {}, []
    for _ in range(ROUNDS):
        revision = analysis_snapshot.revision(case_id)
        payments |= {int(writer): item.position for item in number_question.candidates(case_id, revision) for writer in item.writers}
        _ok(client.get("/api/graph", params={"case_id": case_id}), "graph")
        if not service.wait_idle(max(0, deadline - time.monotonic())) or time.monotonic() >= deadline:
            broken.append(("questions_timeout", False))
            break
        if analysis_snapshot.revision(case_id) == revision:
            break
    else:
        broken.append(("questions_keep_changing", False))
    every = [{**row, "counts": json.loads(row["counts_json"] or "{}")} for row in db.q_raw(
        "select position,outcome,reason,counts_json from model_attempts where case_id=? and domain=? order by recorded_at,rowid",
        [case_id, number_question.DOMAIN])]
    last = {row["position"]: row for row in every}
    for row in last.values():
        # What the program itself asks again, or could not read to the end, is no answer.
        # A review over its budget did come to its end: on the same input it would be over it again.
        ended = row["outcome"] in ("adopted", "undecided") or row["outcome"] == "over_budget" and row["counts"].get("review_headings")
        if not ended or row["reason"] == number_question.UNREAD:
            broken.append(("question_" + (row["reason"] or row["outcome"]), left_unread(row["reason"], row["counts"])))
    if set(number_question.pending(case_id)) - last.keys():
        broken.append(("question_not_asked", False))
    return last, payments, [row for row in every if row is not last[row["position"]]], broken


def _joined(case_id):
    """The pairs of records that stand as one transfer by this question's answer."""
    from app import mirror_pairs

    standing, found = mirror_pairs._decisions(case_id), []
    for row in db.q_raw("""select decision_id,verdict,json_extract_string(try_cast(basis_json as json),'$.model_proof.claim') claim
            from mirror_decisions where case_id=? and actor='model'""", [case_id]):
        if row["claim"] == number_question.CLAIM and row["verdict"] == "same" and row["decision_id"] in standing:
            found.append(frozenset(standing[row["decision_id"]]["sides"]))
    return found


def _steps(client, case_id, credits, canvas_id):
    """The payments the program follows from each credit, one step. Drawn on ``canvas_id``."""
    found = []
    for flow_id in credits:
        [step] = _ok(client.post("/api/track/bulk", json={"case_id": case_id, "canvas_id": canvas_id, "flow_ids": [flow_id],
                                                          "direction": "target", "x": 5}), "trace")["detail"]
        found.append(tuple(sorted(map(int, step.get("picked_ids") or ()))))
    return found


def _ended(broken, found=None):
    """The end of a case with questions that did not end. Its code is the first one that a tool is not to blame for."""
    codes = [code for code, unread in broken if not unread] or [code for code, _ in broken]
    return Unfinished(codes[0], reasons=[code for code, _ in broken], unread=all(unread for _, unread in broken), found=found)


def answer(client, case_id, case, contents, *, timeout=1800):
    """{"id", "asked", "path", "joined", "routes", "reviewed", "review_path", "attempts", "settled", "earlier"} of one case. ``client`` calls the product's application in
    this process; ``case_id`` is a new, empty case; ``contents``: {file: bytes}.

    ``review_path``: how the review path ended in a held-out run, {"accepts", "reasons", "said_no"}; None where no review was
    asked. ``reviewed``: {"joined", "routes"} as that path alone gives them, only where each question's path gave its yes or the
    review itself said no; any other end is no answer of the review, and its reason stands in ``review_path``. A question whose
    review said no joins nothing, and a step it opened is as it was before the questions."""
    for name in case["files"]:
        _import(client, case_id, name, contents[name], min(timeout, FILE_SECONDS))
    for account in case["books"]:
        _ok(client.post("/api/main-accounts", json={"case_id": case_id, "account": account}), "main_account")
    names = {row["source_id"]: row["filename"] for row in db.q_raw(
        "select source_id,filename from import_sources where case_id=?", [case_id])}
    if sorted(names.values()) != sorted(case["files"]):
        raise Unfinished("files_not_imported")
    # The physical line of each stored record, the heading line included.
    lines = {(row["source_id"], int(row["record_no"])): (names[row["source_id"]], int(row["source_row"])) for row in db.q_raw(
        "select source_id,record_no,source_row from import_records where case_id=?", [case_id])}
    rows, places = {}, {}
    for row in db.q_raw("select source_id,source_row,flow_id from flow_sources where case_id=? order by source_id,source_row", [case_id]):
        place = lines[row["source_id"], int(row["source_row"])]
        rows[place] = int(row["flow_id"])
        places.setdefault(int(row["flow_id"]), []).append(place)
    if not {tuple(credit) for credit in case["credits"]} <= rows.keys():
        raise Unfinished("credit_not_imported")
    credits = [rows[tuple(credit)] for credit in case["credits"]]
    # A canvas of its own, so that the one a user reads is untouched before the questions.
    aside = int(_ok(client.post("/api/canvases/save", json={"case_id": case_id, "name": "before", "snapshot": {}}), "canvas")["canvas_id"])
    before = _steps(client, case_id, credits, aside)
    with measuring(client.app.state.model_runtime):
        attempts, payments, earlier, broken = _settle(client, case_id, timeout)
        try:
            steps, pairs = _steps(client, case_id, credits, 0), _joined(case_id)
        except Exception:
            if not broken:
                raise
            raise _ended(broken) from None
    # A payment is named by its own row in the payer's file: what a step picks are the payer's records.
    named = lambda found: [[list(credit), [list(place) for place in sorted(place for flow_id in step for place in places[flow_id])]]
                           for credit, step in zip(case["credits"], found)]
    joined = lambda found: [[list(place) for place in pair] for pair in sorted(
        sorted(place for flow_id in pair for place in places[flow_id]) for pair in found)]
    counts = {position: row["counts"] for position, row in attempts.items()}
    path = ("review" if any(one.get("review_headings") for one in counts.values())
            else "first" if any(one.get("first_formed") for one in counts.values()) else None)
    # The program settled every place by the import's reading or the heading's words: no answer of a model to count.
    settled = path is None and any(one.get("decided") for one in counts.values())
    reviewed = ended = None
    asked = [one for one in counts.values() if one.get("review_headings")]
    if asked and heading_meaning.HELD_OUT:
        # A review that did not end said nothing of its own.
        silent = [{code.removeprefix("question_") for code, _ in broken} or {"review_unfinished"}
                  for one in asked if "review_path_accepts" not in one]
        if silent and not broken:
            broken.append(("review_unfinished", False))
        asked = [one for one in asked if "review_path_accepts" in one]
        why = silent + [{key[len("review_path_"):] for key, value in one.items() if key.startswith("review_path_") and value == 1} - {"accepts"}
               for one in asked if not one["review_path_accepts"]]
        # A yes of the review that was not written: the reason of the attempt, which is no refusal of the review.
        why += [{row["reason"] or row["outcome"]} for row in attempts.values()
                if row["counts"].get("review_path_accepts") and row["outcome"] != "adopted"]
        ended = {"accepts": not why, "reasons": sorted(set().union(*why)), "said_no": bool(why) and all(one and one <= set(SAID_NO) for one in why)}
    if ended and (ended["accepts"] or ended["said_no"]):
        # A question no review was asked about stands as it does: another computer does not ask one either.
        refused = {pair for pair in pairs for flow_id in pair
                   if (one := counts.get(payments.get(flow_id), {})).get("review_headings") and not one["review_path_accepts"]}
        gone = {flow_id for pair in refused for flow_id in pair}
        alone = [old if gone.intersection(new) else new for old, new in zip(before, steps)]
        reviewed = {"joined": joined(set(pairs) - refused), "routes": named(alone)}
    found = {"id": case["id"], "asked": path in ("first", "review"), "path": path, "joined": joined(pairs), "routes": named(steps), "reviewed": reviewed,
            "review_path": ended, "settled": settled, **{name: [{key: row[key] for key in ("outcome", "reason", "counts")} for row in rows]
                                                             for name, rows in (("attempts", [row for _, row in sorted(attempts.items())]), ("earlier", earlier))}}
    if broken:
        raise _ended(broken, found)
    return found
