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
values are worked by hand from the rows below. The contract:
``same_side_pending`` on /api/graph, ``same_side_groups`` in the trace review
modal and ``POST /api/v1/cases/{id}/same-side-decisions``. The controls held
on a7a8b6d already and keep holding.
"""
import io
import itertools
import zipfile
from decimal import Decimal

import pytest

from earlier_program import earlier_program
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _commit, _flows, _graph, _import, _send, _sources, _table
from test_mirror_pending_groups import export_import
from package_formats import layered

NUMBER_HEAD = [*PAYMENT_HEAD, "支付唯一编号"]
LISTED_HEAD = [*NUMBER_HEAD, "行号"]
# A: the 1st batch's 23rd payment; B: the 12th batch's 3rd; C: one number in
# one piece that may be a copy of either, and a third payment.
REVIEW_FILES = {"A.csv": ("SYN-1-23",), "B.csv": ("SYN-12-3",), "C.csv": ("SYN123", "SYN999")}


def _numbered(numbers, kind="csv"):
    return _table([NUMBER_HEAD, *([*PAYMENT_ROW, number] for number in numbers)], kind)


def _listed(rows):
    return _table([LISTED_HEAD, *([*PAYMENT_ROW, number, ordinal] for number, ordinal in rows)], "csv")


def _maybe(count):
    """``count`` rows whose numbers may all be one (SYN-1, SYN-01, SYN-001 ...): two payments each pair, a dot.

    Ruling D3 (2026-12-04) leaves only such rows of one file pending: one number on two rows apart by
    their ordinal is one payment, rows without a number or a balance are two payments without a dot.
    The tests of the user's answers used a list of one number apart by its ordinal; they use these rows.
    """
    return _numbered(["SYN-" + "0" * index + "1" for index in range(count)])


def _upload(client, case_id, name, blob):
    view = _send(client, case_id, name, blob)
    return view, _commit(client, case_id, view)


def _withdraw(client, case_id, upload):
    view, receipt = upload
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(receipt["batch_id"])})
    assert response.status_code == 200, response.text


def _named(source):
    """(file, physical row) of an original row; an archive's rows also name their member."""
    name = source["filename"]
    if name.endswith(".zip"):
        name = f"{name}/{source['member_path']}"
    return name, source["member_row"]


def _state(client, case_id):
    """(count, total, rows of each flow, open pending pairs) as the canvas of every flow shows them.

    A flow is named by the original rows (file, physical row) its active
    sources state, so internal IDs may differ between cases.
    """
    items = _flows(client, case_id)
    rows = {str(item["id"]): tuple(sorted({_named(source) for source in _sources(client, case_id, item["id"])}))
            for item in items}
    graph = _graph(client, case_id, list(rows))
    # One payment may show on two edges (an evidence record's typed endpoints
    # beside a table row's raw accounts); it is counted on one of them.
    edges = graph["edges"]
    count, total = sum(edge["cnt"] for edge in edges), sum(Decimal(edge["total"]) for edge in edges)
    pending = sorted(sorted(tuple(sorted((rows[str(left)], rows[str(right)]))) for left, right in group["open_pairs"])
                     for group in graph.get("same_side_pending", []))
    return count, format(total, ".2f"), sorted(rows.values()), pending


def _group(client, case_id, flow_id):
    """The pending group of a flow, as the trace review modal of that flow lists it."""
    canvas = client.post("/api/canvases/from-flows", json={
        "case_id": case_id, "name": "synthetic review", "flow_ids": [int(item["id"]) for item in _flows(client, case_id)],
        "snapshot": {}})
    assert canvas.status_code == 200, canvas.text
    context = client.get(f"/api/context/{flow_id}", params={"case_id": case_id, "review": True,
                                                           "canvas_id": canvas.json()["canvas_id"]})
    assert context.status_code == 200, context.text
    [group] = [group for group in context.json()["same_side_groups"] if str(flow_id) in group["member_ids"]]
    return group


def _flow_of(client, case_id, row):
    [found] = [str(item["id"]) for item in _flows(client, case_id)
               if row in {_named(source) for source in _sources(client, case_id, item["id"])}]
    return found


def _decide(client, case_id, rows, verdict):
    revision = client.get("/api/graph", params={"case_id": case_id}).json()["analysis_revision"]
    members = [_flow_of(client, case_id, row) for row in rows]
    return client.post(f"/api/v1/cases/{case_id}/same-side-decisions", json={
        "group_key": _group(client, case_id, members[0])["group_key"], "verdict": verdict, "analysis_revision": revision,
        "member_ids": members})


A2, B2, C2, C3 = (("A.csv", 2),), (("B.csv", 2),), (("C.csv", 2),), (("C.csv", 3),)
# Four payments as the rows state them; C/R2 may be a copy of A/R2 or of B/R2,
# never of both (A and B differ part by part); SYN999 is told apart from all.
# Ruling 2026-12-04 (Codex recheck of 99d0198, item 2): A and B are cut at
# different places but merge alike, so A–B is pending too (formerly distinct).
REVIEW_STATE = (4, "400.00", [A2, B2, C2, C3], [[(A2, B2), (A2, C2), (B2, C2)]])


@pytest.mark.parametrize("order", ["".join(order) for order in itertools.permutations("ABC")])
def test_a_number_in_one_piece_beside_two_numbers_in_parts_is_counted_apart_and_pending_in_any_order(client, make_case, order):
    """Review: 400 in two orders and 300 in four, with no dot. Every order: 400 and one pending row."""
    case_id = make_case()
    for name in order:
        _import(client, case_id, f"{name}.csv", _numbered(REVIEW_FILES[f"{name}.csv"]))
    assert _state(client, case_id) == REVIEW_STATE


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


RESAVED = {"A.csv": ("SYN-1-23", "csv"), "A2.xlsx": ("SYN-1-23", "xlsx"), "B.csv": ("SYN123", "csv")}


def _resaved(name):
    number, kind = RESAVED[name]
    return _numbered((number,), kind)


def _fresh_state(client, make_case, names, judged):
    """A new case of ``names`` alone, in that order, with the pair judged one payment when ``judged``."""
    case_id = make_case(f"Synthetic fresh {'-'.join(names)} {judged}")
    for name in names:
        _import(client, case_id, name, _resaved(name))
    if judged:
        answered = _decide(client, case_id, [("A2.xlsx", 2), ("B.csv", 2)], "same")
        assert answered.status_code == 200, answered.text
    return _state(client, case_id)


@pytest.mark.parametrize("judged", [False, True], ids=["open", "judged"])
@pytest.mark.parametrize("order", [("A.csv", "A2.xlsx", "B.csv"), ("B.csv", "A.csv", "A2.xlsx"), ("A.csv", "B.csv", "A2.xlsx")],
                         ids=lambda order: "-".join(name.split(".")[0] for name in order))
def test_withdrawing_a_file_reads_as_a_new_case_of_the_files_left_in_any_order(client, make_case, order, judged):
    """Review blocking item 1: A (SYN-1-23), A2 (A saved again as Excel), B (SYN123).

    A2 reads as A and joins its payment; B may be that payment: two payments,
    one pending pair, in every order. Withdrawing A leaves A2 and B, which
    read exactly as a new case of A2 and B: the same amount, the same pending
    pair (or, judged one payment before the withdrawal, the same single
    payment), whichever file came first.
    """
    case_id = make_case()
    uploads = {name: _upload(client, case_id, name, _resaved(name)) for name in order}
    copied = tuple(sorted((("A.csv", 2), ("A2.xlsx", 2))))
    assert _state(client, case_id) == (2, "200.00", [copied, B2], [[(copied, B2)]])
    if judged:
        answered = _decide(client, case_id, [("A.csv", 2), ("B.csv", 2)], "same")
        assert answered.status_code == 200, answered.text
        assert _state(client, case_id)[:2] == (1, "100.00")
    _withdraw(client, case_id, uploads["A.csv"])
    rest = [name for name in order if name != "A.csv"]
    expected = _fresh_state(client, make_case, rest, judged)
    assert _state(client, case_id) == expected
    assert expected == ((1, "100.00", [(("A2.xlsx", 2),), B2], []) if judged else
                        (2, "200.00", [(("A2.xlsx", 2),), B2], [[((("A2.xlsx", 2),), B2)]]))


def test_rows_of_a_file_in_reverse_order_meet_the_same_reading(client, make_case):
    """C's rows reversed: SYN999 on R2, SYN123 on R3; the same four payments and the same pending row."""
    case_id = make_case()
    _import(client, case_id, "C.csv", _numbered(("SYN999", "SYN123")))
    _import(client, case_id, "A.csv", _numbered(REVIEW_FILES["A.csv"]))
    _import(client, case_id, "B.csv", _numbered(REVIEW_FILES["B.csv"]))
    # Ruling 2026-12-04 (item 2): A–B pending as well (formerly distinct).
    assert _state(client, case_id) == (4, "400.00", [A2, B2, C2, C3], [[(A2, B2), (A2, C3), (B2, C3)]])


def test_a_number_in_one_piece_beside_one_number_in_parts_is_no_longer_folded_unseen(client, make_case):
    """SYN-1-23 then SYN123 alone: two rows counted apart, one pending pair (formerly one payment, no dot)."""
    case_id = make_case()
    _import(client, case_id, "A.csv", _numbered(REVIEW_FILES["A.csv"]))
    _import(client, case_id, "C.csv", _numbered(("SYN123",)))
    assert _state(client, case_id) == (2, "200.00", [A2, C2], [[(A2, C2)]])


def test_a_user_verdict_on_the_ambiguous_row_holds_through_withdrawal_and_package(client, make_case):
    """The user's receipt shows C/R2 is A/R2's copy: 300. Ruling 2026-12-04 (item 2): A/R2 and B/R2 may
    be one number, so B/R2 stays open beside that payment until the user says it is another (formerly
    A–B were distinct and B≡C was refused): then 300, nothing open."""
    case_id = make_case()
    uploads = {name: _upload(client, case_id, name, _numbered(REVIEW_FILES[name])) for name in ("A.csv", "B.csv", "C.csv")}
    answered = _decide(client, case_id, [A2[0], C2[0]], "same")
    assert answered.status_code == 200, answered.text
    assert _state(client, case_id)[:2] == (3, "300.00")
    assert _decide(client, case_id, [B2[0], C2[0]], "separate").status_code == 200
    assert _state(client, case_id) == (3, "300.00", [A2, B2, C2, C3], [])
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
    # ("000123", 123, "xlsx") moved to tests/test_recheck_numbers.py: ruling 2026-12-04 (item 1)
    # reads leading zeros as possibly the same number, two payments and a dot (formerly one).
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


@pytest.mark.parametrize("reverse", [False, True])
def test_one_number_listed_twice_apart_only_by_its_ordinal_is_one_payment(client, make_case, reverse):
    """Review item 8: SYN-A0001 on rows numbered 1 and 2.

    Ruling D3 (2026-12-04): one issuer number on two rows of equal facts that differ only by their
    ordinal is one payment, no dot (formerly two payments under a dot, 100 once the user answered
    "same"). It stays one through a withdrawal and the same bytes uploaded again, and a package.
    """
    case_id = make_case()
    rows = [("SYN-A0001", "1"), ("SYN-A0001", "2")]
    blob = _listed(rows[::-1] if reverse else rows)
    one = (1, "100.00", [L2 + L3], [])
    upload = _upload(client, case_id, "list.csv", blob)
    assert (upload[1]["ok"], upload[1]["rows_dup"]) == (1, 1)
    assert _state(client, case_id) == one
    _withdraw(client, case_id, upload)
    _import(client, case_id, "list.csv", blob)
    assert _state(client, case_id) == one
    _, restored = export_import(client, case_id)
    assert _state(client, restored) == one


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


@pytest.mark.parametrize("y_first", [False, True])
def test_two_files_listing_one_number_apart_by_ordinals_are_one_payment_in_either_order(client, make_case, y_first):
    """Review line 72: SYN-A0001 numbered 1, 2 on one page and 3, 4 on the next.

    Ruling D3 (2026-12-04): in each file the two rows of one number are one payment, and the two files
    align as multisets (R1 yields): one payment holding all four rows, no dot, in either order
    (formerly R1 counted four payments in one pending group).
    """
    case_id = make_case()
    files = {"x.csv": _listed([("SYN-A0001", "1"), ("SYN-A0001", "2")]),
             "y.csv": _listed([("SYN-A0001", "3"), ("SYN-A0001", "4")])}
    for name in (("y.csv", "x.csv") if y_first else ("x.csv", "y.csv")):
        _import(client, case_id, name, files[name])
    count, total, flows, pending = _state(client, case_id)
    assert (count, total, flows) == (1, "100.00", [tuple(sorted(X2 + X3 + Y2 + Y3))])
    assert pending == []


# Review of the design (B1): every heading of the closed list counts, a missing or blank cell as a value.
def _vector_file(columns, *rows):
    return _table([[*PAYMENT_HEAD, *columns], *([*PAYMENT_ROW, *row] for row in rows)], "csv")


X, Y, Z1, Z2 = (("X.csv", 2),), (("Y.csv", 2),), (("Z.csv", 2),), (("Z.csv", 3),)


@pytest.mark.parametrize("second", ["指令编号", "参考号"])
@pytest.mark.parametrize("order", ["".join(order) for order in itertools.permutations("XYZ")])
def test_a_row_lacking_one_number_is_pending_beside_rows_stating_two_and_never_joins_them(client, make_case, order, second):
    """X states SYN-P1 and SYN-V1, Y only SYN-P1, Z SYN-P1 with SYN-V2 and an unrelated SYN-P2 with SYN-V3.

    X and Z name two instructions; Y may be either: four rows, four payments,
    Y pending with X and with Z's first row, whatever the order.
    """
    head = ["支付唯一编号", second]
    files = {"X": _vector_file(head, ("SYN-P1", "SYN-V1")), "Y": _vector_file(head[:1], ("SYN-P1",)),
             "Z": _vector_file(head, ("SYN-P1", "SYN-V2"), ("SYN-P2", "SYN-V3"))}
    case_id = make_case()
    for name in order:
        _import(client, case_id, f"{name}.csv", files[name])
    assert _state(client, case_id) == (4, "400.00", [X, Y, Z1, Z2], [[(X, Y), (Y, Z1)]])


U, N1, N2 = (("U.csv", 2),), (("N1.csv", 2),), (("N2.csv", 2),)


@pytest.mark.parametrize("order", ["".join(order) for order in itertools.permutations("UAB")])
def test_a_row_without_a_number_beside_two_numbered_rows_is_pending_with_both(client, make_case, order):
    """M1: U states no number; N1 SYN-A1 and N2 SYN-A2 are two payments. Three rows counted, U pending with each."""
    files = {"U": ("U.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv")),
             "A": ("N1.csv", _numbered(("SYN-A1",))), "B": ("N2.csv", _numbered(("SYN-A2",)))}
    case_id = make_case()
    for key in order:
        _import(client, case_id, *files[key])
    assert _state(client, case_id) == (3, "300.00", [N1, N2, U], [[(N1, U), (N2, U)]])


@pytest.mark.parametrize("left,right,relation", [
    ("PAY-0001", "PAY0001", "same"), ("PAY0001", "pay0001", "same"), ("PAY-1-23", "PAY_1_23", "same"),
    ("000123", "123", "possible"),  # ruling 2026-12-04, item 1 (formerly "same")
    ("NO.PAY0001", "PAY0001", "same"),
    # L2: a label read without regard to case or the separator after it.
    ("no.123", "NO.123", "same"), ("NO-123", "NO123", "same"), ("No:PAY1", "pay1", "same"),
    # L3: spaces separate; full-width characters read as their ASCII forms.
    ("SYN 0001", "SYN0001", "same"), ("ＳＹＮ０００１", "SYN0001", "same"),
    # M2: one spelling may hide a boundary or leading zeros of a digit run.
    ("PAY123", "PAY-1-23", "possible"), ("PAY123", "PAY-12-3", "possible"), ("ABCDEF1", "ABC-DEF1", "possible"), ("ABCDEF", "ABC-GHI", "same"),
    ("PAY-01-23", "PAY-1-23", "possible"), ("PAY0001", "PAY1", "possible"), ("0012-3456", "00123456", "possible"),
    ("01-23", "0123", "possible"), ("000-123", "000123", "possible"), ("PAY-01-23", "PAY123", "possible"),
    ("PAY-1-23", "PAY0123", "possible"), ("付款1号", "付款2号", "possible"), ("付款一号", "付款二号", "same"),
    ("PAY-1-23", "PAY-12-3", "possible"),  # ruling 2026-12-04, item 2 (formerly "distinct")
    ("NOVA1", "VA1", "distinct"), ("SYN-A1", "SYN-A2", "distinct"),
])
def test_the_relation_of_two_number_cells(left, right, relation):
    from app.services.import_posting_overlap import number_relation
    assert number_relation(left, right) == relation
    assert number_relation(right, left) == relation


@pytest.mark.parametrize("numbers", [("0012-3456", "00123456"), ("01-23", "0123"), ("000-123", "000123")])
def test_numbers_of_digits_split_differently_are_pending_not_two_unmarked_payments(client, make_case, numbers):
    """M2: such spellings folded into one payment before; now two rows counted, the pair pending."""
    case_id = make_case()
    _import(client, case_id, "A.csv", _numbered(numbers[:1]))
    _import(client, case_id, "C.csv", _numbered(numbers[1:]))
    assert _state(client, case_id) == (2, "200.00", [A2, C2], [[(A2, C2)]])


XL2, XL3, YL2 = (("x.csv", 2),), (("x.csv", 3),), (("y.csv", 2),)


@pytest.mark.parametrize("y_first", [False, True])
def test_a_single_row_and_a_list_repeating_its_number_are_one_payment_in_either_order(client, make_case, y_first):
    """L1: x lists SYN-A0001 on rows numbered 1 and 2; y states it once.

    Ruling D3 (2026-12-04): x's two rows are one payment and y's row is the same payment: one, no dot,
    in either order (formerly three rows counted in one pending group)."""
    files = {"x.csv": _listed([("SYN-A0001", "1"), ("SYN-A0001", "2")]), "y.csv": _numbered(("SYN-A0001",))}
    case_id = make_case()
    for name in (("y.csv", "x.csv") if y_first else ("x.csv", "y.csv")):
        _import(client, case_id, name, files[name])
    assert _state(client, case_id) == (1, "100.00", [tuple(sorted(XL2 + XL3 + YL2))], [])


@pytest.mark.parametrize("packaged", [False, True])
def test_rows_compared_after_a_package_round_trip_read_as_before(client, make_case, packaged):
    """M5: A alone, then (after a package round trip, without originals) a copy of A and C's SYN123.

    The copy reads as A from the stored cells and adds nothing; SYN123 is pending with A.
    """
    case_id = make_case()
    _import(client, case_id, "A.csv", _numbered(REVIEW_FILES["A.csv"]))
    if packaged:
        _, case_id = export_import(client, case_id)
    copy = _import(client, case_id, "A-copy.xlsx", _numbered(REVIEW_FILES["A.csv"], "xlsx"))
    assert (copy["ok"], copy["rows_dup"]) == (0, 1)
    _import(client, case_id, "C.csv", _numbered(("SYN123",)))
    count, total, flows, pending = _state(client, case_id)
    copied = tuple(sorted((*A2, ("A-copy.xlsx", 2))))
    assert (count, total, flows, pending) == (2, "200.00", [copied, C2], [[(copied, C2)]])


def test_rows_of_one_archive_member_that_may_share_a_number_are_pending_as_in_a_table(client, make_case):
    """A member of an archive is a file (review of 4720ea7, item 3): two of its rows whose numbers may be
    one are two payments with a dot, as in a standalone table."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("first/payments.csv", _numbered(("SYN-1-23", "SYN123")))
    case_id = make_case()
    _import(client, case_id, "payments.zip", out.getvalue())
    count, _, flows, pending = _state(client, case_id)
    assert (count, len(flows), len(pending)) == (2, 2, 1)


@pytest.mark.parametrize("card_stale", [False, True])
def test_a_database_written_before_the_cells_were_stored_reads_them_once_on_start(client, database, make_case, card_stale):
    """Legacy: two rows whose numbers may be one, imported before numbers were stored (ruling D3: formerly
    a list split by its ordinal, now one payment). The first start reads the retained original and stores
    the cells; the pair becomes pending from them.

    ``card_stale``: the card projection of that database is also stale, so an
    earlier startup step rebuilds the case first; the read still happens
    (review item 4).
    """
    case_id = make_case()
    _upload(client, case_id, "list.csv", _maybe(2))
    for table in ("source_number_cells", "source_number_members", "same_side_state"):
        database.x(f"delete from {table} where case_id=?", [case_id])
    from app import same_side_pairs
    with database.transaction():
        same_side_pairs.rebuild(case_id)
    database.x("delete from same_side_state where case_id=?", [case_id])
    if card_stale:
        database.x("""insert into resolution_projection_versions(case_id,card_version) values (?,'synthetic-old')
                      on conflict(case_id) do update set card_version=excluded.card_version""", [case_id])
        assert database.q_raw("select count(*) n from resolution_state where case_id=?", [case_id]) == [{"n": 1}]
    assert _state(client, case_id)[3] == []
    with database._lock:
        database._con.close()
        database._con = None
    database.con()
    assert _state(client, case_id) == (2, "200.00", [L2, L3], [[(L2, L3)]])
    # One number cell per row (formerly the number and the ordinal: 4).
    assert database.q_raw("select count(*) n from source_number_cells where case_id=?", [case_id]) == [{"n": 2}]
    assert database.q_raw("select numbers_version from same_side_state where case_id=?", [case_id]) == [
        {"numbers_version": same_side_pairs.NUMBERS_VERSION}]


SPELLINGS = ["SYN-1-23", "SYN-12-3", "SYN123", "SYN-01-23", "SYN999", "SYN_1_23", "SYN-0001", "SYN0001", ""]


def _random_files(rng):
    files = {}
    for index in range(3):
        kind = rng.choice(["csv", "xlsx", "zip"])
        if kind == "zip":
            # An archive of one or two members (review of e40a2ed, item 1).
            blob = _archive({f"m{member}/payments.csv": rng.sample(SPELLINGS, rng.randint(1, 2))
                             for member in range(rng.randint(1, 2))})
        elif rng.random() < 0.3:
            blob = _table([LISTED_HEAD, *([*PAYMENT_ROW, "SYN-A0001", ordinal] for ordinal in ("1", "2"))], kind)
        else:
            blob = _numbered(rng.sample(SPELLINGS, rng.randint(1, 3)), kind)
        files[f"f{index}.{kind}"] = blob
    return files


EVIDENCE = ".dir.csv"


def _put(client, case_id, name, blob):
    """Upload a file as ``_upload`` does; a ``.dir.csv`` file is a table in an evidence folder, whose
    endpoints resolve to typed entities (review of 4e3a1a2: a payment on two edges)."""
    if name.endswith(EVIDENCE):
        from test_folder_evidence import accepted
        return accepted(client, case_id, [(name, blob)], scope_bank=None)
    return _upload(client, case_id, name, blob)


def _swapped_carriers(files):
    """The rows of ``files`` in the other carrier: each CSV table as the one member of an archive, each
    archive's members as tables of their own. A workbook stays as it is: an archive holding a workbook
    at its top level is no table archive the importer takes; so does an evidence folder's table."""
    swapped = {}
    for name, blob in files.items():
        stem = name.split(".")[0]
        if name.endswith(".xlsx") or name.endswith(EVIDENCE):
            swapped[name] = blob
        elif name.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                for member in archive.namelist():
                    swapped[f"{stem}-{member.split('/')[0]}.csv"] = archive.read(member)
        else:
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as archive:
                archive.writestr(name, blob)
            swapped[f"{stem}.zip"] = out.getvalue()
    return swapped


def _canonical(name):
    """One name for a file's rows in either carrier: ``f0`` for a table, ``f1/m0`` for an archive member."""
    if "-" in name.split("/")[0] and name.endswith(".csv") and "/" not in name:
        stem, member = name[:-4].split("-", 1)
        return f"{stem}/{member}"
    head, _, rest = name.partition("/")
    stem = head.split(".")[0]
    if not rest or rest.startswith(stem + "."):
        return stem
    return f"{stem}/{rest.split('/')[0]}"


def _canonical_state(state):
    count, total, flows, pending = state
    rename = lambda rows: tuple(sorted((_canonical(name), row) for name, row in rows))
    return (count, total, sorted(rename(rows) for rows in flows),
            sorted(sorted(tuple(sorted((rename(left), rename(right)))) for left, right in group) for group in pending))


def _uploaded_state(client, case_id):
    return _state(client, case_id) if _flows(client, case_id) else (0, None, [], [])


@pytest.mark.parametrize("seed", [20261203, 20261204, 20261205, 20261206, 20261207, 20261208, 20261209, 20261210])
def test_random_files_read_the_same_in_any_order_after_withdrawals_and_a_package(client, make_case, seed):
    """Invariant: amounts, pending groups, verdicts and the flow of every active original row.

    Three files of a few spellings (a blank cell among them) or a list of one
    number, csv or xlsx. Every order of import gives one state; withdrawing a
    file and uploading its bytes again, uploading a file twice, and a package
    round trip keep it, before and after the user judges a pair. Even seeds
    add a fourth file in an evidence folder: its rows resolve to typed
    entities, so a pending or judged pair may span two edges (review of
    4e3a1a2).
    """
    import itertools
    import random
    rng = random.Random(seed)
    files = _random_files(rng)
    if seed % 2 == 0:
        # A trailing blank line keeps its bytes apart from every other file: the
        # same original in a folder and as a table is refused as overlapping scope.
        files["f3" + EVIDENCE] = _numbered(rng.sample(SPELLINGS, rng.randint(1, 2))) + b"\r\n"
    orders = rng.sample(list(itertools.permutations(files)), 3)
    states, uploads = [], {}
    for order in orders:
        case_id = make_case(f"Synthetic invariant {seed} {order}")
        uploads = {name: _put(client, case_id, name, files[name]) for name in order}
        states.append(_uploaded_state(client, case_id))
    assert states[1:] == states[:1] * 2, (files, orders)
    expected = states[0]
    # The same rows in the other carrier (a table as an archive member, an
    # archive's members as tables) read alike (review of 4720ea7, item 3).
    swapped = _swapped_carriers(files)
    other = make_case(f"Synthetic invariant {seed} other carrier")
    stems = [original.split(".")[0] for original in orders[-1]]
    for name in sorted(swapped, key=lambda name: (stems.index(_canonical(name).split("/")[0]), name)):
        _put(client, other, name, swapped[name])
    assert _canonical_state(_uploaded_state(client, other)) == _canonical_state(expected), (files, sorted(swapped))

    def churn(case_id, state):
        name = rng.choice(sorted(files))
        _withdraw(client, case_id, uploads[name])
        uploads[name] = _put(client, case_id, name, files[name])
        assert _uploaded_state(client, case_id) == state
        _, twice = _put(client, case_id, name, files[name])
        assert twice["ok"] == 0
        assert _uploaded_state(client, case_id) == state
        _, restored = export_import(client, case_id)
        assert _uploaded_state(client, restored) == state

    # Withdrawing each file reads as a new case of the files left (review
    # blocking item 1): what links rows never depends on who came first.
    for name in sorted(files):
        _withdraw(client, case_id, uploads[name])
        fresh = make_case(f"Synthetic invariant {seed} without {name}")
        for other in orders[-1]:
            if other != name:
                _put(client, fresh, other, files[other])
        assert _uploaded_state(client, case_id) == _uploaded_state(client, fresh), (files, name)
        uploads[name] = _put(client, case_id, name, files[name])
        assert _uploaded_state(client, case_id) == expected
    churn(case_id, expected)
    if expected[3]:
        left, right = expected[3][0][0]
        answered = _decide(client, case_id, [left[0], right[0]], "same")
        assert answered.status_code == 200, answered.text
        judged = _uploaded_state(client, case_id)
        assert judged[0] == expected[0] - 1
        churn(case_id, judged)


def test_exports_state_the_same_side_groups_they_show(client, make_case):
    """D8: PNG, PDF and HTML state the open same-side groups among the records they show; a judged pair, none."""
    from test_export_pending_note import descriptions, raw_graph_snapshot
    from test_ledger_mirror_pairs import track_all
    note = "另有同侧可能重复的记录 1 组"
    case_id = make_case()
    # Ruling D3: rows that may be one number (formerly one number apart by its ordinal, now one payment).
    _upload(client, case_id, "list.csv", _maybe(2))
    ids = [int(value) for value in track_all(client, case_id)]
    png, pdf = descriptions(client, case_id, ids)
    assert note in png and note in pdf
    png, pdf = descriptions(client, case_id, ids[:1])
    assert note not in png and note not in pdf
    current = client.get("/api/graph", params={"case_id": case_id}).json()
    assert note in client.post("/api/export/graph.html", json=raw_graph_snapshot(case_id, current)).text
    assert _decide(client, case_id, [L2[0], L3[0]], "same").status_code == 200
    png, pdf = descriptions(client, case_id, ids)
    assert note not in png and note not in pdf


def _judged_list(client, make_case):
    case_id = make_case()
    # Ruling D3: rows that may be one number (formerly one number apart by its ordinal, now one payment).
    _upload(client, case_id, "list.csv", _maybe(2))
    assert _decide(client, case_id, [L2[0], L3[0]], "same").status_code == 200
    return case_id


def test_a_payment_judged_one_counts_once_in_statistics_listings_and_the_canvas(client, make_case):
    """Funds projection: the two records stay, the later one light; counts and the CNY total take one."""
    case_id = _judged_list(client, make_case)
    stats = client.get(f"/api/v1/cases/{case_id}/stats").json()
    assert (stats["funds"]["count"]["upper"], stats["funds"]["observation_count"],
            stats["funds"].get("folded_observation_count"), stats["amount_totals"]) == (
        1, 2, 1, [{"currency": "CNY", "amount": "100.00"}])
    items = client.get(f"/api/v1/cases/{case_id}/flows", params={"page_size": 100}).json()["items"]
    roles = sorted((item["same_side_role"], item["same_side_kept_id"] == min(entry["id"] for entry in items)) for item in items)
    assert roles == [("folded", True), ("kept", True)]
    from test_ledger_mirror_pairs import track_all
    track_all(client, case_id)
    [edge] = client.get("/api/graph", params={"case_id": case_id}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00")


def test_a_payment_judged_one_counts_once_in_a_time_window(client, make_case):
    """Time window: the judged payment counts once inside its window, not at all outside it."""
    from test_event_graph import projection
    from test_ledger_mirror_pairs import track_all
    case_id = _judged_list(client, make_case)
    track_all(client, case_id)
    inside = projection(client, case_id, start="2026-03-04T09:00:00", end="2026-03-04T10:00:00")
    assert [(edge["cnt"], edge["total"]) for edge in inside["edges"]] == [(1, "100.00")]
    outside = projection(client, case_id, start="2026-03-05T09:00:00", end="2026-03-05T10:00:00")
    assert outside["edges"] == []


def test_a_payment_judged_one_counts_once_in_case_analysis(client, make_case):
    """Case analysis (paths, statistics) reads the judged payment as one fact."""
    case_id = _judged_list(client, make_case)
    response = client.post("/api/analysis/run", json={"case_id": case_id, "params": {}})
    assert response.status_code == 200, response.text
    funds = response.json()["funds"]
    assert (funds["count"], funds["observation_count"], funds["folded_observation_count"], funds["totals"]) == (
        {"lower": 0, "upper": 1}, 2, 1, [{"currency": "CNY", "amount": None, "lower": "0.00", "upper": "100.00"}])


def test_an_oversized_group_is_marked_whole_and_answered_pair_by_pair(client, make_case):
    """70 rows whose numbers may be one (ruling D3: formerly one number apart by its ordinal, now one
    payment): one group past the 64-member limit.

    The canvas marks it without listing pairs; the pair pages count all
    2,415 pairs; one pair answered "same" counts 69 payments.
    """
    case_id = make_case()
    _upload(client, case_id, "list.csv", _maybe(70))
    items = client.get(f"/api/v1/cases/{case_id}/flows", params={"page_size": 100}).json()["items"]
    assert len(items) == 70
    graph = _graph(client, case_id, [item["id"] for item in items])
    [group] = graph["same_side_pending"]
    assert (group["oversize"], group["open_pairs"], len(group["member_ids"])) == (True, None, 70)
    page = client.get(f"/api/v1/cases/{case_id}/same-side-groups/{group['group_key']}/pairs",
                      params={"limit": 5, "anchor": group["member_ids"][-1]}).json()
    assert (page["total"], len(page["items"])) == (2415, 5)
    assert all(group["member_ids"][-1] in (item["left"]["id"], item["right"]["id"]) for item in page["items"])
    pair = [page["items"][0]["left"]["id"], page["items"][0]["right"]["id"]]
    revision = client.get("/api/graph", params={"case_id": case_id}).json()["analysis_revision"]
    answered = client.post(f"/api/v1/cases/{case_id}/same-side-decisions", json={
        "group_key": group["group_key"], "member_ids": pair, "verdict": "same", "analysis_revision": revision})
    assert answered.status_code == 200, answered.text
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    assert (edge["cnt"], edge["total"]) == (69, "6900.00")


def test_a_payment_judged_one_counts_once_in_the_principal_ledger(client, make_case):
    """Review item 5: an own ledger lists two records that may be one payment (SYN-1-23, SYN123) until the
    user judges them one; then it lists the kept record only."""
    from datetime import datetime
    from app import principal_ledger
    head = ["本方账号", "对方账号", "借贷标志", "交易金额", "交易时间", "币种", "支付唯一编号"]
    rows = [["SYN-OWN-B", "SYN-OTHER-C", "借", "100.00", "2026-03-04 09:10:11", "CNY", number] for number in ("SYN-1-23", "SYN123")]
    case_id = make_case()
    _upload(client, case_id, "book.csv", _table([head, *rows], "csv"))

    def ledger():
        return [row["id"] for row in principal_ledger.read(
            case_id, "SYN-OWN-B", "CNY", datetime(2026, 3, 4), datetime(2026, 3, 5))["rows"]]

    listed = ledger()
    assert len(listed) == 2
    revision = client.get("/api/graph", params={"case_id": case_id}).json()["analysis_revision"]
    group = _group(client, case_id, listed[0])
    answered = client.post(f"/api/v1/cases/{case_id}/same-side-decisions", json={
        "group_key": group["group_key"], "verdict": "same", "analysis_revision": revision, "member_ids": listed})
    assert answered.status_code == 200, answered.text
    assert ledger() == [min(listed, key=int)]


def _rewritten(content, table, select):
    """The package with ``{table}.parquet`` replaced by ``select`` over it (``{rows}``)."""
    import io
    import tempfile
    import zipfile
    from app import duckdb_engine
    source, target = zipfile.ZipFile(io.BytesIO(content)), io.BytesIO()
    with tempfile.TemporaryDirectory() as folder, zipfile.ZipFile(target, "w") as archive:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == f"{table}.parquet":
                before, after = f"{folder}/before.parquet", f"{folder}/after.parquet"
                with open(before, "wb") as stream:
                    stream.write(data)
                con = duckdb_engine.connect()
                con.execute(f"copy ({select.format(rows=f'read_parquet({before!r})')}) to {after!r} (format parquet)")
                con.close()
                with open(after, "rb") as stream:
                    data = stream.read()
            archive.writestr(item.filename, data)
    from package_formats import resealed
    return resealed(target.getvalue())


NULLABLE = {"source_number_cells": ("source_row", "header_row", "header_width", "column_index", "heading", "literal"),
            "source_number_members": ("member_path",),
            "same_side_decisions": ("seq", "verdict", "actor", "policy", "created_at_utc", "scope"),
            "same_side_decision_members": ("side", "source_sha256", "source_size", "member_path", "member_sha256",
                                           "source_row", "flow_id")}


def test_a_format_nine_package_with_an_empty_or_forged_same_side_value_is_refused(client, database, make_case):
    """Review item 8: every same-side column of a format 9 package is required (a decision's supersedes
    excepted); an empty one, a group decision "same" or a group of one row is refused (400), no case added."""
    from test_mirror_pending_groups import package_meta
    case_id = _judged_list(client, make_case)
    content = client.get(f"/api/cases/{case_id}/export").content
    meta, names = package_meta(content)
    assert layered(meta) == 9 and {f"{table}.parquet" for table in NULLABLE} <= names
    cases_before = database.q_raw("select count(*) n from cases")[0]["n"]
    forged = [_rewritten(content, table, f"select * replace (case when true then null else {column} end as {column}) from {{rows}}")
              for table, columns in NULLABLE.items() for column in columns]
    forged += [_rewritten(content, "same_side_decisions", "select * replace ('group' as scope) from {rows}"),
               _rewritten(content, "same_side_decision_members", "select * replace ('group' as side) from {rows} limit 1")]
    for package in forged:
        response = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package)})
        assert response.status_code == 400, response.text
    assert database.q_raw("select count(*) n from cases")[0]["n"] == cases_before
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", content)})
    assert restored.status_code == 200, restored.text


def _archive(members):
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for path, numbers in members.items():
            archive.writestr(path, _numbered(numbers))
    return out.getvalue()


@pytest.mark.parametrize("packaged", [False, True])
def test_rows_compared_with_an_archive_member_after_a_package_round_trip_read_as_before(client, make_case, packaged):
    """Review item 9: an archive member's number cells are registered at import, so after a package
    round trip (no originals) a copy of its row still joins it and SYN123 is still pending beside it."""
    case_id = make_case()
    _import(client, case_id, "Z.zip", _archive({"first/payments.csv": ("SYN-1-23",)}))
    if packaged:
        _, case_id = export_import(client, case_id)
    copy = _import(client, case_id, "Z-copy.xlsx", _numbered(("SYN-1-23",), "xlsx"))
    assert (copy["ok"], copy["rows_dup"]) == (0, 1)
    _import(client, case_id, "C.csv", _numbered(("SYN123",)))
    count, total, flows, pending = _state(client, case_id)
    [archived] = [rows for rows in flows if ("Z-copy.xlsx", 2) in rows]
    assert (count, total, len(archived), pending) == (2, "200.00", 2, [[(C2, archived)]])


def _decide_group(client, case_id, verdict, anchor=("list.csv", 2)):
    revision = client.get("/api/graph", params={"case_id": case_id}).json()["analysis_revision"]
    group = _group(client, case_id, anchor if isinstance(anchor, str) else _flow_of(client, case_id, anchor))
    return client.post(f"/api/v1/cases/{case_id}/same-side-decisions", json={
        "group_key": group["group_key"], "verdict": verdict, "analysis_revision": revision,
        "member_ids": group["member_ids"], "scope": "group"})


def _pages(client, case_id, anchor=("list.csv", 2)):
    """Every pair of the anchor's group, page by page, as ``(rows, rows, judged, withdrawable)``."""
    group = _group(client, case_id, _flow_of(client, case_id, anchor))
    names = {}
    for item in _flows(client, case_id):
        names[str(item["id"])] = sorted(_named(source) for source in _sources(client, case_id, item["id"]))[0]
    found, offset = [], 0
    while True:
        page = client.get(f"/api/v1/cases/{case_id}/same-side-groups/{group['group_key']}/pairs",
                          params={"offset": offset, "limit": 20}).json()
        found += [(names[item["left"]["id"]], names[item["right"]["id"]], item["judged"], item["withdrawable"]) for item in page["items"]]
        offset += 20
        if offset >= page["total"]:
            return group, page["total"], found


def test_a_group_answered_all_apart_closes_every_pair_and_can_be_withdrawn(client, make_case):
    """Review item 6: eight rows whose numbers may be one, 28 pairs on two pages (ruling D3: formerly
    one number apart by its ordinal, now one payment).

    One pair judged one payment; then 其余全部不是同一笔 closes the other
    pairs at once: 7 payments, no dot, no export note. The pairs it closes
    are withdrawn on the group, not one by one; withdrawing it reopens them.
    """
    case_id = make_case()
    _upload(client, case_id, "list.csv", _maybe(8))
    group, total, pairs = _pages(client, case_id)
    assert (total, len(pairs), group["open"]) == (28, 28, True)
    assert _decide(client, case_id, [("list.csv", 2), ("list.csv", 3)], "same").status_code == 200
    answered = _decide_group(client, case_id, "separate")
    assert answered.status_code == 200, answered.text
    group, total, pairs = _pages(client, case_id)
    judged = sorted((judged, withdrawable) for _, _, judged, withdrawable in pairs)
    assert (total, group["open"], judged) == (28, False, [("same", True)] + [("separate", False)] * 27)
    assert [item["seq"] for item in group["group_verdicts"]] == [2]
    count, money, _, pending = _state(client, case_id)
    assert (count, money, pending) == (7, "700.00", [])
    from app import same_side_pairs
    assert same_side_pairs.undecided_count(case_id) == 0
    again = _decide_group(client, case_id, "separate")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "same_side_pair_already_judged")
    refused = _decide(client, case_id, [("list.csv", 4), ("list.csv", 5)], "open")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "same_side_pair_already_judged")
    withdrawn = _decide_group(client, case_id, "open")
    assert withdrawn.status_code == 200, withdrawn.text
    group, _, pairs = _pages(client, case_id)
    assert (group["open"], group["group_verdicts"], sum(judged is None for _, _, judged, _ in pairs)) == (True, [], 27)
    # The group's answer travels in the package.
    assert _decide_group(client, case_id, "separate").status_code == 200
    _, restored = export_import(client, case_id)
    assert _state(client, restored)[:2] == (7, "700.00") and _state(client, restored)[3] == []


def test_a_pair_joined_through_other_answers_names_them_when_told_apart(client, make_case):
    """Review low item 11: R2≡R3 and R3≡R4 make R2 and R4 one payment through those answers; that pair
    offers no withdrawal of its own, and telling it apart is refused naming answers 1 and 2. Ruling D3:
    three rows whose numbers may be one (formerly one number apart by its ordinal, now one payment)."""
    case_id = make_case()
    _upload(client, case_id, "list.csv", _maybe(3))
    for pair in ([("list.csv", 2), ("list.csv", 3)], [("list.csv", 3), ("list.csv", 4)]):
        assert _decide(client, case_id, pair, "same").status_code == 200
    _, _, pairs = _pages(client, case_id)
    assert sorted(pairs) == [(("list.csv", 2), ("list.csv", 3), "same", True), (("list.csv", 2), ("list.csv", 4), "same", False),
                             (("list.csv", 3), ("list.csv", 4), "same", True)]
    refused = _decide(client, case_id, [("list.csv", 2), ("list.csv", 4)], "separate")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "same_side_conflict")
    assert "第 1 项认定" in refused.json()["error"]["message"] and "第 2 项认定" in refused.json()["error"]["message"]


def test_an_oversized_group_answered_all_apart_carries_no_dot(client, make_case):
    """Review item 6: seventy rows whose numbers may be one (ruling D3: formerly one number apart by its
    ordinal); 其余全部不是同一笔 settles the group: 70 payments, no dot."""
    case_id = make_case()
    _upload(client, case_id, "list.csv", _maybe(70))
    items = client.get(f"/api/v1/cases/{case_id}/flows", params={"page_size": 100}).json()["items"]
    answered = _decide_group(client, case_id, "separate", anchor=str(items[0]["id"]))
    assert answered.status_code == 200, answered.text
    graph = _graph(client, case_id, [item["id"] for item in items])
    assert graph["same_side_pending"] == [] and (graph["edges"][0]["cnt"], graph["edges"][0]["total"]) == (70, "7000.00")
    from app import same_side_pairs
    assert same_side_pairs.undecided_count(case_id) == 0
    group = _group(client, case_id, str(items[0]["id"]))
    page = group["pair_page"]
    assert (group["open"], page["total"], {item["judged"] for item in page["items"]}) == (False, 2415, {"separate"})


def test_uploading_the_same_bytes_again_keeps_the_group_key(client, make_case):
    """Review low item 10: the group key digests each original row once, so a repeat upload of the same
    bytes (each row now held by two sources) names the same group. Ruling D3: rows whose numbers may be
    one (formerly one number apart by its ordinal, now one payment)."""
    case_id = make_case()
    blob = _maybe(2)
    _upload(client, case_id, "list.csv", blob)
    before = _group(client, case_id, _flow_of(client, case_id, ("list.csv", 2)))["group_key"]
    again = _import(client, case_id, "list.csv", blob)
    assert again["ok"] == 0
    assert _group(client, case_id, _flow_of(client, case_id, ("list.csv", 2)))["group_key"] == before


ZIPPED = "Z.zip/payments.csv"


@pytest.mark.parametrize("table_first", [True, False], ids=["table-first", "archive-first"])
def test_an_archive_record_and_a_table_row_of_one_number_are_one_payment_in_either_order(client, make_case, table_first):
    """Review of e40a2ed, item 1: C.csv and an archive member (other bytes) both state SYN-1-23.

    Either way one payment, no dot; withdrawing either file and uploading
    its bytes again returns to it.
    """
    case_id = make_case()
    # Other bytes, one reading: SYN_1_23 reads as SYN-1-23.
    files = {"C.csv": _numbered(("SYN-1-23",)), "Z.zip": _archive({"payments.csv": ("SYN_1_23",)})}
    order = ("C.csv", "Z.zip") if table_first else ("Z.zip", "C.csv")
    uploads = {name: _upload(client, case_id, name, files[name]) for name in order}
    one = (1, "100.00", [tuple(sorted((C2[0], (ZIPPED, 2))))], [])
    assert _state(client, case_id) == one
    for name in order:
        _withdraw(client, case_id, uploads[name])
        left = [(other if other != "Z.zip" else ZIPPED, 2) for other in order if other != name]
        assert _state(client, case_id) == (1, "100.00", [tuple(left)], [])
        uploads[name] = _upload(client, case_id, name, files[name])
        assert _state(client, case_id) == one


T_ROWS = {"identical": [("SYN-P1", "1"), ("SYN-P1", "1")], "spelled": [("SYN_P1", "1"), ("SYN P1", "1")],
          "ordinal": [("SYN-P1", "1"), ("SYN-P1", "2")], "possible": [("SYN-1-23", "1"), ("SYN123", "1")]}


def _carrier_run(client, make_case, rows, carrier, table_first):
    """Import T (as a table or the one member of an archive) and C.csv (SYN-P1), judge C the same payment
    as T's R2, then as T's R3, withdraw and upload each file again: every state, T's rows named alike."""
    t_blob = _table([LISTED_HEAD, *([*PAYMENT_ROW, number, ordinal] for number, ordinal in rows)], "csv")
    if carrier == "zip":
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("T.csv", t_blob)
        files, t_name = {"T.zip": out.getvalue()}, "T.zip/T.csv"
    else:
        files, t_name = {"T.csv": t_blob}, "T.csv"
    files["C.csv"] = _numbered(("SYN-P1",))
    order = [name for name in files if name != "C.csv"] + ["C.csv"]
    if not table_first:
        order.reverse()
    case_id = make_case(f"Synthetic carrier {carrier} {table_first}")
    uploads = {name: _upload(client, case_id, name, files[name]) for name in order}
    rename = lambda state: _canonical_state(state) if state[2] else state
    states = [rename(_uploaded_state(client, case_id))]
    for row in (2, 3):
        flows = {rows_: flow for rows_, flow in ((tuple(sorted(_named(source) for source in _sources(client, case_id, item["id"]))),
                                                   str(item["id"])) for item in _flows(client, case_id))}
        names = {name for rows_ in flows for name in rows_}
        if (t_name, row) in names and ("C.csv", 2) in names:
            from app import db
            pair = {int(_flow_of(client, case_id, (t_name, row))), int(_flow_of(client, case_id, ("C.csv", 2)))}
            keys = {item["group_key"] for item in db.q_raw(
                "select group_key from same_side_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))",
                [case_id, sorted(pair)])}
            together = len(pair) == 2 and len(keys) == 1 and len(db.q_raw(
                "select flow_id from same_side_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))",
                [case_id, sorted(pair)])) == 2
            answered = _decide(client, case_id, [("C.csv", 2), (t_name, row)], "same") if together else None
            states.append(("judge", row, None if answered is None else answered.status_code))
        states.append(rename(_uploaded_state(client, case_id)))
    for name in order:
        _withdraw(client, case_id, uploads[name])
        states.append(rename(_uploaded_state(client, case_id)))
        uploads[name] = _upload(client, case_id, name, files[name])
        states.append(rename(_uploaded_state(client, case_id)))
    _, restored = export_import(client, case_id)
    states.append(rename(_uploaded_state(client, restored)))
    return states


def _canonical_t(state):
    if isinstance(state[0], str):
        return state
    count, total, flows, pending = state
    fix = lambda name: "T" if name in ("T", "T.csv") else name
    rename = lambda rows: tuple(sorted((fix(name), row) for name, row in rows))
    return count, total, sorted(rename(rows) for rows in flows), sorted(
        sorted(tuple(sorted((rename(left), rename(right)))) for left, right in group) for group in pending)


@pytest.mark.parametrize("table_first", [True, False], ids=["table-first", "c-first"])
@pytest.mark.parametrize("rows", list(T_ROWS), ids=list(T_ROWS))
def test_a_table_wrapped_as_an_archive_member_reads_as_the_table_itself(client, make_case, rows, table_first):
    """Review of 4720ea7, item 3: a member of an archive is a file.

    T lists SYN-P1 twice (cell for cell, in two spellings, or apart by its
    row ordinal) or two numbers that may be one; C.csv states SYN-P1. T
    imported alone and T as the one member of an archive give the same
    states in either order: after import, after judging C the same payment
    as each of T's rows in turn, after withdrawing and uploading each file
    again, and after a package round trip.
    """
    plain = _carrier_run(client, make_case, T_ROWS[rows], "csv", table_first)
    zipped = _carrier_run(client, make_case, T_ROWS[rows], "zip", table_first)
    assert [_canonical_t(state) for state in zipped] == [_canonical_t(state) for state in plain]


def test_a_list_apart_only_by_its_ordinal_in_an_archive_member_is_one_payment(client, make_case):
    """Review of 4720ea7, item 3: two rows of one member read as in a standalone table.

    Ruling D3 (2026-12-04): SYN-P1 on two rows apart only by their ordinal is one payment, no dot
    (formerly two payments with a dot, judged one by the user); without the number the two rows are
    two payments, no dot."""
    case_id = make_case()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("T.csv", _listed([("SYN-P1", "1"), ("SYN-P1", "2")]))
    _import(client, case_id, "T.zip", out.getvalue())
    first, second = (("T.zip/T.csv", 2),), (("T.zip/T.csv", 3),)
    assert _state(client, case_id) == (1, "100.00", [first + second], [])
    bare = make_case("Synthetic member without a number")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("T.csv", _table([[*PAYMENT_HEAD, "行号"], [*PAYMENT_ROW, "1"], [*PAYMENT_ROW, "2"]], "csv"))
    _import(client, bare, "T.zip", out.getvalue())
    assert _state(client, bare) == (2, "200.00", [first, second], [])


MONTHS = {"jan.csv": [("100.00", "SYN-P1"), ("200.00", "SYN-J1")], "feb.csv": [("100.00", "SYN_P1"), ("300.00", "SYN-F1")]}


def _month(rows, kind="csv"):
    return _table([NUMBER_HEAD, *([*PAYMENT_ROW[:3], amount, "CNY", number] for amount, number in rows)], kind)


def _months_state(client, case_id):
    """(count, total, open pairs, whether the two SYN-P1 rows and C's share one flow)."""
    count, total, flows, pending = _state(client, case_id)
    shared = [rows for rows in flows if any(name.endswith("jan.csv") and row == 2 for name, row in rows)]
    together = len(shared) == 1 and any(name.endswith("feb.csv") and row == 2 for name, row in shared[0])
    return count, total, len(pending), together


@pytest.mark.parametrize("third", ["none", "first", "last"])
@pytest.mark.parametrize("carrier", ["files", "zip", "zip-reversed"])
def test_overlapping_members_of_one_archive_read_as_the_same_files_uploaded_apart(client, make_case, carrier, third):
    """Review of 6f70b3c, item 2: January and February each list SYN-P1 (one payment, the overlap).

    Two CSVs, or one archive of both in either member order, with or without
    a third table C stating SYN-P1 first or last: three payments, 600, the
    overlap one payment, no dot. Withdrawing a file and uploading its bytes
    again, and a package round trip, keep it.
    """
    case_id = make_case()
    members = {name: _month(rows) for name, rows in MONTHS.items()}
    if carrier == "files":
        files = dict(members)
    else:
        names = sorted(members, reverse=carrier == "zip-reversed")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for name in names:
                archive.writestr(name, members[name])
        files = {"Z.zip": out.getvalue()}
    table = {"C.xlsx": _numbered(("SYN P1",), "xlsx")}
    order = ([*table] if third == "first" else []) + [*files] + ([*table] if third == "last" else [])
    blobs = {**files, **table}
    uploads = {name: _upload(client, case_id, name, blobs[name]) for name in order}
    expected = (3, "600.00", 0, True)
    assert _months_state(client, case_id) == expected
    for name in order:
        _withdraw(client, case_id, uploads[name])
        uploads[name] = _upload(client, case_id, name, blobs[name])
        assert _months_state(client, case_id) == expected
    _, restored = export_import(client, case_id)
    assert _months_state(client, restored) == expected


@pytest.mark.parametrize("carrier", ["files", "zip"])
def test_two_members_of_one_archive_that_may_share_a_number_are_pending_and_can_be_judged(client, make_case, carrier):
    """Review of 6f70b3c, item 2: SYN-1-23 in one member, SYN123 in another, as two files would be."""
    case_id = make_case()
    members = {"a.csv": _numbered(("SYN-1-23",)), "b.csv": _numbered(("SYN123",))}
    files = members if carrier == "files" else {"Z.zip": _archive({"a/payments.csv": ("SYN-1-23",), "b/payments.csv": ("SYN123",)})}
    for name, blob in files.items():
        _import(client, case_id, name, blob)
    count, total, flows, pending = _state(client, case_id)
    assert (count, total, len(pending), len(pending[0]) if pending else 0) == (2, "200.00", 1, 1)
    [[(left, right)]] = pending
    answered = _decide(client, case_id, [left[0], right[0]], "same")
    assert answered.status_code == 200, answered.text
    assert _state(client, case_id)[:2] == (1, "100.00")


@pytest.mark.parametrize("variant", ["same", "possible"])
@pytest.mark.parametrize("folder_first", [True, False], ids=["folder-first", "table-first"])
def test_an_evidence_archive_record_and_a_table_row_read_alike_in_either_order(client, make_case, variant, folder_first):
    """Review of 6f70b3c, item 1: an evidence folder's archive record and C.csv's row.

    The same reference (SYN-E1, spelled SYN_E1 in C): one payment in either
    order. C without a reference: one as well. Both write both ends whole and
    alike, the second, amount and currency too, and a cell one file leaves
    out contradicts nothing (rulings of 2026-12-24; formerly two and a dot).
    """
    from test_folder_evidence import accepted
    from app import db
    case_id = make_case()
    plain = _numbered(("SYN_E1",) if variant == "same" else ("",))
    steps = [lambda: accepted(client, case_id, [("ledger.csv", _numbered(("SYN-E1",)))], scope_bank=None),
             lambda: _upload(client, case_id, "C.csv", plain)]
    for step in (steps if folder_first else steps[::-1]):
        step()
    count = db.q_raw("select count(*) n from flows where case_id=? and id in (select id from source_effective_flows where case_id=?)",
                     [case_id, case_id])[0]["n"]
    from app import same_side_pairs
    if variant == "same":
        assert (count, same_side_pairs.undecided_count(case_id)) == (1, 0)
    else:
        folded = db.q_raw("select count(distinct flow_id)-count(distinct kept_id) n from same_side_folds where case_id=?", [case_id])[0]["n"]
        assert (count - folded, same_side_pairs.undecided_count(case_id)) == (1, 0)


def test_tables_archives_and_evidence_tables_meet_pending_pairs_by_one_rule():
    """One rule for the dot and the import note (``pending_kind``; review of 6f70b3c, item 1).

    Ordinary tables fold; every archive (an evidence folder's included) and
    every evidence table keeps each record of a member and meets others as a
    table does; direct CSVs, bank 39-column workbooks and trial tables (an
    archive of trial members included) stay out.
    """
    from app import evidence_resolution, table_archive, table_import
    from app.services import import_posting_overlap as overlap
    assert overlap.pending_kind("funds-trace-table-v69") == "table"
    assert {overlap.pending_kind(profile) for profile in table_archive.SUPPORTED_PROFILES
            if profile != table_archive.TRIAL_MEMBER_PROFILE} == {"record"}
    assert overlap.pending_kind(table_archive.TRIAL_MEMBER_PROFILE) is None
    assert overlap.pending_kind("funds-trace-table-v71") == "record"
    assert {overlap.pending_kind(profile) for profile in evidence_resolution.OCCURRENCE_PROFILES
            if profile in table_import.SUPPORTED_PROFILES} == {"record"}
    for profiles in (table_import.CSV_DIRECT_ORIGINAL_PROFILES, table_import.BANK_FEEDBACK39_WORKBOOK_PROFILES,
                     table_import.TRIAL_TABLE_PROFILES):
        assert {overlap.pending_kind(profile) for profile in profiles} == {None}


@pytest.mark.parametrize("variant", ["same", "possible"])
@pytest.mark.parametrize("evidence_first", [True, False], ids=["evidence-first", "table-first"])
def test_an_evidence_table_row_and_a_table_row_read_alike_in_either_order(client, database, make_case, variant, evidence_first):
    """Review of 6f70b3c, item 1, for an evidence table (an event ledger): the same numbers, the event
    reference included, are one payment in either order; a table row stating only the reference (the
    other number missing) is a second payment with a dot in either order."""
    from test_event_import import csv_rows, transaction
    from app import same_side_pairs
    case_id = make_case()
    ledger = transaction("SYN-A", **{"支付唯一编号": "SYN-E1"})
    table = {name: value for name, value in ledger.items() if name not in ("参考号机构", "参考号渠道", "参考号业务域")}
    table["支付唯一编号"] = "SYN_E1" if variant == "same" else ""
    steps = [("ledger.csv", csv_rows([ledger])), ("table.csv", csv_rows([table]))]
    for name, blob in (steps if evidence_first else steps[::-1]):
        _import(client, case_id, name, blob)
    profiles = {row["parser_version"] for row in database.q_raw("select parser_version from import_sources where case_id=?", [case_id])}
    assert profiles == {"funds-trace-table-v71", "funds-trace-table-v69"}
    count = database.q_raw("""select count(*) n from flows where case_id=?
        and id in (select id from source_effective_flows where case_id=?)""", [case_id, case_id])[0]["n"]
    assert (count, same_side_pairs.undecided_count(case_id)) == ((1, 0) if variant == "same" else (2, 1))


@pytest.mark.parametrize("exclusion", ["voucher", "institutions", "one_institution"])
def test_a_verified_voucher_or_institutions_declared_apart_carry_no_dot(client, database, make_case, exclusion):
    """Low item 6 (M4 under derived edges): two rows whose numbers may be one are pending (ruling D3:
    formerly a list of one number apart by its ordinal, now one payment); a verified voucher on one row,
    or the two rows declared under two institutions, end it. One institution declared on both keeps it."""
    case_id = make_case()
    _upload(client, case_id, "list.csv", _maybe(2))
    assert _state(client, case_id)[3] == [[(L2, L3)]]
    from app import same_side_pairs, table_import
    if exclusion == "voucher":
        database.x(f"""update import_records set details_json=json_merge_patch(details_json,
            '{{"{table_import.VERIFIED_REFERENCE_OCCURRENCE}": "synthetic-verified"}}')
            where case_id=? and source_row=2""", [case_id])
    else:
        for row, scope in ((2, "SYN-BANK-1"), (3, "SYN-BANK-2" if exclusion == "institutions" else "SYN-BANK-1")):
            database.x(f"""update import_records set details_json=json_merge_patch(details_json,
                '{{"occurrence_scope": "{scope}"}}') where case_id=? and source_row=?""", [case_id, row])
    with database.transaction():
        same_side_pairs.rebuild(case_id)
    assert _state(client, case_id)[3] == ([[(L2, L3)]] if exclusion == "one_institution" else [])


# Sources that decide duplicates by comparing their originals (review of
# 4720ea7, item 2): a direct-read CSV (v179: the original headings only, one
# short row) and a bank 39-column workbook (v181). Accounts are digits, as
# both require.
DIRECT_ROW = "2026-03-04 09:10:11,0000100000001,0000200000002,100.00"
BANK39_VALUES = {"交易卡号": "0000500000005", "交易账号": "0000300000003", "主户名": "合成户名", "交易日期": "2026-03-04",
                 "交易时间": "2026-03-04 09:10:11", "交易金额": "100.00", "交易余额": "500.00", "收付标志": "出",
                 "交易对手账卡号": "0000400000004", "对手户名": "合成对手", "摘要说明": "本行ATM取款 1A2 3", "交易币种": "CNY",
                 "交易是否成功": "01", "交易流水号": "SYN-T1", "日志号": "SYN-L1"}


def _by_original(kind, variant):
    """``(its file, a table's file)``: the same posting, the table stating a number the source lacks
    (``possible``) or the same numbers (``same``)."""
    from openpyxl import Workbook
    from app import table_import

    def workbook(headers, rows):
        book = Workbook()
        sheet = book.active
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        for line in sheet.iter_rows():
            for cell in line:
                cell.number_format = "@"
        out = io.BytesIO()
        book.save(out)
        return out.getvalue()

    if kind == "direct":
        source = ("direct.csv", ("交易时间,付款方账号,收款方账号,原币金额,货币名称\n" + DIRECT_ROW
                                 + ",人民币\n2026-03-05 09:10:11,0000100000001\n").encode())
        table = ("table.csv", ("交易时间,付款方账号,收款方账号,交易金额,交易币种,支付唯一编号\n" + DIRECT_ROW + ",CNY,"
                               + ("" if variant == "same" else "SYN-1") + "\n").encode())
        return source, table
    columns = sorted(table_import.BANK_FEEDBACK_39_COLUMNS)
    values = dict(BANK39_VALUES, **({"日志号": ""} if variant == "possible" else {}))
    return (("bank39.xlsx", workbook(columns, [[BANK39_VALUES.get(name, "") for name in columns]])),
            ("table.xlsx", workbook([*columns, "附注"], [[*(values.get(name, "") for name in columns), "合成附注"]])))


@pytest.mark.parametrize("variant", ["same", "possible"])
@pytest.mark.parametrize("source_first", [True, False], ids=["source-first", "table-first"])
@pytest.mark.parametrize("kind", ["direct", "bank39"])
def test_a_source_read_through_its_originals_and_a_table_row_alike_are_counted_and_pending_in_either_order(
        client, database, make_case, monkeypatch, kind, source_first, variant):
    """Review of 4720ea7, item 2: the source's own rule compares originals cell by cell; numbers alone
    prove nothing. Coordinator ruling 2026-12-04, item 1: whichever comes second, both rows are counted
    and pending beside each other (a dot), in either order; nothing is held in silence."""
    if kind in ("direct", "bank39"):  # v179 and v181 are an earlier program's readings
        earlier_program(monkeypatch)
    case_id = make_case()
    files = list(_by_original(kind, variant))
    for name, blob in (files if source_first else files[::-1]):
        _import(client, case_id, name, blob)
    profiles = {row["parser_version"] for row in database.q_raw("select parser_version from import_sources where case_id=?", [case_id])}
    assert profiles == {"funds-trace-table-v179" if kind == "direct" else "funds-trace-table-v181", "funds-trace-table-v69"}
    from app import same_side_pairs
    count = database.q_raw("""select count(*) n from flows where case_id=?
        and id in (select id from source_effective_flows where case_id=?)""", [case_id, case_id])[0]["n"]
    second = files[1 if source_first else 0][0]
    held = database.q_raw("""select count(*) n from import_records r join import_sources s
        on s.case_id=r.case_id and s.source_id=r.source_id
        where r.case_id=? and s.filename=? and r.disposition not in ('imported','duplicate') and r.source_row=2""",
                          [case_id, second])[0]["n"]
    # Ruling 2026-12-04 (Codex recheck of 99d0198, item 5): numbers decide beside such a source; item 1
    # of the coordinator's later ruling: the same number unproved, or a missing or possibly different
    # one, is a payment of its own with a dot (``unproved`` or ``possible``). On 27b3468 (1, 0, 1) for
    # "same" (the later row held, no dot) and (2, 0, 0) for "possible" (no dot); before that (1, 0, 1).
    # Since posting-identity-v14 the bank rows, one transaction number and one balance in one second, are one. The two
    # tables of payers and payees that write both ends whole, the second and the amount alike are one payment too, by
    # rule (2026-12-24): two rows, counted once, nothing asked. A number one of them alone writes proves nothing: asked.
    assert (count, same_side_pairs.undecided_count(case_id), held) == (
        (1, 0, 0) if kind == "bank39" else (2, 0, 0) if variant == "same" else (2, 1, 0))
    folded = database.q_raw("select count(distinct kept_id) n from same_side_folds where case_id=?", [case_id])[0]["n"]
    assert folded == (kind == "direct" and variant == "same")


@pytest.mark.parametrize("variant", ["same", "possible"])
@pytest.mark.parametrize("trial_first", [True, False], ids=["trial-first", "table-first"])
def test_a_trial_table_row_and_a_table_row_alike_are_counted_and_pending_in_either_order(
        client, database, make_case, monkeypatch, trial_first, variant):
    """Review of 4720ea7, item 1: a trial table (v95) keeps its own rule for its own copies; beside a
    table row it does not prove a copy of, both rows are counted and pending (coordinator ruling
    2026-12-04, item 1), in either order."""
    from test_automatic_table_import import complete, preview
    case_id = make_case()
    source, table = _by_original("bank39", variant)

    def trial():
        with monkeypatch.context() as patch:
            patch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
            view = preview(client, case_id, source[1], "trial.xlsx")
            assert view["table_summary"]["profile"] == "funds-trace-table-v95"
            assert complete(client, case_id, view)["stage"] == "done"

    for step in ((trial, lambda: _import(client, case_id, *table)) if trial_first else
                 (lambda: _import(client, case_id, *table), trial)):
        step()
    from app import same_side_pairs
    count = database.q_raw("""select count(*) n from flows where case_id=?
        and id in (select id from source_effective_flows where case_id=?)""", [case_id, case_id])[0]["n"]
    # Ruling 2026-12-04 (item 5): a possibly different number makes a payment of its own (formerly 1);
    # item 1 of the later ruling: so does the same number unproved, and both carry a dot (27b3468: (1, 0)
    # for "same", (2, 0) for "possible"). Since posting-identity-v14 one transaction number and one balance in
    # one second are one payment.
    assert (count, same_side_pairs.undecided_count(case_id)) == (1, 0)


def test_two_equal_rows_an_archive_kept_apart_before_read_as_such_and_stay_judgeable(client, database, make_case, monkeypatch):
    """Final review of d95b76e, low 3: an archive imported when each physical row was its own flow keeps
    its two cell-for-cell equal rows apart (history is not rewritten).

    Ruling D3 (same-side policy v6): the former "historical" pair is gone. Two rows of one number are
    one payment by rule, so the old flows stay two without a dot; uploading the bytes again replays each
    row onto its own flow and says so, and withdrawing every import of the original and importing it
    again counts one payment (formerly a "historical" pair the user could judge one)."""
    from app import same_side_pairs
    from app.services import import_posting_overlap
    case_id = make_case()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("T.csv", _numbered(("SYN-P1", "SYN-P1")))
    with monkeypatch.context() as earlier:
        earlier.setattr(import_posting_overlap, "held_rows", lambda *args, **options: set())
        _import(client, case_id, "T.zip", out.getvalue())
    with database.transaction():
        same_side_pairs.backfill(case_id)
        same_side_pairs.rebuild(case_id)
    first, second = (("T.zip/T.csv", 2),), (("T.zip/T.csv", 3),)
    assert _state(client, case_id) == (2, "200.00", [first, second], [])
    # F47 (same-side policy v7) adds "related" (a related number naming another row's own number, the
    # other facts matching in part), v8 "unproved" (a special source's row it cannot prove a copy of,
    # coordinator ruling 2026-12-04 item 1); "historical" stays gone.
    assert (set(same_side_pairs.RELATIONS) == {"possible", "related", "unproved", "shared"}
            and "旧版导入时各自成笔" not in same_side_pairs.note(1))
    view, receipt = _upload(client, case_id, "T.zip", out.getvalue())
    assert (receipt["ok"], receipt["rows_dup"]) == (0, 2)
    assert _state(client, case_id) == (2, "200.00", [first, second], [])
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert ["D3" in record["details"].get("reason", "") for record in records] == [False, True]
    for source in database.q_raw("select source_id,batch_id from import_source_operations where case_id=?", [case_id]):
        _withdraw(client, case_id, ({"import_id": source["source_id"]}, {"batch_id": source["batch_id"]}))
    _import(client, case_id, "T.zip", out.getvalue())
    assert _state(client, case_id) == (1, "100.00", [first + second], [])


def test_a_pair_split_across_two_edges_is_listed_and_one_record_alone_says_where_the_other_is(client, database, make_case):
    """Final review of d95b76e, mid 1: an evidence folder's record resolves its endpoints to typed
    entities, a table row of the same facts stays on the raw accounts. The open pair spans two canvas
    edges (the canvas marks both, ``same_side_judgment_harness.mjs``); an export of both counts the
    group, an export of one record says the other is outside it."""
    from test_folder_evidence import accepted
    from test_export_pending_note import descriptions
    case_id = make_case()
    accepted(client, case_id, [("ledger.csv", _numbered(("SYN-1-23",)))], scope_bank=None)
    _upload(client, case_id, "C.csv", _numbered(("SYN123",)))
    flows = [str(item["id"]) for item in _flows(client, case_id)]
    graph = _graph(client, case_id, flows)
    [group] = graph["same_side_pending"]
    [pair] = group["open_pairs"]
    holding = [edge for edge in graph["edges"] if set(map(str, edge["ids"])) & set(pair)]
    assert len(holding) == 2 and all(len(set(map(str, edge["ids"])) & set(pair)) == 1 for edge in holding)
    from test_ledger_mirror_pairs import track_all
    track_all(client, case_id)
    both = descriptions(client, case_id, [int(value) for value in flows])
    assert all("另有同侧可能重复的记录 1 组" in text for text in both)
    table_row = _flow_of(client, case_id, ("C.csv", 2))
    alone = descriptions(client, case_id, [int(table_row)])
    assert all("1 组同侧可能重复的记录只有一条在本图中" in text for text in alone)


def test_a_pair_split_across_two_edges_judged_one_counts_once_and_the_other_edge_says_where(client, database, make_case):
    """Browser walk of mid 1: judging the split pair "same" answered /api/graph with 500 (the
    folded record's edge had no fact of its own). One payment of 100 now: the kept record's
    edge counts it; the other edge counts nothing, keeps ``counted_elsewhere`` and reads
    "已计入另一连线" alone (coordinator ruling on e0fc01b), in an HTML export of the graph as
    /api/graph returns it too."""
    from test_folder_evidence import accepted
    from test_export_pending_note import raw_graph_snapshot
    from test_ledger_mirror_pairs import track_all
    case_id = make_case()
    accepted(client, case_id, [("ledger.csv", _numbered(("SYN-1-23",)))], scope_bank=None)
    _upload(client, case_id, "C.csv", _numbered(("SYN123",)))
    flows = [str(item["id"]) for item in _flows(client, case_id)]
    track_all(client, case_id)
    revision = client.get("/api/graph", params={"case_id": case_id}).json()["analysis_revision"]
    answered = client.post(f"/api/v1/cases/{case_id}/same-side-decisions", json={
        "group_key": _group(client, case_id, flows[0])["group_key"], "verdict": "same",
        "analysis_revision": revision, "member_ids": flows})
    assert answered.status_code == 200, answered.text
    response = client.get("/api/graph", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    graph = response.json()
    assert graph["transaction_count"] == 1 and not graph.get("same_side_pending")
    counted = sorted((edge["cnt"], edge["total"], edge.get("counted_elsewhere", 0)) for edge in graph["edges"])
    assert counted == [(0, "0.00", 1), (1, "100.00", 0)]
    # Review of 4e3a1a2, low 3: the edge names the edge it is counted on (side panel, export tooltip).
    [kept] = [edge for edge in graph["edges"] if edge["cnt"]]
    [other] = [edge for edge in graph["edges"] if not edge["cnt"]]
    assert other["counted_on"] == [{"source": kept["source"], "target": kept["target"]}]
    kind = "证据解析的账户" if kept["source"].startswith("fte_") else "原始账号"
    exported = client.post("/api/export/graph.html", json=raw_graph_snapshot(case_id, graph))
    assert exported.status_code == 200, exported.text
    assert "已计入另一连线" in exported.text and r"¥100.00\n1笔" in exported.text and "0笔" not in exported.text
    assert f"本连线有 1 条记录计入另一连线「SYN-PAY-A → SYN-PAY-B，{kind}」，此处不重复计。" in exported.text
    # An edge with a payment of its own beside one counted elsewhere keeps its normal label.
    mixed = [{**edge, "counted_elsewhere": 1} if edge["cnt"] else edge for edge in graph["edges"]]
    exported = client.post("/api/export/graph.html", json=raw_graph_snapshot(case_id, graph, mixed))
    assert exported.status_code == 200, exported.text
    assert r"¥100.00\n1笔" in exported.text and "条已计入" not in exported.text


def test_a_judged_class_holding_a_repeated_leg_keeps_the_judged_record(monkeypatch):
    """A payment judged one keeps the record it was kept under when a repeated leg of one ledger
    (account_identity) joins its class; the leg's other records fold to it too."""
    from app import same_side_pairs
    monkeypatch.setattr(same_side_pairs.db, "q_raw", lambda *_: [{"flow_id": 5, "leg": 9}, {"flow_id": 9, "leg": 9}])
    assert sorted(same_side_pairs._with_ledger_legs(1, [(5, 3), (3, 3)])) == [(3, 3), (5, 3), (9, 3)]
