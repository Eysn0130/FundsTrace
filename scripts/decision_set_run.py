"""Run a set of 2+1 question cases through the product's own path and write the answers, one line per case.

Not packaged and never run by the product. For the held-out runs and their rehearsal. It reads no truth and
scores nothing: whoever keeps the truth scores the answer file. It prints a case's number and seconds, never
anything of the set.

The path is the product's: a case is created, its files are imported in full, the table is previewed, the import's
decision queue asks, the product's model runtime starts the shipped model server with the shipped parameters and
picks the review model's start by its own rule, and the review runs in the product's review host.

    python scripts/decision_set_run.py import-party|number --set QUESTIONS --out ANSWERS --runtime runtime.json \\
        [--held-out] [--start cpu|vulkan] [--first 1 --last 600] [--data DIR] [--timeout 900]
        [--first-only] [--no-repack] [--device NAME] [--split]
    python scripts/decision_set_run.py import-party|number --looked --held-out --set QUESTIONS --out ANSWERS ...

QUESTIONS is a questions folder as the question-set side writes it:
    questions.jsonl     one line per case, run in this order. Import: {"id", "first": [files], "table": file}.
                        Number question: {"id", "files", "books", "credits"}
    cases/<id>/...      the case's files
    seal.json           every file's SHA-256; checked before the first case, where the file is there

ANSWERS is a folder this run writes into, one folder per run:
    answers.jsonl       what the program gives: one line per finished case, appended when the case is finished
                        and never changed. Import: {"id", "asked", "path", "column"}: whether any model was asked,
                        by which path the case went ("first", "review" or null), and the column (from 1) the
                        program itself took as the other party's account, or null. Number question:
                        {"id", "asked", "path", "joined", "routes"}
    reviewed.jsonl      the review's own answer, in the same format, for every case in which the review was
                        asked, also where the first models had settled it. There from the start of a run
    failed.jsonl        a case that failed (error, timeout, a review that did not finish): {"id", "error"}. It is
                        not in answers.jsonl and is run again by the next start of this command
    details.jsonl       per case, by code only: what each first model answered in each option order, the
                        readings made of them, the review's look and its two answers, the attempts with their
                        reasons and counts, the staged decisions, the start and server build the runtime
                        reports, and the seconds. No heading, no cell and no tool text
    first.jsonl         only with --first-only: per case, the first models' answers and nothing else
    looked.jsonl        only with --looked: per case, what the review itself said about a case the first models'
                        lines stopped: {"id", "yes": true, false or null, "reason"}. Not scored for or against
                        a question type
    looked-details.jsonl  only with --looked: per case, by code only, as details.jsonl

runtime.json is what the desktop hands the backend at start: {"server", "lowMemory", "weights": {role: {"path",
"bytes", "sha256"}}, "review": {"runtime", "node"}}.

A case already in answers.jsonl is skipped, so a run that was stopped (a restart of the computer, a kill) goes on
where it stopped; the case it was in is run again from its beginning. `--first` and `--last` (counted from 1 over
the lines of questions.jsonl) let several computers share a set.

`--held-out` is how an acceptance set is run (docs/decision-acceptance.md): the first gate at the unraised
routing gate, the support lines one allowance lower, and the review asked wherever another computer would send
the question to it, also where the two first models already agree. It sets FUNDS_TRACE_HELD_OUT_RUN for the
program it loads and marks the run's own data folder, the only place where the program honours the setting.

`--start` names the start of the review model the run is made for. `cpu`: the program is told that no display
adapter is usable, so the review runs on the processor on every computer. `vulkan`: the product's own rule must
take the computer's adapter. A case whose review used another start is written to details.jsonl only, with
`start_as_expected: false`; it has no answer line and is run again.

`--first-only` asks the two first models and no review, and writes first.jsonl; with `--no-repack` every model
server is started with that switch, for the differently rounded run of the first models.

`--looked` is a pass of its own, started after the counted part is finished for the range, with the same
`--held-out`, `--start` and runtime. In the product a case whose first models' lines do not stand never reaches the
review. This pass asks the review about every such case all the same, each of them alike, to show how the
review does where the lines would not have helped. It reads answers.jsonl and details.jsonl, runs each of those
cases once more with the one difference that the review is asked beyond the lines, and writes looked.jsonl and
looked-details.jsonl only. The program still refuses what the lines refuse, so the case's answer must come out as
in the counted part; if it does not, the pass stops. It can neither pass nor fail a question type.

`--device` and `--split` are for development only: the first puts the review model on a display adapter the
product would not pick (the Mac's), and the answers then count for no start that ships; the second keeps the
memory small on a computer the product would give all three models at once.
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
# The file that marks a data folder as a held-out run's own: `heading_meaning.HELD_OUT_MARK`, named here because
# the folder is marked before the program is loaded. The run stops if the program knows another name.
HELD_OUT_MARK = "held-out-run"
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
    parser.add_argument("--held-out", action="store_true", help="run as an acceptance set is run")
    parser.add_argument("--start", choices=("cpu", "vulkan"), help="the review model's start this run is made for")
    parser.add_argument("--first-only", action="store_true", help="the two first models only; writes first.jsonl")
    parser.add_argument("--no-repack", action="store_true", help="start every model server with --no-repack")
    parser.add_argument("--data", help="where this run keeps its cases (a new folder inside it); default: a temporary one")
    parser.add_argument("--timeout", type=float, default=900, help="seconds a case's questions may take")
    parser.add_argument("--looked", action="store_true",
                        help="after the counted part: ask the review about every asked case the lines stopped; "
                             "writes looked.jsonl only")
    parser.add_argument("--device", help="development only: a display adapter for the review model")
    parser.add_argument("--split", action="store_true",
                        help="development only: unload the first two models before the review model loads, as the "
                             "product does by itself on a computer with little memory")
    return parser.parse_args()


def _ready(status, first_only=False):
    """Whether the runtime can serve a run: the models, and the review host unless only the first models are
    asked."""
    review = status.get("review") if isinstance(status, dict) else None
    return (isinstance(status, dict) and status.get("state") == "ready"
            and (first_only or isinstance(review, dict) and review.get("state") == "ready"))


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


def _stated(answer):
    """The probabilities a first answer carries, by option, or None where the program keeps none."""
    stated = getattr(answer, "probabilities", None)
    return None if stated is None else dict(stated)


def _number(value):
    """A figure as JSON can hold it: a ratio without bound is written as a word."""
    return value if value is None or abs(value) != float("inf") else ("inf" if value > 0 else "-inf")


def _against(meaning, kind, readings):
    """Whether, by this computer's figures, a first model names another meaning than the allowing one in both
    orders at the dissent line. A held-out run applies no dissent and counts such a place all the same; a sealed
    result lists these places apart, so that a wrong yes the line would hide on this computer stays visible.
    None where the program knows no such line."""
    line = getattr(meaning, "DISSENT", None)
    return None if line is None else bool(meaning.outcome(kind, dict(readings), dissent=line).against)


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
            # Each answer with every option's probability as the model server stated it: they are part of the
            # answer when two runs of the first models are compared, and the support line reads them.
            self.first_requests.append({"order": list(options), "answers": None if answers is None else {
                tag: [answer.choice, answer.confidence, _stated(answer)] for tag, answer in answers.items()}})
            return answers

        def ask(provider, kind, places, active):
            found = kept["ask"](provider, kind, places, active)
            self.readings.append(None if found is None else [
                # Per model: the meaning, the confidence, the support and the ratio over the kind's rival.
                {"readings": {tag: [item.meaning, item.confidence, getattr(item, "support", None),
                                    _number(getattr(item, "ratio", None))] for tag, item in place.items()},
                 "against": _against(self.meaning, kind, place),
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
            # What the review itself said, by the form's own gate, with the place taken as cited and the unit as
            # measured: [whether it is a yes, the reason where it is none].
            said = None if found is None else self.meaning.review_gate(kind, found, measured=True, cited=True)
            self.reviews.append(None if found is None else {
                **found._asdict(), "said": [said.passed, said.reason], "seconds": round(time.monotonic() - began, 1)})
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


class Unfinished(Exception):
    """A case without an answer, for a reason given as a code that holds nothing of the case."""


def import_party(client, app, question, folder, recorder, timeout):
    """One case of the question "is this unread column the other party's account?": (answer, details, the
    review's own answer or None). The files in `first` are imported in full, the table is opened, and the
    program finishes its questions; no column is chosen by hand."""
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
    looked = bool(recorder.looks or recorder.reviews)
    details = {"first_rows": books, "first_requests": recorder.first_requests, "readings": recorder.readings,
               "looks": recorder.looks, "reviews": recorder.reviews, "attempts": attempts, "decisions": decisions,
               "by_rule": bool(by_rule is not None and not decisions)}
    answer = {"asked": asked, "path": "review" if looked else "first" if asked else None,
              "column": taken[0] if taken else None}
    # The review path's own answer, where the review was asked: the wiring counts it for every review that
    # finished (`review_path_accepts`, 1 or 0), also where the first models had settled the case.
    from app.services.decisions import heading_meaning

    reviewed = None
    counted = [(attempt["position"], attempt["counts"]) for attempt in attempts
               if "review_path_accepts" in attempt["counts"]]
    if looked and len(counted) == 1 and counted[0][0][1:].isdigit():
        position, counts = counted[0]
        reviewed, why = review_line(counts, int(position[1:]))
        details["review_path"] = why
    elif looked and getattr(heading_meaning, "HELD_OUT", False):
        # Asked and without a result: the review did not finish. Never a refusal, and never scored.
        raise Unfinished("review_unfinished")
    return answer, details, reviewed


# The reasons with which the review itself said no: it named another meaning, or said it cannot tell.
REVIEW_SAID_NO = ("review_disagree", "review_abstained")


def review_line(counts, column):
    """(the review's own answer for `reviewed.jsonl` or None, what to note in the details) from an attempt's
    counts. The wiring leaves `review_path_accepts`, 1 or 0, for a review that came to its end, and beside a 0
    `review_path_<reason>`.

    A line is written only where the review path gave the answer, or where the review itself said no. A review
    that ended otherwise (a reply the model got wrong, an input over the budget, a look without a result, a yes
    the program's proof refused) gave no answer of its own: it is neither an acceptance nor a refused near-miss,
    so it gets no line and is listed in the details with its reason, where a yes that only the proof stopped
    stays visible."""
    reasons = sorted(key[len("review_path_"):] for key, value in counts.items()
                     if key.startswith("review_path_") and key != "review_path_accepts" and value == 1)
    if counts["review_path_accepts"] == 1:
        return {"asked": True, "path": "review", "column": column}, {"accepts": True, "reasons": reasons}
    said_no = bool(reasons) and all(reason in REVIEW_SAID_NO for reason in reasons)
    return ({"asked": True, "path": "review", "column": None} if said_no else None,
            {"accepts": False, "reasons": reasons, "said_no": said_no})


def number(client, app, question, folder, recorder, timeout):
    """One case of the number question (same transaction and tracing): (answer, details, the review's own
    answer or None). The question's own
    steps are the tracing line's, in `decision_set_number.py` beside this file: import all files into a new case,
    set the books as main accounts, let the program finish its questions, then trace from each listed credit."""
    import decision_set_number

    case = int(client.post("/api/v1/cases", json={"name": f"set-{time.time_ns()}"}).json()["id"])
    contents = {name: (folder / name).read_bytes() for name in question["files"]}
    recorder.clear()
    found = decision_set_number.answer(client, case, question, contents, timeout=timeout)
    details = {"first_requests": recorder.first_requests, "readings": recorder.readings, "looks": recorder.looks,
               "reviews": recorder.reviews, "attempts": found["attempts"]}
    if found["review_path"]:
        details["review_path"] = found["review_path"]
    answer = {name: found[name] for name in ("asked", "path", "joined", "routes")}
    reviewed = found.get("reviewed")
    return answer, details, None if reviewed is None else {
        "asked": True, "path": "review", "joined": reviewed["joined"], "routes": reviewed["routes"]}


# A kind's function takes (client, app, question, folder of the case's files, recorder, timeout) and returns
# (the answer's fields besides "id", as the question-set side reads them; details by code only; the review
# path's own answer in the same fields, or None where the review was not asked). It raises for a case that
# failed, `Unfinished` with a code where it knows why.
KINDS = {"import-party": import_party, "number": number}
# What a case's answer holds besides whether and by which path a model was asked: what the program gives.
GIVEN = {"import-party": ("column",), "number": ("joined", "routes")}


def stopped_by_the_lines(answered, detailed):
    """The ids, in the order of `answered`, of the finished cases in which the first models were asked and the
    review was not: the first models' lines stopped them. `answered` are the lines of answers.jsonl, `detailed`
    those of details.jsonl (a later line for a case is the one that counts)."""
    last = {entry["id"]: entry for entry in detailed}
    return [entry["id"] for entry in answered if entry["id"] in last
            and last[entry["id"]].get("first_requests") and not last[entry["id"]].get("looks")
            and not last[entry["id"]].get("reviews")]


def beyond_the_lines(meaning):
    """(the form's `plan`, a `plan` for the pass after the counted part). The second asks the review about every
    place the first models were asked about, also where their lines do not stand. Nothing else changes: the
    wirings still go by `may_write`, which refuses what the lines refuse, so nothing can be written."""
    kept = meaning.plan

    def plan(kind, readings, first_threshold=None):
        found = kept(kind, readings, first_threshold)
        return found if found.ask_review else found._replace(ask_review=True)

    return kept, plan


def looked_line(looks, reviews):
    """(yes, reason) for looked.jsonl from what the recorder saw of a case's review: True where the review itself
    said yes for every place it was asked about; False where it said no (it named another meaning or said it
    cannot tell); None with the reason where it ended otherwise or was not asked."""
    if any(one is None for one in (*looks, *reviews)):
        return None, "stale"
    broken = [look["reason"] for look in looks if look.get("reason")]
    if broken:
        # A look that ended without an answer is no answer of the review.
        return None, broken[0]
    if not reviews:
        return None, "review_not_asked"
    refused = [review["said"][1] for review in reviews if not review["said"][0]]
    if not refused:
        return True, None
    other = [reason for reason in refused if reason not in REVIEW_SAID_NO]
    return (None, other[0]) if other else (False, refused[0])


def main():
    args = _arguments()
    folder = Path(args.questions)
    questions = [json.loads(line) for line in (folder / "questions.jsonl").read_text("utf-8").splitlines() if line.strip()]
    last = args.last or len(questions)
    if not 1 <= args.first <= last <= len(questions):
        raise SystemExit(f"the set has {len(questions)} cases; --first and --last must lie within them")
    if args.no_repack and not args.first_only:
        raise SystemExit("--no-repack is for the first models' own run: use it with --first-only")
    if args.looked and (not args.held_out or args.first_only or args.device):
        raise SystemExit("--looked follows a held-out run of all three models on a start that ships: use it "
                         "with --held-out, without --first-only and --device")
    checked = _sealed(folder)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    answers, reviewed, failed, details, firsts = (out / name for name in (
        "answers.jsonl", "reviewed.jsonl", "failed.jsonl", "details.jsonl", "first.jsonl"))
    if not args.first_only:
        # Both answer files are there from the start of a run, empty if there is nothing yet.
        answers.touch()
        reviewed.touch()
    done = {entry["id"] for entry in _lines(firsts if args.first_only else answers)}
    looked, looked_details, counted, beyond = out / "looked.jsonl", out / "looked-details.jsonl", {}, set()
    if args.looked:
        # After the counted part, never beside it: every case of the range has its answer.
        wanted = [question["id"] for position, question in enumerate(questions, 1) if args.first <= position <= last]
        missing = [one for one in wanted if one not in done]
        if missing:
            raise SystemExit(f"the counted part is not finished: {len(missing)} of this range not answered; "
                             "nothing was run")
        counted = {entry["id"]: entry for entry in _lines(answers)}
        beyond = set(stopped_by_the_lines([counted[one] for one in wanted], _lines(details)))
        looked.touch()
        done = {entry["id"] for entry in _lines(looked)}
    data = tempfile.mkdtemp(prefix="set-run-", dir=args.data)
    os.environ.update(FUND_DATA_DIR=str(Path(data) / "data"), MPLCONFIGDIR=data)
    os.environ.setdefault("FUNDS_TRACE_LICENSE_SECRET", "synthetic-regression-key-not-for-use")
    if args.held_out:
        os.environ["FUNDS_TRACE_HELD_OUT_RUN"] = "1"
        # The program honours the setting only in a data folder marked as a run's own
        # (`heading_meaning.HELD_OUT_MARK`), so that a held-out run writes nowhere else.
        marked = Path(data) / "data"
        marked.mkdir(parents=True, exist_ok=True)
        (marked / HELD_OUT_MARK).touch()
    else:
        os.environ.pop("FUNDS_TRACE_HELD_OUT_RUN", None)

    from types import MappingProxyType

    from fastapi.testclient import TestClient

    from app.main import app
    from app.services import model_runtime, qwen_device
    from app.services.decisions import heading_meaning, review

    if args.held_out and (getattr(heading_meaning, "HELD_OUT", None) is not True
                          or getattr(heading_meaning, "HELD_OUT_MARK", HELD_OUT_MARK) != HELD_OUT_MARK):
        raise SystemExit("this program knows no held-out setting, or it is a distributed build: nothing was run")
    parameters = {name: list(values) for name, values in model_runtime.PARAMETERS.items()}
    if args.device:
        # Development only. The shipped start of the review model is the processor, or the adapter the product's
        # own rule picks; answers under this start count for neither.
        parameters["recheck"][parameters["recheck"].index("--gpu-layers") + 1] = "999"
        parameters["recheck"][parameters["recheck"].index("--device") + 1] = args.device
    if args.no_repack:
        # The differently rounded run of the first models (docs/decision-acceptance.md): every server with it.
        for name in ("common", "recheck"):
            parameters[name].append("--no-repack")
    if args.device or args.no_repack:
        model_runtime.PARAMETERS = MappingProxyType({name: tuple(values) for name, values in parameters.items()})
    if args.start == "cpu":
        # The program is told that no display adapter is usable: the review then runs on the processor, as on
        # a computer without one, and the runtime names that start in its facts.
        qwen_device.probe = lambda *_, **__: None
    config = json.loads(Path(args.runtime).read_text("utf-8"))
    if args.first_only:
        config.pop("review", None)  # no review host: the two first models answer and nothing follows
    run = {"kind": args.kind, "form": heading_meaning.VERSION, "review": review.REVIEW_VERSION,
           "held_out": args.held_out, "start": args.start, "first_only": args.first_only, "no_repack": args.no_repack,
           "development_device": args.device, "development_split": args.split, "range": [args.first, last]}
    if args.looked:
        run["looked"] = True
        print(f"set of {len(questions)} cases, {args.first} to {last}; the lines stopped {len(beyond)} asked cases, "
              f"{len(beyond & done)} already looked at; "
              f"seal: {'not there' if checked is None else f'{checked} files checked'}", flush=True)
    else:
        print(f"set of {len(questions)} cases, {args.first} to {last}; {len(done)} already answered; "
              f"seal: {'not there' if checked is None else f'{checked} files checked'}", flush=True)
    elsewhere = 0
    kept_plan, plan_beyond = beyond_the_lines(heading_meaning)
    with TestClient(app, raise_server_exceptions=False) as client:
        runtime = app.state.model_runtime = model_runtime.from_bootstrap(config)
        if args.split:
            runtime._split = True
        try:
            status = runtime.status()
            print("runtime", status, flush=True)
            if not _ready(status, args.first_only):
                # A run with a model or the review host missing would answer the easy cases and fail the rest
                # one after another.
                raise SystemExit("the models or the review host are not ready: nothing was run")
            with Recorder() as recorder:
                if args.looked:
                    heading_meaning.plan = plan_beyond
                for position, question in enumerate(questions, 1):
                    if not args.first <= position <= last or question["id"] in done:
                        continue
                    if args.looked and question["id"] not in beyond:
                        continue
                    began, error = time.monotonic(), None
                    try:
                        answer, more, review_answer = KINDS[args.kind](
                            client, app, question, folder / "cases" / str(question["id"]), recorder, args.timeout)
                    except Exception as raised:  # noqa: BLE001 - listed as failed, run again by the next start
                        error = raised
                    seconds = round(time.monotonic() - began, 1)
                    try:
                        facts = runtime.facts()
                    except Exception:  # noqa: BLE001
                        facts = {}
                    start = {key: facts[key] for key in START_KEYS if key in facts}
                    if args.looked:
                        # What the review itself said, and nothing of the counted files. A case that broke is
                        # written with no answer: this pass counts for nothing and is not repeated for it.
                        if error is None:
                            given = [name for name in GIVEN[args.kind] if answer.get(name) != counted[question["id"]].get(name)]
                            if given:
                                # The program gave another answer than in the counted part: the pass changed
                                # more than whom it asks, and nothing of it can be trusted.
                                raise SystemExit(f"case {position}: beyond the lines the program gave another answer "
                                                 "than in the counted part; the pass is stopped")
                            yes, reason = looked_line(recorder.looks, recorder.reviews)
                            if args.start and (start.get("backend") != args.start):
                                # Not the start this run is made for: what the review said there is not written.
                                yes, reason = None, "another_start"
                        else:
                            yes, reason = None, (str(error) if type(error).__name__ == "Unfinished" else type(error).__name__)
                        _write(looked_details, {"id": question["id"], "number": position, "looks": recorder.looks,
                                                "reviews": recorder.reviews, "readings": recorder.readings,
                                                "start": start, "run": run, "seconds": seconds})
                        _write(looked, {"id": question["id"], "yes": yes, "reason": reason})
                        print(f"{position}/{len(questions)} looked {seconds}s", flush=True)
                        continue
                    if args.first_only:
                        # What the two first models answered, whatever the program did with it afterwards.
                        _write(firsts, {"id": question["id"], "first_requests": recorder.first_requests,
                                        "readings": recorder.readings, "start": start, "run": run, "seconds": seconds})
                        print(f"{position}/{len(questions)} {seconds}s", flush=True)
                        continue
                    if error is not None:
                        # A kind's own "unfinished" carries a code that holds nothing of the case; any other
                        # error is listed by its kind alone.
                        code = str(error) if type(error).__name__ == "Unfinished" else None
                        _write(failed, {"id": question["id"], "error": type(error).__name__,
                                        **({"code": code} if code else {}), "seconds": seconds})
                        print(f"{position}/{len(questions)} failed ({type(error).__name__})", flush=True)
                        continue
                    detail = {"id": question["id"], "number": position, **more, "start": start, "run": run, "seconds": seconds}
                    if args.start:
                        detail["start_as_expected"] = start.get("backend") == args.start and not args.device
                    # The details first: an answer line is never without them, and a stop between the lines
                    # leaves a case that is simply run again (a second details line for it is the later one).
                    _write(details, detail)
                    if not detail.get("start_as_expected", True):
                        # Not an answer of the start this run is made for: in the details only, and run again.
                        elsewhere += 1
                        print(f"{position}/{len(questions)} {seconds}s (another start than expected: not answered)", flush=True)
                        continue
                    if review_answer is not None:
                        _write(reviewed, {"id": question["id"], **review_answer})
                    _write(answers, {"id": question["id"], **answer})
                    print(f"{position}/{len(questions)} {seconds}s", flush=True)
        finally:
            from app.services.decisions import import_queue

            heading_meaning.plan = kept_plan
            import_queue.settle(app, 60)
            queue = getattr(app.state, "decision_queue", None)
            if queue is not None:
                queue.close()
            runtime.close()
    if args.looked:
        print(f"END; {len(beyond - {entry['id'] for entry in _lines(looked)})} of the {len(beyond)} cases the lines "
              "stopped not looked at", flush=True)
        return
    wanted = {question["id"] for position, question in enumerate(questions, 1) if args.first <= position <= last}
    left = len(wanted - {entry["id"] for entry in _lines(firsts if args.first_only else answers)})
    print(f"END; {left} of this range not answered"
          + (f", {elsewhere} of them on another start than expected" if elsewhere else "")
          + (" (start again to run them)" if left else ""), flush=True)


if __name__ == "__main__":
    main()
