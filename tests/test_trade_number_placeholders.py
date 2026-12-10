"""A placeholder in the mapped transaction number column states no number (F77, H1 of the review of 97af85f).

The 交易流水号 column maps to the flow's transaction number. A cell there
holding only a placeholder (-, —, /, \\, N/A, No., 无, 空, null) reads as a
blank one, in the import, the startup backfill and the analysis alike:

* in one file two such rows are two payments, as two blank ones are (D3: no
  own number proves them one);
* across files a blank or placeholder row and a row without the column, or
  with another placeholder, are one kind of row: the later is a duplicate;
* beside a row stating a real number they are two payments and a dot (the
  analysis links blank and real numbers as "possible", as unmapped cells).

The same in a table, archives, a directory, both orders and after a package.
Every row is synthetic.
"""
import pytest

from test_identity_dedup_p0 import _table
from test_mirror_pending_groups import export_import
from test_recheck_carriers import _paid
from test_recheck_review import _carry
from test_same_side_pending import _upload

HEAD = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种"]
ROW = ["2026-03-01 10:00:00", "SYN-PAY-A", "SYN-PAY-B", "100.00", "CNY"]


def _file(*numbers):
    """One CSV of the payment, a row per number; None: no 交易流水号 column at all."""
    if numbers == (None,):
        return _table([HEAD, ROW], "csv")
    return _table([[*HEAD, "交易流水号"], *([*ROW, number] for number in numbers)], "csv")


CARRIERS = ["table", "zip-each", "zip-one", "directory"]


@pytest.mark.parametrize("carrier", ["table", "zip-one", "directory"])
@pytest.mark.parametrize("number", ["-", "N/A", "无", ""])
def test_two_placeholder_rows_of_one_file_are_two_payments_as_two_blank_rows(client, make_case, carrier, number):
    case_id = make_case(f"Synthetic placeholder rows {carrier} {number!r}")
    _carry(client, case_id, carrier, [("SYN-one.csv", _file(number, number))])
    assert _paid(client, case_id) == (2, "200.00", [])


# (first, second, expected): a blank or a placeholder beside a placeholder or
# no column is one kind of row; beside a real number two payments and a dot.
PAIRS = [
    ("", "无", (1, "100.00", [])),
    ("-", "N/A", (1, "100.00", [])),
    (None, "-", (1, "100.00", [])),
    ("—", "null", (1, "100.00", [])),
    ("", "SYN-000001", (2, "200.00", [1])),
    ("-", "SYN-000001", (2, "200.00", [1])),
    ("SYN-000001", "SYN-000002", (2, "200.00", [])),
    ("SYN-000001", "SYN-000001", (1, "100.00", [])),
]
IDS = ["blank-wu", "dash-na", "nocolumn-dash", "emdash-null", "blank-real", "dash-real", "real-other", "real-same"]


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("order", ["forward", "reverse"])
@pytest.mark.parametrize("first,second,expected", PAIRS,
                         ids=IDS)
def test_a_placeholder_number_meets_other_files_as_a_blank_one(client, make_case, carrier, order, first, second,
                                                               expected):
    files = [("SYN-first.csv", _file(first)), ("SYN-second.csv", _file(second))]
    if order == "reverse":
        files.reverse()
    case_id = make_case(f"Synthetic placeholder pair {carrier} {order} {first!r} {second!r}")
    _carry(client, case_id, carrier, files)
    assert _paid(client, case_id) == expected


@pytest.mark.parametrize("first,second,expected", PAIRS,
                         ids=IDS)
def test_a_placeholder_number_reads_alike_after_a_package(client, make_case, first, second, expected):
    original = make_case(f"Synthetic placeholder package {first!r} {second!r}")
    _upload(client, original, "SYN-first.csv", _file(first))
    _, restored = export_import(client, original)
    for case_id in (original, restored):
        _upload(client, case_id, "SYN-second.csv", _file(second))
        assert _paid(client, case_id) == expected


def _records(case_id):
    """(disposition, reason) of every record, by upload and row."""
    from app import db
    return [(row["disposition"], row["reason_code"]) for row in db.q_raw("""select r.disposition, r.reason_code
        from import_records r join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
        where r.case_id=? order by o.batch_id, r.member_path, r.record_no""", [case_id])]


# B1 of the review of 2ef1f6a: a case where a placeholder row was recorded as a duplicate of a flow
# whose number is blank or another placeholder restores from its own package (the duplicate's
# digest names the flow once its own placeholder, read from its field evidence, takes the flow's),
# and reads as before. Formerly the restore refused it: "自动表格流水与来源规范事实不一致".
BOTH = [
    (("", "无"), (1, "100.00", [])),
    (("-", "N/A"), (1, "100.00", [])),
    ((None, "-"), (1, "100.00", [])),
    (("-", None), (1, "100.00", [])),
    (("-", "", "SYN-000001"), (2, "200.00", [1])),
    ((("-", "-"), ""), (2, "200.00", [])),
]


# The directory entry too: a path that stopped writing source_field_evidence would fail here.
@pytest.mark.parametrize("carrier", ["table", "zip-each", "zip-one", "directory"])
@pytest.mark.parametrize("numbers,expected", BOTH,
                         ids=["blank-wu", "dash-na", "nocolumn-dash", "dash-nocolumn", "dash-blank-real", "two-dashes-blank"])
def test_a_case_whose_placeholder_rows_were_joined_restores_from_its_own_package(
        client, make_case, carrier, numbers, expected):
    files = [(f"SYN-{index}.csv", _file(*number) if isinstance(number, tuple) else _file(number))
             for index, number in enumerate(numbers)]
    original = make_case(f"Synthetic joined placeholders {carrier} {numbers!r}")
    _carry(client, original, carrier, files)
    assert _paid(client, original) == expected
    _, restored = export_import(client, original)
    assert _paid(client, restored) == expected
    assert _records(restored) == _records(original)


# H2 of the review of 2ef1f6a: the old guard on alternate column readings compares the reference
# cell and the transaction number as stated numbers only. "-" beside "—" states no number on
# either side, as two blanks do: the later row is held for review, not recorded as a duplicate
# unproved (formerly "-" and "—" read as two different numbers and the row became a duplicate).
SUMMED = ["摘要", "备注"]


def _summed(number):
    return _table([[*HEAD, "交易流水号", *SUMMED], [*ROW, number, "货款", "x"]], "csv")


def _summed_more(number):
    return _table([[*HEAD, "交易流水号", *SUMMED, "柜员代码"], [*ROW, number, "货款", "x", "SYN-T1"],
                   [*ROW, "SYN-000002", "货款", "x", "SYN-T1"]], "csv")


@pytest.mark.parametrize("carrier", ["table", "zip-each"])
@pytest.mark.parametrize("order", ["forward", "reverse"])
@pytest.mark.parametrize("first,second", [("", ""), ("-", "-"), ("-", "—")], ids=["blank", "dash", "dash-emdash"])
def test_placeholder_spellings_never_prove_two_rows_apart_under_the_old_guard(client, make_case, carrier, order,
                                                                               first, second):
    files = [("SYN-A.csv", _summed(first)), ("SYN-B.csv", _summed_more(second))]
    if order == "reverse":
        files.reverse()
    case_id = make_case(f"Synthetic summed placeholders {carrier} {order} {first!r} {second!r}")
    _carry(client, case_id, carrier, files)
    held = ("unresolved", "conflicting_field")
    if order == "forward":
        assert _paid(client, case_id) == (1, "100.00", [])
        assert _records(case_id) == [("imported", "transaction_valid"), held, held]
    else:
        assert _paid(client, case_id) == (2, "200.00", [1])
        assert _records(case_id) == [("imported", "transaction_valid"), ("imported", "transaction_valid"), held]
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == _paid(client, case_id)


# Coordinator ruling 2026-12-09 on the T3 merge, item 1: two exports of one payment that state the
# same real transaction number and differ only in their text (the second has a 交易说明 column read
# into the summary) read alike whether they come in two uploads, one archive or one directory: the
# first counts, the later rows are held (conflicting_field), never a second payment. Without a real
# number (blank or a placeholder) the rows of one container keep the alignment (DA-DZ: two payments).
TEXT_HEAD = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种", "交易流水号", "摘要"]


def _texts(numbers, extra=False):
    rows = [[f"2026-03-01 1{index}:00:00", "SYN-PAY-A", "SYN-PAY-B", f"{index + 1}0.00", "CNY", number, "货款",
             *(["合成说明"] if extra else [])] for index, number in enumerate(numbers)]
    return _table([[*TEXT_HEAD, *(["交易说明"] if extra else [])], *rows], "csv")


@pytest.mark.parametrize("carrier", ["table", "zip-one", "directory"])
@pytest.mark.parametrize("numbers,expected,held", [
    (("SYN-000001", "SYN-000002", "SYN-000003"), (3, "60.00", []), 3),
    (("", "", ""), (6, "120.00", []), 0),
    (("-", "-", "-"), (6, "120.00", []), 0),
], ids=["real", "blank", "placeholder"])
def test_one_upload_of_two_text_variants_reads_like_two_uploads(client, make_case, carrier, numbers, expected, held):
    files = [("SYN-A.csv", _texts(numbers)), ("SYN-B.csv", _texts(numbers, extra=True))]
    case_id = make_case(f"Synthetic text variants {carrier} {numbers!r}")
    _carry(client, case_id, carrier, files)
    if carrier == "table" and not held:
        # Two uploads of number-less rows: the guard on alternate readings holds them (F62).
        expected, held = (3, "60.00", []), 3
    assert _paid(client, case_id) == expected
    assert _records(case_id).count(("unresolved", "conflicting_field")) == held
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == expected
    assert _records(restored) == _records(case_id)
