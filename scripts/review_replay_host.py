"""The desktop backend for a replay (scripts/review_replay.py), with what the replay asks of it and nothing else.

Never packaged and never started by the product. It runs ``desktop_backend.main`` unchanged in this process
after these changes, all made only here and only for this process. It never starts the upgrade re-read
(``hold_upgrade_reread``): the replayed records stay the snapshot's. It accepts a review staged as a folder
(``accept_staged_review``). And, on request:

* ``FT_REPLAY_OPEN_PATHS=1`` turns on the question paths the shipped product keeps off (the same-pair and
  trace switches of 2026-12-17), so a replay can show what the models would be asked. The checks, the
  calibration gates and the write-back stay as they are: an answer the program cannot prove is still not
  adopted.
* ``FT_REPLAY_REASONING=<tokens>`` gives every review turn that reasoning allowance (0 for none), so two
  allowances can be compared on the same questions and checkout.
* ``FT_REPLAY_CAPTURE=<folder>`` writes every exchange with a model to that folder, one JSON file each, in
  order: the two first answers (the request body and the reply), and each turn of the review as the gate
  forwarded it to the review model (the request bytes the model received, its tool results included, and
  the stream it returned, its reasoning included). The replay moves the files of each question into the
  question's own folder. They hold the case's original values and the models' replies: keep the folder on
  the authorised machine, never in the repository, a log or a report.
"""
import itertools
import json
import os
import re
from pathlib import Path
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
OPEN_SWITCHES = (("app.services.decisions.card_queue", "PAIR_MODEL_PATH"),
                 ("app.services.decisions.pair_group", "MODEL_PATH"),
                 ("app.services.decisions.trace_route", "MODEL_PATH"))


def open_paths():
    """Turn on every question path the shipped product keeps off; return the switches found."""
    import importlib

    found = []
    for module, name in OPEN_SWITCHES:
        loaded = importlib.import_module(module)
        if hasattr(loaded, name):
            setattr(loaded, name, True)
            found.append(f"{module}.{name}")
    return found


class Capture:
    """Numbered files in one folder, written whole (a reader never sees half a file)."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._numbers = itertools.count(1)
        self._lock = threading.Lock()

    def write(self, kind, record):
        with self._lock:
            number = next(self._numbers)
        path = self.folder / f"{number:05d}-{kind}.json"
        partial = path.with_suffix(".part")
        partial.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        partial.replace(path)


def _text(data):
    if isinstance(data, (bytes, bytearray)):
        return bytes(data).decode("utf-8", "replace")
    return data


def install_capture(capture):
    """Record each first answer and each forwarded review turn, request and reply, as the model saw them."""
    from app.services import desktop_model_trial, official_review_gateway

    first = desktop_model_trial._LoopbackProvider._request

    def request(self, tag, route, payload, *args, **kwargs):
        # The review gate's token counts go through the same call: kept apart from the first answers.
        kind = "count" if route == "/tokenize" else "first"
        try:
            result = first(self, tag, route, payload, *args, **kwargs)
        except Exception as error:
            capture.write(kind, {"tag": tag, "route": route, "request": payload, "error": type(error).__name__})
            raise
        capture.write(kind, {"tag": tag, "route": route, "request": payload, "reply": result})
        return result

    desktop_model_trial._LoopbackProvider._request = request

    forward = official_review_gateway.OfficialReviewProvider._forward

    def forwarded(self, path, raw, *args, **kwargs):
        try:
            body = forward(self, path, raw, *args, **kwargs)
        except Exception as error:
            capture.write("review", {"path": path, "request": _text(raw), "error": type(error).__name__})
            raise
        capture.write("review", {"path": path, "request": _text(raw), "reply": _text(body)})
        return body

    official_review_gateway.OfficialReviewProvider._forward = forwarded


def accept_staged_review(backend):
    """Let the bootstrap name a review already staged as a folder, ``{"runtime", "node"}``, as the product's
    review host accepts in development and tests (official_review_host.create_review_host), besides the
    installed ``{"archive", "unpackRoot", "node"}``. Only the review's shape is widened; every other check of
    the runtime stays the product's own."""
    product = backend._valid_model_runtime

    def valid(value):
        review = value.get("review") if type(value) is dict else None
        if (type(review) is dict and set(review) == {"runtime", "node"}
                and all(type(path) is str and Path(path).is_absolute() for path in review.values())):
            return product({key: item for key, item in value.items() if key != "review"})
        return product(value)

    backend._valid_model_runtime = valid
    return valid


def hold_upgrade_reread():
    """Keep the snapshot's records as they were frozen: the upgrade re-read (P5) is not started. On a
    snapshot written under an earlier ``REREAD_GENERATION`` it would read every original again in the
    background and give the cases new records, so the questions' anchor ids would no longer be found and
    two replays would not see the same input. A snapshot due for re-reading is re-read by the product
    first, and frozen after."""
    from app.services import upgrade_reread

    upgrade_reread.start_background = lambda: False


def set_reasoning(tokens):
    """One reasoning allowance for every turn of the review (decisions.review), its name following, as a
    reviewer of another allowance. For comparing allowances on the same questions only."""
    from app.services.decisions import review

    review.BLIND_REASONING = review.TOOL_TURN_REASONING = review.FINAL_REASONING = tokens
    review.REVIEW_VERSION = re.sub(r"reasoning-\d+-\d+-\d+", f"reasoning-{tokens}-{tokens}-{tokens}",
                                   review.REVIEW_VERSION)
    return review.REVIEW_VERSION


def main():
    sys.path.insert(0, str(ROOT))
    hold_upgrade_reread()
    if (tokens := os.environ.get("FT_REPLAY_REASONING")) is not None:
        print(json.dumps({"replay_reasoning": set_reasoning(int(tokens))}), file=sys.stderr, flush=True)
    if os.environ.get("FT_REPLAY_OPEN_PATHS") == "1":
        print(json.dumps({"replay_open_paths": open_paths()}), file=sys.stderr, flush=True)
    if folder := os.environ.get("FT_REPLAY_CAPTURE"):
        install_capture(Capture(folder))
    sys.argv = [str(ROOT / "desktop_backend.py")]
    import desktop_backend
    accept_staged_review(desktop_backend)
    # desktop_backend's own entry, on the module whose runtime check now also takes a staged review.
    try:
        desktop_backend.main()
    except (KeyboardInterrupt, BrokenPipeError):
        pass


if __name__ == "__main__":
    main()
