"""Ruling D3 (coordinator, 2026-12-04; checklist item F7): rows of one file and of two files.

Within one file, two physical rows are two payments by default: no 2+1 and no
small yellow dot, but that two rows alike in every cell, silent about the balance and
the number, may be one line printed twice: both count, and the pair is asked
(ruling of 2026-12-25). Only two things make them one payment: the same issuer
number on rows of equal facts (a row ordinal alone may differ), or a running
balance proving a repeated print (the same balance after a movement). Two
files of one account that overlap in time align as multisets: each kind of
equal row (equal facts, equal number vector) counts as often as the file
that lists it most often. Rows are synthetic: one payer, one payee, the same
second, no transaction number and no balance unless stated.
"""
import pytest

from test_folder_evidence import accepted
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _flows, _table
from test_mirror_pending_groups import export_import
from test_recheck_carriers import _paid, _zip
from test_same_side_pending import _state, _upload, _withdraw


def _row(amount, *extra):
    return [*PAYMENT_ROW[:3], amount, PAYMENT_ROW[4], *extra]


def _file(amounts, head=PAYMENT_HEAD, extra=()):
    return _table([list(head), *(_row(amount, *extra) for amount in amounts)], "csv")


A = _file(["50.00", "50.00", "30.00"])
B = _file(["50.00", "50.00", "70.00"])


def _put(client, case_id, carrier, name, blob):
    """One file as a table, as the one member of a ZIP, or through the directory entry."""
    if carrier == "zip":
        return _upload(client, case_id, name.replace(".csv", ".zip"), _zip([(name, blob)]))
    if carrier == "directory":
        return accepted(client, case_id, [(name, blob)], scope_bank=None)
    return _upload(client, case_id, name, blob)


CARRIERS = ["table", "zip", "directory"]


# Test 1: one file 50, 50, 30 without a number or a balance. On d5d8bcb the
# writer folded the two 50 rows by their full fingerprint: 80.
@pytest.mark.parametrize("carrier", CARRIERS)
def test_two_equal_rows_of_one_file_are_two_payments_and_are_asked(client, make_case, carrier):
    case_id = make_case(f"Synthetic D3 equal rows {carrier}")
    _, receipt = _put(client, case_id, carrier, "SYN-A.csv", A)
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 0)
    assert _paid(client, case_id) == (3, "130.00", [1])
    # The same file again replays each physical row onto its own flow.
    _, again = _put(client, case_id, carrier, "SYN-A.csv", A)
    assert (again["ok"], again["rows_dup"]) == (0, 3)
    assert _paid(client, case_id) == (3, "130.00", [1])
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (3, "130.00", [1])


def _alike(client, case_id):
    """``_state`` with each payment named by the files and rows it holds, whatever the carrier, and
    the number of open pairs of each group."""
    count, total, _, pending = _state(client, case_id)
    named = []
    for item in _flows(client, case_id):
        sources = client.get(f"/api/v1/cases/{case_id}/flows/{item['id']}/sources").json()["items"]
        named.append(tuple(sorted((source["member_path"] if source["member_path"].startswith("SYN-")
                                   else source["filename"], source["member_row"]) for source in sources)))
    return count, total, sorted(named), [len(group) for group in pending]


# Test 2: A lists 50, 50, 30 and B 50, 50, 70 for one account over the same
# time: each kind of row counts as often as the file listing it most often.
# On d5d8bcb: 150 (both 50 rows of each file on one flow).
EXPECTED_AB = (4, "200.00", sorted([(("SYN-A.csv", 2), ("SYN-B.csv", 2)), (("SYN-A.csv", 3), ("SYN-B.csv", 3)),
                                     (("SYN-A.csv", 4),), (("SYN-B.csv", 4),)]), [1])


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("a_first", [True, False], ids=["a-first", "b-first"])
def test_two_overlapping_files_align_as_multisets_in_any_order(client, make_case, a_first, carrier):
    case_id = make_case(f"Synthetic D3 multiset {a_first} {carrier}")
    files = [("SYN-A.csv", A), ("SYN-B.csv", B)]
    uploads = {}
    for name, blob in files if a_first else files[::-1]:
        uploads[name] = _put(client, case_id, carrier, name, blob)
    assert _alike(client, case_id) == EXPECTED_AB
    # Withdrawing either file and uploading its bytes again returns to the same state.
    for name, blob in files:
        _withdraw(client, case_id, uploads[name])
        left = [other for other, _ in files if other != name][0]
        assert _paid(client, case_id) == (3, "130.00" if left == "SYN-A.csv" else "170.00", [1])
        uploads[name] = _put(client, case_id, carrier, name, blob)
        assert _alike(client, case_id) == EXPECTED_AB
    _, restored = export_import(client, case_id)
    assert _alike(client, restored) == EXPECTED_AB


def test_a_third_overlapping_file_takes_the_payments_its_kind_already_holds(client, make_case):
    """A third file with one 50 row adds nothing; one with three adds one payment."""
    case_id = make_case("Synthetic D3 multiset third")
    _upload(client, case_id, "SYN-A.csv", A)
    _upload(client, case_id, "SYN-B.csv", B)
    _, single = _upload(client, case_id, "SYN-C.csv", _file(["50.00"]))
    assert (single["ok"], single["rows_dup"]) == (0, 1)
    _, triple = _upload(client, case_id, "SYN-D.csv", _file(["50.00", "50.00", "50.00"]))
    assert (triple["ok"], triple["rows_dup"]) == (1, 2)
    assert _paid(client, case_id) == (5, "250.00", [3])


NUMBER_HEAD = [*PAYMENT_HEAD, "支付唯一编号"]
LISTED_HEAD = [*NUMBER_HEAD, "行号"]
ORDINAL_HEAD = [*PAYMENT_HEAD, "行号"]
BALANCE_HEAD = [*PAYMENT_HEAD, "余额"]
TRADE_HEAD = [*PAYMENT_HEAD, "交易流水号"]
TELLER_HEAD = [*PAYMENT_HEAD, "柜员代码"]

# (rows of one file, payments, total): tests 3, 4 and 7 and the D3 default.
WITHIN = {
    # Test 3: one issuer number on two rows of equal facts is one payment.
    "same-number": ([NUMBER_HEAD, _row("100.00", "SYN-P1"), _row("100.00", "SYN-P1")], 1),
    "same-mapped-number": ([TRADE_HEAD, _row("100.00", "SYN-T1"), _row("100.00", "SYN-T1")], 1),
    # Test 4 (Codex #154 item 2): SYN-A0001 on rows 1 and 2 is one payment; without the number the rows
    # differ only by their ordinal and are two (on d5d8bcb both were two payments under a dot).
    "same-number-ordinals": ([LISTED_HEAD, _row("100.00", "SYN-A0001", "1"), _row("100.00", "SYN-A0001", "2")], 1),
    "ordinals-only": ([ORDINAL_HEAD, _row("100.00", "1"), _row("100.00", "2")], 2),
    # Test 7: the same balance after a movement proves a repeated print (the present stand-in for the
    # balance chain), also when only the ordinal differs (overlapping pages; held on d5d8bcb).
    "same-balance": ([BALANCE_HEAD, _row("100.00", "900.00"), _row("100.00", "900.00")], 1),
    "same-balance-ordinals": ([[*BALANCE_HEAD, "行号"], _row("100.00", "900.00", "1"), _row("100.00", "900.00", "2")], 1),
    # Different physical rows without a number or a balance: two (held on d5d8bcb, 0).
    "other-cell": ([TELLER_HEAD, _row("100.00", "T01"), _row("100.00", "T02")], 2),
}


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("case", sorted(WITHIN))
def test_rows_of_one_file_are_one_payment_only_by_a_number_or_a_balance(client, make_case, case, carrier):
    rows, payments = WITHIN[case]
    case_id = make_case(f"Synthetic D3 {case} {carrier}")
    _put(client, case_id, carrier, "SYN-W.csv", _table(rows, "csv"))
    expected = (payments, f"{payments}00.00", [])
    assert _paid(client, case_id) == expected
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == expected


def test_a_former_fold_is_booked_apart_when_the_original_is_imported_again(client, make_case, monkeypatch):
    """A case keeps what an earlier rule merged until the original is imported again (ruling D3: old cases
    are not rewritten and need a re-import). Then the row booked apart gets its own payment, the former
    import's link of that row follows it (as for a former fold of two numbers), and its record says why."""
    from app.services import import_posting_overlap
    case_id = make_case("Synthetic D3 former fold")
    with monkeypatch.context() as former:
        # The former writer folded rows equal cell for cell.
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        first = _upload(client, case_id, "SYN-A.csv", A)
    assert _paid(client, case_id) == (2, "80.00", [])
    view, again = _upload(client, case_id, "SYN-A.csv", A)
    assert (again["ok"], again["rows_dup"], again.get("rows_corrected")) == (1, 2, 1)
    assert _paid(client, case_id) == (3, "130.00", [1])
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    notes = [record["details"].get("reason", "") for record in records]
    assert ["D3" in note for note in notes] == [False, True, False], notes
    # Withdrawing either import keeps the three payments.
    _withdraw(client, case_id, first)
    assert _paid(client, case_id) == (3, "130.00", [1])
