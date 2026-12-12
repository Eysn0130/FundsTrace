"""F78: one transfer recorded in both ledgers counts once, whatever carries the ledgers.

A pays B 100.00 at 10:00:00 and 50.00 at 11:00:00; B's ledger books each 30 seconds later. Four records,
two transfers: the 120-second rule folds each pair, 2 payments, 150.00 (with the four 1.00 records that
open and close the ledgers: 6 payments, 154.00), no dot, in every carrier and order.
Uploaded alone or in a ZIP this holds. Through the directory entry it does not (main cec2120 and 30eec68):
a directory source reads typed endpoints, and without a declared bank each account becomes an entity scoped
to its own source ("unscoped:<source>", evidence_resolution._compute), so SYN-A-0001 in A's ledger and in
B's are two entities and the two ledgers never meet: 4 payments, 300.00, no dot. Strict xfail until ruled.
"""
import io
import zipfile

import pytest

from test_cross_source_support import register
from test_folder_evidence import complete as folder_complete, preview as folder_preview

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
# Each ledger opens a day before and closes a day after (with 丙), so both balance chains close
# around the transfers in time order (W5, v21); without that the pairs would wait for 2+1.
PAYER = ("payer.csv", (HEAD + "2026-01-01 09:00:00,SYN-A-0001,甲,SYN-C-0003,丙,贷,1.00,1000.00\n"
                       "2026-01-02 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,900.00\n"
                       "2026-01-02 11:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,50.00,850.00\n"
                       "2026-01-03 09:00:00,SYN-A-0001,甲,SYN-C-0003,丙,借,1.00,849.00\n").encode())
PAYEE = ("payee.csv", (HEAD + "2026-01-01 09:00:00,SYN-B-0002,乙,SYN-C-0003,丙,贷,1.00,500.00\n"
                       "2026-01-02 10:00:30,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,600.00\n"
                       "2026-01-02 11:00:30,SYN-B-0002,乙,SYN-A-0001,甲,贷,50.00,650.00\n"
                       "2026-01-03 09:00:00,SYN-B-0002,乙,SYN-C-0003,丙,借,1.00,649.00\n").encode())


def _folder(client, cid, *books, zipped=False):
    view = folder_preview(client, cid, list(books), zipped=zipped, scope_bank=None)
    assert folder_complete(client, cid, view)["stage"] == "done"


CARRIERS = {
    "single_twice": lambda client, cid, x, y: (register(client, cid, x), register(client, cid, y)),
    "zip": lambda client, cid, x, y: _folder(client, cid, x, y, zipped=True),
    "directory_once": lambda client, cid, x, y: _folder(client, cid, x, y),
    "directory_twice": lambda client, cid, x, y: (_folder(client, cid, x), _folder(client, cid, y)),
    "directory_then_single": lambda client, cid, x, y: (_folder(client, cid, x), register(client, cid, y)),
}
BROKEN = {"directory_once", "directory_twice", "directory_then_single"}


@pytest.mark.parametrize("payee_first", [False, True])
@pytest.mark.parametrize("carrier", [
    pytest.param(name, marks=pytest.mark.xfail(strict=True, reason="F78: directory entities are scoped per source"))
    if name in BROKEN else name for name in CARRIERS])
def test_two_ledgers_of_one_transfer_count_once_in_every_carrier(client, make_case, carrier, payee_first):
    cid = make_case(f"Synthetic F78 {carrier} {payee_first}")
    x, y = (PAYEE, PAYER) if payee_first else (PAYER, PAYEE)
    CARRIERS[carrier](client, cid, x, y)
    ids = [int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows",
                                                  params={"granularity": "observations"}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (len(ids), stats["funds"]["count"]["upper"], stats["amount_totals"][0]["amount"], len(graph["mirror_pending"])) == (
        8, 6, "154.00", 0)
