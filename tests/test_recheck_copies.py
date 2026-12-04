"""Codex recheck of main 99d0198, item 3: a member byte-identical to a registered source or to another
member of the same upload is the same original uploaded again and replays per physical row, so separate
files, one ZIP, two ZIPs and the directory entry count alike (ruling 2026-12-04)."""
import pytest

from test_folder_evidence import accepted
from test_mirror_pending_groups import export_import
from test_recheck_carriers import LISTED, _paid, _zip
from test_same_side_pending import _upload


# Two byte-identical copies of the list, SYN-A.csv and SYN-B.csv, in each carrier.
CARRIERS = {
    "two-tables": lambda client, case_id: [_upload(client, case_id, "SYN-A.csv", LISTED),
                                          _upload(client, case_id, "SYN-B.csv", LISTED)],
    "one-zip": lambda client, case_id: [_upload(client, case_id, "SYN-both.zip",
                                                _zip([("SYN-A.csv", LISTED), ("SYN-B.csv", LISTED)]))],
    "two-zips": lambda client, case_id: [_upload(client, case_id, "SYN-a.zip", _zip([("SYN-A.csv", LISTED)])),
                                        _upload(client, case_id, "SYN-b.zip", _zip([("SYN-B.csv", LISTED)]))],
    "directory": lambda client, case_id: [accepted(client, case_id, [("SYN-A.csv", LISTED), ("SYN-B.csv", LISTED)],
                                                   scope_bank=None)],
    "table-then-zip": lambda client, case_id: [_upload(client, case_id, "SYN-A.csv", LISTED),
                                              _upload(client, case_id, "SYN-b.zip", _zip([("SYN-B.csv", LISTED)]))],
    "zip-then-table": lambda client, case_id: [_upload(client, case_id, "SYN-a.zip", _zip([("SYN-A.csv", LISTED)])),
                                              _upload(client, case_id, "SYN-B.csv", LISTED)],
}


@pytest.mark.parametrize("carrier", sorted(CARRIERS))
def test_a_list_uploaded_twice_counts_its_rows_once_in_every_carrier(client, make_case, carrier):
    """Item 3. On 99d0198 a ZIP of both, two ZIPs or the directory entry read 400 with six pairs, kept
    through a package, against 200 and one pair for two tables. Ruling D3 (2026-12-04): the two rows of
    one list state one issued number (SYN-Z) and differ only by their row ordinal, so each list is one
    payment, and its byte-identical copy replays it: 100 and no dot in every carrier (formerly 200 and
    one pending pair, when an ordinal alone counted each row)."""
    case_id = make_case(f"Synthetic copies {carrier}")
    CARRIERS[carrier](client, case_id)
    assert _paid(client, case_id) == (1, "100.00", [])
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (1, "100.00", [])


