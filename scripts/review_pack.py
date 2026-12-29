"""One call that asks the review model a small set of invented questions through the real review host.

Development only: not packaged, never run by the product, reads no sealed set and no real file. The review runs as in
the product: the shipped model server and parameters, the review host with its gate, tools and procedures. The two first
judges are not loaded. Their answers are played by this script, so that the review meets judges that are right, split and
wrong together.

    python scripts/review_pack.py --set FOLDER --out FOLDER --runtime runtime.json [--part table|column] [--only ID,ID]

FOLDER of --set holds questions.jsonl (and files/ for the column part). One line per question:
    table   {"part": "table", "id", "rows": {row: {column: text}}, "column", "heading", "truth", "about"}: what does this money
            heading say (`table_review`)? Asked twice, once per option order. The judges aren't shown to this review, so
            one answer stands for every way they may have answered; `summary` counts it against each.
    column  {"part": "column", "id", "file", "truth", "judges": {name: [first, second]}}: a file whose table leaves one column
            open, through the ordinary upload and its queue. Each entry of "judges" is a run of its own; an answer may be
            [answer, confidence]. "answer" is what the review handed in, None where the program didn't ask it.

--out gets answers.jsonl (one line per finished run, wrong and unresolved ones included), trace/ (every turn and tool result) and run.json (commit, versions,
model digests, set digest). A run that is there already is skipped, so a stopped call goes on with the same command.
"""
import argparse
from collections import Counter
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
JUDGES = ("d1-2b", "d3-nano")
CONFIDENT = 0.97


def _write(path, entry):
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str) + "\n")
        out.flush()
        os.fsync(out.fileno())


def _read(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()] if path.exists() else []


class Judges:
    """A loopback server that answers as the two first models would, with the answers it was told to give."""

    def __init__(self):
        judges = self
        self.answers, self.asked = {}, []

        def handler(tag):
            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *_args):
                    pass

                def do_POST(self):
                    asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    [question] = asked["questions"].values()
                    options = list(question["criteria"])
                    said, sure = judges.answers[tag] if isinstance(judges.answers[tag], list) else (judges.answers[tag], CONFIDENT)
                    said = said if said in options else "NONE"
                    judges.asked.append([tag, options, said, sure])
                    rest = (1 - sure) / max(1, len(options) - 1)
                    body = json.dumps({"usage": {"input_tokens": 1, "output_tokens": 0}, "answers": {"choice": {
                        "type": "choice", "choice": said, "confidence": sure,
                        "probabilities": {code: sure if code == said else rest for code in options}}}}).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
            return Handler

        self.servers = {tag: ThreadingHTTPServer(("127.0.0.1", 0), handler(tag)) for tag in JUDGES}
        for server in self.servers.values():
            Thread(target=server.serve_forever, daemon=True).start()

    def play(self, runtime):
        """The runtime serves the judges from here and everything else as it is."""
        ensure, check = runtime._ensure, runtime._check_answers
        ports = {tag: server.server_address[1] for tag, server in self.servers.items()}
        runtime._ensure = lambda role, *more, **named: ports[role] if role in ports else ensure(role, *more, **named)
        runtime._check_answers = lambda role, *more: None if role in ports else check(role, *more)

    def close(self):
        for server in self.servers.values():
            server.shutdown()


def table(runtime, question, order, case, trace):
    """One look at one money heading, in a unit of work of its own."""
    from app.services.decisions import gates, queue, table_review, table_shape
    from app.services.desktop_model_trial import FormedFirst

    rows = {int(row): {int(column): text for column, text in cells.items()} for row, cells in question["rows"].items()}
    shape = table_shape.read(rows)
    decision = queue.Decision(gates.Gate(False, None, "first_disagree"), FormedFirst({}), {}, sha256(b"").hexdigest())
    with runtime.lease(("qwen35-9b",)) as provider:
        provider.begin_decision()  # The unit's clock of the product's queue; without it every unit ends after 60 seconds.
        found = table_review.look(provider, shape, rows, question["column"], decision, {"case_id": case}, lambda: True, order=order, trace=trace)
    if found is None:
        return {"answer": None, "reason": "not_asked"}
    result, refused = found
    return {"answer": result.answer, "refused": refused, "reason": result.reason, "stage": result.stage,
            "basis": list(result.verdict.basis) if result.verdict else [], "counts": result.counts}


def column(client, app, question, folder, judges, played, traces):
    """One file through the upload and the queue, the judges answering as `played`."""
    from app import db
    from app.services.decisions import import_queue

    case = int(client.post("/api/v1/cases", json={"name": f"pack-{time.time_ns()}"}).json()["id"])
    judges.answers, judges.asked = dict(zip(JUDGES, played)), []
    path, before = folder / "files" / question["file"], set(traces.iterdir())
    view = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (path.name, path.read_bytes())}).json()
    ended = import_queue.settle(app, 1800)
    revision = (view.get("ready_evidence") or {}).get("revision")
    attempts = [{**row, "counts_json": json.loads(row["counts_json"] or "{}")} for row in db.q_raw(
        "select position, outcome, reason, gate_passed, counts_json from model_attempts where case_id=? order by recorded_at, rowid", [case])]
    found = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions", params={"revision": revision})
    staged = found.json().get("decisions", []) if found.status_code == 200 else []
    # The attempt keeps codes only. What the review handed in stands at the end of its own trace.
    ends = [json.loads(path.read_text("utf-8").splitlines()[-1]) for path in sorted(set(traces.iterdir()) - before)]
    said = next((end.get("answer") for end in reversed(ends)), None)
    return {"answer": said, "reason": None if ended else "questions_timeout", "asked_review": bool(ends) or any(row["counts_json"].get("review_asked") for row in attempts), "asked": judges.asked, "attempts": attempts,
            "decisions": [{key: item.get(key) for key in ("field", "column", "admission", "basis", "review", "first")} for item in staged]}


def _fits(truth):
    return (truth,) if isinstance(truth, str) else tuple(truth)


def summary(answers):
    """Counts over the full denominator, for the table part per way the judges may have answered."""
    lines = []
    looks = {}
    for entry in answers:
        if entry["part"] == "table":
            looks.setdefault((entry["id"], entry["heading"]), {})[entry["run"]] = entry
    grades = Counter()
    for (name, heading), orders in sorted(looks.items()):
        said = {entry["answer"] if not entry.get("refused") else "REFUSED" for entry in orders.values()}
        truth = next(iter(orders.values()))["truth"]
        one = said.pop() if len(orders) == 2 and len(said) == 1 else "ORDER" if len(orders) == 2 else "UNFINISHED"
        grade = ("right" if one in _fits(truth) else "wrong" if one not in ("OPEN", "ORDER", "REFUSED", "UNFINISHED", None) else "unresolved")
        grades[grade] += 1
        each = ", ".join(f"{run} {entry['answer']}" + (f" (refused: {entry['refused']})" if entry.get("refused") else "") +
                         ("" if entry["answer"] else f" ({entry.get('stage') or entry.get('reason')})") for run, entry in sorted(orders.items()))
        lines.append(f"{name} {heading}: truth {truth}, review {one}: {grade} [{each}]")
    if looks:
        held = sum(bool(entry.get("refused")) and entry["answer"] in _fits(entry["truth"]) for orders in looks.values() for entry in orders.values())
        single = sum(not entry.get("refused") and entry["answer"] not in (None, "OPEN") and entry["answer"] not in _fits(entry["truth"])
                     for orders in looks.values() for entry in orders.values())
        lines += [f"right answers the program refused: {held}", f"single looks with a wrong answer the program let through: {single}"]
        lines.append(f"table: {len(looks)} questions, {dict(grades)}. The review is not shown the judges: right means that split judges are settled "
                     "and judges wrong together are contradicted; wrong means that right judges are contradicted.")
    runs = [entry for entry in answers if entry["part"] == "column"]
    for entry in runs:
        lines.append(f"{entry['id']} judges {entry['run']}: truth {entry['truth']}, review "
                     f"{entry['answer'] if entry.get('asked_review') else 'not asked'}, "
                     f"{[(one['outcome'], one['reason']) for one in entry.get('attempts', [])]}")
    if runs:
        lines.append(f"column: {len(runs)} runs, " + str(dict(Counter(
            (entry["run"], "not asked" if not entry.get("asked_review") else "right" if entry["answer"] == entry["truth"] else "none" if entry["answer"] in (None, "NONE") else "wrong") for entry in runs))))
    return "\n".join(lines)


def _end(out, answers):
    text = summary(_read(answers))
    (out / "summary.txt").write_text(text + "\n", "utf-8")
    print(text, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--set", required=True, dest="questions")
    parser.add_argument("--out", required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--part", choices=("table", "column"))
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    folder, out = Path(args.questions).resolve(), Path(args.out).resolve()
    trace_dir = out / "trace"
    trace_dir.mkdir(parents=True, exist_ok=True)
    only = set(filter(None, args.only.split(",")))
    questions = [one for one in _read(folder / "questions.jsonl")
                 if (not args.part or one["part"] == args.part) and (not only or one["id"] in only)]
    answers = out / "answers.jsonl"
    done = {(entry["part"], entry["id"], entry.get("heading"), entry["run"]) for entry in _read(answers)}
    left = [(question, run) for question in questions for run in (("forward", "backward") if question["part"] == "table" else question["judges"])
            if (question["part"], question["id"], question.get("heading"), run) not in done]
    if not left:
        return _end(out, answers)
    data = tempfile.mkdtemp(prefix="review-pack-")
    os.environ.update(FUND_DATA_DIR=str(Path(data) / "data"), MPLCONFIGDIR=data, FUNDS_TRACE_REVIEW_TRACE_DIR=str(trace_dir))
    os.environ.setdefault("FUNDS_TRACE_LICENSE_SECRET", "synthetic-regression-key-not-for-use")
    os.environ.pop("FUNDS_TRACE_HELD_OUT_RUN", None)

    from fastapi.testclient import TestClient

    from app.main import app
    from app.services import model_runtime
    from app.services.decisions import import_columns, import_queue, review, review_trace, table_review

    config = json.loads(Path(args.runtime).read_text("utf-8"))
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    changed = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True).stdout
    setting = {"commit": commit, "changed_files": len(changed.splitlines()), "table_question": table_review.VERSION, "column_question": import_columns.MATERIAL_VERSION,
               "review": review.REVIEW_VERSION, "models": {role: one["sha256"] for role, one in sorted(config["weights"].items())},
               "set": sha256((folder / "questions.jsonl").read_bytes()).hexdigest()}
    if (out / "run.json").exists() and json.loads((out / "run.json").read_text("utf-8"))["setting"] != setting:
        raise SystemExit("this folder was run with another program, model or set: start in a new folder")
    judges = Judges()
    with TestClient(app, raise_server_exceptions=False) as client:
        runtime = app.state.model_runtime = model_runtime.from_bootstrap(config)
        try:
            status = runtime.status()
            print("runtime", status, flush=True)
            if status.get("state") != "ready" or (status.get("review") or {}).get("state") != "ready":
                raise SystemExit("the models or the review host are not ready: nothing was run")
            judges.play(runtime)
            case = int(client.post("/api/v1/cases", json={"name": "pack"}).json()["id"])
            stated = {"setting": setting, "review_host": type(runtime._host).__name__}
            (out / "run.json").write_text(json.dumps(stated, ensure_ascii=False, indent=1), "utf-8")
            for question, run in left:
                began = time.monotonic()
                try:
                    if question["part"] == "table":
                        found = table(runtime, question, run, case, review_trace.sink("pack", lambda: True))
                    else:
                        found = column(client, app, question, folder, judges, question["judges"][run], trace_dir)
                except Exception as raised:  # noqa: BLE001 - kept in the denominator with its kind
                    found = {"answer": None, "reason": f"{type(raised).__name__}: {raised}"}
                _write(answers, {"part": question["part"], "id": question["id"], "heading": question.get("heading"), "run": run,
                                 "truth": question["truth"], **found, "seconds": round(time.monotonic() - began, 1)})
                print(question["id"], question.get("heading") or "", run, found["answer"], found.get("reason"),
                      f"{time.monotonic() - began:.0f}s", flush=True)
            (out / "run.json").write_text(json.dumps({**stated, "facts": runtime.facts()}, ensure_ascii=False, indent=1, default=str), "utf-8")
        finally:
            import_queue.settle(app, 60)
            queue = getattr(app.state, "decision_queue", None)
            if queue is not None:
                queue.close()
            runtime.close()
            judges.close()
    _end(out, answers)


if __name__ == "__main__":
    main()
