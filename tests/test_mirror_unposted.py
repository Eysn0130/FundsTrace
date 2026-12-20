"""Unposted competition in a supplementary statement with no balance column."""
import pytest

from test_cross_source_support import register, withdraw
from test_mirror_closed_side import GAP_BEFORE, _cell
from test_mirror_closed_side_rule import _load, _reopen
from test_mirror_second_review import HEAD, book, peers, state


def _supplement(cells, amount="300.00", unit="CNY", clock="2041-03-02 10:00:12"):
    rows = [[clock, c.account("A"), "合成甲", c.account("B"), "合成乙", "未释义", amount, unit,
             f"SYN-X{c.number}", "转账", ""] for c in cells]
    rows.append(["2041-05-31 10:00:12", "SYN-Z00", "合成丙", "SYN-Z01", "合成丁", "借", "7.00", "CNY",
                 "SYN-ZZ", "转账", ""])
    return book("no-balance.csv", rows, head=[h for h in HEAD if h != "余额"])


def _books(client, cid):
    # One pair originally proved by two closed books, the other by B alone.
    cells = [_cell(370, [(10, 13)]), _cell(371, [(10, 13)], extra=GAP_BEFORE)]
    _load(client, cid, *cells)
    assert state(client, cid) == (18, "616.00", 0)
    return cells


@pytest.mark.parametrize("amount,unit,competes", [
    ("300.00", "CNY", True), ("299.99", "CNY", False), ("300.00", "USD", False),
])
def test_no_balance_direction_unknown(client, make_case, database, amount, unit, competes):
    cid = make_case()
    cells = _books(client, cid)
    before = peers(client, cid)
    batch = register(client, cid, _supplement(cells, amount, unit))
    for number in (2, 3):
        row = batch["rows"][number]
        assert (row["disposition"], row["reason_code"], row["flow_id"]) == ("unresolved", "invalid_direction", None)
    # Sixteen 1-yuan bookends, two or four observations of 300 and a single posted 7.
    expected = (21, "1223.00", 2) if competes else (19, "623.00", 0)
    for cold in (False, True):
        if cold:
            _reopen(database)
        assert state(client, cid) == expected
        current = peers(client, cid)
        for cell in cells:
            p, r = (f"SYN-{cell.number:05d}-{side}0" for side in ("P", "R"))
            assert (current[p], current[r]) == ((None, None) if competes else (r, p))
    assert withdraw(client, cid, batch) == 200
    _reopen(database)
    assert state(client, cid) == (18, "616.00", 0)
    assert peers(client, cid) == before


def test_physical_rows_units_and_withdrawn_batch(client, database, make_case, monkeypatch):
    from decimal import Decimal

    from app import balance_chain, mirror_pairs, mirror_unposted
    from app.services import imports

    cid = make_case()
    cells = _books(client, cid)
    # The first data row is physical row 3, journal entry 2. The same title
    # reappears above the second row. No amount can be borrowed from its neighbour.
    name, body = _supplement(cells, "30000")
    head, first, second, last = body.replace("交易金额".encode(), "交易金额(分)".encode()).splitlines()
    body = b"statement\n" + b"\n".join((head, first, head, second.replace(b"30000", b"29999"),
                                         last.replace(b"7.00", b"700"))) + b"\n"
    calls = []
    original = imports.get_source_file

    def counted(case, source):
        calls.append(source)
        return original(case, source)

    monkeypatch.setattr(imports, "get_source_file", counted)
    batch = register(client, cid, (name, body))
    assert calls.count(batch["source_id"]) == 1
    assert state(client, cid) == (20, "923.00", 1)
    assert peers(client, cid)["SYN-00371-P0"] == "SYN-00371-R0"

    calls.clear()
    active = list(mirror_unposted.journal_movements(cid))
    assert calls == [batch["source_id"]]
    assert len(active) == 2
    for cell, item, position, value in zip(cells, sorted(active, key=lambda item: item[-1]["source_row"]),
                                           (3, 5), ("300.00", "299.99"), strict=True):
        key, endpoints, raw, issues, amount, record = item
        assert key == (balance_chain.account_key(cell.account("A")), "CNY")
        assert endpoints == {cell.account("A"), cell.account("B")}
        assert "invalid_direction" in issues and not raw and amount == Decimal(value)
        assert (record["source_row"], record["record_no"]) == (position, position - 1)
    assert not list(mirror_unposted.journal_movements(make_case("SYN other"), batch_id=batch["batch_id"]))
    calls.clear()
    assert not mirror_pairs.rebuild(cid)
    assert calls == [batch["source_id"]]
    assert withdraw(client, cid, batch) == 200
    assert not list(mirror_unposted.journal_movements(cid))
    changed = list(mirror_unposted.journal_movements(cid, batch_id=batch["batch_id"]))
    assert sorted(item[4] for item in changed) == [Decimal("299.99"), Decimal("300.00")]
    _reopen(database)
    assert state(client, cid) == (18, "616.00", 0)


def test_old_source_without_identity_index_uses_verified_positions(client, database, make_case):
    cid = make_case()
    cells = _books(client, cid)
    batch = register(client, cid, _supplement(cells))
    database.x("delete from import_identity_cells where case_id=? and source_id=?", [cid, batch["source_id"]])
    database.x("update mirror_state set policy='ledger-mirror-pairs-v33' where case_id=?", [cid])
    _reopen(database)
    assert state(client, cid) == (21, "1223.00", 2)
    assert withdraw(client, cid, batch) == 200
    assert state(client, cid) == (18, "616.00", 0)


def test_missing_or_changed_original_preserves_only_local_uncertainty(client, database, make_case, monkeypatch, tmp_path):
    from app.services import imports

    cid = make_case()
    cells = _books(client, cid)
    raw = _supplement(cells[:1])
    batch = register(client, cid, raw)
    path = imports._path
    different = tmp_path / "substitute.csv"
    monkeypatch.setattr(imports, "_path", lambda key, suffix: different if key == batch["source_id"] else path(key, suffix))
    for missing in (True, False):
        if not missing:
            different.write_bytes(raw[1].replace(b"300.00", b"299.99"))
        database.x("update mirror_state set policy='ledger-mirror-pairs-v33' where case_id=?", [cid])
        _reopen(database)
        assert state(client, cid) == (20, "923.00", 1)
        actual = peers(client, cid)
        assert actual["SYN-00370-P0"] is None
        assert actual["SYN-00371-P0"] == "SYN-00371-R0"
    assert withdraw(client, cid, batch) == 200
    assert state(client, cid) == (18, "616.00", 0)
