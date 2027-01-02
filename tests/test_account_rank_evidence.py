"""Independent account sorting must follow the confirmed amount on the current original."""
import os

import pytest

from app import account_identity, analysis_snapshot
from app.services import imports
from test_confirmed_totals import read
from test_cross_source_support import cold_reopen, pair, withdraw
from test_reread_money_effects import _original_warning, _warnings


@pytest.mark.parametrize("csv_first", [True, False])
def test_new_top_account_is_selected_before_pagination_even_in_one_revision(client, make_case, database, csv_first):
    cid = make_case("Synthetic order")
    old, valid = pair(client, cid, csv_first)
    assert account_identity.wait_idle(60)
    csv, book = (old, valid) if csv_first else (valid, old)
    _warnings(cid, _original_warning(cid, csv, 2))
    key = analysis_snapshot.revision(cid)
    path = imports._path(book["source_id"], ".xlsx")
    data, info = path.read_bytes(), path.stat()

    def top(order="desc", page=1):
        registry = read(client, "/api/account-registry", case_id=cid, with_activity=True, page=page,
                        page_size=1, sort="in_amount", currency="CNY", order=order)
        [row] = registry["items"]
        return row["account"]

    assert top() == "000810" and top("asc") == "10004"
    path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert top() == "10003"
    assert top("asc") == "000810"
    assert top(page=2) == "10004"
    assert analysis_snapshot.revision(cid) == key
    assert read(client, "/api/account-registry", case_id=cid, sort="in_amount", currency="USD",
                order="desc", page_size=1)["items"][0]["account"] == "10005"
    cold_reopen(database)
    assert top() == "10003"
    path.write_bytes(data)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert top() == "000810" and top("asc") == "10004"
    assert analysis_snapshot.revision(cid) == key
    assert withdraw(client, cid, book) == 200
    assert account_identity.wait_idle(60) and account_identity.unread(cid) is None
    assert top() == "10003" and top("asc") == "000810"


@pytest.mark.parametrize("change_again", [False, True])
def test_an_original_that_changes_between_selection_and_activity_is_rechecked(
        client, make_case, monkeypatch, change_again):
    from app.services import accounts

    cid = make_case("Synthetic account page race")
    csv, book = pair(client, cid, True)
    assert account_identity.wait_idle(60)
    _warnings(cid, _original_warning(cid, csv, 2))
    path = imports._path(book["source_id"], ".xlsx")
    data = path.read_bytes()
    visited = []
    activity = accounts._with_activity

    def late(case, rows):
        visited.append(rows[0]["account"])
        if len(visited) == 1:
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        elif change_again:
            path.write_bytes(data)
        return activity(case, rows)

    monkeypatch.setattr(accounts, "_with_activity", late)
    reply = client.get("/api/account-registry", params={"case_id": cid, "with_activity": True, "page_size": 1,
                                                          "sort": "in_amount", "order": "desc", "currency": "CNY"})
    assert visited == ["000810", "10003"]
    if change_again:
        assert reply.status_code == 409 and "items" not in reply.json()
        assert reply.json() == {"detail": "排序期间原件发生变化，请重新查询。"}
    else:
        [row] = reply.raise_for_status().json()["items"]
        assert row["account"] == "10003"
        [entry] = row["in_certainty"]["confirmed"]["amount_totals"]
        assert entry["currency"] == "CNY" and entry["amount"] == "13.44"
