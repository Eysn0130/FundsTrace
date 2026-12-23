"""What a domain's program check says about one conclusion a model proposed.

A model names a conclusion; it never proves one. The domain rereads the
originals, lists every competing explanation itself and tries to exclude each
with a fact it recomputes. `Verified` is the record of that check, in a shape
the three domains share: codes, positions in the originals, counts and
digests. It never holds a cell value, a header text or a model reply.
"""
from collections.abc import Mapping
import re
from typing import NamedTuple


STATUSES = ("supported", "insufficient", "refuted")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CLAIM = re.compile(r"[A-Z][A-Z0-9-]{0,31}")
_RIVAL = re.compile(r"[a-z][a-z0-9_]{0,31}:[A-Za-z0-9_.-]{1,64}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
# The kinds of fact a domain may cite: registered once, by the module that recomputes them.
_KINDS: set[str] = set()
# A conclusion the rules could not prove and the program could only check around a model's answer. Its
# calibration never shares a unit with the proved form of the same conclusion.
ASSESSED = "-ASSESSED"


def register_kinds(kinds):
    kinds = set(kinds)
    if not all(type(kind) is str and _CODE.fullmatch(kind) for kind in kinds):
        raise ValueError("fact kinds must be codes")
    _KINDS.update(kinds)


class Fact(NamedTuple):
    """One fact of the originals the program recomputed for this check."""
    # A registered kind.
    kind: str
    # Where the originals show it, by domain: same-pair and trace
    # ((source_id, record_no[, column]), ...); import ((member_path,
    # header_row, column[, physical_row]), ...). Flat tuples of strings and integers.
    places: tuple
    # Counts only. A figure that could quote the original does not belong here.
    numbers: Mapping[str, int]
    # SHA-256 of what the recomputation read, for checking again after a cold start.
    digest: str


class Exclusion(NamedTuple):
    """One competing explanation and whether a fact removed it."""
    # "<kind>:<target>", for example "row:R5", "absent:payee" or "column:12".
    rival: str
    # The fact that excludes it; None while it stands.
    fact: Fact | None

    @property
    def excluded(self):
        return self.fact is not None


class Verified(NamedTuple):
    status: str
    # The conclusion's type as the domain names it, for example "PAIR-SAME".
    claim: str | None = None
    # The path of the check that held; None unless supported.
    path: str | None = None
    # Why the check did not hold: a reason code registered with the receipts.
    reason: str | None = None
    facts: tuple[Fact, ...] = ()
    exclusions: tuple[Exclusion, ...] = ()
    # SHA-256 of the complete competition the program listed.
    scope_digest: str | None = None

    @property
    def supported(self):
        return self.status == "supported"


def _check_fact(fact):
    if not isinstance(fact, Fact) or fact.kind not in _KINDS:
        raise ValueError("a claim cites registered facts")
    if not (isinstance(fact.places, tuple) and all(
            isinstance(place, tuple) and all(type(part) in (str, int) for part in place) for place in fact.places)):
        raise ValueError("a fact's places are flat tuples of strings and integers")
    if not (isinstance(fact.numbers, Mapping) and all(
            type(key) is str and _CODE.fullmatch(key) and type(value) is int and value >= 0
            for key, value in fact.numbers.items())):
        raise ValueError("a fact's numbers are named counts")
    if type(fact.digest) is not str or not _DIGEST.fullmatch(fact.digest):
        raise ValueError("a fact carries the digest of what was read")


def checked(value):
    """The domain's answer as a `Verified`, refusing a malformed one.

    A bare status string is the earlier form of a domain check: it carries no
    claim type and no path. A supported result must have excluded every rival
    it listed, so a caller cannot publish past an open one by mistake.
    """
    if type(value) is str:
        if value not in STATUSES:
            raise ValueError("unregistered verification status")
        return Verified(value)
    if not isinstance(value, Verified) or value.status not in STATUSES:
        raise ValueError("a domain check returns a Verified")
    if value.claim is not None and not (type(value.claim) is str and _CLAIM.fullmatch(value.claim)):
        raise ValueError("a claim type is a code")
    for code in (value.path, value.reason):
        if code is not None and not (type(code) is str and _CODE.fullmatch(code)):
            raise ValueError("paths and reasons are codes")
    if value.scope_digest is not None and not (type(value.scope_digest) is str and _DIGEST.fullmatch(value.scope_digest)):
        raise ValueError("the competition scope is named by its digest")
    for fact in value.facts:
        _check_fact(fact)
    for item in value.exclusions:
        if not isinstance(item, Exclusion) or type(item.rival) is not str or not _RIVAL.fullmatch(item.rival):
            raise ValueError("an exclusion names its rival by a code")
        if item.fact is not None:
            _check_fact(item.fact)
    if value.supported:
        if value.reason is not None or any(not item.excluded for item in value.exclusions):
            raise ValueError("a supported claim leaves no rival standing and gives no refusal")
        if value.path is not None and value.claim is None:
            raise ValueError("a path belongs to a claim type")
        if assessed(value) and not (value.path and value.facts and value.scope_digest and value.exclusions):
            raise ValueError("an assessed claim names its path, its facts and the whole competition it excluded")
    elif value.path is not None:
        raise ValueError("only a supported claim names the path that held")
    return value


def assessed(value):
    """Whether this check is of the assessed level."""
    return value.claim is not None and value.claim.endswith(ASSESSED)


def same_ground(one, other):
    """Whether two supported checks rest on the same conclusion type, path and competition."""
    return (one.supported and other.supported
            and (one.claim, one.path, one.scope_digest) == (other.claim, other.path, other.scope_digest))


def counts(value):
    """What the attempt receipt keeps of a check: counts, never a place or a value."""
    return {"claim_rivals": len(value.exclusions),
            "claim_excluded": sum(1 for item in value.exclusions if item.excluded),
            "claim_facts": len(value.facts)}
