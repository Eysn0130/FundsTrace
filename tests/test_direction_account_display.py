"""The direction drawer keeps the raw Excel account and its verified reading together."""
from copy import deepcopy
import json
import os
import subprocess

from test_direction_account_reading import _book
from test_direction_cell_display import _check, _pages, _row
from test_flag_inverted_dots import _graph


def test_direction_drawer_explains_both_account_formats_and_discards_stale_readings(client, make_case):
    case = make_case()
    entries = _pages(client, case, "accounts.xlsx", _book())
    [first, plain, text] = entries
    assert _check(entries) == [_row(entry)["original"] for entry in entries]
    assert _row(plain)["original"][5]["value"] == "512"
    assert _row(text)["original"][5]["value"] == "0000513"
    assert all("account_reading" not in _row(entry)["original"][5] for entry in (plain, text))
    graph = _graph(client, case, scope="visible", visible_accounts=["0000123", "00000502"],
                   visible_edges=[{"source": "0000123", "target": "00000502"}])
    [edge] = graph["edges"]
    assert edge["direction_question"]["records"] == [first["locator"]]
    fixture = dict(case_id=case, canvas_id=0, edge=edge, pages=[first["page"]],
                   analysis_revision=graph["analysis_revision"], membership_digest=graph["membership_digest"])
    run = subprocess.run(["node", "--test", "--test-name-pattern=direction account masks",
                          "tests/edge_workspace_harness.mjs"], capture_output=True, text=True, timeout=15,
                         env={**os.environ, "FT_DIRECTION_ORIGINAL": json.dumps(fixture)})
    assert run.returncode == 0 and "direction account masks" in run.stdout, run.stdout + run.stderr


def test_direction_reading_cannot_be_borrowed_from_a_different_cell_or_source(client, make_case):
    first, _, incoming = _pages(client, make_case(), "account-proof.xlsx", _book())
    # Workbook numbers can spell the same integer exactly in several ways.
    exact = deepcopy(first)
    _row(exact)["original"][4]["value"] = "1.23E+2"
    _row(exact)["original"][5]["value"] = "502.00"
    repeated = deepcopy(first)
    cells = _row(repeated)["original"]
    cells[5]["header"] = "交易对方账号 [列6]"
    cells[6] = {**cells[5], "column": 7, "header": "交易对方账号 [列7]"}
    card = deepcopy(incoming)
    cells = _row(card)["original"]
    cells[6].update(fields=["counter_card"], header="对方卡号", kind="text", value="0000513")
    cells[5]["value"] = ""
    valid = [exact, repeated, card]
    assert _check(valid) == [_row(entry)["original"] for entry in valid]
    wrong = []
    for changes in [
        {"column": 7}, {"header_row": None}, {"present": False}, {"kind": "text"}, {"kind": "formula"},
        {"fields": ["counter_card"]}, {"fields": ["counter_account", "self_account"]},
        {"value": "502.000000000000001"}, {"value": "503"}, {"value": "00000502", "kind": "text"},
        {"value": ""}, {"account_reading": None},
    ]:
        entry = deepcopy(first)
        _row(entry)["original"][5].update(changes)
        wrong.append(entry)
    for changes in [{"field": "self_account"}, {"number_format": "0000000"}, {"number_format": "0000000#"},
                    {"value": "0000502"}, {"value": 502}]:
        entry = deepcopy(first)
        _row(entry)["original"][5]["account_reading"].update(changes)
        wrong.append(entry)
    for field in ("case_id", "source_id", "member_path"):
        entry = deepcopy(first)
        entry["page"][field] += "1"
        wrong.append(entry)
    for role in ([], ["counter_account"], ["counter_card"]):
        entry = deepcopy(first)
        cells = _row(entry)["original"]
        # Column 7 contains the identical number but does not prove column 6.
        cells[6].update(fields=role, account_reading=cells[5].pop("account_reading"))
        wrong.append(entry)
    for role in ("counter_account", "counter_card"):
        entry = deepcopy(first)
        cells = _row(entry)["original"]
        del cells[5]["account_reading"]
        cells[6].update(fields=[role], kind="text", value="00000502")
        wrong.append(entry)
    entry = deepcopy(first)
    _row(entry)["details"]["identity_conflict"] = "conflicting_field"
    wrong.append(entry)
    entry = deepcopy(incoming)
    _row(entry)["original"][5]["value"] = "513"  # Text zeros are significant.
    wrong.append(entry)
    assert _check(wrong) == [None] * len(wrong)
