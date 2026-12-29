"""Ruling D3 on every route (coordinator, 2026-12-04, item 3): no rule depends on the route or carrier.

Fact-equal rows of one file are two payments unless they share the record's
own number or a balance proves a reprint, whether the file comes through the
v1 import, the legacy /api/import/* routes, a ZIP, the directory entry, or is
read through its originals (direct CSV v179, bank 39-column workbook v181).
Every file is synthetic: one payer, one payee, the same second, 50, 50 and 30.
"""
import io
import time
from decimal import Decimal

import pytest
from openpyxl import Workbook

from earlier_program import earlier_program
from test_folder_evidence import accepted
from test_identity_dedup_p0 import _flows
from test_recheck_carriers import _zip
from test_same_side_pending import BANK39_VALUES, _upload

AMOUNTS = ("50.00", "50.00", "30.00")
PLAIN = ("交易时间,付款方账号,收款方账号,交易金额,交易币种\n" + "".join(
    f"2026-03-04 09:10:11,SYN-PAY-A,SYN-PAY-B,{amount},CNY\n" for amount in AMOUNTS)).encode()
# A direct-read CSV (v179): the original headings only, one short row.
DIRECT = ("交易时间,付款方账号,收款方账号,原币金额,货币名称\n" + "".join(
    f"2026-03-04 09:10:11,0000100000001,0000200000002,{amount},人民币\n" for amount in AMOUNTS)
    + "2026-03-05 09:10:11,0000100000001\n").encode()


def _bank39(creator="SYN", **changes):
    """A bank 39-column workbook (v181) of the three rows; ``creator`` changes its bytes, not its cells."""
    from app import table_import
    columns = sorted(table_import.BANK_FEEDBACK_39_COLUMNS)
    book = Workbook()
    book.properties.creator = creator
    sheet = book.active
    sheet.append(columns)
    for amount in AMOUNTS:
        values = dict(BANK39_VALUES, **changes, 交易金额=amount)
        sheet.append([values.get(name, "") for name in columns])
    for line in sheet.iter_rows():
        for cell in line:
            cell.number_format = "@"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# No number of the record's own and no balance: the rows prove nothing.
BANK39_BARE = _bank39(交易流水号="", 日志号="", 交易余额="")
# The record's own numbers (交易流水号, 日志号) and one balance: the two 50 rows are one payment.
BANK39_NUMBERED = _bank39()


def _legacy(client, case_id, name, blob):
    """The legacy preview, commit and progress routes; the preview names the case, so a case that already
    holds comparable rows is read before the commit (a preview without one ends such a commit with
    ``preview_history_changed``, on 8fd8bad as well)."""
    view = client.post("/api/import/preview", params={"case_id": case_id}, files={"file": (name, blob)})
    assert view.status_code == 200, view.text
    body = view.json()
    started = client.post("/api/import/commit", json={"import_id": body["import_id"], "mode": body["mode"],
                                                      "mapping": body["mapping"], "case_id": case_id, "mark_accounts": ""})
    assert started.status_code == 200, started.text
    deadline = time.monotonic() + 30
    while (job := client.get("/api/import/progress", params={"import_id": body["import_id"], "case_id": case_id}
                             ).json())["stage"] not in ("done", "error") and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    return job["result"]


ROUTES = {
    "v1": lambda client, case_id, name, blob: _upload(client, case_id, name, blob),
    "legacy": _legacy,
    "zip": lambda client, case_id, name, blob: _upload(client, case_id, "SYN-carrier.zip", _zip([(name, blob)])),
    "directory": lambda client, case_id, name, blob: accepted(client, case_id, [(name, blob)], scope_bank=None),
}


def _paid(client, case_id):
    items = _flows(client, case_id)
    return len(items), format(sum((Decimal(item["amount"]) for item in items), Decimal("0")), ".2f")


def _profiles(database, case_id):
    return sorted({row["parser_version"] for row in database.q_raw(
        "select parser_version from import_sources where case_id=?", [case_id])})


# Each file through the routes that read it as the same table. On 8fd8bad the
# legacy route, the direct CSV and the bank workbook folded the two 50 rows
# (2 payments, 80); only the v1 single table and the archives counted 130.
# Not here, as they read the file otherwise (reported, not D3): the direct CSV
# through legacy, a ZIP or the directory entry (no direct profile: 0 rows); the
# bank workbook in a ZIP (refused) or the directory entry (its originals are
# not read there, so fact-equal rows are held, as on 8fd8bad).
EQUIVALENT = {
    "plain": ("SYN-plain.csv", PLAIN, ("v1", "legacy", "zip", "directory"), (3, "130.00")),
    "direct": ("SYN-direct.csv", DIRECT, ("v1",), (3, "130.00")),
    "bank39-bare": ("SYN-bank.xlsx", BANK39_BARE, ("v1", "legacy"), (3, "130.00")),
    "bank39-numbered": ("SYN-bank.xlsx", BANK39_NUMBERED, ("v1", "legacy"), (2, "80.00")),
}


@pytest.mark.parametrize("kind", sorted(EQUIVALENT))
def test_the_same_file_counts_alike_through_every_route(client, make_case, kind):
    """Route equivalence: one count per file whatever the route; uploading it again adds nothing."""
    name, blob, routes, expected = EQUIVALENT[kind]
    counts = {}
    for route in routes:
        case_id = make_case(f"Synthetic {kind} {route}")
        ROUTES[route](client, case_id, name, blob)
        first = _paid(client, case_id)
        ROUTES[route](client, case_id, name, blob)
        counts[route] = (first, _paid(client, case_id))
    assert counts == {route: (expected, expected) for route in routes}


def test_the_legacy_route_counts_two_equal_rows_as_two_payments(client, make_case, database):
    """On 8fd8bad: 2 payments, 80 (the legacy surface skipped the duplicate reading)."""
    case_id = make_case("Synthetic legacy")
    result = _legacy(client, case_id, "SYN-plain.csv", PLAIN)
    assert (result["ok"], result["rows_dup"]) == (3, 0)
    assert _profiles(database, case_id) == ["funds-trace-table-v69"]
    assert _paid(client, case_id) == (3, "130.00")


def test_two_overlapping_files_align_as_multisets_through_the_legacy_route(client, make_case):
    """The cross-file rule of D3 holds on the legacy route too: 50, 50, 30 and 50, 50, 70 are four payments."""
    other = PLAIN.replace(b"30.00", b"70.00")
    for order in ((PLAIN, other), (other, PLAIN)):
        case_id = make_case(f"Synthetic legacy multiset {order[0] == PLAIN}")
        for index, blob in enumerate(order):
            _legacy(client, case_id, f"SYN-{index}.csv", blob)
        assert _paid(client, case_id) == (4, "200.00")


@pytest.mark.parametrize("kind", ["direct", "bank39"])
def test_a_table_read_through_its_originals_counts_two_equal_rows_as_two_payments(
        client, make_case, database, monkeypatch, kind):
    """On 8fd8bad: 2 payments, 80 (the writer folded rows equal cell for cell). Its own rule still decides
    how it meets registered rows: the same bytes again replay each row, and another export of the same
    rows (other bytes) is a copy, row for row, so neither adds a payment."""
    if kind in ("direct", "bank39"):  # v179 and v181 are an earlier program's readings
        earlier_program(monkeypatch)
    name, blob, profile = (("SYN-direct.csv", DIRECT, "funds-trace-table-v179") if kind == "direct" else
                           ("SYN-bank.xlsx", BANK39_BARE, "funds-trace-table-v181"))
    case_id = make_case(f"Synthetic originals {kind}")
    _, first = _upload(client, case_id, name, blob)
    assert (first["ok"], first["rows_dup"]) == (3, 0)
    assert _profiles(database, case_id) == [profile]
    _, again = _upload(client, case_id, name, blob)
    assert (again["ok"], again["rows_dup"]) == (0, 3)
    copy = (DIRECT.replace(b"\n2026-03-05", b"\n\n2026-03-05") if kind == "direct"
            else _bank39("SYN-copy", 交易流水号="", 日志号="", 交易余额=""))
    assert copy != blob
    _, copied = _upload(client, case_id, name, copy)
    assert (copied["ok"], copied["rows_dup"]) == (0, 3)
    assert _paid(client, case_id) == (3, "130.00")


def test_a_bank_workbook_under_its_own_numbers_keeps_one_payment(client, make_case):
    """Control (held on 8fd8bad too): the two 50 rows state the record's own numbers and one balance."""
    case_id = make_case("Synthetic bank numbered")
    _, first = _upload(client, case_id, "SYN-bank.xlsx", BANK39_NUMBERED)
    assert (first["ok"], first["rows_dup"]) == (2, 1)
    assert _paid(client, case_id) == (2, "80.00")
