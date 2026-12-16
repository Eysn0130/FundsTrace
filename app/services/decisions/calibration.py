"""Which model conclusions may be written back, and at what confidence.

One entry per unit: a domain, a conclusion type, the path of the program check
that held, the question version and the model configuration. A unit without an
entry is unmeasured: its conclusions stay suggestions at their original
control. An entry is added only after a held-out run on real originals with
independent truth ended without a wrong adoption, in a commit of its own.

The table holds thresholds, counts and the digest of the sealed question set:
never a threshold without the measurement behind it.
"""
import re
from typing import NamedTuple

from . import registry


# "write": adopt at the original position. "suggest": prefill for the user's confirmation.
ACTIONS = ("write", "suggest")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CLAIM = re.compile(r"[A-Z][A-Z0-9-]{0,31}")
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:=-]{0,127}")
_DIGEST = re.compile(r"[0-9a-f]{64}")


class Entry(NamedTuple):
    domain: str
    # The conclusion type; in the import domain, the standard field.
    claim: str
    path: str
    # The question (packet and wording) version the measurement used.
    question: str
    # The model configuration: reviewer, thinking, temperature, cache, window and runtime parameters.
    model: str
    # Each first answer's least confidence, where the two agree.
    first_threshold: float
    # The reviewer's least confidence; None while review conclusions of this unit are unmeasured.
    review_threshold: float | None
    # The held-out run: conclusions that passed every gate, and how many of them were wrong.
    holdout_adopted: int
    holdout_errors: int
    # SHA-256 of the sealed held-out set (question and truth digests).
    set_sha256: str
    action: str = "write"


def _checked(entry):
    if not isinstance(entry, Entry) or entry.domain not in registry.DOMAINS:
        raise ValueError("a calibration entry names a registered domain")
    if not (type(entry.claim) is str and (_CLAIM.fullmatch(entry.claim) or _CODE.fullmatch(entry.claim))
            and type(entry.path) is str and _CODE.fullmatch(entry.path)):
        raise ValueError("a calibration entry names its conclusion type and path by codes")
    if not all(type(value) is str and _VERSION.fullmatch(value) for value in (entry.question, entry.model)):
        raise ValueError("a calibration entry names the question and model versions it measured")
    thresholds = [entry.first_threshold] + ([] if entry.review_threshold is None else [entry.review_threshold])
    if not all(type(value) in (int, float) and 0 < value <= 1 for value in thresholds):
        raise ValueError("calibrated thresholds are in (0, 1]")
    if (type(entry.holdout_adopted) is not int or entry.holdout_adopted < 1
            or type(entry.holdout_errors) is not int or entry.holdout_errors != 0):
        raise ValueError("an entry needs a held-out run with adoptions and no wrong one")
    if type(entry.set_sha256) is not str or not _DIGEST.fullmatch(entry.set_sha256):
        raise ValueError("an entry names its sealed held-out set")
    if entry.action not in ACTIONS:
        raise ValueError("an entry writes back or suggests")
    return entry


# Empty until a unit's held-out run is reviewed. One commit per entry.
ENTRIES: tuple[Entry, ...] = ()


def _index(entries):
    found = {}
    for entry in entries:
        key = _checked(entry)[:5]
        if key in found:
            raise ValueError("one calibration entry per unit")
        found[key] = entry
    return found


def lookup(domain, claim, path, question, model, *, entries=None):
    """The entry of exactly this unit, or None: nothing measured under another
    question or model configuration carries over."""
    return _index(ENTRIES if entries is None else entries).get((domain, claim, path, question, model))
