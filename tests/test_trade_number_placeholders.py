"""A placeholder in the mapped transaction number column states no number (F77, H1 of the review of 97af85f).

The 交易流水号 column maps to the flow's transaction number. A cell there
holding only a placeholder (no digit, whatever the word, or zeros alone) reads as a
blank one, in the import, the startup backfill and the analysis alike:

* in one file two such rows are two payments, as two blank ones are (D3: no
  own number proves them one) and, alike in every cell with no balance, are
  asked (ruling of 2026-12-25);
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
@pytest.mark.parametrize("number", ["-", "N/A", "无", "", "0", "0000", "网上银行"])
def test_two_placeholder_rows_of_one_file_are_two_payments_as_two_blank_rows(client, make_case, carrier, number):
    case_id = make_case(f"Synthetic placeholder rows {carrier} {number!r}")
    _carry(client, case_id, carrier, [("SYN-one.csv", _file(number, number))])
    assert _paid(client, case_id) == (2, "200.00", [1])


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
    ("网上银行", "柜面", (1, "100.00", [])),
    ("0", "", (1, "100.00", [])),
    ("网上银行", "SYN-000001", (2, "200.00", [1])),
]
IDS = ["blank-wu", "dash-na", "nocolumn-dash", "emdash-null", "blank-real", "dash-real", "real-other", "real-same", "word-word", "zero-blank", "word-real"]


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("order", ["forward", "reverse"])
@pytest.mark.parametrize("first,second,expected", PAIRS,
                         ids=IDS)
def test_a_placeholder_number_meets_other_files_as_a_blank_one(client, make_case, carrier, order, first, second,
                                                               expected):
    files = [("SYN-first.csv", _file(first)), ("SYN-second1.csv", _file(second))]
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
        _upload(client, case_id, "SYN-second1.csv", _file(second))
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
    # Two rows of one file alike in every cell, no balance: both count and are asked, as in the file alone
    # (import-lifecycle; money-contract, same-side v13). The third row, in another file, prints one of them and answers nothing.
    ((("-", "-"), ""), (2, "200.00", [1])),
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
# either side, as two blanks do: every cell both files write is alike, so the row is that row again,
# in either order (ruling of 2026-12-24).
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
    # One row twice (every cell both files write is alike) counts once, the numbered one beside it counts and is asked.
    assert _paid(client, case_id) == (2, "200.00", [1])
    # Two dashes that differ are not one cell: a table of its own books the row, and the two are folded into one payment.
    booked = "imported" if (carrier, second) == ("table", "—") else "duplicate"
    assert [disposition for disposition, _ in _records(case_id)] == (
        ["imported", booked, "imported"] if order == "forward" else ["imported", "imported", booked])
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == _paid(client, case_id)


# Coordinator rulings 2026-12-09/10 on the T3 merge: two exports of one payment that differ only in
# their text (a 交易说明 column read into the summary, or another summary) read alike whether they come
# in two uploads, two archives, one archive or one directory: the first counts, the later rows are
# held (conflicting_field), never a second payment, with or without a real transaction number. Only
# rows of one file are two payments by D3.
TEXT_HEAD = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种", "交易流水号", "摘要"]


def _texts(numbers, extra=False):
    rows = [[f"2026-03-01 1{index}:00:00", "SYN-PAY-A", "SYN-PAY-B", f"{index + 1}0.00", "CNY", number, "货款",
             *(["合成说明"] if extra else [])] for index, number in enumerate(numbers)]
    return _table([[*TEXT_HEAD, *(["交易说明"] if extra else [])], *rows], "csv")


@pytest.mark.parametrize("carrier", ["table", "zip-each", "zip-one", "directory"])
@pytest.mark.parametrize("numbers,extra", [
    (("SYN-000001", "SYN-000002", "SYN-000003"), True),
    (("SYN-000001", "SYN-000002", "SYN-000003"), False),
    (("", "", ""), True),
    (("-", "-", "-"), True),
    (("", "", ""), False),
], ids=["real-extra-column", "real-summary-only", "blank", "placeholder", "blank-summary-only"])
def test_one_upload_of_two_text_variants_reads_like_two_uploads(client, make_case, carrier, numbers, extra):
    # Review of ec995dc, medium 1: whatever the carrier and whether a real number is written, the
    # later file's rows apart only in text are held: 3 payments and 3 rows held (as main read them
    # without a number; with one, main had counted 6 across two tables whose summaries alone differ).
    later = _texts(numbers, extra=True) if extra else _table(
        [TEXT_HEAD, *([f"2026-03-01 1{index}:00:00", "SYN-PAY-A", "SYN-PAY-B", f"{index + 1}0.00", "CNY", number, "退款"]
                      for index, number in enumerate(numbers))], "csv")
    files = [("SYN-A.csv", _texts(numbers)), ("SYN-B.csv", later)]
    case_id = make_case(f"Synthetic text variants {carrier} {numbers!r} {extra}")
    _carry(client, case_id, carrier, files)
    # Rows with no real number and only another summary: nothing proves them one, each counts and is asked beside the
    # other, in every carrier. Beside a column more they are one payment by rule: only the numbered are held.
    expected, held = ((6, "120.00", [1, 1, 1]), 0) if not extra and not numbers[0] else (
        (3, "60.00", []), 3 if numbers[0].startswith("SYN") else 0)
    assert _paid(client, case_id) == expected
    assert _records(case_id).count(("unresolved", "conflicting_field")) == held
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == expected
    assert _records(restored) == _records(case_id)


# Review of ec995dc, high 2 (main #178): a row an earlier structure reading registered as other money
# is held under the reading-history reason; an archive or directory's held row carries the archive
# basis, so the case restores from its own package (formerly 400 "自动表格历史冲突标记无效").
@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
def test_a_reading_history_hold_restores_from_its_own_package(client, database, make_case, monkeypatch, carrier):
    import io
    import json
    import zipfile
    from decimal import Decimal
    from app import table_import
    from test_table_structure_reading import committed, lines, records
    from test_total_line_and_grouped_rows import HEAD as SPENT_HEAD, SPENT
    payload = lines(SPENT_HEAD, *SPENT)
    case = make_case(f"Synthetic reading history {carrier}")

    def upload():
        base = f"/api/v1/cases/{case}/imports"
        if carrier == "directory":
            response = client.post(base + "/directory/preview", files=[("files", ("spent.csv", payload))])
        elif carrier == "zip":
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as target:
                target.writestr("spent.csv", payload)
            response = client.post(base + "/preview", files={"file": ("spent.zip", stream.getvalue())})
        else:
            response = client.post(base + "/preview", files={"file": ("spent.csv", payload)})
        assert response.status_code == 200, response.text
        view = response.json()
        committed(client, case, view)
        return records(client, case, view)

    with monkeypatch.context() as former:
        # The earlier reading read 2.81 as 2.80 and recorded table-structure-reading-v1.
        real = table_import._amount_field

        def read(row, candidates, name, issues):
            value = real(row, candidates, name, issues)
            return Decimal("2.80") if name == "amount" and value == Decimal("2.81") else value
        former.setattr(table_import, "_amount_field", read)
        upload()
    database.x("update import_sources set readings_json=? where case_id=?",
               [json.dumps({"table_structure": "table-structure-reading-v1"}), case])
    again = upload()
    assert [(record["source_row"], record["disposition"]) for record in again] == [(2, "duplicate"), (3, "unresolved")]
    _, restored = export_import(client, case)
    assert client.get(f"/api/v1/cases/{restored}/stats").json()["flows"] == 2


# Review of e90e99eb (medium): one file with two rows under one number apart only in their summary
# (货款, 退款), in a table without an own account, is two payments by D3 and, as they share their own number, asked
# (money-contract, same-side v13). Uploading the same file again, in any carrier, or after a package round trip,
# finds each row's own registered row: two duplicates, nothing held. So does one archive holding the file and its
# byte copy (formerly every row was held as conflicting_field).
def _same_number_two_texts():
    return _table([TEXT_HEAD, ["2026-03-01 10:00:00", "SYN-PAY-A", "SYN-PAY-B", "100.00", "CNY", "SYN-000009", "货款"],
                   ["2026-03-01 10:00:00", "SYN-PAY-A", "SYN-PAY-B", "100.00", "CNY", "SYN-000009", "退款"]], "csv")


@pytest.mark.parametrize("carrier", ["table", "zip-each", "zip-one", "directory"])
def test_a_file_of_one_number_and_two_texts_uploaded_again_is_its_own_duplicate(client, make_case, carrier):
    blob = _same_number_two_texts()
    case_id = make_case(f"Synthetic one number two texts {carrier}")
    _carry(client, case_id, carrier, [("SYN-F.csv", blob)])
    assert _paid(client, case_id) == (2, "200.00", [1])
    # The directory entry refuses the same original twice (evidence_context_overlap): it comes again alone.
    again = "table" if carrier == "directory" else carrier
    _carry(client, case_id, again, [("SYN-F-again.csv", blob)])
    assert _paid(client, case_id) == (2, "200.00", [1])
    assert ("unresolved", "conflicting_field") not in _records(case_id)
    assert _records(case_id).count(("duplicate", "transaction_valid")) == 2
    _, restored = export_import(client, case_id)
    _carry(client, restored, again, [("SYN-F-third.csv", blob)])
    assert _paid(client, restored) == (2, "200.00", [1])
    assert ("unresolved", "conflicting_field") not in _records(restored)


@pytest.mark.parametrize("carrier", ["zip-one", "directory"])
def test_one_container_of_a_file_and_its_copy_reads_the_copy_as_duplicates(client, make_case, carrier):
    blob = _same_number_two_texts()
    case_id = make_case(f"Synthetic file and copy {carrier}")
    _carry(client, case_id, carrier, [("SYN-F.csv", blob), ("SYN-F-copy.csv", blob)])
    assert _paid(client, case_id) == (2, "200.00", [1])
    assert ("unresolved", "conflicting_field") not in _records(case_id)
