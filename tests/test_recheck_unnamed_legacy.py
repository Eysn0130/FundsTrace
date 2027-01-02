"""Review of df74368, H1: unnamed cells of a member a former build completed unread.

From 99d0198 to 27b3468 ``_capture_numbers`` marked a table without number
columns complete without reading its rows, so a blank heading's text was
never stored. df74368 read such a member as "no unnamed text" and merged
silently. Now a member whose unnamed cells were not read states unknown text:
the retained original decides at import, and beside known text it may be any
text (possible, a dot), never the same; after a package (no originals, no
receipt) it stays unknown. Every row is synthetic.

The former database is made by importing with this build and then putting
back what 99d0198 persisted, table by table and column by column (99d0198
``app/db.py``): ``source_number_members`` (case_id, source_id, member_path)
lists the member; ``source_number_cells`` (case_id, source_id, member_path,
source_row, header_row, header_width, column_index, heading, literal, kind)
holds no cell of it; ``source_number_unnamed`` did not exist; and
``same_side_state`` (case_id, policy, numbers_version) records
``same-side-pending-v4`` and numbers version ``2``; ``import_sources`` records
no readings (``readings_json``, format 10, came later).
"""
import pytest

from package_formats import uncelled
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _table
from test_mirror_pending_groups import export_import, package_meta
from test_recheck_carriers import _paid
from test_same_side_pending import _upload, _withdraw

OTHER_ROW = ["2026-03-04 10:00:00", *PAYMENT_ROW[1:3], "70.00", *PAYMENT_ROW[4:]]
JAN = ("SYN-jan.csv", _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "x"]], "csv"))
# U2: another export of the same payment without the unnamed column.
PJ = ("SYN-pj.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
assert PJ[1] != JAN[1]
# U1: the same payment with the same unnamed text, and another payment.
JANFEB = ("SYN-janfeb.csv", _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "x"], [*OTHER_ROW, "y"]], "csv"))
# What a new database counts (df74368 too): U2 two payments and a dot, U1 the same payment once.
NEW = {"U2": (PJ, (2, "200.00", [1])), "U1": (JANFEB, (2, "170.00", []))}


def _as_former_build(database, case_id):
    database.x("delete from source_number_cells where case_id=? and kind='unnamed'", [case_id])
    if database.q_raw("select count(*) n from information_schema.tables where table_name='source_number_unnamed'")[0]["n"]:
        database.x("delete from source_number_unnamed where case_id=?", [case_id])
    # 99d0198 recorded no session-level readings (format 10's readings_json came later).
    if database.q_raw("""select count(*) n from information_schema.columns
                         where table_name='import_sources' and column_name='readings_json'""")[0]["n"]:
        database.x("update import_sources set readings_json=null where case_id=?", [case_id])
    database.x("""insert into same_side_state(case_id,policy,numbers_version) values (?,'same-side-pending-v4','2')
                  on conflict(case_id) do update set policy=excluded.policy,numbers_version=excluded.numbers_version""",
               [case_id])


def _open_on_this_build():
    """The startup of this build over the former database (``same_side_pairs.ensure``)."""
    from app import same_side_pairs
    same_side_pairs.ensure()


@pytest.mark.parametrize("case", sorted(NEW))
def test_a_new_database_counts_the_unnamed_text(client, make_case, case):
    case_id = make_case(f"Synthetic new {case}")
    later, expected = NEW[case]
    _upload(client, case_id, *JAN)
    _upload(client, case_id, *later)
    assert _paid(client, case_id) == expected


@pytest.mark.parametrize("case", sorted(NEW))
def test_a_former_database_reads_the_retained_original_and_never_merges_unseen(client, database, make_case, case):
    """df74368: U2 one payment, no dot (merged unseen); U1 three payments and a dot."""
    case_id = make_case(f"Synthetic former {case}")
    later, expected = NEW[case]
    _upload(client, case_id, *JAN)
    _as_former_build(database, case_id)
    _open_on_this_build()
    _upload(client, case_id, *later)
    assert _paid(client, case_id) == expected


@pytest.mark.parametrize("case", sorted(NEW))
def test_a_former_source_withdrawn_and_added_again_reads_as_new(client, database, make_case, case):
    case_id = make_case(f"Synthetic former again {case}")
    later, expected = NEW[case]
    first = _upload(client, case_id, *JAN)
    _as_former_build(database, case_id)
    _open_on_this_build()
    _upload(client, case_id, *later)
    _withdraw(client, case_id, first)
    _upload(client, case_id, *JAN)
    assert _paid(client, case_id) == expected


@pytest.mark.parametrize("case,expected", [("U2", (3, "300.00", [1])), ("U1", (4, "370.00", [1]))])
def test_a_former_package_keeps_the_unnamed_text_unknown(client, database, make_case, case, expected):
    """A package of the former build carries neither the originals nor the receipt: the unnamed text
    of its member stays unknown, so a later row is counted on its own and pending beside it, never
    merged unseen (df74368: U2 one payment, no dot)."""
    case_id = make_case(f"Synthetic former package {case}")
    later, _ = NEW[case]
    _upload(client, case_id, *JAN)
    # Another table of the case states a number of its own, so the package carries the number cells
    # and the complete members (format 9), as the reviewer's package did.
    _upload(client, case_id, "SYN-numbered.csv", _table([[*PAYMENT_HEAD, "支付唯一编号"],
                                                          ["2026-03-05 08:00:00", *PAYMENT_ROW[1:], "SYN-P9"]], "csv"))
    _as_former_build(database, case_id)
    _open_on_this_build()
    content, restored = export_import(client, case_id)
    meta, names = package_meta(content)
    assert uncelled(meta)[0] == 9 and "source_number_members.parquet" in names
    _upload(client, restored, *later)
    assert _paid(client, restored) == expected
