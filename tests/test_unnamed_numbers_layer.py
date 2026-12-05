"""The unnamed_numbers package layer (coordinator ruling on 65df11d).

A package carries the cells no heading names and the members whose such
cells were read in their own layer (format 11, beside the same-side layer),
so a restored case reads a later import exactly as the case did: no extra
dot, no extra payment. Declared, both tables come; undeclared, none. A
package without the layer (a former build's) restores members whose unnamed
text is unknown (tests/test_recheck_unnamed_legacy.py). Every row is
synthetic.
"""
import json

import pytest

from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _table
from test_mirror_pending_groups import export_import, package_meta
from test_public_csv_support import package_bytes, package_members
from test_recheck_carriers import _paid
from test_same_side_pending import _upload

OTHER_ROW = ["2026-03-04 10:00:00", *PAYMENT_ROW[1:3], "70.00", *PAYMENT_ROW[4:]]
PLAIN = ("SYN-jan.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
UNNAMED = ("SYN-jan.csv", _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "x"]], "csv"))
NUMBERED = ("SYN-numbered.csv", _table([[*PAYMENT_HEAD, "支付唯一编号"], ["2026-03-05 08:00:00", *PAYMENT_ROW[1:], "SYN-P9"]], "csv"))
LATER = {
    # Another export of the same payment (other bytes: CRLF line ends), no number, no unnamed column.
    "same-facts-no-number": ("SYN-pj.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv").replace(b"\n", b"\r\n")),
    "same-unnamed-text": ("SYN-janfeb.csv", _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "x"], [*OTHER_ROW, "y"]], "csv")),
    "other-unnamed-text": ("SYN-janfeb.csv", _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "z"], [*OTHER_ROW, "y"]], "csv")),
}


CASES = [pytest.param(first, later, True, id=f"{label}-{later}-beside-a-numbered-table")
         for first, label in ((PLAIN, "no-unnamed-column"), (UNNAMED, "unnamed-column")) for later in sorted(LATER)]
CASES += [pytest.param(UNNAMED, later, False, id=f"unnamed-column-{later}-no-other-number") for later in sorted(LATER)]
# A case of plain tables alone states no number cell: its complete members travel only beside cells (main's
# package rule before this branch), so its restored copy reads its rows unread and counts another export of
# the same payment apart, with a dot. F67 (coordinator ruling on 1866aa1) carries the complete-member marks
# in a package layer of their own, on a branch after this one; until then a known limitation.
CASES += [pytest.param(PLAIN, "same-facts-no-number", False, id="plain-tables-alone", marks=pytest.mark.xfail(
    strict=True, reason="F67: plain tables alone carry no complete members in a package (main's rule)"))]


@pytest.mark.parametrize("first,later,numbered", CASES)
def test_a_later_import_reads_alike_in_the_case_and_after_its_package(client, make_case, first, later, numbered):
    """The same later file in the case and in its restored copy: the same payments, totals and dots."""
    original = make_case(f"Synthetic layer original {first[0]} {later} {numbered}")
    for name, blob in (first, NUMBERED) if numbered else (first,):
        _upload(client, original, name, blob)
    content, restored = export_import(client, original)
    for case_id in (original, restored):
        _upload(client, case_id, *LATER[later])
    assert _paid(client, restored) == _paid(client, original)
    meta, names = package_meta(content)
    assert "unnamed_numbers" in meta["layers"] and meta["format"] == 11
    assert {"source_number_unnamed.parquet", "source_number_unnamed_cells.parquet"} <= names


def _package(client, make_case):
    case_id = make_case("Synthetic layer package")
    for name, blob in (UNNAMED, NUMBERED):
        _upload(client, case_id, name, blob)
    return package_members(client.get(f"/api/cases/{case_id}/export").content)


def _restore(client, members):
    return client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package_bytes(members))})


def _declare(members, layers):
    meta = json.loads(members["meta.json"])
    meta["layers"] = layers
    members["meta.json"] = json.dumps(meta).encode()


@pytest.mark.parametrize("tamper", ["undeclared-but-carried", "declared-but-missing", "declared-one-table"])
def test_the_layer_is_carried_exactly_when_declared(client, make_case, tamper):
    members = _package(client, make_case)
    meta = json.loads(members["meta.json"])
    assert "unnamed_numbers" in meta["layers"]
    if tamper == "undeclared-but-carried":
        _declare(members, [layer for layer in meta["layers"] if layer != "unnamed_numbers"])
    elif tamper == "declared-but-missing":
        members.pop("source_number_unnamed.parquet")
        members.pop("source_number_unnamed_cells.parquet")
    else:
        members.pop("source_number_unnamed_cells.parquet")
    response = _restore(client, members)
    assert response.status_code == 400, response.text
    assert "无列名原格层" in response.text


def test_unnamed_headings_never_ride_the_same_side_number_cells(client, make_case):
    """Format 9's number cells keep their closed headings: an unnamed cell moved there is refused."""
    import duckdb
    import tempfile
    from pathlib import Path
    members = _package(client, make_case)
    with tempfile.TemporaryDirectory() as directory:
        cells, unnamed, target = (Path(directory) / name for name in ("cells.parquet", "unnamed.parquet", "out.parquet"))
        cells.write_bytes(members["source_number_cells.parquet"])
        unnamed.write_bytes(members["source_number_unnamed_cells.parquet"])
        with duckdb.connect() as con:
            con.execute(f"copy (select * from read_parquet('{cells}') union all select * from read_parquet('{unnamed}'))"
                        f" to '{target}' (format parquet)")
        members["source_number_cells.parquet"] = target.read_bytes()
    response = _restore(client, members)
    assert response.status_code == 400, response.text
    assert "同侧编号原格表头无效" in response.text
