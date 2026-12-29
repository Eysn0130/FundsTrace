from dataclasses import replace
import sqlite3

import pytest

from . import books, examples, windows
from .receipts import Ledger, Stale


@pytest.mark.parametrize("domain,yes,no", [
    ("import", examples.MIX, examples.MIX.edit(7, 3, "贷")),
    ("pair", books.pairs()["p01"], books.pairs()["p02"]),
    ("trace", windows.BASE, windows.sample()["t08"]),
])
def test_ledger(tmp_path, domain, yes, no):
    path = tmp_path / "synthetic.db"
    store = Ledger(path)
    ticket = store.register("A", "same.csv", domain, yes)
    other = store.register("B", "same.csv", domain, no)
    for wrong in (replace(ticket, revision=2), replace(ticket, source="other.csv"),
                  replace(ticket, digest="0"*64), other):
        with pytest.raises(Stale):
            store.apply("A", wrong)
    assert store.get("A", ticket) is None
    first = store.apply("A", ticket)
    assert first["status"] == "verified"
    reopened = Ledger(path)
    assert reopened.get("A", ticket) == reopened.apply("A", ticket) == first
    assert reopened.apply("B", other)["status"] == "withheld"
    reopened.withdraw("A", ticket)
    assert reopened.get("B", other)["status"] == "withheld"
    with pytest.raises(Stale):
        store.get("A", ticket)
    restored = store.register("A", "same.csv", domain, yes)
    assert ticket.digest == restored.digest and ticket.revision != restored.revision
    with pytest.raises(Stale):
        store.apply("A", ticket)
    assert not store.get("A", restored)
    with sqlite3.connect(path) as db:
        assert db.execute("select count(*) from audit").fetchone() == (3,)
        db.execute("update inventory set body='{}' where case_id='A'")
    with pytest.raises(Stale):
        store.apply("A", restored)


def test_atomic_failure(tmp_path, monkeypatch):
    from . import receipts
    path = tmp_path / "synthetic.db"
    store = Ledger(path)
    ticket = store.register("A", "same.csv", "trace", windows.sample()["t02"])
    with monkeypatch.context() as patch:
        def crash(*args):
            raise RuntimeError("interrupted")
        patch.setattr(receipts, "resolve", crash)
        with pytest.raises(RuntimeError):
            store.apply("A", ticket)
    assert Ledger(path).get("A", ticket) is None
    result = store.apply("A", ticket)
    assert result["status"] == "verified" and result["proof"]["draw"] == []
    assert result["proof"]["status"] == "range"
