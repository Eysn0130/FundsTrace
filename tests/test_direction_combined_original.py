"""A direction dot shows its physical identifiers without treating a joined card as an alias."""
import json
import os
import subprocess
from io import BytesIO

from openpyxl import Workbook
import pytest

from test_bank_own_mixed import CARD
from test_cross_source_support import cold_reopen
from test_direction_account_reading import OWN, _readings
from test_direction_cell_display import _check, _pages, _row
from test_flag_inverted_dots import HEADING, _dots, _graph, _graph_edges, _import, _lines, _observations


def _book(extra, *, text=False, peer=False, swap=False, second=CARD):
    book = Workbook()
    sheet = book.active
    cells = second if isinstance(second, list) else [second] if extra else []
    headers = HEADING.strip().split(",") + [extra] * len(cells)
    if swap:
        headers[4], headers[6] = headers[6], headers[4]
    sheet.append(headers)
    for n, line in enumerate(_lines(), 2):
        row = line.split(",") + cells
        row[4] = "0000123" if text else 123
        if peer:
            row[5] = 500 + n
        if swap:
            row[4], row[6] = row[6], row[4]
        sheet.append(row)
        if not text:
            sheet.cell(n, 7 if swap else 5).number_format = "0000000"
        if peer:
            sheet.cell(n, 6).number_format = "00000000"
        if isinstance(second, int):
            sheet.cell(n, 7).number_format = "00000000"
    out = BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


@pytest.mark.parametrize("extra,text,peer,swap", [
    ("交易账卡号", False, False, False),
    ("交易账卡号", True, False, False),
    ("", False, False, False),
    ("交易卡号", False, False, False),
    ("交易账卡号", False, True, True),
], ids=["combined", "plain", "padding", "card", "swapped-and-peer"])
def test_direction_original_keeps_the_account_mask_on_its_own_column(
        client, database, make_case, extra, text, peer, swap):
    case = make_case()
    view, job = _import(client, case, "ledger.xlsx", _book(extra, text=text, peer=peer, swap=swap))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 23, "flag_contrary_to_balance_chain": 3}
    assert job["result"]["ok"] == 23
    cold_reopen(database)
    assert len(_observations(client, case)) == 23
    _graph_edges(client, case)
    dots = _dots(_graph(client, case))
    assert len(dots) == 3
    entries = []
    for n in (2, 12, 13):
        other = f"{500 + n:08}" if peer else f"SYN-P{n - 2}"
        source, target = (other, "0000123") if n == 13 else ("0000123", other)
        [locator] = dots[source, target]["records"]
        assert locator["source_row"] == n
        page = client.get(locator["review_url"]).raise_for_status().json()
        entry = dict(workspace=dict(context=dict(caseId=case), source=source, target=target),
                     locator=locator, page=page)
        entries.append(entry)
        item = _row(entry)
        assert item["flow_id"] is None and item["disposition"] == "unresolved"
        assert item["original"][6 if swap else 4]["value"] == ("0000123" if text else "123")
        if extra:
            assert item["original"][4 if swap else 6]["value"] == CARD
            own_card = json.loads(item["details"]["source_ledger_evidence"])["own_card"]
            assert own_card == (CARD if extra == "交易卡号" else "")
        expected = {} if text else {7 if swap else 5: OWN}
        if peer:
            expected[6] = dict(field="counter_account", number_format="00000000", value=other)
        assert _readings(item) == expected
    assert _check(entries) == [_row(entry)["original"] for entry in entries]
    if extra == "交易账卡号":
        for table in ("card_account_bindings", "flow_source_cards"):
            assert not database.q_raw(f"select 1 from {table} where case_id=?", [case])
    if extra and not text:
        subprocess.run(["node", "tests/direction_combined_original.mjs"], input=json.dumps(entries[0]),
                       text=True, check=True, timeout=15)
    if swap:
        client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                      params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
        cold_reopen(database)
        assert not _observations(client, case) and not _dots(_graph(client, case))
        first = entries[0]
        first["page"] = client.get(first["locator"]["review_url"]).raise_for_status().json()
        assert not _readings(_row(first)) and "direction_self_cells" not in _row(first)["details"]
        assert _check([first]) == [None]


@pytest.mark.parametrize("heading,second", [("交易账卡号", "0000123"), ("交易卡号", 456)])
def test_original_keeps_the_second_identifier_separate(client, make_case, heading, second):
    # A joined value that is an account must corroborate the independent key.
    # A separately labelled card with its own mask must never lend that mask.
    pages = _pages(client, make_case(), "roles.xlsx", _book(heading, second=second))
    item = _row(pages[1])
    assert item["original"][6]["value"] == str(second)
    assert _readings(item) == {5: OWN}
    assert _check(pages) == [_row(entry)["original"] for entry in pages]
    item["original"][6]["value"] = "0000124"
    assert _check([pages[1]]) == [None]


def test_combined_direction_needs_active_registration_and_exact_identity_cells(client, make_case, database):
    case = make_case()
    entries = _pages(client, case, "both.xlsx", _book("交易账卡号", peer=True))
    first = entries[0]
    graph = _graph(client, case, scope="visible", visible_accounts=["0000123", "00000502"],
                   visible_edges=[{"source": "0000123", "target": "00000502"}])
    [edge] = graph["edges"]
    fixture = dict(case_id=case, canvas_id=0, edge=edge, pages=[first["page"]],
                   analysis_revision=graph["analysis_revision"], membership_digest=graph["membership_digest"])
    run = subprocess.run(["node", "--test", "--test-name-pattern=direction original refuses mismatched bindings",
                          "tests/edge_workspace_harness.mjs"], capture_output=True, text=True, timeout=15,
                         env={**os.environ, "FT_DIRECTION_ORIGINAL": json.dumps(fixture)})
    assert run.returncode == 0 and "direction original refuses" in run.stdout, run.stdout + run.stderr

    source = first["locator"]["source_id"]
    for entry, change in zip(entries, ["joined_value='5555555555554444'", "joined_shape='account'", "joined_column=5"]):
        locator = entry["locator"]
        database.x(f"update import_identity_cells set {change} where source_id=? and side='self' and record_no=?",
                   [source, locator["record_no"]])
        entry["page"] = client.get(locator["review_url"]).raise_for_status().json()
        assert set(_readings(_row(entry))) == {6}
    assert _check(entries) == [None] * 3


@pytest.mark.parametrize("joined", [["0000000"], ["-"], [CARD, CARD], [CARD, "-"]])
def test_placeholder_and_repeated_joined_cells_keep_their_own_original(client, make_case, joined):
    pages = _pages(client, make_case(), "joined.xlsx", _book("交易账卡号", second=joined))
    assert _check(pages) == [_row(entry)["original"] for entry in pages]
    for entry in pages:
        item = _row(entry)
        assert _readings(item) == {5: OWN}
        assert [cell["value"] for cell in item["original"][6:]] == joined
        assert json.loads(item["details"]["source_ledger_evidence"])["own_card"] == ""
    subprocess.run(["node", "tests/direction_combined_original.mjs"], input=json.dumps(pages[0]),
                   text=True, check=True, timeout=15)
    _row(pages[1])["original"][-1]["header"] = "交易账卡号 [列5]"
    assert _check([pages[1]]) == [None]
