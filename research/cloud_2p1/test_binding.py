"""Type-bound identity checks. Python and SQLite both coerce several of these values."""
from dataclasses import replace

import pytest

from . import receipts, tracing, windows


@pytest.mark.parametrize("mutation", [
    {"case": 1}, {"source": 7}, {"revision": True}, {"revision": 1.0}, {"revision": "1"},
])
def test_coercible_ticket_cannot_read_apply_or_withdraw(tmp_path, mutation):
    ledger = receipts.Ledger(tmp_path/"exercises.db")
    valid = ledger.register("1", "7", "trace", windows.BASE)
    changed = replace(valid, **mutation)
    for method in (ledger.get, ledger.apply, ledger.withdraw):
        with pytest.raises(receipts.Stale):
            method(changed.case, changed)
    assert ledger.get("1", valid) is None
    result = ledger.apply("1", valid)
    assert result["status"] == "verified"
    with pytest.raises(receipts.Stale):
        ledger.get(changed.case, changed)
    assert ledger.get("1", valid) == result


@pytest.mark.parametrize("key", [None, True, 7, "", "   ", " 7", "7\n"])
def test_no_unaddressable_or_aliased_inventory(tmp_path, key):
    ledger = receipts.Ledger(tmp_path/"exercises.db")
    for case, name in (("A", key), (key, "7")):
        with pytest.raises(ValueError):
            ledger.register(case, name, "trace", windows.BASE)


@pytest.mark.parametrize("token", [[], None, True, 82, " 000082 ", "000082\n", "000000", "００００８２"])
def test_synthetic_row_id_must_be_literal_ascii_and_nonzero(token):
    # These are independently issued physical ordinals in this synthetic
    # namespace. Leading zeroes and very large string IDs must survive.
    case = replace(windows.BASE, rows=(windows.X, replace(windows.Y, id=token), windows.Z),
                   manifest=(windows.X.id, token, windows.Z.id))
    answer = tracing.trace(case)
    assert answer["status"] == "coverage" and not answer["draw"] and answer["shares"] is None
    assert tracing.trace(windows.BASE)["draw"] == ["000082", "000083"]
