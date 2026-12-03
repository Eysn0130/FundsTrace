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
import itertools

import pytest

from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _commit, _flows, _graph, _import, _send, _sources, _table
from test_mirror_pending_groups import export_import

NUMBER_HEAD = [*PAYMENT_HEAD, "支付唯一编号"]
LISTED_HEAD = [*NUMBER_HEAD, "行号"]
# A: the 1st batch's 23rd payment; B: the 12th batch's 3rd; C: one number in
# one piece that may be a copy of either, and a third payment.
REVIEW_FILES = {"A.csv": ("SYN-1-23",), "B.csv": ("SYN-12-3",), "C.csv": ("SYN123", "SYN999")}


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


def _group(client, case_id, flow_id):
    """The pending group of a flow, as the trace review modal of that flow lists it."""
    canvas = client.post("/api/canvases/from-flows", json={
        "case_id": case_id, "name": "synthetic review", "flow_ids": [int(item["id"]) for item in _flows(client, case_id)],
        "snapshot": {}})
    assert canvas.status_code == 200, canvas.text
    context = client.get(f"/api/context/{flow_id}", params={"case_id": case_id, "review": True,
                                                           "canvas_id": canvas.json()["canvas_id"]})
    assert context.status_code == 200, context.text
    [group] = context.json()["same_side_groups"]
    return group


def _flow_of(client, case_id, row):
    [found] = [str(item["id"]) for item in _flows(client, case_id)
               if row in {(source["filename"], source["member_row"]) for source in _sources(client, case_id, item["id"])}]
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
REVIEW_STATE = (4, "400.00", [A2, B2, C2, C3], [[(A2, C2), (B2, C2)]])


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


def test_rows_of_a_file_in_reverse_order_meet_the_same_reading(client, make_case):
    """C's rows reversed: SYN999 on R2, SYN123 on R3; the same four payments and the same pending row."""
    case_id = make_case()
    _import(client, case_id, "C.csv", _numbered(("SYN999", "SYN123")))
    _import(client, case_id, "A.csv", _numbered(REVIEW_FILES["A.csv"]))
    _import(client, case_id, "B.csv", _numbered(REVIEW_FILES["B.csv"]))
    assert _state(client, case_id) == (4, "400.00", [A2, B2, C2, C3], [[(A2, C3), (B2, C3)]])


def test_a_number_in_one_piece_beside_one_number_in_parts_is_no_longer_folded_unseen(client, make_case):
    """SYN-1-23 then SYN123 alone: two rows counted apart, one pending pair (formerly one payment, no dot)."""
    case_id = make_case()
    _import(client, case_id, "A.csv", _numbered(REVIEW_FILES["A.csv"]))
    _import(client, case_id, "C.csv", _numbered(("SYN123",)))
    assert _state(client, case_id) == (2, "200.00", [A2, C2], [[(A2, C2)]])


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


@pytest.mark.parametrize("y_first", [False, True])
def test_two_files_listing_one_number_apart_by_ordinals_count_every_row_until_judged(client, make_case, y_first):
    """Review line 72: a ledger numbered 1, 2 on one page and 3, 4 on the next is four payments; main counts 200.

    Ruling R1 (2026-12-03): the rows of a number its own list repeats are not
    claimed one to one across files; all four count and are one pending group.
    """
    case_id = make_case()
    files = {"x.csv": _listed([("SYN-A0001", "1"), ("SYN-A0001", "2")]),
             "y.csv": _listed([("SYN-A0001", "3"), ("SYN-A0001", "4")])}
    for name in (("y.csv", "x.csv") if y_first else ("x.csv", "y.csv")):
        _import(client, case_id, name, files[name])
    count, total, flows, pending = _state(client, case_id)
    assert (count, total, flows) == (4, "400.00", [X2, X3, Y2, Y3])
    assert pending == [sorted(tuple(sorted(pair)) for pair in itertools.combinations([X2, X3, Y2, Y3], 2))]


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
    ("000123", "123", "same"), ("NO.PAY0001", "PAY0001", "same"),
    # L2: a label read without regard to case or the separator after it.
    ("no.123", "NO.123", "same"), ("NO-123", "NO123", "same"), ("No:PAY1", "pay1", "same"),
    # L3: spaces separate; full-width characters read as their ASCII forms.
    ("SYN 0001", "SYN0001", "same"), ("ＳＹＮ０００１", "SYN0001", "same"),
    # M2: one spelling may hide a boundary or leading zeros of a digit run.
    ("PAY123", "PAY-1-23", "possible"), ("PAY123", "PAY-12-3", "possible"), ("ABCDEF", "ABC-DEF", "possible"),
    ("PAY-01-23", "PAY-1-23", "possible"), ("PAY0001", "PAY1", "possible"), ("0012-3456", "00123456", "possible"),
    ("01-23", "0123", "possible"), ("000-123", "000123", "possible"), ("PAY-01-23", "PAY123", "possible"),
    ("PAY-1-23", "PAY0123", "possible"), ("付款一号", "付款二号", "possible"), ("付款一号", "付款一号", "same"),
    ("PAY-1-23", "PAY-12-3", "distinct"), ("NOVA1", "VA1", "distinct"), ("SYN-A1", "SYN-A2", "distinct"),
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
def test_a_single_row_and_a_list_repeating_its_number_count_every_row_in_either_order(client, make_case, y_first):
    """L1: x lists SYN-A0001 on rows numbered 1 and 2; y states it once. Three rows, one pending group."""
    files = {"x.csv": _listed([("SYN-A0001", "1"), ("SYN-A0001", "2")]), "y.csv": _numbered(("SYN-A0001",))}
    case_id = make_case()
    for name in (("y.csv", "x.csv") if y_first else ("x.csv", "y.csv")):
        _import(client, case_id, name, files[name])
    assert _state(client, case_id) == (3, "300.00", [XL2, XL3, YL2], [[(XL2, XL3), (XL2, YL2), (XL3, YL2)]])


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


def test_records_an_archive_keeps_apart_carry_no_dot(client, make_case):
    """M4: an archive keeps each member record, whatever its number; no import basis, no pending pair."""
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("first/payments.csv", _numbered(("SYN-1-23",)))
        archive.writestr("second/payments.csv", _numbered(("SYN123",)))
    case_id = make_case()
    _import(client, case_id, "payments.zip", out.getvalue())
    count, _, flows, pending = _state(client, case_id)
    assert (count, len(flows), pending) == (2, 2, [])


def test_a_database_written_before_the_cells_were_stored_reads_them_once_on_start(client, database, make_case):
    """Legacy: a list split by its ordinal before numbers were stored. The first start reads the retained
    original, stores the cells and the basis the import records now, and the pair becomes pending."""
    case_id = make_case()
    _upload(client, case_id, "list.csv", _listed([("SYN-A0001", "1"), ("SYN-A0001", "2")]))
    for table in ("source_number_cells", "source_number_members", "source_row_bases", "same_side_state"):
        database.x(f"delete from {table} where case_id=?", [case_id])
    from app import same_side_pairs
    with database.transaction():
        same_side_pairs.rebuild(case_id)
    database.x("delete from same_side_state where case_id=?", [case_id])
    assert _state(client, case_id)[3] == []
    with database._lock:
        database._con.close()
        database._con = None
    database.con()
    assert _state(client, case_id) == (2, "200.00", [L2, L3], [[(L2, L3)]])
    assert database.q_raw("select basis from source_row_bases where case_id=? order by source_row", [case_id]) == [
        {"basis": "ordinal"}, {"basis": "ordinal"}]


SPELLINGS = ["SYN-1-23", "SYN-12-3", "SYN123", "SYN-01-23", "SYN999", "SYN_1_23", "SYN-0001", "SYN0001", ""]


def _random_files(rng):
    files = {}
    for index in range(3):
        kind = rng.choice(["csv", "xlsx"])
        if rng.random() < 0.3:
            blob = _table([LISTED_HEAD, *([*PAYMENT_ROW, "SYN-A0001", ordinal] for ordinal in ("1", "2"))], kind)
        else:
            blob = _numbered(rng.sample(SPELLINGS, rng.randint(1, 3)), kind)
        files[f"f{index}.{kind}"] = blob
    return files


def _uploaded_state(client, case_id):
    return _state(client, case_id) if _flows(client, case_id) else (0, None, [], [])


@pytest.mark.parametrize("seed", [20261203, 20261204, 20261205, 20261206])
def test_random_files_read_the_same_in_any_order_after_withdrawals_and_a_package(client, make_case, seed):
    """Invariant: amounts, pending groups, verdicts and the flow of every active original row.

    Three files of a few spellings (a blank cell among them) or a list of one
    number, csv or xlsx. Every order of import gives one state; withdrawing a
    file and uploading its bytes again, uploading a file twice, and a package
    round trip keep it, before and after the user judges a pair.
    """
    import itertools
    import random
    rng = random.Random(seed)
    files = _random_files(rng)
    orders = rng.sample(list(itertools.permutations(files)), 3)
    states, uploads = [], {}
    for order in orders:
        case_id = make_case(f"Synthetic invariant {seed} {order}")
        uploads = {name: _upload(client, case_id, name, files[name]) for name in order}
        states.append(_uploaded_state(client, case_id))
    assert states[1:] == states[:1] * 2, (files, orders)
    expected = states[0]

    def churn(case_id, state):
        name = rng.choice(sorted(files))
        _withdraw(client, case_id, uploads[name])
        uploads[name] = _upload(client, case_id, name, files[name])
        assert _uploaded_state(client, case_id) == state
        twice = _import(client, case_id, name, files[name])
        assert twice["ok"] == 0
        assert _uploaded_state(client, case_id) == state
        _, restored = export_import(client, case_id)
        assert _uploaded_state(client, restored) == state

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
    _upload(client, case_id, "list.csv", _listed([("SYN-A0001", "1"), ("SYN-A0001", "2")]))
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
    _upload(client, case_id, "list.csv", _listed([("SYN-A0001", "1"), ("SYN-A0001", "2")]))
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
    """70 rows of one number apart only by their ordinal: one group past the 64-member limit.

    The canvas marks it without listing pairs; the pair pages count all
    2,415 pairs; one pair answered "same" counts 69 payments.
    """
    case_id = make_case()
    _upload(client, case_id, "list.csv", _listed([("SYN-A0001", str(ordinal)) for ordinal in range(1, 71)]))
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
