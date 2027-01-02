"""A case's books can stay unchanged while the independent original supporting a payment changes."""
import pytest

from app import account_identity, analysis_snapshot, confirmed_totals
from app.services import cases, imports
from test_confirmed_totals import read
from test_cross_source_support import cold_reopen, pair, supports, withdraw
from test_reread_money_effects import _original_warning, _warnings


# Only PUBLIC-2 is disputed. PUBLIC-3 and PUBLIC-4 pay 13.44 and 11.16, PUBLIC-5 pays USD 9.36.
SUPPORTED = (4, [("CNY", "64.81"), ("USD", "9.36")], 0, [])
DISPUTED = (3, [("CNY", "24.60"), ("USD", "9.36")], 1, [("CNY", "40.21", 1)])


def _warned(client, make_case):
    cid = make_case("Synthetic independent workbook")
    csv, helper = pair(client, cid, True)
    assert account_identity.wait_idle(60)
    assert csv["rows"][2]["flow_id"] == helper["rows"][2]["flow_id"]
    _warnings(cid, _original_warning(cid, csv, 2))
    return cid, csv, helper, imports._path(helper["source_id"], ".xlsx")


def _listed(client, cid):
    items = read(client, "/api/v1/cases", with_counts=True)["items"]
    return next(item for item in items if item["id"] == str(cid))


def _beside(client, url, expected_status=200):
    from test_case_waits import answers
    [(status, body)] = answers(client, {"read": url}, seconds=10).values()
    assert status == expected_status
    return body


def _split(entry):
    result = entry["certainty"]
    assert result["state"] == "settled"
    sure, opened = result["confirmed"], result["open"]
    return (sure["cnt"], sorted((row["currency"], row["amount"]) for row in sure["amount_totals"]),
            opened["cnt"], sorted((row["currency"], row["amount"], row["count"]) for row in opened["amount_totals"]))


def _compare(client, cid, revision, expected):
    listed = _listed(client, cid)
    stats = read(client, f"/api/v1/cases/{cid}/stats")
    account = read(client, "/api/account-registry/profile", case_id=cid, account="000810")
    registry = read(client, "/api/account-registry", case_id=cid, with_activity=True,
                    sort="in_amount", currency="CNY", order="desc")["items"]
    [activity] = [row for row in registry if row["account"] == "000810"]
    assert stats["analysis_revision"] == revision
    assert stats["flows"] == listed["flow_count"] == 4
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "64.81"}, {"currency": "USD", "amount": "9.36"}]
    assert _split(stats) == expected
    assert _split(account) == expected
    assert _split(activity) == expected
    print("Confirmed incoming CNY in requested descending order",
          [amount["amount"] for item in registry for amount in item["in_certainty"]["confirmed"]["amount_totals"]
           if amount["currency"] == "CNY"])
    return _split(listed)


def test_case_list_follows_the_independent_workbook(client, make_case):
    cid, csv, helper, path = _warned(client, make_case)
    flow = csv["rows"][2]["flow_id"]
    assert supports(client, cid, flow) == 2
    revision = analysis_snapshot.revision(cid)
    original = path.read_bytes()
    assert _compare(client, cid, revision, SUPPORTED) == SUPPORTED
    path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
    assert _compare(client, cid, revision, DISPUTED) == DISPUTED
    path.write_bytes(original)
    assert _compare(client, cid, revision, SUPPORTED) == SUPPORTED

    assert withdraw(client, cid, helper) == 200
    assert account_identity.wait_idle(60)
    after = analysis_snapshot.revision(cid)
    assert after != revision and supports(client, cid, flow) == 1
    assert _compare(client, cid, after, DISPUTED) == DISPUTED
    assert withdraw(client, cid, csv) == 200
    assert account_identity.wait_idle(60)
    assert _split(_listed(client, cid)) == (0, [], 0, [])


def test_missing_witness_is_rechecked_when_restored_after_reopen(client, make_case, database):
    cid, _, _, path = _warned(client, make_case)
    revision = analysis_snapshot.revision(cid)
    away = path.rename(path.with_suffix(".away"))
    cold_reopen(database)
    for cache in (cases._COUNTS, confirmed_totals._HELD):
        cache.pop((str(database.DB_PATH), cid), None)
    assert _compare(client, cid, revision, DISPUTED) == DISPUTED
    away.rename(path)
    assert _compare(client, cid, revision, SUPPORTED) == SUPPORTED


def test_a_kept_page_cannot_vouch_for_a_lost_witness_beside_an_unrelated_writer(
        client, make_case, database, monkeypatch):
    from app import pages_beside
    from app.services import upgrade_reread

    cid, _, _, path = _warned(client, make_case)
    revision = analysis_snapshot.revision(cid)
    other = int(client.post("/api/v1/cases", json={"name": "Synthetic writer"}).raise_for_status().json()["id"])
    names = {item["id"]: item["name"] for item in read(client, "/api/v1/cases")["items"]}
    assert names[str(other)] == "Synthetic writer"
    before = _listed(client, cid)
    assert _split(before) == SUPPORTED
    # Use the same admission boundary as a large case with only four synthetic payments.
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)

    def listed():
        items = _beside(client, "/api/v1/cases?with_counts=true")["items"]
        assert {item["id"]: item["name"] for item in items} == names
        return next(item for item in items if item["id"] == str(cid))

    with pages_beside.prepared(other, whole=True), database.memory_headroom("synthetic"), database.transaction():
        database.x("update cases set name='Synthetic busy' where id=?", [other])
        assert listed() == before
        first_page = f"/api/v1/cases/{cid}/flows"
        assert _split(_beside(client, first_page)) == SUPPORTED
        away = path.rename(path.with_suffix(".away"))
        lost = listed()
        stats = _beside(client, f"/api/v1/cases/{cid}/stats")
        page = _beside(client, first_page, 409)
    # A kept flow page also has per-row dispute markers. It cannot show stale markers with a new total.
    assert "items" not in page and page["error"]["code"] == "source_changed"
    pending = {"state": "pending", "confirmed": None, "open": None}
    assert (lost, stats["certainty"]) == ({**before, "certainty": pending}, pending)
    assert _compare(client, cid, revision, DISPUTED) == DISPUTED
    fresh = read(client, first_page)
    assert _split(fresh) == DISPUTED
    assert [row["trade_no"] for row in fresh["items"] if row.get("undecided")] == ["PUBLIC-2"]
    away.rename(path)
    assert _compare(client, cid, revision, SUPPORTED) == SUPPORTED
    restored = read(client, first_page)
    assert _split(restored) == SUPPORTED and not any(row.get("undecided") for row in restored["items"])


def test_the_split_and_its_stamps_come_from_one_reading(client, make_case, monkeypatch):
    cid, _, _, path = _warned(client, make_case)
    original = path.read_bytes()
    split = confirmed_totals.whole_case
    calls = []

    def change_after_split(reading, *args, **kwargs):
        result = split(reading, *args, **kwargs)
        if getattr(reading, "case_id", reading) == cid:
            calls.append(_split({"certainty": result}))
            if len(calls) == 1:
                path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        return result

    monkeypatch.setattr(confirmed_totals, "whole_case", change_after_split)
    first = _listed(client, cid)
    assert first["flow_count"] == 4
    assert first["certainty"] == {"state": "pending", "confirmed": None, "open": None}
    assert calls == [SUPPORTED]

    def no_recount(_):
        raise AssertionError("Changing one witness does not change the raw counts")

    monkeypatch.setattr(cases, "account_count", no_recount)
    for expected in (DISPUTED, SUPPORTED):
        if expected == SUPPORTED:
            path.write_bytes(original)
        assert _split(_listed(client, cid)) == expected
        assert _split(_listed(client, cid)) == expected
    assert calls == [SUPPORTED, DISPUTED, SUPPORTED]


def test_small_case_recalculates_a_changed_split_beside_an_unrelated_write(client, make_case, database):
    cid, _, helper, path = _warned(client, make_case)
    revision = analysis_snapshot.revision(cid)
    other = client.post("/api/v1/cases", json={"name": "Other synthetic case"}).raise_for_status().json()["id"]
    original = path.read_bytes()
    before = _listed(client, cid)
    assert _split(before) == SUPPORTED

    def listed():
        response = _beside(client, "/api/v1/cases?with_counts=true")
        items = {item["id"]: item for item in response["items"]}
        assert items[other]["name"] == "Other synthetic case"
        return items[str(cid)]

    def retired():
        [row] = database.q_raw("select revoked_revision from import_sessions where case_id=? and import_id=?",
                               [cid, helper["source_id"]])
        return row["revoked_revision"]

    assert retired() is None
    for expected, content in ((DISPUTED, bytes([original[0] ^ 1]) + original[1:]), (SUPPORTED, original)):
        with database.transaction():
            database.x("update cases set name='Uncommitted' where id=?", [int(other)])
            path.write_bytes(content)
            # An integrity failure can require a write to retire the registration.
            # The list must still open with no amount certified in the meantime.
            assert listed() == {**before, "certainty": {"state": "pending", "confirmed": None, "open": None}}
            database.x("update cases set name='Other synthetic case' where id=?", [int(other)])
        assert _compare(client, cid, revision, expected) == expected
        assert retired()
        with database.transaction():
            database.x("update cases set name='Uncommitted' where id=?", [int(other)])
            assert _split(listed()) == expected
            assert _split(_beside(client, f"/api/v1/cases/{cid}/stats")) == expected
            assert _split(_beside(client, f"/api/account-registry/profile?case_id={cid}&account=000810")) == expected
            database.x("update cases set name='Other synthetic case' where id=?", [int(other)])
    assert _split(_listed(client, cid)) == SUPPORTED


@pytest.mark.parametrize("warm", [True, False])
def test_a_writer_arriving_mid_refresh_cannot_hold_the_list(client, make_case, database, monkeypatch, warm):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    cid, _, _, path = _warned(client, make_case)
    other = int(client.post("/api/v1/cases", json={"name": "Synthetic late writer"}).raise_for_status().json()["id"])
    if warm:
        assert _split(_listed(client, cid)) == SUPPORTED
    data = path.read_bytes()
    path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    arrived, resume = Event(), Event()
    whole = confirmed_totals.whole_case

    def before_proof(reading, *args, **kwargs):
        if getattr(reading, "case_id", reading) == cid:
            arrived.set()
            assert resume.wait(30)
        return whole(reading, *args, **kwargs)

    monkeypatch.setattr(confirmed_totals, "whole_case", before_proof)
    with ThreadPoolExecutor(1) as reader:
        refresh = reader.submit(_listed, client, cid)
        try:
            assert arrived.wait(30)
            # A writer tries to start after admission but before the failed
            # digest check needs to retire the original's grant.
            if database._lock.acquire(blocking=False):
                try:
                    with database.transaction():
                        database.x("update cases set name='Synthetic busy' where id=?", [other])
                        resume.set()
                        refresh.result(timeout=10)
                finally:
                    database._lock.release()
        finally:
            resume.set()
        assert _split(refresh.result(timeout=10)) == DISPUTED
