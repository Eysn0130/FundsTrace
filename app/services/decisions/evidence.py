"""Read-only evidence tools for the review's stepwise investigation (G1').

Two ways run the same tools: the product runs one between two tool-free
review calls and hands its finding to the next step (the baseline,
`investigate`), or the background agent in
the official host calls them itself as read-only MCP tools, the host keeping
the step limit, retries and time. Each domain's
tools live in `evidence_import`, `evidence_pair` and `evidence_trace` and are
listed in their module's `TOOLS`.

A tool reads the original only (through the session's retained snapshot),
writes nothing, and gives the same bytes for the same input. Its finding is
one short conclusion with a few numbers and the original cells it cites.
"""
from collections.abc import Callable, Mapping
from typing import Any, NamedTuple


class Finding(NamedTuple):
    # One sentence and a few numbers, within the tool's limit (cut and marked otherwise).
    text: str
    # The figures the program judges by (for example same_rows, differ_rows,
    # first_differ_row). A figure the tool could not read is left out, never 0.
    numbers: Mapping[str, int | str]
    # The original places cited, by domain: import ((member_path, physical_row,
    # column), ...), columns from 1; same-pair and trace ((source_id, record_no), ...),
    # the registered record numbers; a search of a book's originals for a number
    # (`evidence_number`) ((member digest, heading row, column, "ledger" | "outside"), ...),
    # never a member's path. Checking a citation against the original
    # follows its domain's form. Each place is a flat tuple of strings and integers.
    cited: tuple
    truncated: bool


class OriginalCells(Finding):
    """The granting reader rendered nonempty original values for this exact question.

    A locator or a derived result may cite the same positions without
    returning their contents. Only the reader of the retained cells can
    distinguish that case, before the result is serialized.
    """
    __slots__ = ()


class Tool(NamedTuple):
    # The most characters `text` may carry: 300 for profiles, comparisons and
    # declarations, 1500 for lists.
    limit: int
    # run(binding, target) -> Finding; `target` names what the step looks at, e.g. {"column": 3}.
    run: Callable[[Mapping[str, Any], Mapping[str, Any]], Finding]
    # One plain sentence for the model: what the tool looks at and what it returns.
    description: str
    # JSON schema of `target` (an object, no additional properties). The same
    # tool is run by the product between two review calls, or offered to the
    # background agent in the official host as a read-only MCP tool whose
    # arguments are `target`; the binding is never the model's to choose.
    target_schema: Mapping[str, Any]
    # The keys of `target` that are open texts, each `{"type": "string", "minLength": 1, "maxLength": N}`: lent
    # only to the background agent through the review gate, which records them by digest and length.
    texts: tuple = ()


class Unavailable(Exception):
    """The tool cannot read now (the original is gone, the time is up); `args[0]` is a reason code."""


_CUT = "（已截断）"


def render(text, limit):
    """`text` within `limit` characters, and whether it was cut."""
    if type(limit) is not int or limit <= len(_CUT):
        raise ValueError("a tool limit must leave room for the cut mark")
    if len(text) <= limit:
        return text, False
    return text[:limit - len(_CUT)] + _CUT, True


# --- the opening dossier: what the first answers and the review read first ---

# The most a dossier and its options may carry, and the most records it may show. Past either the question is
# over budget: competition is never cut to fit (a cut rival would be excluded for the model).
DOSSIER_CHARS = 6_000
DOSSIER_RECORDS = 24


class Dossier(NamedTuple):
    # The dossier format version (part of the question version and of the calibration key).
    version: str
    # The JSON text the models read; None when over budget.
    text: str | None
    # Record code ("R0", "R1", ...) -> its registered place (source_id, record_no); for the program only.
    refs: Mapping[str, tuple]
    # The program's complete competition, by rival code ("row:R3", "opening:balance", ...), in listed order.
    rivals: tuple[str, ...]
    # SHA-256 of `text` (of the refused content when over budget).
    digest: str
    # None, or why the question is over budget: "rows" or "chars".
    over: str | None = None


def _dump(value):
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def dossier(version, head, records, rivals, options):
    """The dossier of one question.

    `head` holds the fields shared by every record (member, header row, ...); `records` maps a record code to
    {"原行": physical row, "place": (source_id, record_no), "cells": [[column, heading, value], ...]} with values
    exactly as the original writes them (None a physically missing cell, "" an explicitly empty one); `rivals`
    maps each rival code to its fixed program sentence; `options` are the question's options as offered (the
    abstention included). A long dossier gives each heading once ("列号、表头") and each record's values with
    their columns ("列号、原值"); one that is still too long is refused, never cut.
    """
    from hashlib import sha256

    listed = [{"代码": code, "说明": sentence} for code, sentence in rivals.items()]
    refs = {code: tuple(record["place"]) for code, record in records.items()}

    def text(packed):
        shown = {code: {"原行": record["原行"], **packed(record["cells"])} for code, record in records.items()}
        return _dump({"版本": version, **head, **extra, "记录": shown, "竞争清单": listed})

    def done(content, over=None):
        return Dossier(version, None if over else content, refs, tuple(rivals),
                       sha256(content.encode("utf-8")).hexdigest(), over)

    extra = {}
    full = text(lambda cells: {"列号、表头、原值": [list(cell) for cell in cells]})
    if len(records) > DOSSIER_RECORDS:
        return done(full, "rows")
    room = DOSSIER_CHARS - len(_dump(options))
    if len(full) <= room:
        return done(full)
    widest = max((record["cells"] for record in records.values()), key=len)
    headings = [[column, heading] for column, heading, _value in widest]
    if any([column, heading] != headings[index] for record in records.values()
           for index, (column, heading, _value) in enumerate(record["cells"])):
        return done(full, "chars")
    extra = {"列号、表头": headings}
    packed = text(lambda cells: {"列号、原值": [[column, value] for column, _heading, value in cells]})
    return done(packed) if len(packed) <= room else done(packed, "chars")


# --- handles: how the review names a record it has seen ---------------------------------------------------

# A record of the question is named by its dossier code (R0, Rn for a trace question, #n for a same-pair group);
# any other record by "@<source number>.<record number>", the source numbered within the case by import order.
HANDLE_PATTERN = "^(R[0-9]{1,2}|#[0-9]{1,3}|@[1-9][0-9]{0,3}\\.[1-9][0-9]{0,8})$"
HANDLE_SCHEMA = {"type": "string", "pattern": HANDLE_PATTERN, "maxLength": 16}
# The most records one review may come to name by handle, and what a result says once it is reached.
SEEN_LIMIT = 500
SEEN_FULL = "（已见记录已达500条上限，本结果新出现的记录不能再点名）"

_SOURCES_SQL = "select source_id from import_sources where case_id=? order by imported_at, source_id"


def source_numbers(case_id):
    """{source_id: its number in the case}, from 1 in import order: the first part of a record's handle."""
    from ... import db

    return {str(row["source_id"]): number for number, row in enumerate(db.q_raw(_SOURCES_SQL, [case_id]), 1)}


def handle(numbers, place):
    """The handle of a registered place (source_id, record_no) under `source_numbers`, or "" when it has none."""
    source, record = place[0], place[1]
    return f"@{numbers[source]}.{record}" if source in numbers and type(record) is int and record > 0 else ""


def place_of(case_id, text):
    """The registered place (source_id, record_no) a "@" handle names, or None."""
    if not isinstance(text, str) or not text.startswith("@") or "." not in text:
        return None
    number, record = text[1:].split(".", 1)
    if not (number.isdigit() and record.isdigit()):
        return None
    by_number = {value: key for key, value in source_numbers(case_id).items()}
    source = by_number.get(int(number))
    return None if source is None else (source, int(record))


class Seen:
    """The records one review has seen, by registered place: those its results cite, in the order first cited,
    at most SEEN_LIMIT. A handle names only these (and the question's own records, by their codes)."""

    def __init__(self, places=()):
        self.places = {}
        self.add(places)

    def add(self, cited):
        """Take the records a result cites; whether any could not be taken past the limit."""
        full = False
        for place in cited:
            if len(place) < 2 or type(place[0]) is not str or type(place[1]) is not int:
                continue
            key = (place[0], place[1])
            if key in self.places:
                continue
            if len(self.places) >= SEEN_LIMIT:
                full = True
                continue
            self.places[key] = None
        return full

    def __contains__(self, place):
        return tuple(place[:2]) in self.places

    def frozen(self):
        return frozenset(self.places)
