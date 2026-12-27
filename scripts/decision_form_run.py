"""Development run of the two heading questions alone: what each model says of a heading, whatever the others said.

Not packaged and never run by the product. It is `decision_set_run.py` with another recorder and two kinds of its
own, so it takes the same options, skips what is already answered and goes on after a stop:

    python scripts/decision_form_run.py form-number|form-party --set QUESTIONS --out ANSWERS --runtime runtime.json \\
        [--start cpu|vulkan] [--first 1 --last 600] [--data DIR] [--timeout 900] [--device NAME] [--split]

The questions come up by the product's own path: the files are imported, the program finds the column and proves the
number, and its queue asks. Only what follows is widened, for the measurement:
  - the two first models answer in both option orders, and the probability of every option is kept (`first`);
  - the review model gives its two answers for every heading with all headings of the table in front and nothing of
    a look (`blind`), which is also what it is asked in the form that does not show the look's results again;
  - where D3-nano gives the allowing meaning at least LOOK in either order, the review also looks with the
    question's own tools, and gives its two answers again with the look's results in front as well, whatever it
    named (`reviews`). At LOOK 0 it looks for every heading.
With FORM_REVIEW=lines the review model is asked nothing where a first model gives the allowing meaning less than a
sealed run's support line (`heading_meaning.held_out`): no yes can come of such a heading, and most of a run's time is
spent on changing the models. Such a line holds the first models' answers alone.
With FORM_PLACES=all a run also asks about headings the proof's word lists refuse, so that the models are measured on
every heading the form asks about and the import has not settled; which of them the product would ask is counted apart from this run.
Nothing here decides anything. No case is traced and no answer is written into an original.

A line of answers.jsonl is {"id", "asked"}; what the models said stands in details.jsonl, by code only.
form-party reads its first files once for all questions that name the same ones.
"""
from hashlib import sha256
import json
import os
import time

import decision_set_run as frame

LOOK = 0
LINES = os.environ.get("FORM_REVIEW") == "lines"
PLACES = os.environ.get("FORM_PLACES") == "all"
# With FORM_RIVALS=off import's question is asked beside another unsettled account column too. It shows what that rule
# holds back; a run that decides anything leaves it on.
RIVALS = os.environ.get("FORM_RIVALS") != "off"


class Recorder(frame.Recorder):
    """Keeps the first models' readings and hands the program readings that say nothing, so that it asks the review."""

    def clear(self):
        super().clear()
        self.blind, self.first, self.looked, self.below = [], [], None, False

    def __enter__(self):
        super().__enter__()
        meaning, ask, look = self.meaning, self.meaning.ask, self.meaning.look
        kept, first_answers = self.kept["ask_review"], self.native.first_answers

        def told(provider, material, question, options, active):
            answers = first_answers(provider, material, question, options, active)
            exchange = getattr(provider, "_first_review", None)
            self.first.append(None if answers is None or exchange is None else {"order": list(options), "probabilities": {
                tag: json.loads(text)["answers"]["choice"].get("probabilities") if isinstance(text, (str, bytes))
                else text["answers"]["choice"].get("probabilities") for tag, text in exchange.pair.responses.items()}})
            return answers

        def unread(provider, kind, places, active):
            found = ask(provider, kind, places, active)
            if found is None:
                return None
            silent, support = [], meaning.held_out()["support"]
            self.below = LINES and all(self.first) and any(
                one["probabilities"][tag][kind.yes] < line for one in self.first for tag, line in support.items())
            for readings in found:
                # No meaning, and support enough for the review to be asked (`heading_meaning.plan`).
                nothing = meaning.Readings({tag: meaning.Reading(None, None, *((0.0, None, None) if self.below else (1.0, float("inf"), float("inf")))) for tag in readings})
                nothing.digests, nothing.receipts = readings.digests, readings.receipts
                silent.append(nothing)
            return tuple(silent)

        def answers(into, provider, kind, place, active, looked, table):
            began = time.monotonic()
            found = kept(provider, kind, *place, active, looked=looked, measure=True, table=table)
            into.append(None if found is None else {**found._asdict(), "seconds": round(time.monotonic() - began, 1)})
            return found

        def looking(provider, kind, heading, fact, decision, tools, schemas, binding, active, **more):
            known = [one["probabilities"]["d3-nano"][kind.yes] for one in self.first if one]
            self.looked = not known or max(known) >= LOOK
            found = None
            if self.looked:
                found = look(provider, kind, heading, fact, decision, tools, schemas, binding, active, **more)
            if found is None or found.answer is None:
                answers(self.blind, provider, kind, (heading, fact), active, None, more.get("table"))
            if self.looked:
                return found
            failed = meaning.investigate.AgentResult(None, "investigation_reply_invalid", stage="not_looked")
            return meaning.Look(None, failed.reason, (), failed, meaning._place(kind, heading, fact))

        def measured(provider, kind, heading, fact, active, *, looked=None, measure=False, table=None):
            if looked is None or looked.answer is None:
                return kept(provider, kind, heading, fact, active, looked=looked, table=table)
            answers(self.blind, provider, kind, (heading, fact), active, None, table)
            return answers(self.reviews, provider, kind, (heading, fact), active, looked, table)

        self.native.first_answers = told
        meaning.ask, meaning.look, meaning.ask_review = unread, looking, measured
        return self


def _attempts(case):
    """[[outcome, reason], ...]: how the product's own record says each question of the case ended. One that broke off, by the
    product's rule for asking again, or was never put is no answer: the case is run again. None at all: the program found no question."""
    from app import db
    from app.services.decisions import number_question

    last = {row["position"]: [row["outcome"], row["reason"]] for row in db.q_raw(
        "select position,outcome,reason from model_attempts where case_id=? and domain=? order by recorded_at,rowid", [case, number_question.DOMAIN])}
    for outcome, reason in last.values():
        if outcome not in ("adopted", "undecided", "over_budget") or reason == number_question.UNREAD:
            raise frame.Unfinished("question_" + (reason or outcome))
    if set(number_question.pending(case)) - last.keys():
        raise frame.Unfinished("question_not_put")
    return list(last.values())


def _told(recorder, attempts=None):
    """(the answer line, the details) of one heading. A turn that broke off leaves no answer: the case is run again. With
    `attempts` the product's record has already said that the review came to its end, whatever it said there."""
    from app.services.decisions import queue

    asked = bool(recorder.readings)
    if asked:
        named = recorder.looks[0] if recorder.looks else None
        wanted = [recorder.readings] if recorder.below else [
                  recorder.readings, recorder.blind, *([recorder.looks] if recorder.looked else ()),
                  *([recorder.reviews] if named and named["answer"] else ())]
        if any(len(kept) != 1 or kept[0] is None for kept in wanted) or len(recorder.first) != 2 or None in recorder.first:
            raise frame.Unfinished("form_incomplete")
        if attempts is None and named and named["answer"] is None and named["reason"] in queue._OUTCOMES:
            raise frame.Unfinished("form_" + named["reason"])
        if attempts is None and (broken := next((one["failure"] for one in (*recorder.reviews, *recorder.blind) if one["failure"]), None)):
            raise frame.Unfinished("form_" + broken)
    return {"asked": asked}, {"first": recorder.first, "readings": recorder.readings, "looks": recorder.looks, "reviews": recorder.reviews,
                              "blind": recorder.blind,
                              "attempts": attempts, "review": "lines" if LINES else "every", "places": "all" if PLACES else "asked"}, None


def number(client, app, question, folder, recorder, timeout):
    """The number question of one case: every file imported, the books set as main accounts, the canvas read once."""
    import decision_set_number as own
    from app import number_proof

    if PLACES:
        number_proof._witnessed = lambda *_, **__: None  # This process measures and writes no answer.
    case = int(client.post("/api/v1/cases", json={"name": f"form-{time.time_ns()}"}).json()["id"])
    for name in question["files"]:
        own._import(client, case, name, (folder / name).read_bytes(), timeout)
    for account in question["books"]:
        own._ok(client.post("/api/main-accounts", json={"case_id": case, "account": account}), "main_account")
    recorder.clear()
    with own.measuring(client.app.state.model_runtime):
        own._ok(client.get("/api/graph", params={"case_id": case}), "graph")
        if not own.queue.for_app(app).wait_idle(timeout):
            raise TimeoutError("the question did not finish")
        attempts = _attempts(case)
    return _told(recorder, attempts)


_cases = {}


def party(client, app, question, folder, recorder, timeout):
    """The question of one table's column, in a case that already holds the first files."""
    from app.services.decisions import import_party_proof, import_queue

    if PLACES:
        import_party_proof.heading_speaks = lambda heading: True  # This process measures; the form's own refusals stay.
    if not RIVALS:
        import_party_proof.rivals = lambda region, column: ()
    first = [(folder / name).read_bytes() for name in question["first"]]
    key = tuple(sha256(content).hexdigest() for content in first)
    if key not in _cases:
        case = int(client.post("/api/v1/cases", json={"name": f"form-{time.time_ns()}"}).json()["id"])
        for name in question["first"]:
            job = frame._job(client, case, frame._preview(client, case, folder / name))
            if job["stage"] != "done":
                raise RuntimeError(f"a first file was not imported: {job['stage']}")
        if not import_queue.settle(app, timeout):
            raise TimeoutError("the questions of the first files did not finish")
        _cases[key] = case
    recorder.clear()
    view = frame._preview(client, _cases[key], folder / question["table"])
    if "import_id" not in view:
        raise RuntimeError(f"the table could not be opened: {view.get('code')}")
    if not import_queue.settle(app, timeout):
        raise TimeoutError("the table's question did not finish")
    return _told(recorder)


frame.Recorder = Recorder
frame.KINDS = {"form-number": number, "form-party": party}

if __name__ == "__main__":
    frame.main()
