"""Copies of one original in one ZIP are the same rows (coordinator's acceptance case from S2's review).

One ZIP holds SYN-A.csv and SYN-B.csv, byte-identical. Ruling: byte-identical
members are copies of one original, so their rows are the same rows. Whether
the case first held SYN-A.csv (or SYN-B.csv) alone, answered, withdrawn and
then received the ZIP, or received the ZIP and was answered on either
member's rows, it reads one payment of 100 with nothing open, also after a
package round trip. Every row is synthetic: one payer, one payee, the same
second, CNY 100.
"""
import pytest

from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _flows, _graph, _sources, _table
from test_mirror_pending_groups import export_import
from test_recheck_carriers import LISTED, _paid, _zip
from test_same_side_pending import _decide, _named, _upload, _withdraw

ZIP = "SYN-copies.zip"
SEQUENCES = ["table-then-zip", "zip"]


def _copies(blob):
    return _zip([("SYN-A.csv", blob), ("SYN-B.csv", blob)])


def _rows_of_flows(client, case_id):
    return sorted(tuple(sorted({_named(source) for source in _sources(client, case_id, item["id"])}))
                  for item in _flows(client, case_id))


@pytest.mark.parametrize("sequence", SEQUENCES)
def test_copies_of_a_list_of_one_number_are_one_payment_with_nothing_to_answer(client, make_case, sequence):
    """The acceptance case as given: each copy lists SYN-Z on rows 1 and 2.

    Ruling D3 (2026-12-04) already makes those two rows one payment, so neither SYN-A.csv alone nor
    the ZIP offers a pair to answer on A's or B's rows: one payment, 100, nothing open, in both
    sequences and after a package. All four rows of the ZIP lie on that payment.
    """
    case_id = make_case(f"Synthetic copies of one number {sequence}")
    if sequence == "table-then-zip":
        upload = _upload(client, case_id, "SYN-A.csv", LISTED)
        assert _paid(client, case_id) == (1, "100.00", [])
        _withdraw(client, case_id, upload)
    _upload(client, case_id, ZIP, _copies(LISTED))
    assert _paid(client, case_id) == (1, "100.00", [])
    assert _rows_of_flows(client, case_id) == [tuple(sorted((f"{ZIP}/{name}", row)
                                                            for name in ("SYN-A.csv", "SYN-B.csv") for row in (2, 3)))]
    assert _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])["same_side_pending"] == []
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (1, "100.00", [])


# The same case with rows that stay pending under D3: two numbers that may be one (SYN-1-23, SYN123),
# so a verdict is needed and must read on both copies.
MAYBE = _table([[*PAYMENT_HEAD, "支付唯一编号"], [*PAYMENT_ROW, "SYN-1-23"], [*PAYMENT_ROW, "SYN123"]], "csv")


def _sequence(name):
    """Sequence 1 needs a verdict stored on a withdrawn file's rows to read on the same rows in a ZIP: the
    cross-container reading of S2's branch (61ccd01, ``same_side_pairs._existing``). Until it is merged
    the case is expected to fail (strict: it must pass once that reading is present); it passes on a
    trial merge of this branch with 61ccd01."""
    from app import same_side_pairs
    if name != "table-then-zip" or hasattr(same_side_pairs, "_existing"):
        return name
    return pytest.param(name, marks=pytest.mark.xfail(
        strict=True, reason="needs S2's cross-container verdict reading (61ccd01)"))


@pytest.mark.parametrize("target", ["SYN-A.csv", "SYN-B.csv"])
@pytest.mark.parametrize("sequence", [_sequence(name) for name in SEQUENCES])
def test_a_verdict_on_one_copy_reads_on_every_copy(client, make_case, sequence, target):
    """Sequence 1: the file alone (named as the answered member), "same" on its two rows, withdrawn,
    then the ZIP. Sequence 2: the ZIP, "same" on the answered member's rows. Either way, either member:
    one payment, 100, nothing open, also after a package round trip."""
    case_id = make_case(f"Synthetic verdict on copies {sequence} {target}")
    if sequence == "table-then-zip":
        upload = _upload(client, case_id, target, MAYBE)
        assert _paid(client, case_id) == (2, "200.00", [1])
        answered = _decide(client, case_id, [(target, 2), (target, 3)], "same")
        assert answered.status_code == 200, answered.text
        assert _paid(client, case_id) == (1, "100.00", [])
        _withdraw(client, case_id, upload)
        _upload(client, case_id, ZIP, _copies(MAYBE))
    else:
        _upload(client, case_id, ZIP, _copies(MAYBE))
        # The copies' rows lie on the flows of the first copy's rows: one pair, not two.
        assert _paid(client, case_id) == (2, "200.00", [1])
        answered = _decide(client, case_id, [(f"{ZIP}/{target}", 2), (f"{ZIP}/{target}", 3)], "same")
        assert answered.status_code == 200, answered.text
    assert _paid(client, case_id) == (1, "100.00", [])
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (1, "100.00", [])
