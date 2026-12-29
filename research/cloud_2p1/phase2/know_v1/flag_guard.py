"""Restrictive policy for two competing flags, open synthetic deposit format only.

The original bytes go to the product unchanged or stay out. A projected
column is an independent arithmetic check, never an upload or a column use.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import re
from types import SimpleNamespace

from ... import examples
from .. import engine
from ..adversaries import money
from ..engine import require
from ..fresh import binary, digest

VERSION = "ft2-direction-safety/1"
HEADER = (*examples.HEADER[:2], "记号甲", *examples.HEADER[3:], "记号乙")
FLAGS = (3, 8)
CENT = re.compile(r"(?:0|[1-9][0-9]{0,15})\.[0-9]{2}")


@dataclass(frozen=True)
class Finding:
    reason: str
    column: int | None = None
    evidence: bytes = b""


def read(raw):
    if (type(raw) is not bytes or not 0 < len(raw) <= 2**21 or not raw.endswith(b"\n")
            or any(c in raw for c in (b'\r', b'"', b'\x00'))):
        return
    try:
        physical = raw.decode("utf-8").split("\n")[:-1]
    except UnicodeError:
        return
    # The independent journal and flow readers both require a single complete page.
    if not 2 <= len(physical) <= 101 or physical[0] != ",".join(HEADER):
        return
    rows = [tuple(s.split(",")) for s in physical[1:]]
    if all(len(r) == 8 for r in rows):
        return rows


def projection(rows, column):
    require(column in FLAGS, "different flag")
    cells = [examples.HEADER] + [(*r[:2], r[column-1], *r[3:7]) for r in rows]
    data = ("\n".join(",".join(r) for r in cells) + "\n").encode()
    source = engine.Original.upload(data)
    return source.digest, engine.evaluate("direction", [source])


def prepared(rows):
    """The only predeclared roles are the six literal, non-competing columns."""
    from ... import mapping
    return SimpleNamespace(decided=mapping.ROLES, headings=dict(enumerate(HEADER, 1)),
                           cells=dict(enumerate(zip(*rows, strict=True), 1)),
                           rows=tuple(range(2, len(rows)+2)))


def inspect(raw):
    rows = read(raw)
    if rows is None:
        return Finding("format")
    ledgers = defaultdict(list)
    totals = defaultdict(int)
    failed = {c: [] for c in FLAGS}
    for n, r in enumerate(rows, 2):
        stamp, amount, left, post, owner, unit, before, right = r
        if unit not in ("CNY", "USD") or not re.fullmatch("[0-9]{10}", owner) or not owner.strip("0"):
            return Finding("book")
        if left not in ("借", "贷") or right not in ("借", "贷"):
            return Finding("missing_flag")
        if not all(CENT.fullmatch(x) for x in (amount, before, post)):
            return Finding("precision")
        value, start, end = (int(x.replace(".", "")) for x in (amount, before, post))
        if value <= 0 or abs(end-start) != value:
            return Finding("movement")
        try:
            when = datetime.fromisoformat(stamp)
        except ValueError:
            return Finding("time")
        if when.tzinfo is not None or str(when) != stamp or stamp.endswith("00:00:00") or len(stamp) != 19:
            return Finding("time")
        ledgers[owner, unit].append((n, stamp, start, end))
        totals[unit] += value
        for column in FLAGS:
            if r[column-1] != ("贷" if end > start else "借"):
                failed[column].append(n)

    chains = []
    for (_, unit), stream in sorted(ledgers.items()):
        physical = [n for n, *_ in stream]
        if len(stream) < 3:
            return Finding("short_book")
        if stream[0][1] > stream[1][1]:
            stream.reverse()
        if not all(a[1] < b[1] and a[3] == b[2] for a, b in zip(stream, stream[1:])):
            return Finding("chain")
        if {end > start for _, _, start, end in stream[1:]} != {True, False}:
            return Finding("one_sided")
        chains.append(dict(currency=unit, physical=physical, owner_at=physical[0]))

    # Check both complete projections, including every possible opening entry.
    evidence = dict(field="direction", column=3, rows=len(rows), chains=chains,
                    totals={u: money(v) for u, v in totals.items()})
    comparisons = []
    for column in FLAGS:
        sha, result = projection(rows, column)
        expect = (dict(status="withheld", reason="contradiction") if failed[column]
                  else dict(status="supported", proof=evidence))
        if binary(result) != binary(expect):
            return Finding("independent_disagreement")
        comparisons.append(dict(physical_column=column, arithmetic_projection=sha, conflicts=failed[column]))
    valid = [c for c in FLAGS if not failed[c]]
    if len(valid) != 1:
        return Finding("both_close" if valid else "neither_closes")

    # An additional veto. The real preview must still make the same decision
    # through the unmodified rules and admission checks, on the real profile.
    from app import table_import
    from app.services.decisions import import_queue as queue
    selected, proof = queue.balance_rule(prepared(rows), ("direction",), table_import.IDENTITY_PROFILE)
    if (selected != {"direction": valid[0]} or proof["rivals"] != len(FLAGS)-1
            or proof["rows"] != len(rows) or proof["steps"] != len(rows)-len(ledgers)):
        return Finding("native_unproved")
    return Finding("eligible", valid[0], binary(dict(version=VERSION, original=digest(raw),
                   comparisons=comparisons, totals=evidence["totals"], proof=proof, chains=chains)))
