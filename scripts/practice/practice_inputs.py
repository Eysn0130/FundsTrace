"""Practice sets only: run them through a program tree's own set runner and keep, beside the runner's results, exactly what
each model received and gave back.

    python practice_inputs.py TREE PRACTICE.json import-party|number --set QUESTIONS --out ANSWERS --runtime runtime.json ...

TREE is the program's checkout; everything after PRACTICE.json is handed to TREE/scripts/decision_set_run.py unchanged.
PRACTICE.json names, by hand, the sets that may be run here: {"sets": [{"path", "questions_sha256"}]}, a path from its own folder. A set that is not
named, whose questions file differs, or that looks kept apart is refused before anything is loaded. There is no switch
that lifts this. Not part of the product and never in its package.

ANSWERS/inputs.jsonl gets one line per call of a model, in order:
    {"id", "attempt", "n", "role", "route", "request", "response", "error", "seconds"}
"id" and "attempt" are the runner's own (its starts.jsonl). "request" is the JSON body as it went over the wire: material,
question, options in order, schema and, for the review, its tools and what they returned so far. "response" is the raw
answer. Nothing the program sends, receives or decides is changed.
"""
import json, os, runpy, sys, threading, time
from hashlib import sha256
from pathlib import Path

# Names of folders and files that hold kept-apart material. A guard beside the list, not in place of it.
APART = ("KEPT_APART", "预留", "真值", "题库-私有", "/bank/", "/keeper/", "sealed", "reserve")


# The option for a heading that does not say it (the definition of a yes, 2026-12-29). It names no heading of a set.
UNSAID = "UNSAID"
UNSAID_WORDS = "表头没有写明是不是本账户自己的号码：只写了卡或账户的种类、品牌、产品，或是同一个人的另一张卡、另一个账户"


def allowed(questions, practice):
    """Whether the set may be run: refuses with a reason, returns nothing."""
    folder = Path(questions).resolve()
    if any(word.lower() in f"{folder}/".lower() for word in APART):
        raise SystemExit("this set lies in a folder of kept-apart material: refused")
    if any(any(word.lower() in path.name.lower() for word in ("KEPT_APART", "真值", "truth")) for path in folder.iterdir()):
        raise SystemExit("this set has kept-apart files beside its questions: refused")
    digest = sha256((folder / "questions.jsonl").read_bytes()).hexdigest()
    named = json.loads(Path(practice).read_text("utf-8"))["sets"]
    if not any((Path(practice).resolve().parent / one["path"]).resolve() == folder and one["questions_sha256"] == digest for one in named):
        raise SystemExit("this set is not named as practice material: refused")


class Kept:
    """Writes one line per model call. ``current``: the runner's case and attempt."""

    def __init__(self, path):
        self.path, self.current, self.n, self.lock = Path(path), (None, None), 0, threading.Lock()

    def begin(self, name, attempt):
        with self.lock:
            self.current, self.n = (name, attempt), 0

    def write(self, role, route, request, response, error, began):
        text = lambda value: value.decode("utf-8", "replace") if isinstance(value, bytes) else value
        with self.lock:
            self.n += 1
            entry = {"id": self.current[0], "attempt": self.current[1], "n": self.n, "role": role, "route": route,
                     "request": json.loads(request), "response": text(response), "error": error,
                     "seconds": round(time.monotonic() - began, 2)}
            with open(self.path, "a", encoding="utf-8") as out:
                out.write(json.dumps(entry, ensure_ascii=False) + "\n")


def watch(kept, models, gateway):
    """Wrap the two places where the program sends a model anything. Returns a function that takes the wraps off."""
    first, review = models._LoopbackProvider._request, gateway.OfficialReviewProvider._forward

    def noted(role, route, body, call):
        began = time.monotonic()
        try:
            value = call()
        except BaseException as error:
            kept.write(role, route, body, None, type(error).__name__, began)
            raise
        kept.write(role, route, body, value, None, began)
        return value

    def request(self, tag, route, payload, **more):
        return noted(tag, route, models._json(payload).encode(), lambda: first(self, tag, route, payload, **more))

    def forward(self, path, raw, **more):
        return noted("review", path, raw, lambda: review(self, path, raw, **more))

    models._LoopbackProvider._request, gateway.OfficialReviewProvider._forward = request, forward

    def off():
        models._LoopbackProvider._request, gateway.OfficialReviewProvider._forward = first, review
    return off


def main():
    tree, practice, rest = Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3:]
    value = lambda name: next((rest[i + 1] if one == name else one.split("=", 1)[1] for i, one in enumerate(rest)
                               if one == name or one.startswith(name + "=")), None)
    if not value("--set") or not value("--out"):
        raise SystemExit("name the set with --set and the results folder with --out")
    allowed(value("--set"), practice)
    if "--fresh" not in rest:
        # The runner starts its parts by its own name, which would leave this record out: one process does the range.
        rest += ["--fresh", "0"]
    elif value("--fresh") != "0":
        raise SystemExit("run the range in one process: --fresh 0, and --first and --last for a part")
    sys.path[:0] = [str(tree), str(tree / "scripts")]
    os.chdir(tree)
    import decision_set_run as runner
    out = Path(value("--out"))
    out.mkdir(parents=True, exist_ok=True)
    kept, ask, enter = Kept(out / "inputs.jsonl"), runner.Log.ask, runner.Recorder.__enter__

    def asked(self, name):
        attempt = ask(self, name)
        kept.begin(name, attempt)
        return attempt

    def entered(self):
        # The runner sets the data folder before it loads the program, so the wraps go on here, after that.
        from app.services import desktop_model_trial, official_review_gateway
        self.unwatch = watch(kept, desktop_model_trial, official_review_gateway)
        return enter(self)

    runner.Log.ask, runner.Recorder.__enter__ = asked, entered
    sys.argv = [str(tree / "scripts" / "decision_set_run.py"), *rest]
    runner.main()


if __name__ == "__main__":
    main()
