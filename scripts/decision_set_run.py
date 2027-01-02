"""Run a set of 2+1 question cases through the product's own path and write the answers, one line per case.

Not packaged and never run by the product. For the held-out runs and their rehearsal. It reads no truth and
scores nothing: whoever keeps the truth scores the answer file. It prints a case's number and seconds, never
anything of the set.

The path is the product's: a case is created, its files are imported in full, the table is previewed, the import's
decision queue asks, the product's model runtime starts the shipped model server with the shipped parameters and
picks the review model's start by its own rule, and the review runs in the product's review host.

    python scripts/decision_set_run.py import-party|number --set QUESTIONS --out ANSWERS --runtime runtime.json \\
        [--held-out --start cpu|vulkan --timeout 7200] [--first 1 --last 600] [--data DIR]
        [--first-only] [--no-repack] [--device NAME] [--split] [--fresh 100]
    python scripts/decision_set_run.py import-party|number --looked --held-out --set QUESTIONS --out ANSWERS ...

QUESTIONS is a questions folder as the question-set side writes it:
    questions.jsonl     one line per case, run in this order. Import: {"id", "first": [files], "table": file}.
                        Number question: {"id", "files", "books", "credits"}
    cases/<id>/...      the case's files
    seal.json           every file's SHA-256, including questions.jsonl for a held-out run

ANSWERS is a folder this run writes into, one folder per run:
    answers.jsonl       what the program gives: one line per finished case, appended when the case is finished
                        and never changed. Import: {"id", "asked", "path", "column"}: whether any model was asked,
                        by which path the case went ("first", "review" or null), and the rule's column (from
                        1) or null. A held-out run also gives the keeper the verified proposal here.
                        The target is only previewed. See import_evidence and decisions in details.jsonl
                        for readback, proposals and admission. No target booking or withdrawal is tested.
                        Number question:
                        {"id", "asked", "path", "joined", "routes"}
    reviewed.jsonl      the review's own answer, in the same format, for every case in which the review was
                        asked, also where the first models had settled it. There from the start of a run. Filled
                        only in a run with --held-out (`uncountable`)
    starts.jsonl        the log of the run, only ever appended: when a process began and with which setting ("run"),
                        the full ordered ids and any looked targets, each attempt before a model is asked
                        ("ask") and its end with what the program and the
                        review gave in it ("end"). An "ask" without an "end" is an attempt the computer cut off
    failed.jsonl        an attempt that failed (error, timeout, a review that did not finish): {"id", "error",
                        "attempt"}. The case is not in answers.jsonl and is run again by the next start of this command
    details.jsonl       per case, by code only: what each first model answered in each option order, the
                        readings made of them, the review's look and its two answers, the attempts with their
                        reasons and counts, the staged decisions, the start and server build the runtime
                        reports, and the seconds. No heading, no cell and no tool text
    failed-details.jsonl  what the models had answered in a case that failed, as details.jsonl
    dropped.jsonl       lines taken out of reviewed.jsonl because the run was stopped before the case had its
                        answer line; the case is run again
    first.jsonl         only with --first-only: per case, the first models' answers and nothing else
    looked.jsonl        only with --looked: per case, what the review itself said about a case the first models'
                        lines stopped: {"id", "yes": true, false or null, "reason"}. "any_yes": true also
                        flags a yes at any place or earlier attempt on this start for the keeper's check
    looked-details.jsonl  only with --looked: per case, by code only, as details.jsonl

runtime.json is what the desktop hands the backend at start: {"server", "lowMemory", "weights": {role: {"path",
"bytes", "sha256"}}, "review": {"runtime", "node"}}.

A case is asked again only for want of an answer (a stop, a time limit, a fault): as often as it takes. The one
exception is the product's own (`investigate.left_unread`): a review that a tool could not serve, and that could not
tell or whose answer was not adopted. Such a case is asked again at most twice (`registry.UNREAD_ASKS`), counted from
starts.jsonl over all starts; the third time what the program gives is its answer. Whatever an attempt gave stands in
starts.jsonl, so that a wrong answer counts also where the case was asked again.

A case already in answers.jsonl is skipped, so a run that was stopped (a restart of the computer, a kill) goes on
where it stopped; the case it was in is run again from its beginning. It goes on only with the same program,
question, models and settings (`run` in the details), and with the time limit of a case (`--timeout`) that every start
in the folder had, whichever pass it was. A run that is not to be counted says so at its end and exits
with 3 (`uncountable`), including an incomplete requested held-out range. A completed range
does not qualify the full set. The keeper checks the external freeze, draw, all attempts, truth and thresholds. `--first` and `--last` (counted from 1 over
the lines of questions.jsonl) let several computers share a set.

`--held-out` is how an acceptance set is run (docs/decision-acceptance.md): the first gate at the unraised
routing gate, the support lines one allowance lower, and the review asked wherever another computer would send
the question to it, also where the two first models already agree. It sets FUNDS_TRACE_HELD_OUT_RUN for the
program it loads and marks the run's own data folder, the only place where the program honours the setting.
Specify --timeout 7200 on every held-out start. Each file import has its own 600 s wait. For the
held-out rerun of the first models use --first-only --no-repack.

`--start` names the start of the review model the run is made for. `cpu`: the program is told that no display
adapter is usable, so the review runs on the processor on every computer. `vulkan`: the product's own rule must
take the computer's adapter. A case whose review used another start is written to details.jsonl only, with
`start_as_expected: false`; it has no answer line and is run again.

`--first-only` asks the two first models and no review, and writes first.jsonl; a case in which one of them gave no
answer goes to failed.jsonl and is asked again. With `--no-repack` every model
server is started with that switch, for the differently rounded run of the first models.

`--looked` is a pass of its own, started after the counted part is finished for the range. In the product a case
whose first models' lines do not stand never reaches the review. This pass asks the review about every such case
all the same, each of them alike, to show how the review does where the lines would not have helped. It never
helps a question type pass. It speaks against one in two cases only (docs/decision-acceptance.md): a wrong answer that
the program itself wrote in this pass, and a near-miss that the lines stopped here and let through in the first
models' other run, for which what the review says here is then its answer.
- It refuses to start unless every case of the range has its answer and was counted under the same kind, form,
  review version, `--held-out` and `--start` as the pass is started with. Do not start a counted run in the same
  output folder while it runs.
- It takes the cases in which the first models were asked, the review was not, and the lines are why, by the
  readings the counted part recorded. It reads answers.jsonl and details.jsonl and never touches them or
  reviewed.jsonl and failed.jsonl; it writes looked.jsonl and looked-details.jsonl only.
- Each of those cases is run again from its beginning in this run's own data folder, so the first models are asked
  again; the one thing changed is that a place the form would not send to the review is sent to it. The program
  still refuses what the lines refuse, so the case's answer must come out as in the counted part.
- Where the first models' answers come out so that the lines stand this time, the review was asked on the product's
  own path: what it said there is written with the reason "lines_stood", and the pass goes on. Where the lines stopped the case again and the
  program gives another answer all the same, that case is written ("answer_differs") and the pass stops: it has
  changed more than whom it asks.
- "yes" is true only where the review itself said yes for every place of the case, by the wiring's own call of
  the form's gate with its own citation; false where it named another meaning or said it cannot tell; null with
  the reason where it ended otherwise (a look that broke off, a bad reply, no table, another start).

A case takes longer the more cases lie in the run's library. A range of more than `--fresh` cases is therefore run in
parts of that many, one after the other, each by a process of its own with a new library; `--fresh 0` runs it whole.
The models are loaded anew with each part. The answers folder is the same, and so is what a stop leaves.

`--device` and `--split` are for development only: the first puts the review model on a display adapter the
product would not pick (the Mac's), and the answers then count for no start that ships; the second keeps the
memory small on a computer the product would give all three models at once.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from scripts import decision_set_evidence as evidence  # noqa: E402

# The file that marks a data folder as a held-out run's own: `heading_meaning.HELD_OUT_MARK`, named here because
# the folder is marked before the program is loaded. The run stops if the program knows another name.
HELD_OUT_MARK = "held-out-run"
FIRST_FILE = "a first file was not imported: "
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
    parser.add_argument("--timeout", type=float, default=900,
                        help="question wait in seconds (practice default 900, held-out requires 7200); file imports have a separate 600 s limit")
    parser.add_argument("--looked", action="store_true",
                        help="after the counted part: ask the review about every asked case the lines stopped; "
                             "writes looked.jsonl only")
    parser.add_argument("--device", help="development only: a display adapter for the review model")
    parser.add_argument("--split", action="store_true",
                        help="development only: unload the first two models before the review model loads, as the "
                             "product does by itself on a computer with little memory")
    parser.add_argument("--fresh", type=int, default=100, help="begin a new library after this many cases; 0: never")
    parser.add_argument("--part", type=int, help=argparse.SUPPRESS)  # set by `_in_parts`: the process that waits for this one
    return parser.parse_args()


def _normal_priority():
    """On Windows: normal priority and no power throttling for this process, whatever started it. Below normal, Windows
    keeps it on the slow cores. The program gives the model servers their own priority."""
    if sys.platform != "win32":
        return
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    kernel.SetProcessInformation.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    this = kernel.GetCurrentProcess()
    # ProcessPowerThrottling (4): version 1, the execution speed is ours to say (1), and it is not throttled (0).
    state = (ctypes.c_uint32 * 3)(1, 1, 0)
    done = kernel.SetPriorityClass(this, 0x20), kernel.SetProcessInformation(this, 4, state, ctypes.sizeof(state))
    if not all(done):
        print("normal priority or full speed was refused: the run will be slower", flush=True)


def _end_with(starter):
    """End this process when the one that started it is gone: a part left alone would write beside the next start."""
    from threading import Thread

    def wait():
        if sys.platform == "win32":
            import _winapi

            try:
                _winapi.WaitForSingleObject(_winapi.OpenProcess(0x100000, False, starter), 0xFFFFFFFF)
            except OSError:
                pass  # it is gone already
        else:
            while os.getppid() == starter:
                time.sleep(0.2)
            os._exit(1)
        os.kill(os.getpid(), signal.SIGTERM)  # on Windows: at once, without the libraries' own ending
    Thread(target=wait, daemon=True).start()


def _in_parts(args, names, out):
    """Run the cases ``names``, the range asked for, in parts of ``--fresh``, each by this same command in a process of
    its own: the exit code. A part that ends otherwise than well ends the run, but for a run that is no sealed one,
    whose every part says that it is not to be counted."""
    import subprocess

    answers = out / ("first.jsonl" if args.first_only else "answers.jsonl")
    done = {entry["id"] for entry in _lines(answers)}
    parts = [(args.first + at, names[at:at + args.fresh]) for at in range(0, len(names), args.fresh)]
    if args.looked:
        # What a part asks of its own cases is asked of the whole range before the first one.
        if missing := [name for name in names if name not in done]:
            raise SystemExit(f"the counted part is not finished: {len(missing)} of this range not answered; "
                             "nothing was run")
        details = {entry["id"]: entry for entry in _lines(out / "details.jsonl")}
        settings = [_setting((details.get(name) or {}).get("run")) for name in names]
        if any(one != settings[0] for one in settings):
            raise SystemExit("the cases of this range were counted under more than one setting; nothing was run")
    else:
        # Without an open case only the last part is run: it checks the folder as every start does.
        parts = [part for part in parts if not done.issuperset(part[1])] or parts[-1:]
    code = 0
    for begin, held in parts:
        part = subprocess.Popen([sys.executable, *subprocess._args_from_interpreter_flags(), os.path.abspath(sys.argv[0]),
                                 *sys.argv[1:], "--fresh", "0", "--part", str(os.getpid()),
                                 "--first", str(begin), "--last", str(begin + len(held) - 1)])
        try:
            ended = part.wait()
        finally:
            if part.poll() is None:
                # Stopped from the keyboard, as the part was too: it closes its models first.
                try:
                    part.wait(20)
                except subprocess.TimeoutExpired:
                    part.kill()
                    part.wait()
        if ended and (ended != 3 or args.held_out):
            return ended
        code = code or ended
    if args.looked:
        left = len(Log(out, "looked").asks.keys() & set(names) - {entry["id"] for entry in _lines(out / "looked.jsonl")})
        print(f"END of all parts; {left} of the whole range not looked at" + (" (start again to run them)" if left else ""), flush=True)
    else:
        left = len(set(names) - {entry["id"] for entry in _lines(answers)})
        print(f"END of all parts; {left} of the whole range not answered" + (" (start again to run them)" if left else ""), flush=True)
    return 3 if left and args.held_out else code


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
        # By bytes and by this one line end: a stop may cut a character, and a name may hold another kind of line end.
        for line in path.read_bytes().split(b"\n"):
            try:
                entry = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            if isinstance(entry, dict) and "id" in entry:
                found.append(entry)
    return found


class Log:
    """starts.jsonl of a run folder, for one pass ("counted", "first" or "looked"). What it holds is read from the file, so
    that a count goes on over a restart."""

    def __init__(self, out, passed):
        self.path, self.passed = Path(out) / "starts.jsonl", passed
        self.asks, self.ends, self.settings, self.timeouts, setting = {}, {}, [], set(), None
        for line in self.path.read_bytes().split(b"\n") if self.path.exists() else ():
            try:
                entry = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            if entry.get("event") == "run":
                setting = _setting(entry["run"])
                if "timeout" in setting:
                    self.timeouts.add(setting["timeout"])
            elif entry.get("pass") == passed and entry["event"] == "ask":
                self.asks[entry["id"]] = entry["attempt"]
            elif entry.get("pass") == passed and entry["event"] == "end":
                self.ends.setdefault(entry["id"], []).append(entry)
                if entry["outcome"] != "no_answer":
                    self.settings.append(setting)

    def _add(self, **entry):
        _write(self.path, {"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **entry})

    def run(self, run, *, ids=None, targets=None):
        self._add(event="run", range=run["range"], run=run, **({"ids": ids} if ids is not None else {}),
                  **({"targets": [name for name in ids if name in targets]} if targets is not None else {}))

    def ask(self, name):
        """The number of this attempt, on the disk before anything of the case is asked."""
        self.asks[name] = self.asks.get(name, 0) + 1
        self._add(event="ask", id=name, attempt=self.asks[name], **{"pass": self.passed})
        return self.asks[name]

    def end(self, name, outcome, *, unread=False, code=None, answer=None, review=None):
        entry = {"event": "end", "id": name, "attempt": self.asks[name], "pass": self.passed, "outcome": outcome,
                 "unread": unread, "code": code, "answer": answer, "review": review}
        self._add(**entry)
        self.ends.setdefault(name, []).append(entry)

    def unread(self, name):
        """How often the case was left unread and is to be asked again for it."""
        return sum(end["outcome"] == "unread" for end in self.ends.get(name, ()))

    def answered(self):
        return {name for name, ends in self.ends.items() if any(end["outcome"] == "answered" for end in ends)}

    def open(self, name):
        """Whether the case's last attempt has no end."""
        return self.asks.get(name, 0) > max((end["attempt"] for end in self.ends.get(name, ())), default=0)


def _setting(run):
    """What must be the same in every case of one run: all but which cases were asked for."""
    return {name: value for name, value in (run or {}).items() if name not in ("range", "looked")}


def _review_problems(out):
    """{reason: the answered cases it holds for} of a run's folder. A run with any is not to be counted.
    "answered_twice", "no_details", "not_held_out", "another_setting" than the first case, "review_not_recorded" (the review was asked and
    its own answer is missing), and "review_line_wrong" (more than one line, or one the details speak against)."""
    out, found = Path(out), {}
    answered = [entry["id"] for entry in _lines(out / "answers.jsonl")]
    written = Counter(entry["id"] for entry in _lines(out / "reviewed.jsonl"))
    # The last details written for a case are those of its answer.
    details = {entry["id"]: entry for entry in _lines(out / "details.jsonl")}
    first = next((_setting(details[name].get("run")) for name in answered if name in details), None)
    if twice := [name for name, count in Counter(answered).items() if count > 1]:
        found["answered_twice"] = twice
    for name in dict.fromkeys(answered):
        entry = details.get(name)
        if entry is None:
            found.setdefault("no_details", []).append(name)
            continue
        ended = entry.get("review_path") or {}
        line = bool(ended.get("accepts") or ended.get("said_no"))
        run = entry.get("run") or {}
        for reason, holds in (("not_held_out", run.get("held_out") is not True),
                              ("wrong_timeout", run.get("timeout") != evidence.DECISION_SECONDS),
                              ("development_start", run.get("development_device") is not None or run.get("development_split")),
                              ("another_setting", _setting(entry.get("run")) != first),
                              ("review_not_recorded", bool(entry.get("looks") or entry.get("reviews")) and not ended
                               or line and name not in written),
                              ("review_line_wrong", written[name] > int(line))):
            if holds:
                found.setdefault(reason, []).append(name)
    return found


def uncountable(out, *, run=None, ids=None, beyond=None, before=False):
    """Runner integrity failures only. A clean run still needs the keeper's independent score."""
    out = Path(out)
    found = {}
    try:
        if not (run or {}).get("first_only"):
            found = _review_problems(out)
        evidence.audit(out, run=run, ids=ids, beyond=beyond, before=before)
    except evidence.Ineligible as error:
        found.setdefault(str(error), error.ids)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        found["invalid_evidence"] = []
    return found


def _check_run(out, run, ids, beyond=None, *, before=False):
    wrong = uncountable(out, run=run, ids=ids, beyond=beyond, before=before)
    if wrong:
        reasons = [f"{reason} in {len(names)} cases" if names else reason for reason, names in sorted(wrong.items())]
        print("NOT TO BE COUNTED: " + ", ".join(reasons), flush=True)
        raise SystemExit(3)
    if not before:
        print("Requested range recorded. The keeper must verify the full set and every attempt.", flush=True)


def _mend(out, *, counted=True, own=()):
    """Before the first case of a start: what a stop left half done. A line that was cut gets its end, so that the next one
    stands by itself, and a line of reviewed.jsonl whose case has no answer line is moved to dropped.jsonl.
    ``counted`` false: the files of the counted part are left as they are, but for those the pass writes too (``own``)."""
    for path in out.glob("*.jsonl"):
        content = path.read_bytes() if counted or path.name.startswith(("looked", "first", "starts", *own)) else b""
        if content and not content.endswith(b"\n"):
            tail = content.rsplit(b"\n", 1)[-1]
            try:
                json.loads(tail)
            except (json.JSONDecodeError, UnicodeError):
                # Keep the original bytes in the append-only log and an exact copy to distinguish this
                # cut from a malformed complete line. A cut answer has not been handed in.
                fragment = evidence.cut_path(path, content.count(b"\n") + 1)
                if not fragment.exists():
                    with fragment.open("xb") as kept:
                        kept.write(tail)
                        kept.flush()
                        os.fsync(kept.fileno())
                if fragment.read_bytes() != tail:
                    raise SystemExit("conflicting cut record; nothing was run")
            with open(path, "ab") as file:
                file.write(b"\n")
    if not counted:
        return
    answered, lines = {entry["id"] for entry in _lines(out / "answers.jsonl")}, _lines(out / "reviewed.jsonl")
    early = [entry for entry in lines if entry["id"] not in answered]
    if early:
        try:
            evidence.records(out / "reviewed.jsonl", recovered=True)
        except ValueError:
            raise SystemExit("invalid review log; nothing was moved") from None
        for entry in early:
            _write(out / "dropped.jsonl", entry)
        kept = out / "reviewed.jsonl.new"
        kept.unlink(missing_ok=True)
        kept.touch()
        for entry in lines:
            if entry["id"] in answered:
                _write(kept, entry)
        os.replace(kept, out / "reviewed.jsonl")


def _program():
    """One digest of the program's own source and of this runner's, as it lies here."""
    whole = sha256()
    for path in sorted([*(ROOT / "app").rglob("*.py"), *(ROOT / "scripts").glob("decision_set_*.py")],
                       key=lambda path: path.relative_to(ROOT).as_posix()):
        if not path.name.startswith("._"):
            whole.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + sha256(path.read_bytes()).digest())
    return whole.hexdigest()


def _drain(app, error, timeout=300):
    """After a case that failed and is listed: nothing it asked may still be running, or it would answer into the next
    case's record. An import that was not waited out could still ask later: the run stops there."""
    from app import db
    from app.services.decisions import import_queue

    queue = getattr(app.state, "decision_queue", None)
    if queue is not None:
        for row in db.q_raw("select id from cases"):
            queue.drop_case(int(row["id"]))
    if not import_queue.settle(app, timeout) or str(error) in ("import_timeout", FIRST_FILE + "timeout"):
        raise SystemExit("a failed case does not stop asking: the run is stopped. Start it again")


def _write(path, entry):
    """One whole line, on the disk before the next case begins."""
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        out.flush()
        os.fsync(out.fileno())


def _sealed(folder, files=None):
    """Check the set's files against seal.json where it is there: how many were checked. A file that is missing
    or differs stops the run before any case. The seal may be {path: sha256}, {"files": that}, or a list of
    {"path", "sha256"}; paths are relative to the questions folder."""
    seal = folder / "seal.json"
    if not seal.is_file():
        return None
    files = evidence.seal_files(folder) if files is None else files
    checked = 0
    for name, digest in files.items():
        path = folder / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != str(digest).lower():
            raise SystemExit(f"seal.json: file {checked + 1} of the list is missing or differs; nothing was run")
        checked += 1
    return checked


def _unlisted(folder, questions):
    """The files of the cases that seal.json does not name."""
    listed = evidence.seal_files(folder)
    try:
        evidence.unique(questions)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    missing = ["questions.jsonl"] if (folder / "questions.jsonl").is_file() and "questions.jsonl" not in listed else []
    return missing + [name for question in questions
            for name in (*question.get("files", ()), *question.get("first", ()), *filter(None, [question.get("table")]))
            if f"cases/{question['id']}/{name}" not in listed]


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
    shared functions of `heading_meaning` and changes nothing they do or return, with one exception that only
    the pass after the counted part switches on (`beyond`): a place the form would not send to the review is
    sent to it."""

    def __init__(self):
        from app.services import desktop_model_trial as native
        from app.services.decisions import heading_meaning

        self.native, self.meaning = native, heading_meaning
        self.kept = {name: getattr(heading_meaning, name) for name in ("ask", "look", "ask_review", "plan", "review_gate")}
        self.kept_first = native.first_answers
        self.beyond = False
        self.clear()

    def clear(self):
        self.first_requests, self.readings, self.looks, self.reviews, self.plans = [], [], [], [], []
        self._gates = []

    @property
    def gates(self):
        """[whether it is a yes, the reason where it is none] of each review, as the wiring's own call of the
        form's gate said it for a measured unit (its own citation included), in the order of the reviews."""
        return [[said.passed, said.reason] for _, said in self._gates]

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
                # Per model: the meaning, the confidence, the support, the ratio over the kind's rival and the lead over
                # every other meaning, in the order of `Reading`'s fields.
                {"readings": {tag: [item.meaning, item.confidence, getattr(item, "support", None),
                                    _number(getattr(item, "ratio", None)), _number(getattr(item, "lead", None))] for tag, item in place.items()},
                 "against": _against(self.meaning, kind, place),
                 "requests": list(place.digests)} for place in found])
            return found

        def plan(kind, readings, first_threshold=None):
            found = kept["plan"](kind, readings, first_threshold)
            asked = found.ask_review or self.beyond and not found.first_yes
            # Per place: whether the agreement is the answer, whether the form sends it to the review, and
            # whether it is sent in this run (the same, except beyond the lines).
            self.plans.append([found.first_yes, found.ask_review, asked])
            return found if asked == found.ask_review else found._replace(ask_review=True)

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

        def review_gate(kind, reviewed, *, measured, cited):
            said = kept["review_gate"](kind, reviewed, measured=measured, cited=cited)
            if measured is True:
                # One verdict per review, the latest: a wiring may ask the gate about the same review twice.
                for position, (seen, _) in enumerate(self._gates):
                    if seen is reviewed:
                        self._gates[position] = (reviewed, said)
                        break
                else:
                    self._gates.append((reviewed, said))
            return said

        self.native.first_answers = recording_first
        for name, function in (("ask", ask), ("look", look), ("ask_review", ask_review), ("plan", plan),
                               ("review_gate", review_gate)):
            setattr(self.meaning, name, function)
        return self

    def __exit__(self, *_):
        self.native.first_answers = self.kept_first
        for name, function in self.kept.items():
            setattr(self.meaning, name, function)


def _job(client, case, view, timeout=evidence.FILE_SECONDS):
    """Import a previewed file in full, as the import dialog does."""
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
            "ready_revision": (view.get("ready_evidence") or view["layout_review"])["revision"]}
    response = client.post(base + "/commit", json=body)
    if response.status_code != 200:
        return {"stage": "refused", "code": response.status_code}
    deadline = time.monotonic() + min(timeout, evidence.FILE_SECONDS)
    while time.monotonic() < deadline:
        response = client.get(base)
        if response.status_code != 200:
            return {"stage": "refused", "code": response.status_code}
        job = response.json()
        left = deadline - time.monotonic()
        if left <= 0:
            break
        if job["stage"] in ("done", "error"):
            return job
        time.sleep(min(.05, left))
    return {"stage": "timeout"}


def _preview(client, case, path):
    response = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (path.name, path.read_bytes())})
    return response.json() if response.status_code == 200 else {"code": response.status_code}


class Unfinished(Exception):
    """A case without an answer, for a reason given as a code that holds nothing of the case. ``reasons``, ``unread``: as
    `decision_set_number.Unfinished`. ``found``: (answer, details, review's own answer) as far as they stand, or None."""

    def __init__(self, code, *, reasons=(), unread=False, found=None):
        super().__init__(code)
        self.reasons, self.unread, self.found = tuple(reasons), unread, found


def _review_only(error):
    """Whether a case ended without an answer only because no review followed: all a run of the first models lacks."""
    reasons = getattr(error, "reasons", ())
    return bool(reasons) and all(reason == "review_unfinished" or reason.startswith(("question_review_", "question_investigation_"))
                                 for reason in reasons)


def import_party(client, app, question, folder, recorder, timeout):
    """One case of the question "is this unread column the other party's account?": (answer, details, the
    review's own answer or None). The files in `first` are imported in full, the table is opened, and the
    program finishes its questions; no column is chosen by hand."""
    from app import db
    from app.services.decisions import import_queue
    from decision_set_number import left_unread

    case = int(client.post("/api/v1/cases", json={"name": f"set-{time.time_ns()}"}).json()["id"])
    books = []
    for name in question["first"]:
        view = _preview(client, case, folder / name)
        job = _job(client, case, view) if "import_id" in view else {"stage": "preview_refused", "code": view.get("code")}
        if job["stage"] != "done":
            raise RuntimeError(FIRST_FILE + job["stage"])
        books.append((job.get("result") or {}).get("ok"))

    def settled():
        deadline = time.monotonic() + timeout
        return import_queue.settle(app, timeout) and time.monotonic() < deadline

    if not settled():
        raise TimeoutError("the questions of the first files did not finish")
    recorder.clear()
    view = _preview(client, case, folder / question["table"])
    if "import_id" not in view:
        raise RuntimeError(f"the table could not be opened: {view.get('code')}")
    broken = [] if settled() else [("questions_timeout", False)]
    revision = (view.get("ready_evidence") or {}).get("revision")
    # The table's own questions, each by its last attempt: the first files' stand in the same case.
    every = [row for row in db.q_raw(
        "select position, outcome, reason, gate_passed, runtime_revision, material_sha256, counts_json from model_attempts "
        "where case_id=? and domain=? order by recorded_at, rowid", [case, import_queue.DOMAIN])
        if revision and row["position"].startswith(revision[:12] + ":")]
    last = {row["position"]: row for row in every}
    for row in last.values():
        # `review_invalid`: the model's own bad answer, the same if asked again. Of the party question it leaves its counts, and
        # where they are missing the check below says so; another column's question does not touch this answer.
        if row["outcome"] in ("failed", "stale", "not_enabled") and row["reason"] != "review_invalid":
            broken.append(("question_" + (row["reason"] or row["outcome"]),
                           left_unread(row["reason"], json.loads(row["counts_json"] or "{}"))))

    def receipt(row):
        return {"position": row["position"].split(":")[-1], "outcome": row["outcome"], "reason": row["reason"],
                "gate_passed": row["gate_passed"], "runtime_revision": row["runtime_revision"],
                "counts": json.loads(row["counts_json"] or "{}")}

    attempts = [receipt(row) for _, row in sorted(last.items())]
    earlier = [receipt(row) for row in every if row is not last[row["position"]]]
    staged = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions", params={"revision": revision})
    if staged.status_code != 200:
        raise Unfinished(f"decisions_{staged.status_code}")
    current = staged.json()
    if (not revision or current.get("revision") != revision or current.get("read_only") or current.get("source_issue")
            or current.get("pending") or not isinstance(current.get("decisions"), list)):
        raise Unfinished("decisions_unavailable")
    decisions = []
    for item in current["decisions"]:
        # A column number alone is not an identity. Compare the actual receipt of this case, table and revision.
        row = last.get(item.get("position"))
        bound = bool(row and row["position"].endswith(f":c{item['column']}")
                     and (item.get("scope") or {}).get("preview_revision") == revision
                     and row.get("material_sha256") and row["material_sha256"] == item.get("material_sha256")
                     and row["runtime_revision"] and row["runtime_revision"] == item.get("runtime_revision"))
        decisions.append({"field": item.get("field"), "column": item.get("column"), "admission": item.get("admission"),
                          "status": item.get("status"), "receipt_matches": bound,
                          "basis": item.get("basis"), "proof": (item.get("proof") or {}).get("kind"),
                          "agreement": (item.get("agreement") or {}).get("reason"),
                          "review": (item.get("review") or {}).get("choice") if isinstance(item.get("review"), dict) else item.get("review"),
                          "first": [[first.get("model"), first.get("choice"), first.get("confidence_bucket")]
                                    for first in item.get("first") or ()]})
    offers = [item for item in decisions if item["field"] == "counter_account" and item["status"] == "suggested"]
    by_rule = (view.get("mapping") or {}).get("counter_account")
    columns = list(view.get("columns") or ())
    if len(offers) > 1 or by_rule is not None and (offers or columns.count(by_rule) != 1):
        raise Unfinished("conflicting_columns")
    rule = columns.index(by_rule) + 1 if by_rule is not None else None
    # The target preview is never submitted. Even an auto-admissible offer is only staged here.
    # A verified answer can be measured by the keeper before a calibration entry exists.
    from app.services.decisions import heading_meaning

    verified = evidence.verified_column(offers, attempts)
    keeper = heading_meaning.HELD_OUT and verified is not None and any(
        row["position"] == f"c{verified}" and row["counts"].get("review_path_accepts") == 1 for row in attempts)
    taken = verified if keeper else rule
    # A yes that the path would only offer is an answer: the program gives no column.
    if heading_meaning.HELD_OUT and not keeper and not all(evidence.offer_only(item, attempts) for item in offers):
        broken.append(("unverified_offer", False))
    asked = bool(recorder.first_requests or recorder.looks or recorder.reviews)
    looked = bool(recorder.looks or recorder.reviews)
    details = {"first_rows": books, "first_requests": recorder.first_requests, "readings": recorder.readings,
               "plans": recorder.plans, "looks": recorder.looks, "reviews": recorder.reviews, "attempts": attempts,
               "earlier_attempts": earlier, "decisions": decisions, "by_rule": rule is not None,
               "import_evidence": {"readback": True, "rule_column": rule, "verified_column": verified, "keeper_only": keeper,
                                   "automatic_adoption": None, "confirmation": None, "booking": None, "withdrawal": None}}
    answer = {"asked": asked, "path": "review" if looked else "first" if asked else None,
              "column": taken}
    # The review path's own answer, where the review was asked: the wiring counts it for every review that
    # finished (`review_path_accepts`, 1 or 0), also where the first models had settled the case.
    reviewed = None
    counted = [(attempt["position"], attempt["counts"]) for attempt in attempts
               if "review_path_accepts" in attempt["counts"] and attempt["counts"].get("party_question")]
    if looked and len(counted) == 1 and counted[0][0].startswith("c") and counted[0][0][1:].isdigit():
        position, counts = counted[0]
        reviewed, why = review_line(counts, int(position[1:]))
        details["review_path"] = why
    elif looked and getattr(heading_meaning, "HELD_OUT", False):
        # Asked and without a result: the review did not finish. Never a refusal of its own.
        broken = broken or [("review_unfinished", False)]
        details["review_path"] = {"accepts": False, "reasons": sorted({code.removeprefix("question_") for code, _ in broken}),
                                  "said_no": False}
    if broken:
        # Its code is the first one that a tool is not to blame for.
        codes = [code for code, unread in broken if not unread] or [code for code, _ in broken]
        raise Unfinished(codes[0], reasons=[code for code, _ in broken], unread=all(unread for _, unread in broken),
                         found=(answer, details, reviewed))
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
    ended = None
    try:
        found = decision_set_number.answer(client, case, question, contents, timeout=timeout)
    except decision_set_number.Unfinished as error:
        if error.found is None:
            raise
        found, ended = error.found, error
    details = {"first_requests": recorder.first_requests, "readings": recorder.readings, "plans": recorder.plans,
               "looks": recorder.looks, "reviews": recorder.reviews, "attempts": found["attempts"],
               "earlier_attempts": found["earlier"], "settled": found["settled"]}
    if found["review_path"]:
        details["review_path"] = found["review_path"]
    answer = {name: found[name] for name in ("asked", "path", "joined", "routes")}
    reviewed = found.get("reviewed")
    given = answer, details, None if reviewed is None else {
        "asked": True, "path": "review", "joined": reviewed["joined"], "routes": reviewed["routes"]}
    if ended is not None:
        raise Unfinished(str(ended), reasons=ended.reasons, unread=ended.unread, found=given)
    return given


# A kind's function takes (client, app, question, folder of the case's files, recorder, timeout) and returns
# (the answer's fields besides "id", as the question-set side reads them; details by code only; the review
# path's own answer in the same fields, or None where the review was not asked). It raises for a case that
# failed, `Unfinished` with a code where it knows why.
KINDS = {"import-party": import_party, "number": number}
# What a case's answer holds besides whether and by which path a model was asked: what the program gives.
GIVEN = {"import-party": ("column",), "number": ("joined", "routes")}


# The question a kind of case asks about a heading, by the form's name for it.
ASKS = {"import-party": "PARTY_ACCOUNT", "number": "OWN_NUMBER"}


def lines_stopped(meaning, kind, detail):
    """Whether the first models' lines stopped a place of a counted case: by the readings its details hold, the
    form's `plan` sends at least one asked place neither to the review nor takes the agreement as the answer.
    False for a case without readings."""
    stopped = False
    for places in detail.get("readings") or ():
        for place in places or ():
            readings = {tag: meaning.Reading(*(float(value) if value in ("inf", "-inf") else value for value in values))
                        for tag, values in place["readings"].items()}
            found = meaning.plan(getattr(meaning, ASKS[kind]), readings)
            stopped |= not found.ask_review and not found.first_yes
    return stopped


def stopped_by_the_lines(answered, detailed, stopped):
    """The ids, in the order of `answered`, of the finished cases in which the first models were asked, the
    review was not, and the lines are why: `stopped(detail)` says so of a case's details. `answered` are the
    lines of answers.jsonl, `detailed` those of details.jsonl (a later line for a case is the one that counts).
    A case whose review was not asked for another reason (the review host was down, the table's end unknown) is
    not one of them."""
    last = {entry["id"]: entry for entry in detailed}
    return [entry["id"] for entry in answered if entry["id"] in last
            and last[entry["id"]].get("first_requests") and not last[entry["id"]].get("looks")
            and not last[entry["id"]].get("reviews") and stopped(last[entry["id"]])]


def _look_summary(detail, any_yes):
    return {"id": detail["id"], "yes": detail["yes"], "reason": detail["reason"],
            **({"any_yes": True} if detail["id"] in any_yes else {})}


def looked_line(looks, reviews, gates):
    """(yes, reason) from what the recorder saw of a case's review: True where the review itself said yes for
    every place it was asked about, by the wiring's own call of the form's gate; False where it said no (it
    named another meaning or said it cannot tell); None with the reason where it ended otherwise or was not
    asked."""
    if any(one is None for one in (*looks, *reviews)):
        return None, "stale"
    if gates:
        refused = [reason for passed, reason in gates if not passed]
        other = [reason for reason in refused if reason not in REVIEW_SAID_NO]
        return (True, None) if not refused else (None, other[0]) if other else (False, refused[0])
    broken = [look["reason"] for look in looks if look.get("reason")]
    # A look that ended without an answer is no answer of the review.
    return None, broken[-1] if broken else "review_not_asked"


# The review was not asked, or not on the start this run is made for: the case is asked again by the next start.
NOT_LOOKED = ("another_start", "not_asked_again", "review_not_asked", "stale")


def looked_outcome(error, plans, differs, start_ok, looks, reviews, gates):
    """(yes, reason, whether the pass must stop) for one case of the pass after the counted part.

    `error`: what the case raised, or None. `plans`: the recorder's, per place [the agreement is the answer, the
    form sends it to the review, it is sent in this run]. `differs`: the program gave another answer than in the
    counted part. `start_ok`: the review ran on the start this run is made for.

    The first models are asked again in this pass. Where their readings now let the form itself send every place
    to the review, the lines did not stop the case this time: what the review says then is the product's own
    path, and whatever the program gives is its own. The review's answer there counts as the look, with the reason
    "lines_stood", and the pass goes on. Only where the lines stopped the case again and the program still gives another
    answer has the pass changed more than whom it asks: that line is written, and the pass stops."""
    if error is not None:
        return None, (str(error) if type(error).__name__ == "Unfinished" else type(error).__name__), False
    if not plans:
        return None, "not_asked_again", False
    if not any(not first_yes and not by_form for first_yes, by_form, _ in plans):
        if not start_ok:
            return None, "another_start", False
        yes, reason = looked_line(looks, reviews, gates)
        return yes, reason if yes is None else "lines_stood", False
    if differs:
        return None, "answer_differs", True
    if not start_ok:
        return None, "another_start", False
    return (*looked_line(looks, reviews, gates), False)


def main():
    # The runner is callable repeatedly in one interpreter. Do not carry
    # the first run's CPU selection, temporary directory or held-out mode
    # into a later run, including when setup is interrupted.
    with ExitStack() as cleanup:
        for key in ("FUND_DATA_DIR", "MPLCONFIGDIR", "FUNDS_TRACE_LICENSE_SECRET", "FUNDS_TRACE_HELD_OUT_RUN"):
            if key in os.environ:
                cleanup.callback(os.environ.__setitem__, key, os.environ[key])
            else:
                cleanup.callback(os.environ.pop, key, None)
        return _run(cleanup)


def _run(cleanup):
    args = _arguments()
    _normal_priority()
    if args.part:
        _end_with(args.part)
    if args.held_out:
        if not args.start:
            raise SystemExit("a held-out run is made for one start of the review model: name it with --start")
        if args.timeout != evidence.DECISION_SECONDS:
            raise SystemExit("a held-out run cannot use another time limit: specify --timeout 7200")
        if args.device is not None or args.split:
            raise SystemExit("development options --device and --split are not eligible for a held-out run")
        if args.first_only and not args.no_repack:
            raise SystemExit("a held-out rerun of the first models requires --first-only --no-repack")
    if args.no_repack and not args.first_only:
        raise SystemExit("--no-repack is for the first models' own run: use it with --first-only")
    if args.looked and (not args.held_out or args.first_only or args.device):
        raise SystemExit("--looked follows a held-out run of all three models on a start that ships: use it "
                         "with --held-out, without --first-only and --device")
    folder = Path(args.questions)
    files = evidence.seal_files(folder) if (folder / "seal.json").is_file() else None
    try:
        questions = evidence.records(folder / "questions.jsonl")
        if args.held_out:
            evidence.check_questions(questions, args.kind, files)
    except ValueError as error:
        raise SystemExit(f"questions.jsonl: {error}; nothing was run") from None
    checked = _sealed(folder, files)
    last = args.last or len(questions)
    if not 1 <= args.first <= last <= len(questions):
        raise SystemExit(f"the set has {len(questions)} cases; --first and --last must lie within them")
    if args.fresh < 0:
        raise SystemExit("--fresh is a number of cases, or 0")
    if args.fresh and last - args.first + 1 > args.fresh:
        raise SystemExit(_in_parts(args, [question["id"] for question in questions[args.first - 1:last]], Path(args.out)))
    ids = [question["id"] for question in questions]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    answers, reviewed, failed, details, firsts = (out / name for name in (
        "answers.jsonl", "reviewed.jsonl", "failed.jsonl", "details.jsonl", "first.jsonl"))
    if not ((out / "starts.jsonl").is_file() and (out / "starts.jsonl").stat().st_size) and any(
            path.stat().st_size for path in out.glob("*.jsonl")):
        # Without the log nobody knows how often a case was asked: whatever another file holds, its count would begin anew.
        raise SystemExit("this folder has been run in and its starts.jsonl is missing or empty: nothing was run. "
                         "Start in a new folder")
    _mend(out, counted=not args.first_only and not args.looked, own=("failed",) if args.first_only else ())
    if not args.first_only and not args.looked:
        # Both answer files are there from the start of a run, empty if there is nothing yet.
        answers.touch()
        reviewed.touch()
    log = Log(out, "first" if args.first_only else "looked" if args.looked else "counted")
    if log.timeouts - {args.timeout}:
        # Also where no case was answered yet: the limit may be why, and the folder's log would show both.
        raise SystemExit("this folder was run in with another time limit for a case: nothing was run. "
                         "Use the same --timeout or start in a new folder")
    done = {entry["id"] for entry in _lines(firsts if args.first_only else answers)}
    looked, looked_details, counted, beyond = out / "looked.jsonl", out / "looked-details.jsonl", {}, set()
    if args.looked:
        # After the counted part, never beside it: every case of the range has its answer. The counted files are
        # read and never touched.
        wanted = [question["id"] for position, question in enumerate(questions, 1) if args.first <= position <= last]
        missing = [one for one in wanted if one not in done]
        if not answers.is_file() or missing:
            raise SystemExit(f"the counted part is not finished: {len(missing)} of this range not answered; "
                             "nothing was run")
        counted = {entry["id"]: entry for entry in _lines(answers)}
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
    from app.services.decisions import heading_meaning, registry, review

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
        cleanup.callback(setattr, model_runtime, "PARAMETERS", model_runtime.PARAMETERS)
        model_runtime.PARAMETERS = MappingProxyType({name: tuple(values) for name, values in parameters.items()})
    if args.start == "cpu":
        # The program is told that no display adapter is usable: the review then runs on the processor, as on
        # a computer without one, and the runtime names that start in its facts.
        cleanup.callback(setattr, qwen_device, "probe", qwen_device.probe)
        qwen_device.probe = lambda *_, **__: None
    config = json.loads(Path(args.runtime).read_text("utf-8"))
    if args.first_only:
        config.pop("review", None)  # no review host: the two first models answer and nothing follows
    from app.services.decisions import number_question

    # The set by its own files: another one in the same folder would be another run.
    digest = lambda name: sha256((folder / name).read_bytes()).hexdigest() if (folder / name).is_file() else None
    run = {"set": [digest("questions.jsonl"), digest("seal.json")], "kind": args.kind, "form": heading_meaning.VERSION, "program": _program(),
           "question": [heading_meaning.version(getattr(heading_meaning, ASKS[args.kind])),
                        *(number_question.questions() if args.kind == "number" else ())],
           "weights": {role: entry["sha256"] for role, entry in sorted(config["weights"].items())}, "review": review.REVIEW_VERSION,
           "held_out": args.held_out, "start": args.start, "first_only": args.first_only, "no_repack": args.no_repack,
           "development_device": args.device, "development_split": args.split, "timeout": args.timeout, "range": [args.first, last]}
    if args.looked:
        run["looked"] = True
        # The cases the lines stopped, by the counted part's own readings; and that part was made as this pass
        # is: the same setting, start and form.
        last_details = {entry["id"]: entry for entry in _lines(details)}
        other = [one for one in wanted if any((last_details.get(one, {}).get("run") or {}).get(name) != run[name]
                                                 for name in ("kind", "form", "review", "held_out", "start",
                                                              "program", "question", "weights", "set", "timeout"))]
        if other:
            raise SystemExit(f"{len(other)} cases of this range were counted under another setting, start, form or time limit "
                             "than this pass is started with; nothing was run")
        beyond = set(stopped_by_the_lines([counted[one] for one in wanted], last_details.values(),
                                          lambda detail: lines_stopped(heading_meaning, args.kind, detail)))
        looked.touch()
        ended = {entry["id"]: entry for entry in _lines(looked)}
        history = _lines(looked_details)
        seen = {entry["id"]: entry for entry in history}
        # A single yes at any position can disqualify a keeper's near-miss, even in a cut-off attempt.
        # Keep the last whole-case answer separate: the runner does not know that truth or the Mac rerun.
        any_yes = {entry["id"] for entry in history if evidence.look_yes(entry, args.start)}
        for name, kept in seen.items():
            if not log.open(name) or kept.get("attempt") != log.asks[name] or _setting(kept.get("run")) != _setting(run):
                continue
            # The details are durable before the summary and the end. Do not spend an extra unread retry
            # or replace an already recorded review if the machine stopped between these writes.
            outcome = kept["outcome"]
            if outcome == "answered" and name not in ended:
                ended[name] = _look_summary(kept, any_yes)
                _write(looked, ended[name])
            log.end(name, outcome, unread=kept["unread"], code=kept["reason"],
                    answer=kept["answer"], review=kept["review"])
        done = set(ended)
        print(f"set of {len(questions)} cases, {args.first} to {last}; the lines stopped {len(beyond)} asked cases, "
              f"{len(beyond & done)} already looked at; "
              f"seal: {'not there' if checked is None else f'{checked} files checked'}", flush=True)
    else:
        # The last details of a case are those of its answer; earlier ones may be of a start that gave none.
        last_details = {entry["id"]: entry for entry in _lines(firsts if args.first_only else details)}
        if any(_setting(entry.get("run")) != _setting(run) for name, entry in last_details.items() if name in done):
            raise SystemExit("this folder's cases were answered under another program, question, model or setting: "
                             "nothing was run. Start in a new folder")
        if any(setting != _setting(run) for setting in log.settings):
            raise SystemExit("this folder's cases were asked under another program, question, model or setting: "
                             "nothing was run. Start in a new folder")
        # Stopped between a case's answer line and its end in the log: the end is written now.
        given = {entry["id"]: entry for entry in _lines(firsts if args.first_only else answers)}
        own = {entry["id"]: entry for entry in _lines(reviewed)}
        plain = lambda entry: None if entry is None else {name: value for name, value in entry.items() if name != "id"}
        for name in given:
            if log.open(name):
                log.end(name, "answered", unread=bool(last_details.get(name, {}).get("unread")),
                        answer=None if args.first_only else plain(given[name]),
                        review=None if args.first_only else plain(own.get(name)))
        if any(log.open(name) for name in log.asks):
            failures = {(row["id"], row["attempt"]): row for row in _lines(failed)}
            for kept in _lines(out / "failed-details.jsonl"):
                name = kept["id"]
                if (log.open(name) and kept["attempt"] == log.asks[name] and _setting(kept.get("run")) == _setting(run)
                        and (failure := failures.get((name, kept["attempt"])))):
                    code = failure.get("code") or failure["error"]
                    log.end(name, "unread" if code == "review_unread" else "no_answer", code=code,
                            unread=kept["unread"], answer=kept["answer"], review=kept["review"])
        done |= log.answered()
        print(f"set of {len(questions)} cases, {args.first} to {last}; {len(done)} already answered; "
              f"seal: {'not there' if checked is None else f'{checked} files checked'}", flush=True)
    if args.held_out and log.path.exists():
        _check_run(out, run, ids, beyond if args.looked else None, before=True)
    # The process owns its application. Never replace or close a runtime
    # or queue already serving a different owner.
    if any(getattr(app.state, name, None) is not None for name in ("model_runtime", "decision_queue")):
        raise SystemExit("a model runtime or queue is already attached to this application")
    elsewhere = 0
    log.run(run, ids=ids, targets=beyond if args.looked else None)
    with TestClient(app, raise_server_exceptions=False) as client:
        runtime = app.state.model_runtime = model_runtime.from_bootstrap(config)
        try:
            if args.split:
                runtime._split = True
            status = runtime.status()
            print("runtime", status, flush=True)
            if not _ready(status, args.first_only):
                # A run with a model or the review host missing would answer the easy cases and fail the rest
                # one after another.
                raise SystemExit("the models or the review host are not ready: nothing was run")
            with Recorder() as recorder:
                recorder.beyond = args.looked
                for position, question in enumerate(questions, 1):
                    if not args.first <= position <= last or question["id"] in done:
                        continue
                    if args.looked and question["id"] not in beyond:
                        continue
                    attempt = log.ask(question["id"])
                    recorder.clear()
                    began, error = time.monotonic(), None
                    try:
                        answer, more, review_answer = KINDS[args.kind](
                            client, app, question, folder / "cases" / str(question["id"]), recorder, args.timeout)
                    except Exception as raised:  # noqa: BLE001 - listed as failed, run again by the next start
                        error = raised
                    unread = bool(getattr(error, "unread", False))
                    seconds = round(time.monotonic() - began, 1)
                    try:
                        facts = runtime.facts()
                    except Exception:  # noqa: BLE001
                        facts = {}
                    start = {key: facts[key] for key in START_KEYS if key in facts}
                    if args.looked:
                        # What the review itself said, and nothing of the counted files. A case that came to its end
                        # without an answer of the review is written as such and is not asked again.
                        differs = error is None and any(
                            answer.get(name) != counted[question["id"]].get(name) for name in GIVEN[args.kind])
                        expected = not args.start or start.get("backend") == args.start
                        yes, reason, stop = looked_outcome(
                            error, recorder.plans, differs, expected, recorder.looks, recorder.reviews, recorder.gates)
                        # What the program and the review gave, also where the attempt ended with an error.
                        given = (answer, more, review_answer) if error is None else getattr(error, "found", None)
                        gave, own = (given[0], given[2]) if given else (None, None)
                        # The review gave nothing because the attempt did not end: asked again by the next start, as in the
                        # counted part and with its limit.
                        if unread and expected:
                            outcome = "unread" if log.unread(question["id"]) < registry.UNREAD_ASKS else "answered"
                        else:
                            outcome = "no_answer" if error is not None or reason in NOT_LOOKED else "answered"
                        if expected and any(passed for passed, _ in recorder.gates):
                            any_yes.add(question["id"])
                        detail = {"id": question["id"], "attempt": attempt, "number": position, **(given[1] if given else {}),
                                  "answer": gave, "review": own, "unread": unread, "yes": yes, "reason": reason,
                                  "plans": recorder.plans, "gates": recorder.gates, "looks": recorder.looks,
                                  "reviews": recorder.reviews, "readings": recorder.readings, "outcome": outcome,
                                  "start": start, "run": run, "seconds": seconds}
                        _write(looked_details, detail)
                        if outcome == "answered":
                            _write(looked, _look_summary(detail, any_yes))
                        log.end(question["id"], outcome, unread=unread, code=reason, answer=gave, review=own)
                        print(f"{position}/{len(questions)} looked {seconds}s", flush=True)
                        if error is not None:
                            _drain(app, error)
                        if stop:
                            # The lines stopped the case again and the program still gave another answer than in
                            # the counted part: the pass changed more than whom it asks.
                            raise SystemExit(f"case {position}: beyond the lines the program gave another answer "
                                             "than in the counted part; the pass is stopped")
                        continue
                    given = (answer, more, review_answer) if error is None else getattr(error, "found", None)
                    gave, own = (given[0], given[2]) if given else (None, None)

                    def without_answer(outcome, kind, code):
                        """An attempt that leaves the case to be asked again: listed, with what it gave."""
                        _write(failed, {"id": question["id"], "attempt": attempt, "error": kind,
                                        **({"code": code} if code else {}), "seconds": seconds})
                        _write(out / "failed-details.jsonl", {
                            "id": question["id"], "attempt": attempt, "number": position, **(given[1] if given else {}),
                            "answer": None if args.first_only else gave, "review": None if args.first_only else own,
                            "unread": unread, "first_requests": recorder.first_requests, "readings": recorder.readings, "plans": recorder.plans,
                            "looks": recorder.looks, "reviews": recorder.reviews, "gates": recorder.gates,
                            "reasons": list(getattr(error, "reasons", ())), "start": start, "run": run})
                        log.end(question["id"], outcome, unread=unread, code=code or kind,
                                answer=None if args.first_only else gave, review=None if args.first_only else own)

                    # A kind's own "unfinished" carries a code that holds nothing of the case; any other error is
                    # listed by its kind alone.
                    kind = type(error).__name__
                    code = str(error) if kind == "Unfinished" else None
                    if args.first_only:
                        # What the two first models answered, whatever the program did with it afterwards: no review
                        # follows here. A case in which one of them gave no answer has none.
                        if error is None or _review_only(error):
                            _write(firsts, {"id": question["id"], "attempt": attempt, "number": position, "first_requests": recorder.first_requests,
                                            "readings": recorder.readings, "start": start, "run": run, "seconds": seconds})
                            log.end(question["id"], "answered", code=code)
                            print(f"{position}/{len(questions)} {seconds}s", flush=True)
                        else:
                            without_answer("no_answer", kind, code)
                            print(f"{position}/{len(questions)} failed ({kind})", flush=True)
                        if error is not None:
                            _drain(app, error)
                        continue
                    expected = not args.start or start.get("backend") == args.start and not args.device
                    # Left unread as often as the product asks again: what the program gives now is the answer.
                    settled = unread and expected and given is not None and log.unread(question["id"]) >= registry.UNREAD_ASKS
                    if error is not None and not settled:
                        again = unread and expected and given is not None
                        without_answer("unread" if again else "no_answer", kind, "review_unread" if again else code)
                        print(f"{position}/{len(questions)} failed ({kind})", flush=True)
                        _drain(app, error)
                        continue
                    answer, more, review_answer = given
                    detail = {"id": question["id"], "attempt": attempt, "number": position, **more, "unread": unread,
                              "answer": answer, "review": review_answer, "gates": recorder.gates,
                              "start": start, "run": run, "seconds": seconds}
                    if args.start:
                        detail["start_as_expected"] = expected
                    # The details first: an answer line is never without them, and a stop between the lines
                    # leaves a case that is simply run again (a second details line for it is the later one).
                    _write(details, detail)
                    if not expected:
                        # Not an answer of the start this run is made for: in the details only, and run again.
                        elsewhere += 1
                        without_answer("no_answer", "AnotherStart", "another_start")
                        print(f"{position}/{len(questions)} {seconds}s (another start than expected: not answered)", flush=True)
                        continue
                    if review_answer is not None:
                        _write(reviewed, {"id": question["id"], **review_answer})
                    _write(answers, {"id": question["id"], **answer})
                    log.end(question["id"], "answered", unread=unread, code=code, answer=answer, review=review_answer)
                    print(f"{position}/{len(questions)} {seconds}s", flush=True)
                    if error is not None:
                        _drain(app, error)
        finally:
            from app.services.decisions import import_queue

            try:
                import_queue.settle(app, 60)
            finally:
                try:
                    if getattr(app.state, "model_runtime", None) is runtime:
                        del app.state.model_runtime
                        queue = getattr(app.state, "decision_queue", None)
                        if queue is not None:
                            del app.state.decision_queue
                            queue.close()
                finally:
                    runtime.close()
    end = "END of this part" if args.part else "END"
    if args.looked:
        left = len(beyond - {entry["id"] for entry in _lines(looked)})
        print(f"{end}; {left} of the {len(beyond)} cases the lines stopped not looked at"
              + (" (start again to run them)" if left else ""), flush=True)
        print(f"{len(any_yes & beyond)} cases with a yes in at least one review gate; keeper check required", flush=True)
        _check_run(out, run, ids, beyond)
        return
    wanted = {question["id"] for position, question in enumerate(questions, 1) if args.first <= position <= last}
    left = len(wanted - {entry["id"] for entry in _lines(firsts if args.first_only else answers)})
    print(f"{end}; {left} of this range not answered"
          + (f", {elsewhere} of them on another start than expected" if elsewhere else "")
          + (" (start again to run them)" if left else ""), flush=True)
    if args.held_out or not args.first_only:
        _check_run(out, run, ids)


if __name__ == "__main__":
    main()
