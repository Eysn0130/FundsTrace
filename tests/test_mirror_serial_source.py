"""A single statement can disprove the uniqueness of its transaction numbers."""
import pytest

from app import mirror_pairs

from test_cross_source_support import register
from test_ledger_mirror_pairs import listing
from test_mirror_second_review import A, B, Z, DAY, HEAD, book, flows, row, state


def serial_book(name, entries, scoped, *, at=0, own_bank=None):
    """Keep the original excerpt or add an independent clearing reference to the target row only."""
    if not scoped:
        return book(name, entries)
    header = [*HEAD, "参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"]
    reference = ["SYN-ISSUER", "SYN-CLEAR", "SYN-PAY", "SYN-ORDER-815"]
    rows = [entry + (reference if i == at else [""] * 4) for i, entry in enumerate(entries)]
    if own_bank:
        header.append("本方开户银行")
        rows = [entry + [own_bank] for entry in rows]
    return book(name, rows, header)


@pytest.mark.parametrize("scoped", [False, True], ids=["local", "scoped"])
@pytest.mark.parametrize("same_table", [True, False])
def test_serial_is_not_an_independent_proof_in_a_reused_column(client, make_case, same_table, scoped):
    cid = make_case("SYN reused issuer identifiers")
    # A publishes a batch identifier twice for different debits. The same
    # field's apparent one-to-one match on the extracts is not a unique ID.
    debits = [row("09:00:00", A, Z, "借", 9, 991, "SYN-EXPORT-1"),
              row("09:01:00", A, Z, "借", 2, 989, "SYN-EXPORT-1")]
    match = row("09:03:00", A, B, "借", 17, 972, "SYN-EXPORT-2")
    if same_table:
        register(client, cid, serial_book("SYN-batch.csv", debits + [match], scoped, at=2))
    else:
        # In the declared format, identify A's ledger across both sources.
        # The clearing reference cannot establish account identity.
        register(client, cid, serial_book("SYN-batch.csv", debits, scoped, at=None, own_bank="SYN Bank A"))
        register(client, cid, serial_book("SYN-separate.csv", [match], scoped, own_bank="SYN Bank A"))
    register(client, cid, serial_book("SYN-receipt.csv", [
        row("09:03:30", B, A, "贷", 17, 117, "SYN-EXPORT-2")], scoped))
    assert state(client, cid) == ((3, "28.00", 0) if scoped else (4, "45.00", 1))
    # Reuse only affects the issuing statement. Even a clean local number
    # needs independent proof, which survives reuse in the local column.
    if not scoped:
        reason = "serial_column_reused" if same_table else "ledger_unclosed"
        assert mirror_pairs.unproven_reasons(cid) == {reason: 1}


@pytest.mark.parametrize("scoped", [False, True], ids=["local", "scoped"])
@pytest.mark.parametrize("own,side", [("SYN-C-0003","借"), (A,"贷")])
def test_different_account_or_direction_keeps_its_own_numbering_scope(client, make_case, own, side, scoped):
    cid = make_case("SYN independent serial sequences")
    register(client, cid, serial_book("SYN-books.csv", [
        row("09:00:00", own, Z, side, 9, 991, "SYN-REF-BATCH-7"),
        row("09:01:00", own, Z, side, 2, 989, "SYN-REF-BATCH-7"),
        row("09:03:00", A, B, "借", 17, 972, "SYN-EXPORT-2")], scoped, at=2))
    register(client, cid, serial_book("SYN-receipt.csv", [
        row("09:03:30", B, A, "贷", 17, 117, "SYN-EXPORT-2")], scoped))
    assert state(client, cid) == ((3, "28.00", 0) if scoped else (4, "45.00", 1))
    reused = mirror_pairs._Classes(cid).reused_serial_rows
    assert reused == {int(r["id"]) for r in flows(client, cid) if r["trade_no"] == "SYN-REF-BATCH-7"}


@pytest.mark.parametrize("owner", [A, "SYN-C-0003"])
def test_cross_window_counterevidence_survives_loss_of_serial_proof(client, make_case, owner):
    cid = make_case("SYN conflicting clocks in two windows")
    long = [row(f"{DAY} 10:00:00.100", A, B, "借", 43, 957, "SYN-101"),
            row("2041-02-22 07:12:01", owner, Z, "借", 7, 993, "SYN-REUSED-4"),
            row("2041-02-22 07:24:01", owner, Z, "借", 4, 989, "SYN-REUSED-4")]
    short = [row("2041-03-01 09:00:00", A, Z, "借", 1, 1000),
             row(f"{DAY} 10:00:40.200", A, B, "借", 43, 914, "SYN-102"),
             row("2041-03-03 09:00:00", A, Z, "贷", 1, 915)]
    receipts = [row("2041-03-01 09:00:00", B, Z, "贷", 1, 500),
                row("10:02:01", B, A, "贷", 43, 543, "SYN-102"),
                row("10:02:41", B, A, "贷", 43, 586, "SYN-101"),
                row("2041-03-03 09:00:00", B, Z, "贷", 1, 587)]
    for name, rows in [("SYN-short.csv", short), ("SYN-long.csv", long), ("SYN-receipts.csv", receipts)]:
        register(client, cid, book(name, rows))
    assert state(client, cid) == (10, "187.00", 1)


_COARSE = {**{key: values[0] for key, values in __import__("adversarial_world").DIMENSIONS.items()},
           "count": 2, "serial": "swap"}


# The generator's cells 149, 150 and 830 of seed 7 before it grew (v31): written out, so new dimensions
# do not move them.
@pytest.mark.parametrize("number,values", [
    (149, {**_COARSE, "precision": "min"}),
    (150, {**_COARSE, "precision": "date"}),
    (830, {**_COARSE, "precision": "date", "spacing": "close", "serial": "batch", "omit": "excerpt", "split": "yes",
           "balance": "no"}),
])
def test_coarse_clock_counterexamples_stay_independent_of_other_accounts(client, database, make_case, number, values):
    from adversarial_run import same_pair

    # Reversed receipt numbers on a day with two transfers, and two
    # one-sided excerpts sharing a batch number without balances.
    assert values["precision"] in ("date", "min") and values["count"] == 2
    violations, stats = same_pair(client, database, make_case, [(number, values)], label="isolated")
    assert not violations and not stats["folds"]


@pytest.mark.parametrize("number", ["", "SYN-UNIQUE-IN-RANGE1"])
def test_short_balance_proof_still_works_across_midnight(client, make_case, number):
    cid = make_case("SYN ten seconds across midnight")
    register(client, cid, book("SYN-a.csv", [
        row("2041-02-24 08:00:10", A, Z, "借", 9, 991, "SYN-REUSED-X5"),
        row("2041-02-24 08:01:10", A, Z, "借", 2, 989, "SYN-REUSED-X5"),
        row("2041-03-01 08:00:10", A, Z, "借", 1, 1000),
        row("2041-03-02 23:59:55", A, B, "借", 17, 983, number),
        row("2041-03-04 08:00:10", A, Z, "贷", 1, 984)]))
    register(client, cid, book("SYN-b.csv", [
        row("2041-03-01 07:00:10", B, Z, "借", 1, 100),
        row("2041-03-03 00:00:05", B, A, "贷", 17, 117, number),
        row("2041-03-04 07:00:10", B, Z, "贷", 1, 118)]))
    assert state(client, cid) == (7, "32.00", 0)
    assert mirror_pairs.proof_census(cid)[0] == {("order_one", True, True): 1}
    anchor = next(item["id"] for item in flows(client, cid) if item["amount"] == "17.00")
    result = client.get(f"/api/context/{anchor}", params={"case_id": cid, "review": True}).raise_for_status().json()
    rule = result["review"]["pair"]["two_ledger_rule"]
    assert "闭合" in rule["statement"] and rule["same_serial"] is bool(number)


@pytest.mark.parametrize("scoped", [False, True], ids=["local", "scoped"])
@pytest.mark.parametrize("first,second,balance,reused", [
    ("09:22:01", "09:22:01", 991, False),
    ("2041-03-02 09:22", "09:22:21", "", False),
    ("2026-11-01T01:30:00-04:00", "2026-11-01T01:30:00-05:00", "", True),
])
def test_reuse_requires_incompatible_original_cells(client, make_case, first, second, balance, reused, scoped):
    cid = make_case("SYN number scope with uncertain time or missing balance")
    register(client, cid, serial_book("SYN-a.csv", [
        row(first, A, Z, "借", 9, "", "SYN-REPEATED-3"),
        row(second, A, Z, "借", 9, balance, "SYN-REPEATED-3"),
        row("09:32:01", A, B, "借", 17, 974, "SYN-CURRENT-6")], scoped, at=2))
    register(client, cid, serial_book("SYN-b.csv", [row("09:32:07", B, A, "贷", 17, 117, "SYN-CURRENT-6")], scoped))
    current = [item for item in listing(client, cid)["items"] if item["trade_no"] == "SYN-CURRENT-6"]
    assert len(current) == 2
    assert bool(mirror_pairs._Classes(cid).reused_serial_rows) is reused
    assert sorted(item["mirror_role"] or "" for item in current) == (["folded", "kept"] if scoped else ["", ""])
    if not scoped:
        reason = "serial_column_reused" if reused else "ledger_unclosed"
        assert mirror_pairs.unproven_reasons(cid) == {reason: 1}


def test_same_number_on_different_journal_pages_still_disproves_uniqueness(client, database, make_case):
    from datetime import datetime, timedelta

    cid = make_case("SYN journal page split")
    start = datetime(2041, 3, 1, 9)
    debits = [row(str(start + timedelta(seconds=i)), A, Z, "借", 1, 5000 - i,
                  "SYN-REUSE-1" if i in {0, 2048} else f"SYN-OWN-{i}") for i in range(2049)]
    debits.append(row("09:00:01", A, B, "借", 17, 2935, "SYN-ROW-17"))
    register(client, cid, book("SYN-a.csv", debits), timeout=180)
    register(client, cid, book("SYN-b.csv", [row("09:00:12", B, A, "贷", 17, 117, "SYN-ROW-17")]), timeout=180)
    assert database.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 2051
    assert len(mirror_pairs._Classes(cid).reused_serial_rows) == len(debits)
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=?", [cid])[0]["n"] == 0
    assert database.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [cid])[0]["n"] == 1


@pytest.mark.parametrize("clock", ["00:01:00", "00:02:01"])
@pytest.mark.parametrize("covered", [False, True], ids=["excerpt", "complete"])
def test_a_dated_payment_and_next_day_scoped_receipt_need_the_three_day_rule(client, make_case, clock, covered):
    cid = make_case("SYN scoped receipt after a date-only payment")
    for name, own, other, sign, stamp, start, end in [
        ("a.csv", A, B, "借", DAY, 1000, 957),
        ("b.csv", B, A, "贷", f"2041-03-03 {clock}", 500, 543),
    ]:
        rows = [row(stamp, own, other, sign, 43, end, "SYN-902")]
        if covered:
            rows = [row("2041-03-01 09:00:00", own, Z, "贷", 1, start), *rows,
                    row("2041-03-04 09:00:00", own, Z, "贷", 1, end + 1)]
        register(client, cid, serial_book(name, rows, True, at=int(covered)))
    assert state(client, cid) == ((5, "47.00", 0) if covered else (2, "86.00", 1))
    ids = [int(item["id"]) for item in flows(client, cid) if item["amount"] == "43.00"]
    assert len(ids) == 2
    proofs = mirror_pairs.rule_pairs(cid, ids)
    assert set(proofs) == (set(ids) if covered else set())
    for anchor in ids:
        response = client.get(f"/api/context/{anchor}", params={"case_id": cid, "review": True}).raise_for_status().json()
        rule = response["review"]["pair"].get("two_ledger_rule")
        if covered:
            assert rule == proofs[anchor]
            assert rule["rule"] == "three_day" and "三日规则" in rule["statement"]
        else:
            assert rule is None
