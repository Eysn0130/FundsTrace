"""Replay the 2+1 review of chosen questions through the product's own path, for maintenance and local audit.

Not packaged and never run by the product. Each run copies a frozen data root, starts the owned desktop
backend on the copy with the model runtime the installed application hands it, opens every question's
card the way the canvas does, waits for its pair and trace checks to end, stops the backend and reads
the receipts the product recorded (``model_attempts``). Nothing outside the copy is written but the
report. The same question set can be replayed on two checkouts (one factor changed) and the two
reports compared question by question.

Run it only where the material is authorised (the maintainer's machine or an approved acceptance host)
and keep the snapshot, the copy, the truth file and the report there: flow ids and reason codes are
not case values, but the report belongs with the case. The report holds ids, codes, states and counts
only, never cell text, model replies or tool findings.

    .venv/bin/python scripts/review_replay.py run --snapshot /lab/snap/data --work /lab/runs/r1 \\
        --questions questions.jsonl --runtime model-runtime.json --truth truth.json --label base --out r1.json
    .venv/bin/python scripts/review_replay.py compare r1.json r2.json

The backend runs through scripts/review_replay_host.py, which never starts the upgrade re-read, so the
replayed records stay the snapshot's (re-read a due snapshot with the product first). Two options change
what it does, in the replay's process only:
``--open-model-paths`` turns on the question paths the shipped product keeps off, so the replay shows what
the models would be asked (their checks and gates unchanged); ``--capture DIR`` keeps every exchange with a
model, request and reply as the model saw them, in ``DIR/<question id>/``. The capture holds the case's
original values and the models' replies: DIR must be on the authorised machine's isolated volume, never in
the repository, a log or a report. The report itself stays codes and counts.

questions.jsonl, one per line: {"id": "t001", "case_id": 1, "canvas_id": 0, "anchor_id": 123}
model-runtime.json: the ``modelRuntime`` object of the desktop bootstrap (server, lowMemory, weights, review).
Without ``--runtime`` the backend has no model runtime and opens no 2+1 question at all (every check is
``no_question``): that only smoke-tests the snapshot, the questions and the backend start.
truth.json (optional): {"t001": {"trace": "destination" | "range" | "none", "pair": 456 | "none"}}; a pair
truth names the counterpart flow id the anchor pairs with, "none" that no pairing may be adopted.

What a report can tell: whether a question was settled by the program's check (adopted) and whether that
agrees with the truth; otherwise the recorded reason and its class (unfinished, improvable, undecidable).
The product records no answer code for an attempt that was not adopted, so a review answer the check
refuted shows as reason ``proof_failed`` and an abstention as ``review_abstained``.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
from urllib.parse import quote
from http.client import HTTPConnection

ROOT = Path(__file__).resolve().parents[1]
TOKEN_HEADER = "x-fundstrace-desktop"
REVIEW_HEADER = "X-FundsTrace-Review"
PROTOCOL = 1
DOMAINS = ("pair", "trace")
ENDED = {"verified", "unresolved", "unavailable"}
START_SECONDS = 300
STOP_SECONDS = 60
EMBED_ROLE = "qwen3-embedding-06b"


# ---------------------------------------------------------------- inputs

def read_questions(path):
    questions, seen = [], set()
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        item = json.loads(line)
        if (type(item) is not dict or set(item) != {"id", "case_id", "canvas_id", "anchor_id"}
                or type(item["id"]) is not str or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", item["id"])
                or item["id"] in (".", "..") or item["id"] in seen
                or not all(type(item[key]) is int and item[key] >= 0 for key in ("case_id", "canvas_id", "anchor_id"))
                or item["case_id"] < 1 or item["anchor_id"] < 1):
            raise ValueError(f"questions line {number}: needs a new id (letters, digits, . _ -) and integer case_id, "
                             "canvas_id, anchor_id")
        seen.add(item["id"])
        questions.append(item)
    if not questions:
        raise ValueError("no questions")
    return questions


def read_truth(path, questions):
    if path is None:
        return {}
    truth = json.loads(Path(path).read_text(encoding="utf-8"))
    known = {item["id"] for item in questions}
    if type(truth) is not dict or not set(truth) <= known:
        raise ValueError("truth names questions that are not in the question set")
    for key, value in truth.items():
        if type(value) is not dict or not set(value) <= set(DOMAINS):
            raise ValueError(f"truth {key}: only pair and trace")
        if value.get("trace", "none") not in ("destination", "range", "none"):
            raise ValueError(f"truth {key}: trace is destination, range or none")
        pair = value.get("pair", "none")
        if pair != "none" and (type(pair) is not int or pair < 1):
            raise ValueError(f"truth {key}: pair is a flow id or none")
    return truth


# ---------------------------------------------------------------- the backend

class Backend:
    """The owned desktop backend on a copy, spoken to as Electron Main and its pages speak to it."""

    def __init__(self, data_dir, runtime, *, python=sys.executable, synthetic=False, open_paths=False, capture=None,
                 reasoning=None):
        self.token = secrets.token_hex(32)
        bootstrap = {"protocol": PROTOCOL, "token": self.token, "dataDir": str(data_dir), "synthetic": synthetic,
                     **({} if runtime is None else {"modelRuntime": runtime})}
        # Always through the replay host: it keeps the snapshot's records (no upgrade re-read).
        entry = ROOT / "scripts" / "review_replay_host.py"
        env = {key: value for key, value in os.environ.items() if not key.startswith("FT_REPLAY_")}
        # The host imports the application before desktop_backend reads its bootstrap: the data root must be
        # known to it from the start, or app.paths settles on the default one.
        env["FUND_DATA_DIR"] = str(data_dir)
        if open_paths:
            env["FT_REPLAY_OPEN_PATHS"] = "1"
        if capture is not None:
            env["FT_REPLAY_CAPTURE"] = str(capture)
        if reasoning is not None:
            env["FT_REPLAY_REASONING"] = str(int(reasoning))
        self.process = subprocess.Popen([python, str(entry)], cwd=ROOT, stdin=subprocess.PIPE, env=env,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.process.stdin.write(json.dumps(bootstrap) + "\n")
        self.process.stdin.flush()
        self.port = self._port()

    def _port(self):
        deadline = time.monotonic() + START_SECONDS
        while time.monotonic() < deadline:
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("backend stopped before it served")
            report = json.loads(line)
            if report.get("protocol") == PROTOCOL and type(report.get("port")) is int:
                return report["port"]
        raise RuntimeError("backend did not serve in time")

    def request(self, method, path, headers=None, body=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=600)
        try:
            headers = {TOKEN_HEADER: self.token, **(headers or {})}
            if body is not None:
                body = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            body = response.read()
            return response.status, json.loads(body) if body else None
        finally:
            connection.close()

    def stop(self):
        try:
            self.process.stdin.write("\n")
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(STOP_SECONDS)


def _checks(card):
    review = (card or {}).get("review") or {}
    checks = review.get("model_checks") or ([review["model_check"]] if review.get("model_check") else [])
    return [check for check in checks if type(check) is dict and check.get("domain") in DOMAINS]


def _kept(check):
    return {key: check[key] for key in ("domain", "position", "state", "result", "retryable", "timed_out")
            if key in check}


TRACK_X = 5


def replay_one(backend, question, *, timeout, poll=5.0, clock=time.monotonic, sleep=time.sleep, track=False):
    """Open one question's card, wait until its checks leave the queue, read them back once and revoke it.
    With ``track``, first trace the anchor's destination as the user's 流向追踪 does."""
    case, canvas, anchor = question["case_id"], question["canvas_id"], question["anchor_id"]
    query = f"case_id={case}&canvas_id={canvas}"
    path = f"/api/context/{anchor}?review=true&{query}"
    started = clock()
    tracked = None
    if track:
        # The user's 流向追踪 on the anchor, as the canvas sends it (without the editor's expected set, the
        # backend starts the step's question itself). A trace question exists only for a traced step.
        status, result = backend.request("POST", "/api/track/bulk", body={
            "case_id": case, "canvas_id": canvas, "flow_ids": [anchor], "direction": "target", "x": TRACK_X})
        detail = next((item for item in (result or {}).get("detail", []) if str(item.get("anchor_id")) == str(anchor)),
                      {}) if status == 200 else {}
        tracked = {"http": status, "reason": detail.get("reason"),
                   "not_main": str(anchor) in {str(item) for item in (result or {}).get("skipped_not_main", [])}}
    status, card = backend.request("GET", path)
    if status != 200:
        return {"id": question["id"], "http": status, "checks": [], "seconds": 0,
                **({"tracked": tracked} if tracked else {})}
    token = card["review"]["token"]
    checks = _checks(card)
    try:
        while checks and any(check.get("state") == "pending" for check in checks) and clock() - started < timeout:
            sleep(poll)
            _, state = backend.request("GET", f"/api/v1/cases/{case}/decisions/status")
            waiting = {(row["domain"], row["position"]) for row in (state or {}).get("pending", [])}
            if any((check["domain"], check["position"]) in waiting for check in checks):
                continue
            # Off the queue: the card's own readback says how each ended.
            status, again = backend.request("GET", path, {REVIEW_HEADER: token})
            if status == 200:
                checks = _checks(again) or checks
                if again.get("review", {}).get("token") not in (None, token):
                    backend.request("DELETE", f"/api/context/review?{query}", {REVIEW_HEADER: again["review"]["token"]})
            if all(check.get("state") != "pending" for check in checks):
                break
    finally:
        backend.request("DELETE", f"/api/context/review?{query}", {REVIEW_HEADER: token})
    return {"id": question["id"], "http": 200, "checks": [_kept(check) for check in checks],
            "seconds": round(clock() - started, 1), **({"tracked": tracked} if tracked else {}),
            **({"timed_out": True} if any(check.get("state") == "pending" for check in checks) else {})}


def wait_idle(backend, case, *, timeout, poll=5.0, clock=time.monotonic, sleep=time.sleep):
    """Wait until the case's decision queue runs nothing and holds nothing; whether it did within ``timeout``."""
    started = clock()
    while True:
        status, state = backend.request("GET", f"/api/v1/cases/{case}/decisions/status")
        if status == 200 and not (state or {}).get("busy") and not (state or {}).get("pending"):
            return True
        if clock() - started >= timeout:
            return False
        sleep(poll)


def file_capture(incoming, folder):
    """Move the exchanges captured while one question ran into that question's own folder; their count."""
    files = sorted(path for path in incoming.glob("*.json"))
    if files:
        folder.mkdir(parents=True, exist_ok=False)
        for path in files:
            path.replace(folder / path.name)
    return len(files)


# ---------------------------------------------------------------- receipts

def attempts(db_path, positions):
    """The latest recorded attempt per (case, domain, position) asked, codes and counts only."""
    import duckdb

    found = {}
    connection = duckdb.connect(str(db_path), read_only=True)
    try:
        for case, domain, position in positions:
            rows = connection.execute(
                """select outcome, reason, gate_passed, counts_json, runtime_revision from model_attempts
                   where case_id=? and domain=? and position=? order by recorded_at desc limit 1""",
                [case, domain, position]).fetchall()
            if rows:
                outcome, reason, gate, counts, revision = rows[0]
                found[(case, domain, position)] = {"outcome": outcome, "reason": reason, "gate_passed": gate,
                                                   "counts": json.loads(counts), "runtime_revision": revision}
    finally:
        connection.close()
    return found


def peers(db_path, anchors):
    """The flow each anchor is paired with (mirror_pairs), or None."""
    import duckdb

    connection = duckdb.connect(str(db_path), read_only=True)
    try:
        return {(case, anchor): (rows[0][0] if (rows := connection.execute(
            "select peer_id from mirror_pairs where case_id=? and flow_id=?", [case, anchor]).fetchall()) else None)
            for case, anchor in anchors}
    finally:
        connection.close()


def reason_classes(data_dir):
    """The product's reason classes, read from this checkout with the copy as its data root."""
    os.environ["FUND_DATA_DIR"] = str(data_dir)
    sys.path.insert(0, str(ROOT))
    from app.services.decisions import registry
    return registry.classes()


def trace_gates(data_dir, questions):
    """Why each traced anchor was or was not asked a trace question, by the product's own gates in their
    order (trace_route.schedule): one code per question. Read from the copy after the backend stopped."""
    os.environ["FUND_DATA_DIR"] = str(data_dir)
    sys.path.insert(0, str(ROOT))
    from app import db
    from app import analysis_snapshot
    from app.services.decisions import trace_route

    found = {}
    for question in questions:
        case, canvas, anchor = question["case_id"], question["canvas_id"], question["anchor_id"]
        rows = db.q_raw("""select p.reason, r.origin from trace_pending p left join trace_requests r
            using(case_id,canvas_id,anchor_id,direction) where p.case_id=? and p.canvas_id=? and p.anchor_id=?
            and p.direction='target'""", [case, canvas, anchor])
        if not db.q_raw("""select 1 from trace_requests where case_id=? and canvas_id=? and anchor_id=?
                           and direction='target'""", [case, canvas, anchor]):
            found[question["id"]] = "not_traced"
        elif not rows:
            found[question["id"]] = "no_dot"
        elif rows[0]["reason"] not in trace_route._PENDING:
            found[question["id"]] = "reason_not_asked:" + str(rows[0]["reason"])
        elif not db.q_raw("""select 1 from effective_flows f join effective_main_accounts m
                             on m.case_id=f.case_id and m.account=f.payee_account where f.case_id=? and f.id=?""",
                          [case, anchor]):
            found[question["id"]] = "payee_not_main"
        else:
            revision = analysis_snapshot.revision(case)
            window = trace_route._read(case, anchor, revision)
            if not window or window.material is None:
                found[question["id"]] = "no_window"
            elif result := trace_route.rule_result(case, window):
                found[question["id"]] = "rule_" + str(result.get("result"))
            else:
                found[question["id"]] = "asked"
    return found


# ---------------------------------------------------------------- judging

def judge(domain, check, attempt, truth, *, peer_before=None, peer_after=None, classes=None):
    """One code per question and domain: correct, wrong (an adopted answer against the truth: 错采),
    adopted (no truth given), rule (settled without an adopted model answer), inconsistent, a reason class,
    abstained, or no_question."""
    if check is None:
        return "no_question"
    if check.get("state") == "verified":
        if attempt is None or attempt["outcome"] != "adopted":
            return "rule"
        if domain == "pair" and (peer_after is None or peer_after == peer_before):
            # An adopted receipt with no new pairing on the copy: report it, never score it.
            return "inconsistent"
        if truth is None:
            return "adopted"
        if domain == "trace":
            return "correct" if truth == check.get("result") else "wrong"
        return "correct" if truth == peer_after else "wrong"
    if check.get("state") == "pending":
        return "unfinished"
    if attempt is None or attempt["reason"] is None:
        return "unfinished"
    if attempt["reason"] in ("review_abstained",):
        return "abstained"
    return (classes or {}).get(attempt["reason"], "unfinished")


def summarize(records):
    by_domain = {domain: Counter() for domain in DOMAINS}
    counts = {domain: Counter() for domain in DOMAINS}
    for record in records:
        for domain, code in record["judged"].items():
            by_domain[domain][code] += 1
        for attempt in record["attempts"]:
            counts[attempt["domain"]].update({key: value for key, value in attempt["counts"].items()
                                             if type(value) is int})
    return {domain: {"judged": dict(sorted(by_domain[domain].items())), "counts": dict(sorted(counts[domain].items()))}
            for domain in DOMAINS}


def compare(first, second):
    """Per domain: the questions whose judgement changed from the first report to the second."""
    rank = {"wrong": 0, "unfinished": 1, "improvable": 1, "undecidable": 1, "abstained": 1, "adopted": 2,
            "rule": 2, "correct": 2, "no_question": 1, "inconsistent": 0}
    left = {record["id"]: record["judged"] for record in first["questions"]}
    right = {record["id"]: record["judged"] for record in second["questions"]}
    result = {}
    for domain in DOMAINS:
        changed = []
        for key in sorted(left.keys() & right.keys()):
            a, b = left[key].get(domain, "no_question"), right[key].get(domain, "no_question")
            if a != b:
                changed.append({"id": key, "from": a, "to": b,
                                "direction": "better" if rank[b] > rank[a] else "worse" if rank[b] < rank[a] else "moved"})
        result[domain] = {"changed": changed, "better": sum(item["direction"] == "better" for item in changed),
                          "worse": sum(item["direction"] == "worse" for item in changed)}
    result["only_first"] = sorted(left.keys() - right.keys())
    result["only_second"] = sorted(right.keys() - left.keys())
    return result


# ---------------------------------------------------------------- the model runtime

def make_runtime(models, server, review_files, node, folder):
    """The ``modelRuntime`` object for this checkout's model manifest (desktop/model-manifest.json), read
    from a local folder of weights: each weight is linked into ``folder`` beside the ``verified.json`` the
    runtime reads, after its size and SHA-256 are checked. Returns the object."""
    import hashlib

    manifest = json.loads((ROOT / "desktop" / "model-manifest.json").read_text(encoding="utf-8"))["files"]
    folder = Path(folder).resolve()
    if folder.exists():
        raise SystemExit("--folder must not exist")
    folder.mkdir(parents=True)
    entries, weights = {}, {}
    for item in manifest:
        real = Path(models) / item["name"]
        if item["id"] == EMBED_ROLE and not real.exists():
            continue  # The embedding model is optional to the runtime; reviews do not use it.
        if not real.is_file() or real.stat().st_size != item["bytes"]:
            raise SystemExit(f"{item['name']}: missing or of another size in {models}")
        digest = hashlib.sha256()
        with real.open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 24), b""):
                digest.update(block)
        if digest.hexdigest() != item["sha256"]:
            raise SystemExit(f"{item['name']}: SHA-256 differs from the manifest")
        link = folder / real.name
        link.symlink_to(real)
        entries[link.name] = {"bytes": item["bytes"], "mtimeMs": link.stat().st_mtime_ns / 1e6, "sha256": item["sha256"]}
        weights[item["id"]] = {"path": str(link), "bytes": item["bytes"], "sha256": item["sha256"]}
    (folder / "verified.json").write_text(json.dumps({"version": 1, "files": entries}), encoding="utf-8")
    runtime = {"server": str(Path(server).resolve()), "lowMemory": False, "weights": weights}
    if review_files is not None:
        runtime["review"] = {"runtime": str(Path(review_files).resolve()), "node": str(Path(node).resolve())}
    return runtime


# ---------------------------------------------------------------- commands

def _commit():
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True,
                                    check=True).stdout.strip())
        return {"commit": head, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "dirty": None}


def run(args):
    questions = read_questions(args.questions)
    truth = read_truth(args.truth, questions)
    # Without a runtime the backend opens no 2+1 question: a smoke test of the setup only.
    runtime = None if args.runtime is None else json.loads(Path(args.runtime).read_text(encoding="utf-8"))
    snapshot, work = Path(args.snapshot).resolve(), Path(args.work).resolve()
    if work.exists():
        raise SystemExit("--work must not exist: every run starts from a fresh copy of the snapshot")
    if not (snapshot / "fund.duckdb").is_file():
        raise SystemExit("--snapshot must be a data root holding fund.duckdb")
    # desktop_backend requires the data root to be named data inside its own folder.
    data = work / "data"
    capture = None
    if args.capture is not None:
        capture = Path(args.capture).resolve()
        if capture.exists():
            raise SystemExit("--capture must not exist: one folder per run")
        if capture == ROOT or ROOT in capture.parents:
            raise SystemExit("--capture must be outside the checkout: it holds the case's original values")
    shutil.copytree(snapshot, data, symlinks=False)
    incoming = None if capture is None else capture / "_incoming"
    backend = Backend(data, runtime, python=args.python, open_paths=args.open_model_paths, capture=incoming,
                      reasoning=args.reasoning)
    replies = []
    try:
        for question in questions:
            replies.append(replay_one(backend, question, timeout=args.timeout, poll=args.poll, track=args.track))
            # Questions run one after another: the next starts only once the case's queue is idle, so a question
            # whose check ended (stale, timed out) while its exchange still ran cannot spill into the next one.
            replies[-1]["queue_idle"] = wait_idle(backend, question["case_id"], timeout=args.timeout, poll=args.poll)
            if incoming is not None:
                replies[-1]["exchanges"] = file_capture(incoming, capture / question["id"])
            print(f"{question['id']}: " + ", ".join(f"{c['domain']}={c.get('state')}" for c in replies[-1]["checks"]),
                  file=sys.stderr, flush=True)
    finally:
        backend.stop()
    positions = {(question["case_id"], check["domain"], check["position"])
                 for question, reply in zip(questions, replies) for check in reply["checks"]}
    found = attempts(data / "fund.duckdb", positions)
    anchors = {(question["case_id"], question["anchor_id"]) for question in questions}
    before, after = peers(snapshot / "fund.duckdb", anchors), peers(data / "fund.duckdb", anchors)
    classes = reason_classes(data)
    gates = trace_gates(data, questions) if args.track else {}
    records = []
    for question, reply in zip(questions, replies):
        case, anchor = question["case_id"], question["anchor_id"]
        by_domain = {check["domain"]: check for check in reply["checks"]}
        listed = [{"domain": check["domain"], "position": check["position"],
                   **found[(case, check["domain"], check["position"])]}
                  for check in reply["checks"] if (case, check["domain"], check["position"]) in found]
        expected = truth.get(question["id"], {})
        judged = {}
        for domain in DOMAINS:
            attempt = next((item for item in listed if item["domain"] == domain), None)
            want = expected.get(domain, "none") if question["id"] in truth else None
            judged[domain] = judge(domain, by_domain.get(domain), attempt, want,
                                   peer_before=before[(case, anchor)], peer_after=after[(case, anchor)], classes=classes)
        records.append({**reply, "attempts": listed, "judged": judged,
                        **({"trace_gate": gates[question["id"]]} if question["id"] in gates else {})})
    report = {"label": args.label, **_commit(), "models": runtime is not None, "questions": records, "summary": summarize(records),
              "trace_gates": dict(sorted(Counter(gates.values()).items())), "tracked": bool(args.track),
              "reasoning": args.reasoning,
              "truth_given": bool(truth), "open_model_paths": bool(args.open_model_paths),
              "captured": capture is not None}
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    wrong = sum(code == "wrong" for record in records for code in record["judged"].values())
    if wrong:
        print(f"{wrong} adopted answers disagree with the truth (错采)", file=sys.stderr)
    return 1 if wrong else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    replay = commands.add_parser("run", help="replay a question set on a fresh copy of a snapshot")
    replay.add_argument("--snapshot", required=True, help="frozen data root (holds fund.duckdb); only read")
    replay.add_argument("--work", required=True, help="new folder for this run's copy; must not exist")
    replay.add_argument("--questions", required=True)
    replay.add_argument("--runtime", help="modelRuntime object of the desktop bootstrap, as JSON; "
                        "leave out only to smoke-test the setup (no question is opened)")
    replay.add_argument("--truth")
    replay.add_argument("--label", default="")
    replay.add_argument("--out", required=True)
    replay.add_argument("--timeout", type=float, default=1800.0, help="seconds per question")
    replay.add_argument("--poll", type=float, default=5.0)
    replay.add_argument("--python", default=sys.executable)
    replay.add_argument("--track", action="store_true",
                        help="trace each anchor's destination first, as the user's 流向追踪 (POST /api/track/bulk), "
                        "and report the gate each trace question stopped at")
    replay.add_argument("--reasoning", type=int, help="reasoning tokens for every review turn in this run (0 for none); "
                        "the checkout's own allowances when left out")
    replay.add_argument("--open-model-paths", action="store_true",
                        help="turn on, in the replay's backend only, the question paths the shipped product keeps off")
    replay.add_argument("--capture", help="new folder outside the checkout for every exchange with a model, by "
                        "question; holds original values: keep it on the authorised machine only")
    made = commands.add_parser("runtime", help="write the modelRuntime JSON for local weights (checked against "
                               "this checkout's model manifest)")
    made.add_argument("--models", required=True, help="folder holding the manifest's weight files")
    made.add_argument("--server", required=True, help="the llama-server binary")
    made.add_argument("--review-runtime", help="the review harness's files folder (DeepSeek-Harness runtime)")
    made.add_argument("--node", help="the node binary for the review harness")
    made.add_argument("--folder", required=True, help="new folder for the weight links and verified.json")
    made.add_argument("--out", required=True)
    pair = commands.add_parser("compare", help="compare two reports of the same question set")
    pair.add_argument("first")
    pair.add_argument("second")
    args = parser.parse_args(argv)
    if args.command == "run":
        return run(args)
    if args.command == "runtime":
        if (args.review_runtime is None) != (args.node is None):
            raise SystemExit("--review-runtime and --node go together")
        runtime = make_runtime(args.models, args.server, args.review_runtime, args.node, args.folder)
        Path(args.out).write_text(json.dumps(runtime, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return 0
    first, second = (json.loads(Path(path).read_text(encoding="utf-8")) for path in (args.first, args.second))
    print(json.dumps(compare(first, second), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
