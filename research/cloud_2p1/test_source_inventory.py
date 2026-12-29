"""Rebuild the source commitments from public CSV constructors, without a live database."""
from hashlib import sha256

import pytest

from . import challenges, coverage, cross_books, evidence, registered_routes, synthetic, windows


def digest(data):
    return sha256(data).hexdigest()


def public_inputs():
    import app  # Initialize repository parser policy before the public fixtures import openpyxl.
    from test_proven_destinations import B, C, D, E
    from test_trace_proof_grades import ledger

    routes, extra = {}, {}
    for name, source in windows.sample().items():
        if name in ("t08", "t15"):
            continue  # An ordinary CSV cannot convey an external omission or a repeated source ID.
        blob, _, _ = registered_routes.export(source)
        routes[name] = digest(blob)
        if name == "t06":
            variant = digest(blob.replace(",余额,".encode(), ",本笔交易后账面余额,".encode(), 1))
    for name, source in challenges.window_deck()[0].items():
        if tuple(r.id for r in source.rows) != source.manifest:
            continue
        peers = sorted(row.peer for row in source.rows[1:])
        aliases = {"SYN-H": B, **dict(zip(peers, (C, D, E), strict=True))}
        extra[name] = digest(registered_routes.export(source, extra_peers=aliases)[0])
    books = {name: [digest(raw) for raw in cross_books.originals(name == "issuer", name != "local")[1]]
             for name in ("local", "empty", "issuer")}
    live = {name: digest(ledger(opening, ("2026-05-01 09:00:00", B, "进", "100.03"),
                                ("2026-05-01 10:00:00", C, "出", "20.01"),
                                ("2026-05-01 11:00:00", D, "出", "30.02")))
            for name, opening in (("exact", -100), ("mixed", 900))}
    context = {key: [digest(synthetic.statement_bytes(s)) for s in pair[:2]]
               for key, pair in coverage.controls().items()}
    assert (len(routes), len(extra)) == (13, 16)
    return dict(routes=routes, variant=variant, books=books, live=live, context=context), extra


@pytest.mark.parametrize("change", ["swap", "book_order", "omission", "header", "context", "live", "open"])
def test_a_changed_carrier_cannot_keep_its_own_grade(monkeypatch, change):
    monkeypatch.syspath_prepend(str(synthetic.ROOT.parents[1] / "tests"))
    main, extra = public_inputs()
    rows = {name: {"sha256": value} for name, value in main["routes"].items()}
    original = {"routes": rows, "declared_balance": {"variant": main["variant"]},
                "cross_books": {k: {"inputs": v} for k, v in main["books"].items()},
                "live_trace": {k: {"original": v} for k, v in main["live"].items()},
                "context": {k: {"intact": {"source": a}, "changed": {"source": b}}
                            for k, (a, b) in main["context"].items()}}
    additional = {k: {"sha256": v} for k, v in extra.items()}
    evidence.source_inventory(original)
    evidence.window_inventory(additional)
    if change == "swap":
        rows["t01"], rows["t11"] = rows["t11"], rows["t01"]
    elif change == "book_order":
        original["cross_books"]["issuer"]["inputs"].reverse()
    elif change == "omission":
        del rows["t12"]
    elif change == "header":
        original["declared_balance"]["variant"] = rows["t06"]["sha256"]
    elif change == "context":
        pair = original["context"]["protected_owner"]
        pair["changed"] = pair["intact"]
    elif change == "live":
        original["live_trace"]["exact"] = original["live_trace"]["mixed"]
    else:
        additional[next(iter(additional))]["sha256"] = "0"*64
    with pytest.raises(ValueError, match="source inventory"):
        evidence.source_inventory(original)
        evidence.window_inventory(additional)
