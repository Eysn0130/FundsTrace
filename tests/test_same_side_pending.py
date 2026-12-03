"""Same-side rows the rules cannot prove one payment or two: counted apart and left to the user.

Review of main a7a8b6d, items 8 and "PAY123 across files". Product rule
(coordinator, 2026-12-03): what the rules prove is decided, what they cannot
prove stays pending under a small yellow dot, and no result depends on the
order of imports, on a withdrawal and upload of the same bytes again, or on a
package round trip. Rows the rules cannot tell apart are counted as the
original records state them until the user judges a pair "same" (then one
payment) or "separate".

Every case is synthetic: one payer and one payee, the same second, CNY 100,
no balance and no local serial number, unless stated otherwise. Expected
values are worked by hand from the rows below. The tests marked xfail encode
the second-stage contract proposed in the design note of 2026-12-03
(``same_side_pending`` on /api/graph, ``POST /api/v1/cases/{id}/same-side-decisions``)
and are red on a7a8b6d; the unmarked ones are controls that hold today and
must keep holding.
"""
import itertools

import pytest

from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _commit, _flows, _graph, _import, _send, _sources, _table
from test_mirror_pending_groups import export_import

NUMBER_HEAD = [*PAYMENT_HEAD, "支付唯一编号"]
LISTED_HEAD = [*NUMBER_HEAD, "行号"]
# A: the 1st batch's 23rd payment; B: the 12th batch's 3rd; C: one number in
# one piece that may be a copy of either, and a third payment.
REVIEW_FILES = {"A.csv": ("SYN-1-23",), "B.csv": ("SYN-12-3",), "C.csv": ("SYN123", "SYN999")}
PENDING_STAGE = pytest.mark.xfail(strict=True, reason="same-side pending relations: second stage of the 2026-12-03 design")


def _numbered(numbers, kind="csv"):
    return _table([NUMBER_HEAD, *([*PAYMENT_ROW, number] for number in numbers)], kind)


def _listed(rows):
    return _table([LISTED_HEAD, *([*PAYMENT_ROW, number, ordinal] for number, ordinal in rows)], "csv")


def _upload(client, case_id, name, blob):
    view = _send(client, case_id, name, blob)
    return view, _commit(client, case_id, view)


def _withdraw(client, case_id, upload):
    view, receipt = upload
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(receipt["batch_id"])})
    assert response.status_code == 200, response.text


def _state(client, case_id):
    """(count, total, rows of each flow, open pending pairs) as the canvas of every flow shows them.

    A flow is named by the original rows (file, physical row) its active
    sources state, so internal IDs may differ between cases.
    """
    items = _flows(client, case_id)
    rows = {str(item["id"]): tuple(sorted({(source["filename"], source["member_row"])
                                           for source in _sources(client, case_id, item["id"])})) for item in items}
    graph = _graph(client, case_id, list(rows))
    [edge] = graph["edges"]
    pending = sorted(sorted(tuple(sorted((rows[str(left)], rows[str(right)]))) for left, right in group["open_pairs"])
                     for group in graph.get("same_side_pending", []))
    return edge["cnt"], edge["total"], sorted(rows.values()), pending


def _group(client, case_id):
    items = _flows(client, case_id)
    [group] = _graph(client, case_id, [item["id"] for item in items])["same_side_pending"]
    return group


def _flow_of(client, case_id, row):
    [found] = [str(item["id"]) for item in _flows(client, case_id)
               if row in {(source["filename"], source["member_row"]) for source in _sources(client, case_id, item["id"])}]
    return found


def _decide(client, case_id, rows, verdict):
    revision = client.get("/api/graph", params={"case_id": case_id}).json()["analysis_revision"]
    return client.post(f"/api/v1/cases/{case_id}/same-side-decisions", json={
        "group_key": _group(client, case_id)["group_key"], "verdict": verdict, "analysis_revision": revision,
        "member_ids": [_flow_of(client, case_id, row) for row in rows]})


A2, B2, C2, C3 = (("A.csv", 2),), (("B.csv", 2),), (("C.csv", 2),), (("C.csv", 3),)
# Four payments as the rows state them; C/R2 may be a copy of A/R2 or of B/R2,
# never of both (A and B differ part by part); SYN999 is told apart from all.
REVIEW_STATE = (4, "400.00", [A2, B2, C2, C3], [[(A2, C2), (B2, C2)]])


@PENDING_STAGE
@pytest.mark.parametrize("order", ["".join(order) for order in itertools.permutations("ABC")])
def test_a_number_in_one_piece_beside_two_numbers_in_parts_is_counted_apart_and_pending_in_any_order(client, make_case, order):
    """Review: 400 in two orders and 300 in four, with no dot. Every order: 400 and one pending row."""
    case_id = make_case()
    for name in order:
        _import(client, case_id, f"{name}.csv", _numbered(REVIEW_FILES[f"{name}.csv"]))
    assert _state(client, case_id) == REVIEW_STATE


@PENDING_STAGE
@pytest.mark.parametrize("withdrawn", ["A.csv", "B.csv", "C.csv"])
def test_withdrawing_any_file_and_uploading_its_bytes_again_returns_to_the_same_state(client, make_case, withdrawn):
    """Review: from A→C→B (300), withdrawing and restoring A, C or B read 400, 400 and 300.

    A plain repeat upload and a package round trip change nothing either.
    """
    case_id = make_case()
    uploads = {name: _upload(client, case_id, name, _numbered(REVIEW_FILES[name])) for name in ("A.csv", "C.csv", "B.csv")}
    assert _state(client, case_id) == REVIEW_STATE
    _withdraw(client, case_id, uploads[withdrawn])
    rest = [rows for rows in REVIEW_STATE[2] if rows[0][0] != withdrawn]
    assert _state(client, case_id)[:3] == (len(rest), f"{len(rest)}00.00", rest)
    _import(client, case_id, withdrawn, _numbered(REVIEW_FILES[withdrawn]))
    assert _state(client, case_id) == REVIEW_STATE
    again = _import(client, case_id, "C.csv", _numbered(REVIEW_FILES["C.csv"]))
    assert (again["ok"], again["rows_dup"]) == (0, 2)
    assert _state(client, case_id) == REVIEW_STATE
    _, restored = export_import(client, case_id)
    assert _state(client, restored) == REVIEW_STATE


@PENDING_STAGE
def test_rows_of_a_file_in_reverse_order_meet_the_same_reading(client, make_case):
    """C's rows reversed: SYN999 on R2, SYN123 on R3; the same four payments and the same pending row."""
    case_id = make_case()
    _import(client, case_id, "C.csv", _numbered(("SYN999", "SYN123")))
    _import(client, case_id, "A.csv", _numbered(REVIEW_FILES["A.csv"]))
    _import(client, case_id, "B.csv", _numbered(REVIEW_FILES["B.csv"]))
    assert _state(client, case_id) == (4, "400.00", [A2, B2, C2, C3], [[(A2, C3), (B2, C3)]])


@PENDING_STAGE
def test_a_number_in_one_piece_beside_one_number_in_parts_is_no_longer_folded_unseen(client, make_case):
    """SYN-1-23 then SYN123 alone: two rows counted apart, one pending pair (formerly one payment, no dot)."""
    case_id = make_case()
    _import(client, case_id, "A.csv", _numbered(REVIEW_FILES["A.csv"]))
    _import(client, case_id, "C.csv", _numbered(("SYN123",)))
    assert _state(client, case_id) == (2, "200.00", [A2, C2], [[(A2, C2)]])


@PENDING_STAGE
def test_a_user_verdict_on_the_ambiguous_row_holds_through_withdrawal_and_package(client, make_case):
    """The user's receipt shows C/R2 is A/R2's copy: 300. C/R2 cannot also be B/R2, which A/R2 is not."""
    case_id = make_case()
    uploads = {name: _upload(client, case_id, name, _numbered(REVIEW_FILES[name])) for name in ("A.csv", "B.csv", "C.csv")}
    answered = _decide(client, case_id, [A2[0], C2[0]], "same")
    assert answered.status_code == 200, answered.text
    assert _state(client, case_id) == (3, "300.00", [A2, B2, C2, C3], [])
    refused = _decide(client, case_id, [B2[0], C2[0]], "same")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "same_side_conflict")
    _withdraw(client, case_id, uploads["C.csv"])
    assert _state(client, case_id)[:2] == (2, "200.00")
    _import(client, case_id, "C.csv", _numbered(REVIEW_FILES["C.csv"]))
    assert _state(client, case_id) == (3, "300.00", [A2, B2, C2, C3], [])
    _, restored = export_import(client, case_id)
    assert _state(client, restored) == (3, "300.00", [A2, B2, C2, C3], [])


@pytest.mark.parametrize("first,second,kind", [
    ("SYN-0001", "SYN0001", "csv"),      # one digit segment: the separator only marks the letters' end
    ("SYN0001", "syn0001", "csv"),       # letter case
    ("SYN-1-23", "SYN_1_23", "csv"),     # another separator, the same parts
    ("000123", 123, "xlsx"),             # an Excel copy keeps the number, not the leading zeros of the whole
])
def test_spellings_the_rule_proves_one_number_stay_one_payment_without_a_dot(client, make_case, first, second, kind):
    """Control: these are decided by the rule, on main and after the second stage."""
    case_id = make_case()
    _import(client, case_id, "A.csv", _numbered((first,)))
    receipt = _import(client, case_id, f"B.{kind}", _numbered((second,), kind))
    assert (receipt["ok"], receipt["rows_dup"]) == (0, 1)
    count, total, flows, pending = _state(client, case_id)
    assert (count, total, len(flows), pending) == (1, "100.00", 1, [])


L2, L3 = (("list.csv", 2),), (("list.csv", 3),)


@PENDING_STAGE
@pytest.mark.parametrize("reverse", [False, True])
def test_one_number_listed_twice_apart_only_by_its_ordinal_is_two_pending_rows(client, make_case, reverse):
    """Review item 8: SYN-A0001 on rows numbered 1 and 2. The 12-02 ruling keeps 200; the pair is now pending.

    A receipt shows one payment: the user answers "same" and the canvas reads
    100. The verdict follows the original rows through a withdrawal and the
    same bytes uploaded again, and through a package; answering "separate"
    returns to 200 without a dot.
    """
    case_id = make_case()
    rows = [("SYN-A0001", "1"), ("SYN-A0001", "2")]
    blob = _listed(rows[::-1] if reverse else rows)
    upload = _upload(client, case_id, "list.csv", blob)
    assert (upload[1]["ok"], upload[1]["rows_dup"]) == (2, 0)
    assert _state(client, case_id) == (2, "200.00", [L2, L3], [[(L2, L3)]])
    answered = _decide(client, case_id, [L2[0], L3[0]], "same")
    assert answered.status_code == 200, answered.text
    assert _state(client, case_id) == (1, "100.00", [L2, L3], [])
    _withdraw(client, case_id, upload)
    _import(client, case_id, "list.csv", blob)
    assert _state(client, case_id) == (1, "100.00", [L2, L3], [])
    _, restored = export_import(client, case_id)
    assert _state(client, restored) == (1, "100.00", [L2, L3], [])
    answered = _decide(client, restored, [L2[0], L3[0]], "separate")
    assert answered.status_code == 200, answered.text
    assert _state(client, restored) == (2, "200.00", [L2, L3], [])


@pytest.mark.parametrize("rows,paid", [
    ((("SYN-A0001", "1"), ("SYN-A0002", "2")), (2, "200.00")),   # two numbers: two payments, nothing pending
    ((("SYN-A0001", "1"), ("SYN-A0001", "1")), (1, "100.00")),   # one row repeated cell for cell: one payment
])
def test_rows_the_rule_decides_carry_no_dot(client, make_case, rows, paid):
    """Control: different issuer numbers, or every cell equal, are decided by the rule."""
    case_id = make_case()
    _import(client, case_id, "list.csv", _listed(rows))
    count, total, _, pending = _state(client, case_id)
    assert ((count, total), pending) == (paid, [])


X2, X3, Y2, Y3 = (("x.csv", 2),), (("x.csv", 3),), (("y.csv", 2),), (("y.csv", 3),)


@pytest.mark.xfail(strict=True, reason="awaits the ruling on cross-file one-to-one reuse (design note, option R1)")
@pytest.mark.parametrize("y_first", [False, True])
def test_two_files_listing_one_number_apart_by_ordinals_count_every_row_until_judged(client, make_case, y_first):
    """Review line 72: a ledger numbered 1, 2 on one page and 3, 4 on the next is four payments; main counts 200.

    Option R1: the rows of a number its own list repeats are not claimed one
    to one across files; all four count and the four rows are one pending group.
    """
    case_id = make_case()
    files = {"x.csv": _listed([("SYN-A0001", "1"), ("SYN-A0001", "2")]),
             "y.csv": _listed([("SYN-A0001", "3"), ("SYN-A0001", "4")])}
    for name in (("y.csv", "x.csv") if y_first else ("x.csv", "y.csv")):
        _import(client, case_id, name, files[name])
    count, total, flows, pending = _state(client, case_id)
    assert (count, total, flows) == (4, "400.00", [X2, X3, Y2, Y3])
    assert pending == [sorted(tuple(sorted(pair)) for pair in itertools.combinations([X2, X3, Y2, Y3], 2))]
