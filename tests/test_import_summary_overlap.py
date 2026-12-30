"""A summary decision changes text, never the count of an unchanged payment.

Since posting-identity-v14 a row of the same second, amount, side and ends is that payment whether or not either
file had its summary read, and whatever the summary says (rulings of 2026-12-24): it is a repeat, not a question.
"""
import json
from decimal import Decimal

import pytest

from app.same_side_pairs import undecided_count
from app.services import import_posting_overlap
from app.services.decisions import calibration
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_decisions_import_queue import models  # noqa: F401
from test_folder_evidence import complete
from test_historical_posting_support import _preview, _withdraw
from test_import_summary_agreement import _ledger, _offers, _submit, measured  # noqa: F401
from test_mirror_pending_groups import export_import
from test_posting_prints import asked, counted

pytestmark = pytest.mark.usefixtures("remark_headings_left_open")


def _data(heading=None, *, first="100101", known=False, ending="\n"):
    data = _ledger("摘要" if known else "业务附言").decode().splitlines()
    if heading:
        for row, text in enumerate(data):
            data[row] = text + "," + (heading if not row else str(int(first) + row - 1))
    return (ending.join(data) + ending).encode()


def _complete(client, case, view):
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job.get("error_code")
    return job["result"]


def _adopt(client, case, data, *, manual=False):
    view = preview(client, case, data)
    [decision] = [d for d in _offers(client, case, view) if d["field"] == "summary"]
    if not manual:
        assert decision["admission"] == "auto"
    adopted = _submit(client, case, view, decision, confirmed_by_user=manual).raise_for_status().json()
    assert not adopted["automatic"]
    result = _complete(client, case, adopted)
    assert result["ok"] == 4
    assert result["model_mapping"][0]["basis"] == ("manual_override" if manual else "model_verified")
    return result


def _assert_book(database, case, count, total):
    for relation in ("flows", "source_effective_flows", "effective_flows"):
        assert database.q_raw(f"select count(*) n,sum(amount) total from {relation} where case_id=? and currency='USD'",
                              [case]) == [{"n": count, "total": Decimal(total) if count else None}]


def _counted(client, case):
    """What the case counts once the same payments are judged: payments, their total, and the open questions."""
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    return stats["flows"], stats["amount_totals"][0]["amount"], undecided_count(case)


@pytest.mark.parametrize("heading,carrier,archive,unchanged", [
    (None, "csv", False, False), (None, "csv", False, True),
    (None, "table.zip", False, True), (None, "zip", False, False),
    (None, "directory", True, False), (None, "csv", True, False),
    ("交易流水号", "csv", False, False), ("本笔支付唯一编号", "zip", True, False),
    ("交易唯一编码", "directory", False, False),
])
def test_unadopted_summary_cannot_book_the_same_export_twice(
        client, database, make_case, measured, monkeypatch, heading, carrier, archive, unchanged):
    case = make_case("SYN optional summary")
    original = _data(heading)
    first = _adopt(client, case, original, manual=heading not in (None, "交易流水号"))
    cold_reopen(database)
    [row] = [r for r in client.get(f"/api/v1/cases/{case}/imports/{first['source_id']}/review",
              params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
             if r["source_row"] == 4]
    assert (row["original"][8]["fields"], row["original"][8]["value"]) == (["summary"], "  水电费  ")
    if archive:
        _, case = export_import(client, case)
        assert not database.q_raw("select 1 from import_sessions where case_id=?", [case])
    monkeypatch.setattr(calibration, "ENTRIES", ())
    later = original if unchanged else original.replace(b"\n", b"\r\n")
    view = _preview(client, case, later, carrier)
    assert "summary" not in view["mapping"]
    second = _complete(client, case, view)
    if archive:
        # A restored package carries no original to compare with: the later rows are stored beside its own and joined,
        # and every page counts them once (test_counted_alike_everywhere).
        assert (second["ok"], second["rows_dup"], second["table_summary"]["unresolved"]) == (4, 0, 0)
        assert (counted(client, case), asked(client, case)) == ((4, [("USD", "11.00")]), 0)
    else:
        _assert_book(database, case, 4, "11.00")
        assert (second["ok"], second["rows_dup"], second["table_summary"]["unresolved"]) == (0, 4, 0)
    # The rows stored beside a package's carry none: their summary column was not adopted.
    assert {r["summary"] for r in database.q_raw("select summary from flows where case_id=?", [case])} == {
        "货款", "代发工资", "水电费", "交通费"} | ({""} if archive else set())
    _, restored = export_import(client, case)
    assert (counted(client, restored), asked(client, restored)) == ((4, [("USD", "11.00")]), 0)
    if not archive:
        # The later export states each payment as well: they stay until it is withdrawn too.
        _withdraw(client, case, first)
        _assert_book(database, case, 4, "11.00")
        _withdraw(client, case, second)
        _assert_book(database, case, 0, None)
        again = _complete(client, case, _preview(client, case, later, carrier))
        assert again["ok"] == 4
        _assert_book(database, case, 4, "11.00")


@pytest.mark.parametrize("heading", ["交易流水号", "本笔支付唯一编号", "交易唯一编码"])
@pytest.mark.parametrize("mapped", [False, True])
def test_different_issued_numbers_still_add_independent_payments(
        client, database, make_case, measured, heading, mapped):
    case = make_case("SYN changed independent payment number")
    first = _adopt(client, case, _data(heading), manual=heading != "交易流水号")
    if heading == "交易唯一编码":
        assert database.q_raw("select distinct kind from source_number_cells where source_id=? and heading=?",
                              [first["source_id"], heading]) == [{"kind": "issued"}]
    _, restored = export_import(client, case)
    for cid in (case, restored):
        data = _data(heading, first="200201", known=mapped, ending="\r\n")
        result = _complete(client, cid, preview(client, cid, data))
        assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (4, 0, 0)
        _assert_book(database, cid, 8, "22.00")


@pytest.mark.parametrize("archive", [False, True])
def test_unadopted_first_cannot_gain_a_second_payment_when_manually_confirmed(
        client, database, make_case, measured, monkeypatch, archive):
    case = make_case("SYN new summary evidence")
    monkeypatch.setattr(calibration, "ENTRIES", ())
    first = _complete(client, case, preview(client, case, _data()))
    assert first["ok"] == 4
    if archive:
        _, case = export_import(client, case)
    view = preview(client, case, _data(ending="\r\n"))
    [suggestion] = _offers(client, case, view)
    assert suggestion["admission"] == "confirm_required"
    assert _submit(client, case, view, suggestion).status_code == 422
    second = _submit(client, case, view, suggestion, confirmed_by_user=True).raise_for_status().json()
    result = _complete(client, case, second)
    # A restored case books the rows beside the old ones and counts each payment once.
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == ((4, 0, 0) if archive else (0, 4, 0))
    assert _counted(client, case) == (4, "11.00", 0)
    if not archive:
        assert {r["summary"] for r in database.q_raw("select summary from flows where case_id=?", [case])} == {""}


@pytest.mark.parametrize("archive", [False, True])
def test_a_summary_adopted_unaided_cannot_book_an_earlier_import_again(
        client, database, make_case, measured, monkeypatch, archive):
    case = make_case("SYN summary adopted later")
    with monkeypatch.context() as off:
        off.setattr(calibration, "ENTRIES", ())
        assert _complete(client, case, preview(client, case, _data()))["ok"] == 4
    if archive:
        _, case = export_import(client, case)
    view = preview(client, case, _data(ending="\r\n"))
    [decision] = _offers(client, case, view)
    assert decision["admission"] == "auto"
    again = _complete(client, case, _submit(client, case, view, decision).raise_for_status().json())
    # A summary tells no two postings apart (v14): the rows are the ones registered. After a package round
    # trip each is registered beside its flow and joined to it by the balance alone: one of the two counts.
    assert (again["ok"], again["rows_dup"], again["table_summary"]["unresolved"]) == ((4, 0, 0) if archive else (0, 4, 0))
    assert counted(client, case) == (4, [("USD", "11.00")]) and asked(client, case) == 0


def test_an_extra_occurrence_is_another_payment_and_a_different_summary_is_not(
        client, database, make_case, measured):
    case = make_case("SYN same ledger expansion")
    # No balances to attest a repeated print. One more identical physical
    # row is a second payment in this file, even without an issued number.
    raw = ("\n".join(",".join([*s.split(",")[:7], s.split(",")[-1]])
                      for s in _ledger().decode().splitlines()) + "\n").encode()
    _adopt(client, case, raw)
    _, restored = export_import(client, case)
    for cid, expanded, more in ((case, raw + raw.splitlines()[1] + b"\n", 1),
                                (restored, raw.replace("货款".encode(), "薪资".encode()), 0)):
        result = _complete(client, cid, preview(client, cid, expanded))
        assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (more, 4, 0)
        _assert_book(database, cid, 4 + more, "12.25" if more else "11.00")


def test_another_code_that_differs_beside_one_number_and_balance_is_asked(
        client, database, make_case, measured):
    """Two different real numbers of one kind are never joined (ruling of 2026-12-25): the row whose own code differs
    counts beside the other and is asked; the three that repeat every number do not."""
    case = make_case("SYN two numbers")
    lines = _data("交易流水号").decode().splitlines()
    raw = ("\n".join([lines[0] + ",交易唯一编码", *[f"{line},{20301001 + 7919 * n}" for n, line in enumerate(lines[1:], 1)]])
           + "\n").encode()
    _adopt(client, case, raw, manual=True)
    _, restored = export_import(client, case)
    for cid in (case, restored):
        result = _complete(client, cid, preview(client, cid, raw.replace(b",20308920", b",20974163")))
        assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (1, 3, 0)
        assert _counted(client, cid) == (5, "12.25", 1)


@pytest.mark.parametrize("same", [False, True])
def test_a_retained_v7_original_can_still_supply_its_missing_transaction_code(
        client, database, make_case, monkeypatch, same):
    case = make_case("SYN former complete member")
    raw = _data("交易唯一编码", known=True)
    previous = import_posting_overlap._issued
    with monkeypatch.context() as old:
        old.setattr(import_posting_overlap, "_issued", lambda name: name != "交易唯一编码" and previous(name))
        old.setattr(import_posting_overlap, "POSTING_IDENTITY_READING", "posting-identity-v7+unmapped-source-reference-v5")
        first = _complete(client, case, preview(client, case, raw))
    assert not database.q_raw("select 1 from source_number_cells where case_id=?", [case])
    before = client.get(f"/api/v1/cases/{case}/imports/{first['source_id']}").json()["result"]
    _, archived_before = export_import(client, case)
    data = _data("交易唯一编码", first="100101" if same else "200201", known=True, ending="\r\n")
    result = _complete(client, case, preview(client, case, data))
    assert (result["ok"], result["rows_dup"]) == ((0, 4) if same else (4, 0))
    [record] = database.q_raw("select disposition, details_json from import_records where source_id=? and source_row=2",
                              [result["source_id"]])
    if same:
        assert record["disposition"] == "duplicate"
    else:
        assert record["disposition"] == "imported" and "编号不同" in json.loads(record["details_json"])["reason"]
    assert client.get(f"/api/v1/cases/{case}/imports/{first['source_id']}").json()["result"] == before
    _, restored = export_import(client, case)
    _assert_book(database, restored, 4 if same else 8, "11.00" if same else "22.00")
    # The old package had neither original nor code. B1 cannot distinguish
    # these two histories: each new observation counts with a pending pair.
    later = _complete(client, archived_before, preview(client, archived_before, data))
    assert (later["ok"], later["rows_dup"], later["table_summary"]["unresolved"]) == (4, 0, 0)
    rows = database.q_raw("select details_json from import_records where source_id=? and disposition='imported'",
                           [later["source_id"]])
    assert len(rows) == 4 and all("另行登记并待核" in json.loads(r["details_json"])["reason"] for r in rows)
    _assert_book(database, archived_before, 8, "22.00")


@pytest.mark.parametrize("same", [True, False])
def test_a_rule_reading_of_the_same_summary_keeps_every_distinct_transaction_code(
        client, database, make_case, measured, same):
    case = make_case("SYN independent transactions")
    first = ("交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,交易币种,业务附言,交易唯一编码\n"
             "2026-01-01 10:01:00,SYN-A,SYN-B,合成乙,出,3.25,USD,交通费,100101\n")
    view = preview(client, case, first.encode())
    [decision] = [d for d in _offers(client, case, view) if d["field"] == "summary"]
    ready = _submit(client, case, view, decision, confirmed_by_user=True).raise_for_status().json()
    assert _complete(client, case, ready)["ok"] == 1
    later = first.replace("业务附言", "摘要")
    if not same:
        later = later.replace("100101", "200201")
    result = _complete(client, case, preview(client, case, later.encode()))
    assert (result["ok"], result["rows_dup"]) == ((0, 1) if same else (1, 0))
    _assert_book(database, case, 1 if same else 2, "3.25" if same else "6.50")


@pytest.mark.parametrize("reverse", [False, True])
def test_missing_number_spellings_cannot_hide_an_omitted_summary(
        client, database, make_case, measured, reverse):
    case = make_case("SYN missing references")

    def with_numbers(values):
        rows = _ledger().decode().splitlines()
        return ("\n".join(f"{row},{number}" for row, number in zip(rows, ["交易流水号", *values], strict=True))
                + "\n").encode()

    first = with_numbers(["—"] * 4)
    if reverse:
        assert _complete(client, case, preview(client, case, first))["ok"] == 4
    else:
        _adopt(client, case, first)
    _, archived = export_import(client, case)
    # Three equivalent absences, and a number only one file writes: the balance after each is one, so are they.
    for cid in (case, archived):
        view = preview(client, cid, with_numbers(["N/A", "", "/", "SYN-PAY-4"]))
        if reverse:
            [decision] = _offers(client, cid, view)
            view = _submit(client, cid, view, decision, confirmed_by_user=True).raise_for_status().json()
        result = _complete(client, cid, view)
        # The rows are stored once more and joined by their balances; each page counts them once.
        assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (4, 0, 0)
        assert (counted(client, cid), asked(client, cid)) == ((4, [("USD", "11.00")]), 0)


def _optional_row(heading, *, number_heading=None, number="", text="交通费", tail=""):
    extra = f",{number_heading}" if number_heading else ""
    value = f",{number}" if number_heading else ""
    return (f"交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,交易币种,{heading}{extra}\n"
            f"2026-01-01 10:01:00,SYN-A,SYN-B,合成乙,出,3.25,USD,{text}{value}{tail}\n").encode()


def _one_summary(client, case, data, *, manual=False, name="A.csv"):
    view = preview(client, case, data, name)
    [choice] = [d for d in _offers(client, case, view) if d["field"] == "summary"]
    if not manual:
        assert choice["admission"] == "auto"
    ready = _submit(client, case, view, choice, confirmed_by_user=manual).raise_for_status().json()
    return _complete(client, case, ready)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("archive", [False, True])
def test_a_summary_under_another_heading_is_the_same_payment(
        client, database, make_case, measured, reverse, archive):
    case = make_case("SYN heading replacement")
    chosen = _optional_row("业务附言")
    plain = _optional_row("交易摘要信息")
    if reverse:
        _complete(client, case, preview(client, case, plain, "B.csv"))
    else:
        _one_summary(client, case, chosen)
    if archive:
        _, case = export_import(client, case)
    result = (_one_summary(client, case, chosen, manual=True) if reverse else
              _complete(client, case, preview(client, case, plain, "B.csv")))
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (0, 1, 0)
    _assert_book(database, case, 1, "3.25")
    _, restored = export_import(client, case)
    _assert_book(database, restored, 1, "3.25")


@pytest.mark.parametrize("heading,text,payments", [
    ("交易摘要信息,转账附言", "交通费,水电费", 1),
    ("交易摘要信息,交易摘要信息", "交通费,交通费", 1),
    # An optional summary column nobody chose is not read, and states nothing.
    ("交易摘要信息", "薪资", 1), ("上笔交易摘要", "交通费", 1), ("经办机构", "交通费", 1),
])
def test_a_column_one_file_lacks_is_no_other_payment(client, database, make_case, measured, heading, text, payments):
    """Neither file writes a number or a balance, and what one of them alone writes, or in a column no field reads,
    makes no second payment."""
    case = make_case("SYN ambiguous optional columns")
    _one_summary(client, case, _optional_row("业务附言"))
    later = _complete(client, case, preview(client, case, _optional_row(heading, text=text), "B.csv"))
    assert (later["ok"], later["rows_dup"], later["table_summary"]["unresolved"]) == (payments - 1, 2 - payments, 0)
    _assert_book(database, case, payments, format(payments * Decimal("3.25"), ".2f"))


@pytest.mark.parametrize("reverse,empty,number_heading", [
    (False, None, "交易唯一编码"), (True, None, "交易唯一编码"),
    (False, "", "本笔支付唯一编号"), (True, "—", "本笔支付唯一编号"),
    (False, "N/A", "交易流水号"), (True, "", "交易流水号"),
])
def test_a_missing_issued_number_remains_a_pending_pair_with_or_without_a_summary(
        client, database, make_case, measured, reverse, empty, number_heading):
    from test_same_side_pending import _state, _decide
    left = _optional_row("业务附言", number_heading=number_heading if empty is not None else None,
                         number=empty or "")
    right = _optional_row("业务附言", number_heading=number_heading, number="200201")
    for adopted in (False, True):
        case = make_case(f"SYN one-sided number {adopted}")
        if reverse:
            _complete(client, case, preview(client, case, right, "B.csv"))
        elif adopted:
            _one_summary(client, case, left, manual=empty is not None)
        else:
            _complete(client, case, preview(client, case, left, "A.csv"))
        if reverse and adopted:
            later = _one_summary(client, case, left, manual=True)
        else:
            later = _complete(client, case, preview(client, case, left if reverse else right,
                                                     "A.csv" if reverse else "B.csv"))
        assert (later["ok"], later["rows_dup"], later["table_summary"]["unresolved"]) == (1, 0, 0)
        if adopted or number_heading != "交易流水号":
            # The original F77 mapped-number control reports the open
            # pair on the canvas without annotating its journal.
            assert "另行登记并待核" in database.q_raw(
                "select details_json from import_records where case_id=? and source_id=? and source_row=2",
                [case, later["source_id"]])[0]["details_json"]
        _assert_book(database, case, 2, "6.50")
        _, restored = export_import(client, case)
        for target in (case, restored):
            n, total, _, pending = _state(client, target)
            assert (n, total, [len(p) for p in pending]) == (2, "6.50", [1])
        if adopted:
            pair = [("A.csv", 2), ("B.csv", 2)]
            _decide(client, case, pair, "same").raise_for_status()
            assert _state(client, case)[:2] == (1, "3.25")
            _, folded = export_import(client, case)
            assert _state(client, folded)[:2] == (1, "3.25")
            _decide(client, folded, pair, "open").raise_for_status()
            assert _state(client, folded)[:2] == (2, "6.50")
            _withdraw(client, case, later)
            assert _state(client, case)[:2] == (1, "3.25")
            assert not _state(client, case)[3]


@pytest.mark.parametrize("withdraw_first", [False, True])
def test_single_sided_number_keeps_its_real_sources_through_withdrawal_and_replay(
        client, database, make_case, measured, withdraw_first):
    from test_same_side_pending import _state, _decide
    case = make_case("SYN pending source turnover")
    first = _optional_row("业务附言")
    second = _optional_row("交易摘要信息", number_heading="交易唯一编码", number="200201")
    original = _one_summary(client, case, first)
    later = _complete(client, case, preview(client, case, second, "B.csv"))
    pair = [("A.csv", 2), ("B.csv", 2)]
    assert _state(client, case)[:2] == (2, "6.50")
    _decide(client, case, pair, "same").raise_for_status()
    _withdraw(client, case, original if withdraw_first else later)
    cold_reopen(database)
    assert _state(client, case)[:2] == (1, "3.25")
    assert not _state(client, case)[3]
    if withdraw_first:
        _one_summary(client, case, first, manual=True)
    else:
        _complete(client, case, preview(client, case, second, "B.csv"))
    _, restored = export_import(client, case)
    assert _state(client, restored)[:2] == (1, "3.25")
    _decide(client, restored, pair, "open").raise_for_status()
    assert _state(client, restored)[:2] == (2, "6.50")


@pytest.mark.parametrize("number", ["200201", "100101"])
def test_a_v8_package_without_the_unassigned_number_cannot_justify_folding(
        client, database, make_case, measured, monkeypatch, number):
    from test_same_side_pending import _state
    case = make_case("SYN earlier code")
    initial = _optional_row("业务附言", number_heading="交易唯一编码", number="100101")
    earlier = import_posting_overlap._issued
    with monkeypatch.context() as old:
        old.setattr(import_posting_overlap, "_issued", lambda h: h != "交易唯一编码" and earlier(h))
        old.setattr(import_posting_overlap, "POSTING_IDENTITY_READING", "posting-identity-v8+unmapped-source-reference-v5")
        _one_summary(client, case, initial, manual=True)
    assert not database.q_raw("select 1 from source_number_cells where case_id=?", [case])
    _, archived = export_import(client, case)
    data = _optional_row("交易摘要信息", number_heading="交易唯一编码", number=number)
    local = _complete(client, case, preview(client, case, data, "B.csv"))
    assert (local["ok"], local["table_summary"]["unresolved"]) == ((0, 1) if number == "100101" else (1, 0))
    assert not _state(client, case)[3]
    later = _complete(client, archived, preview(client, archived, data, "B.csv"))
    assert (later["ok"], later["rows_dup"], later["table_summary"]["unresolved"]) == (1, 0, 0)
    _, restored = export_import(client, archived)
    for target in (archived, restored):
        n, total, _, questions = _state(client, target)
        assert (n, total, [len(g) for g in questions]) == (2, "6.50", [1])


def test_a_number_only_one_file_writes_is_asked_whatever_the_summaries_say(client, make_case, measured):
    """Another summary is no other payment (ruling of 2026-12-24): the pair is asked as one with one summary is."""
    from test_same_side_pending import _state
    case = make_case("SYN two declared descriptions")
    _one_summary(client, case, _optional_row("业务附言"))
    other = _optional_row("交易摘要信息", number_heading="交易唯一编码", number="200201", text="租金")
    _one_summary(client, case, other, manual=True, name="B.csv")
    count, amount, _, pending = _state(client, case)
    assert (count, amount, pending) == (2, "6.50", [[((("A.csv", 2),), (("B.csv", 2),))]])


@pytest.mark.parametrize("carrier", ["uploads", "zip"])
@pytest.mark.parametrize("texts", [("转账", "往来"), ("转账", ""), ("货款", "退款")])
def test_the_two_sides_of_a_transfer_count_whatever_each_writes_for_its_text(client, database, make_case, carrier, texts):
    """One number, second and amount, no balance: the payee's row was withheld when its 摘要 read otherwise."""
    import io
    import zipfile

    case, ends = make_case("Synthetic two sides"), ("99870000011112345678", "99870000022287654321")

    def book(own, peer, flag, text):
        rows = [f"2052-08-{day:02d} 11:20:3{day % 9},{own},{'借' if day % 2 else '贷'},{100 + day * 7}.00,,9998{day:03d}{own[-4:]},Q{own[-3:]}{day:04d},转账"
                for day in range(1, 28, 3)]
        rows.append(f"2052-08-28 10:55:47,{own},{flag},2500.00,,{peer},M10022783107484751,{text}")
        return "\n".join(["交易时间,本方账号,借贷标志,交易金额,账户余额,对方账号,流水号,摘要", *rows, ""]).encode()
    files = [("a.csv", book(*ends, "借", texts[0])), ("b.csv", book(*ends[::-1], "贷", texts[1]))]
    if carrier == "zip":
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as archive:
            for name, data in files:
                archive.writestr(name, data)
        files = [("both.zip", box.getvalue())]
    for file in files:
        _complete(client, case, preview(client, case, file[1], file[0]))
    assert database.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [case]) == [{"n": 0}]
    found = database.q_raw("select self_account own,summary from flows where case_id=? and amount=2500 order by own", [case])
    assert [(row["own"], row["summary"] or "") for row in found] == list(zip(ends, texts))


@pytest.mark.parametrize("heading,version,switch", [("摘要名称", 13, "summary_names"), ("文字摘要", 13, "summary_names"),
                                                    ("摘要描述", 4, "summary_descriptions")])
@pytest.mark.parametrize("numbered", [False, True])
def test_a_longer_export_books_no_row_again_for_a_summary_the_earlier_reading_left_unread(
        client, database, make_case, monkeypatch, heading, version, switch, numbered):
    """Review of 0b8ab7f1: three rows recorded without their text stood beside the same three of the longer export."""
    from app import table_import, table_structure_reading
    from app.services import imports, upgrade_reread

    def export(count):
        rows = [f"2030-04-{n:02d} 09:12:3{n},SYN-OWN,SYN-PEER,出,{10 + n}.00,人民币,转账" + (f",NO{n}" if numbered else "")
                for n in range(1, count + 1)]
        return "\n".join([f"交易时间,本方账号,对方账号,收付标志,交易金额,币种,{heading}" + (",交易流水号" if numbered else ""), *rows, ""]).encode()
    case = make_case("Synthetic unread summary")
    with monkeypatch.context() as old:
        old.setattr(table_structure_reading, "summary_names", lambda: False)
        old.setattr(table_structure_reading, switch, lambda: False)
        old.setattr(table_structure_reading, "cut_tails_and_twin_headings", lambda: False)  # reads 摘要名称 since v15
        old.setattr(table_structure_reading, "POLICY", f"table-structure-reading-v{version}")
        old.setattr(upgrade_reread, "REREAD_GENERATION", 53)
        old.setitem(imports._READING_GATES, "table_structure", (version, table_structure_reading.REPREVIEW))
        _complete(client, case, preview(client, case, export(3), "short.csv"))
    assert database.q_raw("select count(*) n,max(coalesce(summary,'')) text from flows where case_id=?", [case]) == [{"n": 3, "text": ""}]
    _complete(client, case, preview(client, case, export(5), "long.csv"))
    assert database.q_raw("select count(*) n,sum(amount) total from effective_flows where case_id=?", [case]) == [
        {"n": 5, "total": Decimal("65.00")}]
