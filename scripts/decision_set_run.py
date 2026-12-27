"""Run a set of 2+1 question cases through the product's own path and write the answers, one line per case.

Not packaged and never run by the product. For the held-out runs and their rehearsal. It reads no truth and
scores nothing: whoever keeps the truth scores the answer file. It prints a case's number and seconds, never
anything of the set.

The path is the product's: a case is created, its files are imported in full, the table is previewed, the import's
decision queue asks, the product's model runtime starts the shipped model server with the shipped parameters and
picks the review model's start by its own rule, and the review runs in the product's review host.

    python scripts/decision_set_run.py import-party|number --set QUESTIONS --out ANSWERS --runtime runtime.json \\
        [--first 1 --last 600] [--expect vulkan|cpu] [--data DIR] [--timeout 900] [--device NAME]

QUESTIONS is a questions folder as the question-set side writes it:
    questions.jsonl     one line per case, run in this order. Import: {"id", "first": [files], "table": file}.
                        Number question: {"id", "files", "books", "credits"}
    cases/<id>/...      the case's files
    seal.json           every file's SHA-256; checked before the first case, where the file is there

ANSWERS is a folder this run writes into:
    answers.jsonl       one line per finished case, appended when the case is finished and never changed.
                        Import: {"id", "asked", "column"}: whether any model was asked, and the column (from 1)
                        the program itself took as the other party's account, or null. Number question:
                        {"id", "asked", "path", "joined", "routes"}
    failed.jsonl        a case that failed (error, timeout) or whose review used another start than `--expect`
                        names: {"id", "error"}. It is not in answers.jsonl and is run again by the next start of
                        this command
    details.jsonl       per finished case, by code only: what each first model answered in each option order, the
                        readings made of them, the review's look and its two answers, the attempts with their
                        reasons and counts, the staged decisions, the start and server build the runtime
                        reports, and the seconds. No heading, no cell and no tool text

runtime.json is what the desktop hands the backend at start: {"server", "lowMemory", "weights": {role: {"path",
"bytes", "sha256"}}, "review": {"runtime", "node"}}.

A case already in answers.jsonl is skipped, so a run that was stopped (a restart of the computer, a kill) goes on
where it stopped; the case it was in is run again from its beginning. `--first` and `--last` (counted from 1 over
the lines of questions.jsonl) let several computers share a set. `--expect` names the start the run is made for:
a case whose review used another one is marked `start_as_expected: false` in details.jsonl, gets no answer line
and is listed as failed, to be run again. `--device` and `--split` are for development only: the first puts the review model on a
display adapter the product would not pick (the Mac's), and the answers then count for no start that ships; the
second keeps the memory small on a computer the product would give all three models at once.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
START_KEYS = ("backend", "device", "offload_layers", "build", "server_build", "parameters_sha256",
              "first_parameters_sha256", "threads", "qwen_threads", "answers_differ")


def _arguments():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("kind", choices=sorted(KINDS))
    parser.add_argument("--set", required=True, dest="questions", help="the questions folder")
    parser.add_argument("--out", required=True, help="the folder for answers.jsonl, failed.jsonl and details.jsonl")
    parser.add_argument("--runtime", required=True, help="the model runtime's start configuration (JSON)")
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--last", type=int, default=0, help="0: to the end of the set")
    parser.add_argument("--expect", choices=("vulkan", "cpu"), help="the start this run is made for")
    parser.add_argument("--data", help="where this run keeps its cases (a new folder inside it); default: a temporary one")
    parser.add_argument("--timeout", type=float, default=900, help="seconds a case's questions may take")
    parser.add_argument("--device", help="development only: a display adapter for the review model")
    parser.add_argument("--split", action="store_true",
                        help="development only: unload the first two models before the review model loads, as the "
                             "product does by itself on a computer with little memory")
    return parser.parse_args()


def _lines(path):
    """The whole lines of a JSON-lines file. A last line cut by a stop is not one."""
    found = []
    if path.exists():
        for line in path.read_text("utf-8").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and "id" in entry:
                found.append(entry)
    return found


def _write(path, entry):
    """One whole line, on the disk before the next case begins."""
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        out.flush()
        os.fsync(out.fileno())


def _sealed(folder):
    """Check the set's files against seal.json where it is there: how many were checked. A file that is missing
    or differs stops the run before any case. The seal may be {path: sha256}, {"files": that}, or a list of
    {"path", "sha256"}; paths are relative to the questions folder."""
    seal = folder / "seal.json"
    if not seal.is_file():
        return None
    listed = json.loads(seal.read_text("utf-8"))
    listed = listed.get("files", listed) if isinstance(listed, dict) else listed
    pairs = (listed.items() if isinstance(listed, dict)
             else [(item["path"], item["sha256"]) for item in listed])
    checked = 0
    for name, digest in pairs:
        path = folder / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != str(digest).lower():
            raise SystemExit(f"seal.json: file {checked + 1} of the list is missing or differs; nothing was run")
        checked += 1
    return checked


class Recorder:
    """What the two first models and the review model answered while a case's question was asked. It wraps the
    shared functions of `heading_meaning` and changes nothing they do or return."""

    def __init__(self):
        from app.services import desktop_model_trial as native
        from app.services.decisions import heading_meaning

        self.native, self.meaning = native, heading_meaning
        self.kept = {name: getattr(heading_meaning, name) for name in ("ask", "look", "ask_review")}
        self.kept_first = native.first_answers
        self.clear()

    def clear(self):
        self.first_requests, self.readings, self.looks, self.reviews = [], [], [], []

    def __enter__(self):
        kept, first_answers = self.kept, self.kept_first

        def recording_first(provider, material, question, options, active):
            answers = first_answers(provider, material, question, options, active)
            self.first_requests.append({"order": list(options), "answers": None if answers is None else {
                tag: [answer.choice, answer.confidence] for tag, answer in answers.items()}})
            return answers

        def ask(provider, kind, places, active):
            found = kept["ask"](provider, kind, places, active)
            self.readings.append(None if found is None else [
                {"readings": {tag: [item.meaning, item.confidence] for tag, item in place.items()},
                 "requests": list(place.digests)} for place in found])
            return found

        def look(provider, kind, heading, fact, decision, tools, schemas, binding, active, **more):
            began = time.monotonic()
            found = kept["look"](provider, kind, heading, fact, decision, tools, schemas, binding, active, **more)
            result = getattr(found, "result", None)
            self.looks.append(None if found is None else {
                "answer": found.answer, "reason": found.reason, "results_received": len(found.facts),
                "stage": getattr(result, "stage", None), "counts": getattr(result, "counts", None),
                "seconds": round(time.monotonic() - began, 1)})
            return found

        def ask_review(provider, kind, heading, fact, active, **more):
            began = time.monotonic()
            found = kept["ask_review"](provider, kind, heading, fact, active, **more)
            self.reviews.append(None if found is None else {**found._asdict(), "seconds": round(time.monotonic() - began, 1)})
            return found

        self.native.first_answers = recording_first
        self.meaning.ask, self.meaning.look, self.meaning.ask_review = ask, look, ask_review
        return self

    def __exit__(self, *_):
        self.native.first_answers = self.kept_first
        for name, function in self.kept.items():
            setattr(self.meaning, name, function)


def _job(client, case, view, timeout=600):
    """Import a previewed file in full, as the import dialog does."""
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
            "ready_revision": (view.get("ready_evidence") or view["layout_review"])["revision"]}
    response = client.post(base + "/commit", json=body)
    if response.status_code != 200:
        return {"stage": "refused", "code": response.status_code}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(base).json()
        if job["stage"] in ("done", "error"):
            return job
        time.sleep(.05)
    return {"stage": "timeout"}


def _preview(client, case, path):
    response = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (path.name, path.read_bytes())})
    return response.json() if response.status_code == 200 else {"code": response.status_code}


def import_party(client, app, question, folder, recorder, timeout):
    """One case of the question "is this unread column the other party's account?": (answer, details). The
    files in `first` are imported in full, the table is opened, and the program finishes its questions; no
    column is chosen by hand."""
    from app import db
    from app.services.decisions import import_queue

    case = int(client.post("/api/v1/cases", json={"name": f"set-{time.time_ns()}"}).json()["id"])
    books = []
    for name in question["first"]:
        view = _preview(client, case, folder / name)
        job = _job(client, case, view) if "import_id" in view else {"stage": "preview_refused", "code": view.get("code")}
        if job["stage"] != "done":
            raise RuntimeError(f"a first file was not imported: {job['stage']}")
        books.append((job.get("result") or {}).get("ok"))
    if not import_queue.settle(app, timeout):
        raise TimeoutError("the questions of the first files did not finish")
    recorder.clear()
    view = _preview(client, case, folder / question["table"])
    if "import_id" not in view:
        raise RuntimeError(f"the table could not be opened: {view.get('code')}")
    if not import_queue.settle(app, timeout):
        raise TimeoutError("the table's questions did not finish")
    attempts = [{"position": row["position"].split(":")[-1], "outcome": row["outcome"], "reason": row["reason"],
                 "gate_passed": row["gate_passed"], "runtime_revision": row["runtime_revision"],
                 "counts": json.loads(row["counts_json"] or "{}")}
                for row in db.q_raw("select position, outcome, reason, gate_passed, runtime_revision, counts_json "
                                    "from model_attempts where case_id=? order by position", [case])]
    revision = (view.get("ready_evidence") or {}).get("revision")
    staged = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions", params={"revision": revision})
    if staged.status_code != 200:
        raise RuntimeError(f"the table's decisions could not be read: {staged.status_code}")
    decisions = [{"field": item.get("field"), "column": item.get("column"), "admission": item.get("admission"),
                  "basis": item.get("basis"), "proof": (item.get("proof") or {}).get("kind"),
                  "agreement": (item.get("agreement") or {}).get("reason"),
                  "review": (item.get("review") or {}).get("choice") if isinstance(item.get("review"), dict) else item.get("review"),
                  "first": [[first.get("model"), first.get("choice"), first.get("confidence_bucket")]
                            for first in item.get("first") or ()]}
                 for item in (staged.json().get("decisions") or [])]
    # The column the program itself took as the other party's account: by a model question (the staged decision,
    # whether written at once or held for the unit's measurement), else by rule (the preview's own mapping).
    taken = sorted({item["column"] for item in decisions if item["field"] == "counter_account"})
    if len(taken) > 1:
        raise RuntimeError("two columns were taken as the other party's account")
    by_rule = (view.get("mapping") or {}).get("counter_account")
    columns = list(view.get("columns") or ())
    if not taken and by_rule is not None and columns.count(by_rule) == 1:
        taken = [columns.index(by_rule) + 1]
    asked = bool(recorder.first_requests or recorder.looks or recorder.reviews)
    details = {"first_rows": books, "first_requests": recorder.first_requests, "readings": recorder.readings,
               "looks": recorder.looks, "reviews": recorder.reviews, "attempts": attempts, "decisions": decisions,
               "by_rule": bool(by_rule is not None and not decisions)}
    return {"asked": asked, "column": taken[0] if taken else None}, details


def number(client, app, question, folder, recorder, timeout):
    """One case of the number question (same transaction and tracing): (answer, details). The question's own
    steps are the tracing line's, in `decision_set_number.py` beside this file: import all files into a new case,
    set the books as main accounts, let the program finish its questions, then trace from each listed credit."""
    import decision_set_number

    case = int(client.post("/api/v1/cases", json={"name": f"set-{time.time_ns()}"}).json()["id"])
    contents = {name: (folder / name).read_bytes() for name in question["files"]}
    recorder.clear()
    found = decision_set_number.answer(client, case, question, contents, timeout=timeout)
    details = {"first_requests": recorder.first_requests, "readings": recorder.readings, "looks": recorder.looks,
               "reviews": recorder.reviews}
    return {name: found[name] for name in ("asked", "path", "joined", "routes")}, details


# A kind's function takes (client, app, question, folder of the case's files, recorder, timeout) and returns
# (the answer's fields besides "id", as the question-set side reads them; details by code only). It raises for a
# case that failed.
KINDS = {"import-party": import_party, "number": number}


def main():
    args = _arguments()
    folder = Path(args.questions)
    questions = [json.loads(line) for line in (folder / "questions.jsonl").read_text("utf-8").splitlines() if line.strip()]
    last = args.last or len(questions)
    if not 1 <= args.first <= last <= len(questions):
        raise SystemExit(f"the set has {len(questions)} cases; --first and --last must lie within them")
    checked = _sealed(folder)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    answers, failed, details = out / "answers.jsonl", out / "failed.jsonl", out / "details.jsonl"
    done = {entry["id"] for entry in _lines(answers)}
    data = tempfile.mkdtemp(prefix="set-run-", dir=args.data)
    os.environ.update(FUND_DATA_DIR=str(Path(data) / "data"), MPLCONFIGDIR=data)
    os.environ.setdefault("FUNDS_TRACE_LICENSE_SECRET", "synthetic-regression-key-not-for-use")

    from fastapi.testclient import TestClient

    from app.main import app
    from app.services import model_runtime
    from app.services.decisions import heading_meaning, review

    if args.device:
        # Development only. The shipped start of the review model is the processor, or the adapter the product's
        # own rule picks; answers under this start count for neither.
        from types import MappingProxyType

        recheck = list(model_runtime.PARAMETERS["recheck"])
        recheck[recheck.index("--gpu-layers") + 1] = "999"
        recheck[recheck.index("--device") + 1] = args.device
        model_runtime.PARAMETERS = MappingProxyType({**model_runtime.PARAMETERS, "recheck": tuple(recheck)})
    config = json.loads(Path(args.runtime).read_text("utf-8"))
    run = {"kind": args.kind, "form": heading_meaning.VERSION, "review": review.REVIEW_VERSION,
           "expect": args.expect, "development_device": args.device, "development_split": args.split,
           "range": [args.first, last]}
    print(f"set of {len(questions)} cases, {args.first} to {last}; {len(done)} already answered; "
          f"seal: {'not there' if checked is None else f'{checked} files checked'}", flush=True)
    with TestClient(app, raise_server_exceptions=False) as client:
        runtime = app.state.model_runtime = model_runtime.from_bootstrap(config)
        if args.split:
            runtime._split = True
        try:
            status = runtime.status()
            print("runtime", status, flush=True)
            # Every case that needs the review would fail, one after the other, and the others would count.
            if status["state"] != "ready" or status["review"]["state"] != "ready":
                raise SystemExit("the models or the review host are not ready; nothing was run")
            with Recorder() as recorder:
                for position, question in enumerate(questions, 1):
                    if not args.first <= position <= last or question["id"] in done:
                        continue
                    began = time.monotonic()
                    try:
                        answer, more = KINDS[args.kind](client, app, question, folder / "cases" / str(question["id"]),
                                                        recorder, args.timeout)
                    except Exception as error:  # noqa: BLE001 - listed as failed, run again by the next start
                        # A kind's own "unfinished" carries a code that holds nothing of the case; any other
                        # error is listed by its kind alone.
                        code = str(error) if type(error).__name__ == "Unfinished" else None
                        _write(failed, {"id": question["id"], "error": type(error).__name__,
                                        **({"code": code} if code else {}),
                                        "seconds": round(time.monotonic() - began, 1)})
                        print(f"{position}/{len(questions)} failed ({type(error).__name__})", flush=True)
                        continue
                    try:
                        facts = runtime.facts()
                    except Exception:  # noqa: BLE001
                        facts = {}
                    start = {key: facts[key] for key in START_KEYS if key in facts}
                    seconds = round(time.monotonic() - began, 1)
                    detail = {"id": question["id"], "number": position, **more, "start": start, "run": run, "seconds": seconds}
                    if args.expect:
                        detail["start_as_expected"] = start.get("backend") == args.expect and not args.device
                    # The details first: an answer line is never without them, and a stop between the two lines
                    # leaves a case that is simply run again (a second details line for it is the later one).
                    _write(details, detail)
                    if not detail.get("start_as_expected", True):
                        # Not an answer of the start this run is made for: not scored, listed, and run again.
                        _write(failed, {"id": question["id"], "error": "start_not_expected", "seconds": seconds})
                        print(f"{position}/{len(questions)} {seconds}s (another start than expected: not answered)", flush=True)
                        continue
                    _write(answers, {"id": question["id"], **answer})
                    print(f"{position}/{len(questions)} {seconds}s", flush=True)
        finally:
            from app.services.decisions import import_queue

            import_queue.settle(app, 60)
            queue = getattr(app.state, "decision_queue", None)
            if queue is not None:
                queue.close()
            runtime.close()
    left = len([q for n, q in enumerate(questions, 1) if args.first <= n <= last]) - len(
        {entry["id"] for entry in _lines(answers)} & {q["id"] for n, q in enumerate(questions, 1) if args.first <= n <= last})
    print(f"END; {left} of this range not answered" + (" (see failed.jsonl; start again to run them)" if left else ""), flush=True)


if __name__ == "__main__":
    main()
