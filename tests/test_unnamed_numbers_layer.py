"""The unnamed_numbers package layer (coordinator rulings on 65df11d and 1866aa1).

A restored case reads a later import exactly as the case did: the same
payments, totals, dots, rows per flow and receipt. A source whose readings
record the duplicate reading v6 states the unnamed text of its complete
members (stored cells, or none), so its package needs no layer for them; and
when the case has no number cell at all the restore marks those members
complete from the same reading (B1 of the review of 1866aa1: plain tables
alone once came back unread and counted another export of the same payment
apart). The layer carries what the reading cannot say: unnamed cells, and
read marks of sources recording no such reading. Declared, both tables come;
undeclared, none. A package without it from a former build restores members
whose unnamed text is unknown (tests/test_recheck_unnamed_legacy.py). Every
row is synthetic.
"""
import json

import pytest

from package_formats import uncelled
from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _table
from test_mirror_pending_groups import export_import, package_meta
from test_public_csv_support import package_bytes, package_members
from test_recheck_carriers import _paid
from test_same_side_pending import _state, _upload

OTHER_ROW = ["2026-03-04 10:00:00", *PAYMENT_ROW[1:3], "70.00", *PAYMENT_ROW[4:]]
UNNAMED = ("SYN-jan.csv", _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "x"]], "csv"))
NUMBERED = ("SYN-numbered.csv", _table([[*PAYMENT_HEAD, "支付唯一编号"], ["2026-03-05 08:00:00", *PAYMENT_ROW[1:], "SYN-P9"]], "csv"))


def _crlf(blob):
    return blob.replace(b"\n", b"\r\n")


# Four kinds of jan.csv, each with another export of the same row (the same text, other bytes) and an
# export whose text differs where the kind lets it: (jan, same text, other text, carries unnamed cells).
REMARKS = [*PAYMENT_HEAD, "备注", "备注"]
KINDS = {
    "no-number": (_table([PAYMENT_HEAD, PAYMENT_ROW], "csv"), None, False),
    # A transaction number the table maps (交易流水号 -> trade_no): no number cell is stored, so only the
    # reading says the member is complete (coordinator note on F68/F66).
    "transaction-number": (_table([[*PAYMENT_HEAD, "交易流水号"], [*PAYMENT_ROW, "SYN-T1"]], "csv"),
                           _table([[*PAYMENT_HEAD, "交易流水号"], [*PAYMENT_ROW, "SYN-T2"]], "csv"), False),
    "own-number": (_table([[*PAYMENT_HEAD, "支付唯一编号"], [*PAYMENT_ROW, "SYN-P1"]], "csv"),
                   _table([[*PAYMENT_HEAD, "支付唯一编号"], [*PAYMENT_ROW, "SYN-P2"]], "csv"), False),
    "unnamed-column": (_table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "x"]], "csv"),
                       _table([[*PAYMENT_HEAD, ""], [*PAYMENT_ROW, "z"]], "csv"), True),
    "repeated-heading": (_table([REMARKS, [*PAYMENT_ROW, "合成", "SYN-a"]], "csv"),
                         _table([REMARKS, [*PAYMENT_ROW, "合成", "SYN-z"]], "csv"), True),
}
MATRIX = [(kind, text) for kind in sorted(KINDS) for text in ("same", "other") if text == "same" or KINDS[kind][1]]


def _reading(client, case_id, name, blob):
    """(receipt ok and duplicate counts, payments, total, dots, rows of each flow) after one more file."""
    _, receipt = _upload(client, case_id, name, blob)
    count, total, rows, pending = _state(client, case_id)
    return (receipt["ok"], receipt["rows_dup"]), _paid(client, case_id), sorted(rows), pending


@pytest.mark.parametrize("kind,text", MATRIX, ids=[f"{kind}-{text}-text" for kind, text in MATRIX])
def test_a_later_file_reads_alike_in_the_case_and_after_its_package(client, make_case, kind, text):
    jan, other, unnamed = KINDS[kind]
    later = ("SYN-later.csv", _crlf(jan) if text == "same" else other)
    original = make_case(f"Synthetic round trip {kind} {text}")
    _upload(client, original, "SYN-jan.csv", jan)
    content, restored = export_import(client, original)
    meta, names = package_meta(content)
    # The layer only where unnamed cells are stored (B1): numbers alone, or no number, keep format 10.
    # Its format is 12 (11 is the trace_state layer, merged first).
    assert ("unnamed_numbers" in meta.get("layers", ())) == unnamed, meta
    assert uncelled(meta)[0] == (12 if unnamed else 10), meta
    if (kind, text) == ("repeated-heading", "same"):
        # Ruling 2026-12-09, 2: a row B1 would join by its numbers first proves its support cell for
        # cell where a text column could read otherwise (a 备注 read into the summary). The package
        # carries no original, and the stored number cells hold neither the registered headings nor
        # its other literals: the proof that decides in the case (the same header and cells, a copy)
        # lacks evidence, as do the column-set and shared-literal proofs; the row has no transaction
        # number either. After the round trip the other export is held (registered_original_unreadable),
        # never counted twice; in the case the original proves it a duplicate.
        from app.services import import_posting_overlap
        view, receipt = _upload(client, restored, *later)
        records = client.get(f"/api/v1/cases/{restored}/imports/{view['import_id']}/records").json()["items"]
        assert [(record["disposition"], record["reason_code"]) for record in records] == [
            ("unresolved", import_posting_overlap.UNREADABLE_REASON)]
        assert ((receipt["ok"], receipt["rows_dup"]), _paid(client, restored)) == ((0, 0), (1, "100.00", []))
        assert _reading(client, original, *later) == ((0, 1), (1, "100.00", []),
                                                      [(("SYN-jan.csv", 2), ("SYN-later.csv", 2))], [])
        return
    assert _reading(client, restored, *later) == _reading(client, original, *later)


@pytest.mark.parametrize("kind", ["no-number", "transaction-number"])
def test_a_case_of_plain_tables_alone_counts_another_export_once_after_its_package(client, make_case, kind):
    """B1 of the review of 1866aa1, exact values: the same row exported again (CRLF) adds nothing, in the
    case and in its restored copy (ad0732e: the copy counted it, 2 payments, 200, a dot; with a mapped
    transaction number the F68 hotfix holds it, overlap_number_unknown, where the case says duplicate)."""
    jan = KINDS[kind][0]
    original = make_case(f"Synthetic plain tables alone {kind}")
    _upload(client, original, "SYN-jan.csv", jan)
    _, restored = export_import(client, original)
    for case_id in (original, restored):
        _, receipt = _upload(client, case_id, "SYN-pj.csv", _crlf(jan))
        assert ((receipt["ok"], receipt["rows_dup"]), _paid(client, case_id)) == ((0, 1), (1, "100.00", []))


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
    from app import duckdb_engine
    import tempfile
    from pathlib import Path
    members = _package(client, make_case)
    with tempfile.TemporaryDirectory() as directory:
        cells, unnamed, target = (Path(directory) / name for name in ("cells.parquet", "unnamed.parquet", "out.parquet"))
        cells.write_bytes(members["source_number_cells.parquet"])
        unnamed.write_bytes(members["source_number_unnamed_cells.parquet"])
        with duckdb_engine.connect() as con:
            con.execute(f"copy (select * from read_parquet('{cells}') union all select * from read_parquet('{unnamed}'))"
                        f" to '{target}' (format parquet)")
        members["source_number_cells.parquet"] = target.read_bytes()
    response = _restore(client, members)
    assert response.status_code == 400, response.text
    assert "同侧编号原格表头无效" in response.text
