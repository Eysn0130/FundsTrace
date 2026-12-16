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
    # the registered record numbers. Checking a citation against the original
    # follows its domain's form. Each place is a flat tuple of strings and integers.
    cited: tuple
    truncated: bool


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
