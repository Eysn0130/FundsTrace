"""A record written at 00:00:00 pairs with its mirror by date, never silently apart.

A's own ledger books 1.00, 2.00 and 100.00 to B; B's own ledger books the 100.00
at 10:00:00 the same day, between 3.00 and 4.00. A's 100.00 is written at
00:00:00. A midnight without an offset is read as a possible date (its time may
have been dropped), so the pair is not held to the 120-second rule ten hours
apart: on a day inside both ledgers' coverage the same-day rule folds it, and on
a coverage boundary day it waits for judgment. A clock elsewhere in A's column
does not change this. Expected values are written by hand from these rows.
"""
import pytest

from test_cross_source_support import register
from test_ledger_mirror_pairs import counted, date_ledger, hundred, track_all


def case(client, make_case, first, day):
    """Both ledgers span 2026-01-01..2026-01-05; the shared 100.00 lies on ``day``."""
    cid = make_case("Synthetic written midnight mirror")
    other = "2026-01-05" if day != "2026-01-05" else "2026-01-03"
    # Post-transaction balances follow chronological order, including the middle-day control.
    middle = day < other
    payer = sorted([(first, "1.00", "999.00"), (f"{other} 00:00:00", "2.00", "897.00" if middle else "997.00"),
                    (f"{day} 00:00:00", "100.00", "899.00" if middle else "897.00")])
    payee = sorted([("2026-01-01 08:00:00", "3.00", "503.00"),
                    (f"{other} 08:00:00", "4.00", "607.00" if middle else "507.00"),
                    (f"{day} 10:00:00", "100.00", "603.00" if middle else "607.00")])
    register(client, cid, date_ledger("payer.csv", "SYN-A-0001", "SYN-B-0002", "借", payer))
    register(client, cid, date_ledger("payee.csv", "SYN-B-0002", "SYN-A-0001", "贷", payee))
    track_all(client, cid)
    return cid


@pytest.mark.parametrize("first", ["2026-01-01 00:00:00", "2026-01-01 09:00:00"])
def test_a_written_midnight_folds_with_its_mirror_by_date(client, make_case, first):
    cid = case(client, make_case, first, "2026-01-03")
    assert hundred(client, cid) == ["folded", "kept"]
    kept = [item for item in client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]
            if item["mirror_role"] == "kept"]
    assert [item["trade_time"] for item in kept] == ["2026-01-03 10:00:00"]
    assert counted(client, cid) == (5, [{"currency": "CNY", "amount": "110.00"}], 1)
    assert client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"] == []


def test_a_written_midnight_on_a_coverage_boundary_day_waits_for_judgment(client, make_case):
    cid = case(client, make_case, "2026-01-01 00:00:00", "2026-01-05")
    assert hundred(client, cid) == ["", ""]
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert group
    # Counted as recorded until judged, with the open pair shown.
    assert counted(client, cid) == (6, [{"currency": "CNY", "amount": "210.00"}], 0)
