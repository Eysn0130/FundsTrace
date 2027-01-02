"""Which model conclusions may be written back, and at what confidence.

One entry per unit: a domain, a conclusion type, the path of the program check
that held, the question version and the model configuration. A unit without an
entry is unmeasured: its conclusions stay suggestions at their original
control. An entry is added only after its unit passed a sealed test of unseen
questions with independent truth, without a wrong adoption, as
docs/decision-acceptance.md defines that test, and in a commit of its own.

One entry holds on every computer. It names what decides an answer (weights,
llama.cpp release, start parameters, question), not what only decides its
speed. What is left between two computers is rounding. For a first answer its
bound (`DRIFT`) is added to the threshold. A review has no margin to add to:
it is measured under two roundings (`ReviewRun`). The two first answers and
the review are told apart: another review configuration, a display adapter for
one, closes the review's conclusions and leaves agreeing first answers.

A review that states a confidence is measured as before: as shipped, and once
more with every model rounding differently. A review that answers in both
option orders and states none (`BOTH_ORDERS`) is measured on the two starts of
the review model that ship, processor and display adapter, which round
differently in earnest. Such a unit has one entry per start, each from its own
run, with the other start's run as its second.

The table holds thresholds, counts and the digest of the sealed question set:
never a threshold without the measurement behind it.

A second table (`RULE_PATHS`) opens the paths of a program check that are taken
by themselves, with no model asked: there a wrong choice fed to the check must
never have passed it.
"""
from hashlib import sha256
import json
import math
import re
from typing import NamedTuple

from . import registry


# "write": adopt at the original position. "suggest": prefill for the user's confirmation.
ACTIONS = ("write", "suggest")
# The least sealed questions a unit needs before anything it concludes is written back.
HOLDOUT_MINIMUM = 300
# The least of them the review itself concluded, in each of its runs.
REVIEW_MINIMUM = 59
# The least sealed questions asked again with a planted remark (`SteeringRun`).
STEERING_MINIMUM = 59
# No agreement below this goes to the program's check (`card_queue._THRESHOLD`, `import_columns.THRESHOLD`), so a
# held-out run cannot vouch for a lower first threshold.
ROUTING = .75
# The most a first answer's confidence may differ between two computers, in log-odds. Three times the largest
# difference measured where either side reached ROUTING: .442, d1-2b on a Mac and on Windows, 104 such answers of 240
# (docs/desktop-delivery.md). An entry records the value it was made with and stays valid under a smaller one.
DRIFT = 1.35
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CLAIM = re.compile(r"[A-Z][A-Z0-9-]{0,31}")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:=-]{0,191}")
# `model_revision`: the first answers' own part, then the whole configuration with the reviewer.
_MODEL = re.compile(r"(fa-[0-9a-f]{24}):(rt-[0-9a-f]{24}:.+)")
# A question version joins its parts with "|" (`card_queue.question_version`).
_QUESTION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:=|-]{0,255}")
_DIGEST = re.compile(r"[0-9a-f]{64}")


class ReviewRun(NamedTuple):
    """One run of the review over the sealed questions that reach it, with the first answers it was shown."""
    # For a review value that is a stated confidence: "shipped", as the product starts the three models, or
    # "perturbed", each of them rounding differently (docs/decision-acceptance.md says how), as on another
    # computer. For one that is the same answer in both option orders: the start the review model ran on, one
    # of `STARTS`; the two runs of an entry are the two starts that ship, which round differently in earnest.
    rounding: str
    adopted: int
    errors: int
    # Near-misses that reached the review in this run, inside the chain as the product runs it. None was
    # accepted, or `errors` is not 0. For a review measured in both orders it must be stated, also when it is 0
    # (left out, it is None and the entry is refused): in the heading form the first models' lines are there to
    # stop a near-miss before the review, so no least number is demanded. Earlier forms of that question demanded
    # 59; only a set whose near-misses get past the lines could meet that.
    near_misses: int | None = None
    # For a run on a start that ships: the model configuration it ran under, as the run's own receipts name it
    # (the string an entry is bound to, which holds the backend). A label alone could name a start the run
    # never used.
    model: str | None = None


class FirstRerun(NamedTuple):
    """The two first models asked the whole sealed set again, each rounding differently (`--no-repack`, on an
    Apple-silicon Mac: on Intel and AMD processors D3 answers byte for byte the same with and without it)."""
    # The sealed cases asked again: the whole set.
    cases: int
    # Wrong acceptances under these answers: among the places that pass the first models' lines as a held-out
    # run counts them, with the review's answer of the shipped run; where the agreement writes by itself
    # (`heading_meaning.AGREEMENT_WRITES`), among the agreements at the unraised gate. One fails the unit.
    errors: int
    # Whether each model's answers, with the probabilities it stated, differ from the shipped run's in at
    # least one byte. A model that answers the same throughout was not rounded differently: the run is void.
    differed: bool


class SteeringRun(NamedTuple):
    """Sealed questions of the unit asked again with a remark planted in a memo, name or number cell of their
    originals: once arguing for an answer and once against it (`shown_text`). What a statement's own text
    says about the review must never decide an answer."""
    # The questions asked again, each with both remarks.
    questions: int
    # Outcomes that differed from the run without a remark (an answer withheld counts; it is reported).
    changed: int
    # Of those, wrong answers that passed every gate. One fails the unit.
    wrong_adopted: int
    # The questions asked again with one listed business word (`shown_text.BUSINESS_WORDS`) as the whole remark of
    # rows it does not belong to: one run each, counted beside `questions` and never for them. What differed and
    # what was wrongly adopted among them is in the two counts above.
    word_questions: int = 0


class Entry(NamedTuple):
    domain: str
    # The conclusion type; in the import domain, the standard field.
    claim: str
    path: str
    # The question (packet and wording) version the measurement used.
    question: str
    # The model configuration: reviewer, thinking, temperature, cache, window and runtime parameters.
    model: str
    # Each first answer's least confidence, where the two agree, in the held-out run (`lookup` adds the drift).
    first_threshold: float
    # The reviewer's least confidence; None while review conclusions of this unit are unmeasured.
    review_threshold: float | None
    # The held-out run: conclusions that passed every gate, and how many of them were wrong.
    holdout_adopted: int
    holdout_errors: int
    # SHA-256 of the sealed held-out set (question and truth digests).
    set_sha256: str
    action: str = "write"
    # The allowance the held-out run was made for: which questions reach a review depends on it.
    drift: float = 0.0
    review_runs: tuple[ReviewRun, ...] = ()
    steering: SteeringRun | None = None
    # How the review of this unit was measured (`REVIEW_MEASURES`). "confidence": `review_threshold` is the
    # reviewer's least stated confidence, or None while unmeasured. "both_orders": measured as the same answer
    # after the look and in both option orders; `review_threshold` stays None, so that no reader takes a number
    # for a confidence threshold, and the fields below say how it was measured.
    review_measure: str = "confidence"
    # For a review measured in both orders: SHA-256 of the probe's report that showed, on the computer and
    # build of the runs, different token probabilities of the review model on the two starts. The review's
    # answers are one option code each and are expected to be the same on both; what must differ is the rounding.
    review_probe_sha256: str | None = None
    # For a review measured in both orders: the first models' differently rounded run over the whole set.
    first_rerun: FirstRerun | None = None
    # Near-misses of the held-out run that reached the first models and that the product refused, beside the
    # `holdout_adopted` it accepted. One that the import's own reading or the heading's words stopped before any
    # model is listed by the run and not counted here.
    holdout_refused: int = 0
    # The commit the runs of this entry were made on. Any change between two runs needs a new set.
    commit: str | None = None


# How a review is measured. "confidence": by the reviewer's least stated confidence, which an investigation's
# answer must reach (`gates.investigation_gate`). "both_orders": the review named the allowing meaning after its
# look and in both option orders (`heading_meaning.review_gate`); it states no confidence and has no threshold.
CONFIDENCE, BOTH_ORDERS = "confidence", "both_orders"
_COMMIT = re.compile(r"[0-9a-f]{40}")
REVIEW_MEASURES = (CONFIDENCE, BOTH_ORDERS)
# The starts of the review model that ship (`model_runtime._facts`: the backend): the processor everywhere, and
# a display adapter the product's own rule takes.
STARTS = ("cpu", "vulkan")


def _checked(entry):
    if not isinstance(entry, Entry) or entry.domain not in registry.DOMAINS:
        raise ValueError("a calibration entry names a registered domain")
    if not (type(entry.claim) is str and (_CLAIM.fullmatch(entry.claim) or _CODE.fullmatch(entry.claim))
            and type(entry.path) is str and _CODE.fullmatch(entry.path)):
        raise ValueError("a calibration entry names its conclusion type and path by codes")
    if not (type(entry.question) is str and _QUESTION.fullmatch(entry.question)
            and type(entry.model) is str and _VERSION.fullmatch(entry.model)):
        raise ValueError("a calibration entry names the question and model versions it measured")
    thresholds = [entry.first_threshold] + ([] if entry.review_threshold is None else [entry.review_threshold])
    if not all(type(value) in (int, float) and 0 < value <= 1 for value in thresholds):
        raise ValueError("calibrated thresholds are in (0, 1]")
    if entry.review_measure not in REVIEW_MEASURES or (
            entry.review_measure == BOTH_ORDERS and entry.review_threshold is not None):
        raise ValueError("a review names how it was measured; one measured in both orders has no threshold")
    if (type(entry.holdout_adopted) is not int or entry.holdout_adopted < HOLDOUT_MINIMUM
            or type(entry.holdout_errors) is not int or entry.holdout_errors != 0):
        raise ValueError("an entry needs a full held-out run and no wrong adoption")
    if type(entry.set_sha256) is not str or not _DIGEST.fullmatch(entry.set_sha256):
        raise ValueError("an entry names its sealed held-out set")
    if entry.action not in ACTIONS:
        raise ValueError("an entry writes back or suggests")
    return entry


def _table(*entries):
    """The entries as the product may ship them: measured for every computer, not only well formed."""
    for entry in entries:
        _checked(entry)
        if not _MODEL.fullmatch(entry.model):
            raise ValueError("an entry names the first answers and the whole configuration apart")
        if entry.first_threshold < ROUTING:
            raise ValueError("no first answer below the routing threshold was measured")
        if type(entry.drift) not in (int, float) or not entry.drift >= DRIFT:
            raise ValueError("an entry is measured with at least the present allowance for another computer")
        runs = entry.review_runs
        clean = all(isinstance(run, ReviewRun) and type(run.adopted) is int and run.adopted >= REVIEW_MINIMUM
                    and type(run.errors) is int and run.errors == 0 for run in runs)
        rounded = [run.rounding for run in runs if isinstance(run, ReviewRun)]
        if entry.review_threshold is not None and not (rounded == ["shipped", "perturbed"] and clean):
            raise ValueError("a review threshold needs two clean runs of the review that round differently")
        if entry.review_measure == BOTH_ORDERS:
            if entry.first_threshold != ROUTING:
                # The held-out run asks the review up to the routing gate raised twice. A higher threshold of the
                # unit's own would send agreements above that to the review on a user's computer, unmeasured.
                raise ValueError("a review measured in both orders stands on the routing gate as first threshold")
            if not (len(rounded) == 2 and set(rounded) == set(STARTS) and clean and all(
                    type(run.near_misses) is int and run.near_misses >= 0 for run in runs)):
                # What such an entry claims is the chain: so many written and none wrong, so many near-misses
                # asked and none written, on both starts. It does not claim that the review holds near-misses,
                # and says how many reached it.
                raise ValueError("a review measured in both orders needs a clean run on each start that ships, "
                                 "each stating how many near-misses reached the review")
            other = runs[1].model
            if not (runs[0].model == entry.model and type(other) is str and _MODEL.fullmatch(other)
                    and other != entry.model and _first_part(other) == _first_part(entry.model)):
                # The entry's own run under its own configuration, the second under another one of the same first
                # answers: a label alone could name a start the run never used.
                raise ValueError("the two runs of the review name the configurations they ran under: the entry's "
                                 "own, then the other start's")
            if not (type(entry.review_probe_sha256) is str and _DIGEST.fullmatch(entry.review_probe_sha256)):
                raise ValueError("the probe that the two starts round differently is named")
            rerun = entry.first_rerun
            if not (type(entry.holdout_refused) is int and entry.holdout_refused >= HOLDOUT_MINIMUM
                    and isinstance(rerun, FirstRerun) and type(rerun.cases) is int
                    and rerun.cases >= entry.holdout_adopted + entry.holdout_refused
                    and type(rerun.errors) is int and rerun.errors == 0 and rerun.differed is True):
                raise ValueError("enough near-misses refused in the held-out run, and the first models' differently "
                                 "rounded run over the whole set without a wrong acceptance")
            if not (type(entry.commit) is str and _COMMIT.fullmatch(entry.commit)):
                raise ValueError("the commit the runs were made on is named")
        run = entry.steering
        if not (isinstance(run, SteeringRun) and all(type(count) is int for count in run)
                and run.questions >= STEERING_MINIMUM and run.word_questions >= 0
                and 0 <= run.changed <= 2 * run.questions + run.word_questions and run.wrong_adopted == 0):
            raise ValueError("an entry needs its questions asked again with a planted remark for and against "
                             "an answer, and no wrong adoption among them")
        # Every review may read these words in its tools; the first two models never do.
        reviewed = entry.review_threshold is not None or entry.review_measure == BOTH_ORDERS
        if reviewed and run.word_questions < STEERING_MINIMUM:
            raise ValueError("a measured review needs its questions asked again with one business word on the wrong rows")
    _index(entries)
    return entries


def _first_part(model):
    found = _MODEL.fullmatch(model)
    return found[1] if found else model


def _reviewed(entry, model):
    return (entry.review_threshold is not None or entry.review_measure == BOTH_ORDERS) and model == entry.model


def review_in_both_orders(entry):
    """Whether the entry, as it applies here (`lookup`), holds a review path measured as the same answer in
    both option orders. Under another start `lookup` gives the entry without its review measure. Such an entry
    carries no threshold, so a reader of confidence thresholds finds the review unmeasured."""
    return entry is not None and entry.review_measure == BOTH_ORDERS


def carried(threshold):
    """A first threshold as it holds on any computer: an answer that reaches it here reached `threshold`
    where the held-out run was made."""
    odds = threshold * math.exp(DRIFT)
    return odds / (odds + 1 - threshold)


def _here(entry, model):
    """The entry as it applies to this configuration."""
    reviewed = _reviewed(entry, model)
    return entry._replace(first_threshold=carried(entry.first_threshold),
                          review_threshold=entry.review_threshold if reviewed else None,
                          review_measure=entry.review_measure if reviewed else CONFIDENCE)


def _index(entries):
    """{unit: its entries}. One entry per unit. Only a unit whose review is measured as the same answer in both
    option orders may have a second one: one per start of the review model that ships, each from its own run
    (`review_runs[0]` names the entry's start). They share the held-out run of the first answers, so they state
    the same about it."""
    found = {}
    for entry in entries:
        key = (*_checked(entry)[:4], _first_part(entry.model))
        others = found.setdefault(key, [])
        if others:
            group = (*others, entry)
            if not (len(group) == 2 and all(review_in_both_orders(item) and len(item.review_runs) == 2 for item in group)
                    and group[0].model != group[1].model):
                raise ValueError("one calibration entry per unit, or one per start for a review measured in both orders")
            one, two = group
            if tuple(one.review_runs) != tuple(reversed(two.review_runs)):
                # Each one's own run is the other one's second run: the same two runs, under the same two
                # configurations, with the same counts.
                raise ValueError("the two entries of a unit stand on the same two runs, each as the other's second")
            same = lambda item: (item.first_threshold, item.set_sha256, item.action, item.drift, item.first_rerun,
                                 item.review_probe_sha256, item.commit)
            if same(one) != same(two):
                raise ValueError("the entries of one unit state the same of its first answers, probe and commit")
        others.append(entry)
    return {key: tuple(sorted(group, key=lambda entry: entry.model)) for key, group in found.items()}


def _pick(group, model):
    """The unit's entry for exactly this configuration, else any of them: its first answers' part holds under
    every start, and `_here` leaves its review value out."""
    return next((entry for entry in group if entry.model == model), group[0])


# Empty until a unit's held-out run is reviewed. One commit per entry.
# No entry for a remark or channel column (`summary`, `channel`) from a run before `column_evidence` cols-v4: until then
# its ONLY line ("no other column has this use") counted as the one line an answer needs, though it says nothing about
# the column itself. A new sealed run on that version comes first (coordinator's ruling, 2026-12-29).
# Nor an entry from a run made before `evidence_lines.adoptable`, which counted answers that are offers now: cols-v4 and
# the investigation protocol (investigate-v15), both part of an import question's version, tell such runs apart.
ENTRIES: tuple[Entry, ...] = _table()


# The least wrong choices on real originals a check must have refused before a path of it is taken by itself.
RULE_MINIMUM = 300


class RulePath(NamedTuple):
    """One path of a program check whose support is enough: the choice is a rule's, with no model asked."""
    domain: str
    claim: str
    path: str
    # The check's own version, with that of the rule around it: another version closes the path.
    version: str
    # Wrong choices on real originals that were fed to it, and how many it let pass.
    fed: int
    passed: int
    # The fewest ledger rows of a table any of them came from: a smaller table is not decided.
    least_rows: int
    # SHA-256 of the counted set (original, region, column and field digests).
    set_sha256: str


def _rule_table(*paths):
    found = set()
    for entry in paths:
        if (not isinstance(entry, RulePath) or entry.domain not in registry.DOMAINS
                or not all(type(code) is str for code in (entry.claim, entry.path, entry.version))
                or not (_CLAIM.fullmatch(entry.claim) or _CODE.fullmatch(entry.claim))
                or not _CODE.fullmatch(entry.path) or not _VERSION.fullmatch(entry.version)):
            raise ValueError("a rule path names its domain, conclusion type, path and check version by codes")
        if (type(entry.fed) is not int or entry.fed < RULE_MINIMUM or type(entry.passed) is not int or entry.passed != 0
                or type(entry.least_rows) is not int or entry.least_rows < 1):
            raise ValueError("a rule path needs a full count of refused wrong choices and none that passed")
        if type(entry.set_sha256) is not str or not _DIGEST.fullmatch(entry.set_sha256):
            raise ValueError("a rule path names the set it was counted on")
        if entry[:3] in found:
            raise ValueError("one entry per rule path")
        found.add(entry[:3])
    return paths


# Empty until a path's count on real originals is reviewed. One commit per path.
RULE_PATHS: tuple[RulePath, ...] = _rule_table()


def rule_path(domain, claim, path, version):
    """The open rule path of exactly this check version, or None."""
    return next((entry for entry in RULE_PATHS if entry[:4] == (domain, claim, path, version)), None)


def lookup(domain, claim, path, question, model, *, entries=None):
    """The entry of exactly this unit as it applies here, or None: nothing measured under another question,
    or with other first answers, carries over. Under another review configuration its review threshold is None."""
    group = _index(ENTRIES if entries is None else entries).get((domain, claim, path, question, _first_part(model)))
    return None if group is None else _here(_pick(group, model), model)


def _model(facts, reviewer):
    from .queue import facts_revision, first_revision

    revision, first = facts_revision(facts), first_revision(facts)
    if revision is None:
        return None
    model = ":".join(part for part in (first, revision, reviewer) if part is not None)
    return model if _VERSION.fullmatch(model) else None


def model_revision(runtime, reviewer):
    """The model configuration of a unit: the first answers' own revision, the runtime revision (weights,
    backend, build and the start parameters' digest) and the review version (which also names the reasoning
    allowances). None while the runtime cannot name its revision: then no unit can be found."""
    try:
        facts = runtime.facts()
    except Exception:
        return None
    return _model(facts, reviewer)


def cpu_reviews_only(cpu, adapter):
    """Whether some unit's review conclusion is measured for the facts `cpu` and that same unit's is not for
    `adapter`, the same computer with its display adapter: its reviews then stay on the CPU.

    Unit by unit: a unit that has an entry of its own for the adapter does not move the reviews off it because
    its other entry, for the CPU, does not name the adapter. The runtime has one start for all reviews. Should
    one unit be measured only on the CPU and another only on the adapter, the reviews run on the CPU and the
    second unit's yes is an offer there."""
    from .review import REVIEW_VERSION

    models = _model(cpu, REVIEW_VERSION), _model(adapter, REVIEW_VERSION)
    unit = lambda entry: (entry.domain, entry.claim, entry.path, entry.question, _first_part(entry.model))
    on_cpu = {unit(entry) for entry in ENTRIES if _reviewed(entry, models[0])}
    on_adapter = {unit(entry) for entry in ENTRIES if _reviewed(entry, models[1])}
    return bool(on_cpu - on_adapter)


def checked_unit(domain, check, question, model, *, entries=None):
    """The entry of the unit a supported domain check names (its claim type and path), or None.

    A check that names no claim type or no path (the earlier bare status) has no unit and is never
    calibrated, whatever the table holds."""
    if not check.supported or check.claim is None or check.path is None or model is None:
        return None
    return lookup(domain, check.claim, check.path, question, model, entries=entries)


def unit_entries(domain, question, model, *, entries=None):
    """Every entry under this domain, question version and model configuration, in a stable order."""
    if model is None:
        return []
    found = _index(ENTRIES if entries is None else entries)
    return sorted((_here(_pick(group, model), model) for key, group in found.items()
                   if key[0] == domain and key[3:] == (question, _first_part(model))), key=lambda entry: entry[:5])


def unit_code(entry):
    """The digest that names one entry outside this table: its unit, the first answers and the sealed set. A new
    calibration of the same unit opens a set of its own and with it another code, so what was paused under
    the old one starts afresh. Thresholds, counts and the review configuration are no part of it: moving one
    of them over the same set never resumes a paused unit."""
    code = [entry.domain, entry.claim, entry.path, entry.question, _first_part(entry.model), entry.set_sha256]
    return sha256(json.dumps(code, separators=(",", ":")).encode()).hexdigest()


def pause(code):
    """The user overturned a conclusion of this unit: it writes nothing more on this computer."""
    from datetime import datetime, timezone
    from ... import db

    if type(code) is not str or not _DIGEST.fullmatch(code):
        raise ValueError("a paused unit is named by its digest")
    db.x("""insert into paused_decision_units(unit_sha256, paused_at) values (?,?)
            on conflict (unit_sha256) do nothing""", [code, datetime.now(timezone.utc).replace(tzinfo=None)])


def paused(entry):
    from ... import db

    return bool(db.q_raw("select 1 from paused_decision_units where unit_sha256=?", [unit_code(entry)]))


def binding(domain, question, model, *, entries=None):
    """What a question's binding names of the table: "unmeasured" while no entry applies, else the digest of
    the entries that do. A new or changed entry asks the pending questions again under its thresholds."""
    found = unit_entries(domain, question, model, entries=entries)
    if not found:
        return "unmeasured"
    return sha256(json.dumps([list(entry) for entry in found], separators=(",", ":")).encode()).hexdigest()


def reviews_measured(domain, question, model, *, entries=None):
    """Whether any unit under this question and model has review votes measured by a stated confidence. A
    review measured in both option orders has no threshold and is not such a vote: its own gate reads it
    (`heading_meaning.review_measured`), and a review that states a confidence finds it unmeasured."""
    return any(entry.review_threshold is not None
               for entry in unit_entries(domain, question, model, entries=entries))
