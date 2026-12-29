"""Evaluation only. Recreate the authorized, open Phase One source files."""
from dataclasses import dataclass
from pathlib import Path
import sys

from .. import books, challenges, examples, holdout, registered_routes, synthetic, windows
from .engine import Original


@dataclass(frozen=True)
class Files:
    kind: str
    bodies: tuple[bytes, ...]
    ids: tuple[str, ...] = ()
    manifest: tuple[str, ...] = ()

    def originals(self):
        return tuple(map(Original.upload, self.bodies))


def decks():
    return dict(imports=examples.statements(), pair=books.pairs(), trace=windows.sample(),
                direction=holdout.decks()[0], issuer=challenges.issuer_deck()[0],
                window=challenges.window_deck()[0])


def inputs():
    result = decks()
    result["import"] = result.pop("imports")
    return result


def carriers(group, case):
    if group in ("import", "direction"):
        return Files("direction", (synthetic.statement_bytes(case),))
    if group in ("pair", "issuer"):
        return Files("issuer", tuple(books.csv(file) for file in case))
    # Reuse the public fixture publisher, including the exact day-before posting.
    import app
    tests = str(Path(__file__).resolve().parents[3]/"tests")
    if tests not in sys.path:
        sys.path.insert(0, tests)
    from test_proven_destinations import B, C, D, E
    extra = {}
    if group == "window":
        peers = sorted({row.peer for row in case.rows[1:]})
        extra = {"SYN-H": B, **dict(zip(peers, (C, D, E)[:len(peers)], strict=True))}
    return Files("window", (registered_routes.export(case, extra_peers=extra)[0],),
                 tuple(row.id for row in case.rows), tuple(case.manifest))
