"""Shared shapes of the read-only evidence tools the review steps call (2+1, three domains).

Placeholder copy written from the base line's board signature (v0); the base
line's own file replaces it on merge.
"""
from typing import Any, Callable, Mapping, NamedTuple


CUT_MARK = "（已截断）"


class Finding(NamedTuple):
    """One tool answer: a short conclusion with a few numbers, already cut to the tool's limit.

    `numbers` are what a program proof reads; `cited` are original positions
    ((member_path, physical_row, column), ...); `truncated` says the text was cut.
    """
    text: str
    numbers: Mapping[str, Any]
    cited: tuple
    truncated: bool


class Tool(NamedTuple):
    limit: int
    run: Callable[[Mapping[str, Any], Mapping[str, Any]], Finding]


class Unavailable(Exception):
    """The original a binding names cannot be read now (reason in args[0])."""


def render(text, limit):
    """`text` cut to `limit` characters ending with CUT_MARK, and whether it was cut."""
    if limit <= len(CUT_MARK):
        raise ValueError("limit must exceed the cut mark")
    if len(text) <= limit:
        return text, False
    return text[:limit - len(CUT_MARK)] + CUT_MARK, True
