"""An invented event is encoded twice. Repeating a contradiction gives no independent support."""
from dataclasses import replace

import pytest

from . import books, pairing, receipts


def issued(posting, n):
    return replace(posting, serial=f"SYN-TX-{n:06d}", ref=f"SYN-REF-{n:06d}")


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("change", ["same_serial_error", "same_reference_error", "rival_error", "shared_rival_key"])
def test_conflicting_event_numbers_must_not_authorize_a_pair_or_exclude_a_rival(tmp_path, reverse, change):
    # Four observations, three independently specified events. The second
    # and third credits have their own amounts recorded in the running balance.
    payer = issued(books.P, 810123)
    credits = tuple(replace(issued(books.Q, n), balance=balance, stamp=f"2026-03-05 10:00:0{i+3}")
                    for i, (n, balance) in enumerate(((810123, "12.34"), (810456, "24.68"), (810789, "37.02"))))
    order = ((payer,), credits)
    if reverse:
        order = order[::-1]
    decision = pairing.check(order)
    assert decision["pairs"] == ([(0, 3)] if reverse else [(0, 1)])
    assert pairing.project(order, decision["pairs"]) == {"CNY": "37.02"}
    assert len(decision["exclusions"]) == 2
    first, second, third = credits
    if change.startswith("same"):
        error = {"serial": "SYN-TX-980888"} if change == "same_serial_error" else {"ref": "SYN-REF-980888"}
        payer = replace(payer, **error)
        first = replace(first, **error)
    elif change == "rival_error":
        second = replace(second, ref="SYN-REF-980888")
    else:
        third = replace(third, serial=second.serial)
    damaged = ((payer,), (first, second, third))
    if reverse:
        damaged = damaged[::-1]
    ledger = receipts.Ledger(tmp_path / "issuer.db")
    ticket = ledger.register("A", "event", "pair", damaged)
    outcome = ledger.apply("A", ticket)
    assert outcome["status"] == "withheld"
    assert not outcome["proof"]["pairs"] and not outcome["proof"].get("exclusions")
    assert len(outcome["proof"]["scope"]) == 4 and "totals" not in outcome["proof"]
    assert receipts.Ledger(ledger.path).get("A", ticket) == outcome
    ledger.withdraw("A", ticket)
    with pytest.raises(receipts.Stale):
        ledger.get("A", ticket)
