"""Codex recheck of main 99d0198: carriers and originals (items 3, 5, 6 and 11).

Ruling 2026-12-04: a result never depends on the import order, the carrier
(single table, ZIP member, directory entry), a withdrawal and re-upload, or a
case package round trip. Every case is synthetic: one payer, one payee, the
same second, CNY 100 per row.
"""
import io
import zipfile

import pytest

from earlier_program import earlier_program
from test_folder_evidence import accepted
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _flows, _table
from test_mirror_pending_groups import export_import
from test_same_side_pending import _state, _upload

LISTED_HEAD = [*PAYMENT_HEAD, "支付唯一编号", "行号"]
# One list: one number on two rows told apart by their row ordinal alone (two
# payments of the list, a same-side pair left to the user).
LISTED = _table([LISTED_HEAD, [*PAYMENT_ROW, "SYN-Z1", "1"], [*PAYMENT_ROW, "SYN-Z1", "2"]], "csv")


def _zip(members):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, blob in members:
            archive.writestr(name, blob)
    return out.getvalue()


def _paid(client, case_id):
    """(payments, CNY total, pending groups' pair counts) on a canvas of every flow."""
    if not _flows(client, case_id):
        return 0, None, []
    count, total, _, pending = _state(client, case_id)
    return count, total, [len(group) for group in pending]


# Items 6 and 11: one payment's time with an explicit offset, written with T in
# one file and a space in the other, the same number, row ordinals 1 and 3. A
# respelled time is one reading only for a copy; the ordinals differ, so the
# later row is held for review (100, nothing added, nothing reused).
def _respelled(ordinal, separator):
    stamp = "2026-11-28" + separator + "09:33:21+08:00"
    return _table([LISTED_HEAD, [stamp, *PAYMENT_ROW[1:], "SYN-100", ordinal]], "csv")


T_FILE, SPACE_FILE = ("SYN-T.csv", _respelled("1", "T")), ("SYN-S.csv", _respelled("3", " "))


def _dispositions(client, case_id, upload):
    view, _ = upload
    response = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records")
    assert response.status_code == 200, response.text
    return [item["disposition"] for item in response.json()["items"]]


def _put(client, case_id, carrier, name, blob):
    if carrier == "zip":
        return _upload(client, case_id, name.replace(".csv", ".zip"), _zip([(name, blob)]))
    return _upload(client, case_id, name, blob)


@pytest.mark.parametrize("packaged", [False, True], ids=["directly", "after-a-package"])
@pytest.mark.parametrize("first,second", [(T_FILE, SPACE_FILE), (SPACE_FILE, T_FILE)], ids=["t-first", "space-first"])
def test_a_respelled_row_with_another_ordinal_is_held_whether_or_not_the_first_original_is_readable(
        client, make_case, first, second, packaged):
    """Item 6. On 99d0198, after a package the first file's original is gone: the comparison of the other
    cells came back empty and the later row became a duplicate source of the payment. Unknown is never
    the same: held, as when the original is read."""
    case_id = make_case()
    _upload(client, case_id, *first)
    if packaged:
        _, case_id = export_import(client, case_id)
    later = _upload(client, case_id, *second)
    assert (_paid(client, case_id), _dispositions(client, case_id, later)) == ((1, "100.00", []), ["unresolved"])


@pytest.mark.parametrize("carriers", [("table", "zip"), ("zip", "table")], ids=["table-first", "zip-first"])
def test_a_table_and_a_single_member_zip_meet_alike_in_either_order(client, make_case, carriers):
    """Item 6. On 99d0198 a table then a ZIP read 200 with a dot, a ZIP then a table 100 with the later
    row held. The respelled rule decides both: 100, the later row held."""
    case_id = make_case()
    _put(client, case_id, carriers[0], *T_FILE)
    later = _put(client, case_id, carriers[1], *SPACE_FILE)
    assert (_paid(client, case_id), _dispositions(client, case_id, later)) == ((1, "100.00", []), ["unresolved"])


NUMBERED_HEAD = [*PAYMENT_HEAD, "支付唯一编号"]


def _numbered(number):
    return _table([NUMBERED_HEAD, [*PAYMENT_ROW, number]], "csv")


def _restored_as_format_six(client, case_id):
    """The case through a package as a client before format 8 wrote it: no number cells, no originals."""
    from test_public_csv_support import as_prior_format, package_bytes, package_members
    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200
    members = as_prior_format(package_members(package.content), 6)
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package_bytes(members))})
    assert restored.status_code == 200, restored.text
    return restored.json()["case_id"]


@pytest.mark.parametrize("packaged", [False, True], ids=["directly", "after-a-format-6-package"])
def test_a_supplement_after_an_old_package_is_counted_and_left_to_the_user(client, make_case, packaged):
    """Item 11. SYN-1-23, then SYN123 (may be one number): 200 and a pending pair. On 99d0198, after a
    format-6 package (which carries neither originals nor number cells) the supplement ended silently at
    100: nothing new, nothing duplicate. Unknown registered numbers are not "no number": nothing can be
    compared, so the supplement is held under overlap_number_unknown, never silent and never booked
    (coordinator ruling on 5781676, as an archive or a directory holds it, hotfix #162)."""
    from app.services import import_posting_overlap
    case_id = make_case()
    _upload(client, case_id, "SYN-A.csv", _numbered("SYN-1-23"))
    if packaged:
        case_id = _restored_as_format_six(client, case_id)
    view, receipt = _upload(client, case_id, "SYN-B.csv", _numbered("SYN123"))
    if not packaged:
        assert (receipt["ok"], receipt["rows_dup"]) == (1, 0)
        assert _paid(client, case_id) == (2, "200.00", [1])
        return
    assert (receipt["ok"], receipt["rows_dup"]) == (0, 0)
    assert _paid(client, case_id) == (1, "100.00", [])
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [(record["disposition"], record["reason_code"]) for record in records] == [
        ("unresolved", import_posting_overlap.NUMBER_UNKNOWN_REASON)]


# Item 5: a source read through its originals (direct CSV v179, bank 39-column
# workbook v181, trial table v95) holds one payment; a plain table holds two
# payments of the same facts under two different numbers (SYN-D11, SYN-D22).
def _special_pair(kind, variant):
    """``(the special file, the plain file)``, built from the 1:1 fixtures of test_same_side_pending."""
    import openpyxl
    from test_same_side_pending import _by_original
    special, single = _by_original("direct" if kind == "direct" else "bank39", "same")
    if kind == "direct":
        head, row = single[1].decode().splitlines()
        plain = ("SYN-plain.csv", (head + "\n" + row + "SYN-D11\n" + row + "SYN-D22\n").encode())
        return ("SYN-special.csv", special[1]), plain
    book = openpyxl.load_workbook(io.BytesIO(single[1]))
    sheet = book.active
    column = list(sheet.values)[0].index("日志号") + 1
    sheet.cell(2, column, "SYN-L1" if variant == "one-matches" else "SYN-D11")
    copy = list(list(sheet.values)[1])
    copy[column - 1] = "SYN-D22"
    sheet.append(copy)
    for line in sheet.iter_rows():
        for cell in line:
            cell.number_format = "@"
    out = io.BytesIO()
    book.save(out)
    return ("SYN-special.xlsx", special[1]), ("SYN-plain.xlsx", out.getvalue())


def _load_special(client, case_id, kind, special, monkeypatch):
    if kind != "trial":
        return _upload(client, case_id, *special)
    from test_automatic_table_import import complete, preview
    with monkeypatch.context() as patch:
        patch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
        view = preview(client, case_id, special[1], "SYN-trial.xlsx")
        assert view["table_summary"]["profile"] == "funds-trace-table-v95"
        assert complete(client, case_id, view)["stage"] == "done"


@pytest.mark.parametrize("kind,variant,payments", [
    ("direct", "different", 3), ("bank39", "different", 2), ("bank39", "one-matches", 1),
    ("trial", "different", 2), ("trial", "one-matches", 1)])
def test_a_special_table_beside_two_plain_payments_counts_alike_in_either_order(client, make_case, monkeypatch, kind,
                                                                                variant, payments):
    """On 99d0198: v179 300 or 200, v181 and v95 100 or 200, by order. The special table's comparison of
    originals only proves its own rows copies of registered rows; otherwise numbers decide as for any table:
    a different or possibly different one is a payment of its own. The rows of the workbooks share the transaction
    number, the balance and the second. Within one file a journal number that differs makes no second payment; between
    two files it does, and is asked (row 2 of the decision table in ``docs/money-contract.md``), unless one of the
    file's own prints of the payment writes the same one."""
    if kind == "bank39":  # v181 is an earlier program's reading
        earlier_program(monkeypatch)
    counts = []
    for special_first in (True, False):
        case_id = make_case(f"Synthetic special {kind} {variant} {special_first}")
        special, plain = _special_pair(kind, variant)
        steps = [lambda: _load_special(client, case_id, kind, special, monkeypatch), lambda: _upload(client, case_id, *plain)]
        for step in steps if special_first else steps[::-1]:
            step()
        counts.append(_paid(client, case_id))
    assert [count[:2] for count in counts] == [(payments, f"{payments}00.00")] * 2
    if variant == "one-matches":
        assert [count[2] for count in counts] == [[]] * 2
    elif kind != "direct":
        assert all(count[2] for count in counts), counts
