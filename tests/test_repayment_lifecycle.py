"""The repeated-return reading belongs to the actual preview and source revision."""
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
import json

import pytest

from app import importer, return_interval
from app.services import imports, upgrade_reread
from test_closed_retry_end import create, observe
from test_cross_source_support import cold_reopen, register
from test_mirror_pending_groups import export_import
from test_review_direction_fixes import _commit, _zip
from test_upgrade_reread import facts, revert_current, status


@contextmanager
def former_reader(monkeypatch):
    with monkeypatch.context() as old:
        old.setattr(return_interval, "_ACTIVE", ContextVar("pre_interval", default=False))
        old.setattr(upgrade_reread, "REREAD_GENERATION", 103)
        old.delitem(imports._READING_GATES, return_interval.RECEIPT_KEY)
        yield


def receipt(database, cid):
    [row] = database.q_raw("""select readings_json from import_sources s where case_id=?
            and exists (select 1 from import_source_operations op where op.case_id=s.case_id
              and op.source_id=s.source_id and op.active)""", [cid])
    readings = json.loads(row["readings_json"])
    assert importer.valid_readings(readings)
    return readings


def test_preview_from_a_previous_reading_cannot_book_a_different_result(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic frozen return")
    data, net, _ = create("copy", False)
    url = f"/api/v1/cases/{cid}/imports/preview"
    with former_reader(monkeypatch):
        view = client.post(url, files={"file": ("repeat.csv", data)}).raise_for_status().json()
    result = _commit(client, cid, view)
    assert result["stage"] == "error" and return_interval.REPREVIEW in json.dumps(result)
    assert observe(client, database, cid)["flows"] == 0
    register(client, cid, ("repeat.csv", data))
    assert Decimal(observe(client, database, cid)["net"]) == net


def test_an_unaffected_preview_stays_usable(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic unaltered result")
    packet, net, _ = create("distinct_refs", False)
    with former_reader(monkeypatch):
        view = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": ("plain.csv", packet)}).raise_for_status().json()
    assert _commit(client, cid, view)["stage"] == "done"
    assert Decimal(observe(client, database, cid)["net"]) == net
    assert return_interval.RECEIPT_KEY not in receipt(database, cid)


def test_older_posting_is_reread_once_and_can_be_restored(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic previous interval")
    data, net, _ = create("copy", False)
    with former_reader(monkeypatch):
        register(client, cid, ("retry.csv", data))
    old = observe(client, database, cid)
    before = facts(database, cid)
    initial = receipt(database, cid)
    assert Decimal(old["net"]) == Decimal("-1.00")
    assert return_interval.RECEIPT_KEY not in initial
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = observe(client, database, cid)
    assert Decimal(current["net"]) == net
    assert receipt(database, cid)[return_interval.RECEIPT_KEY] == return_interval.POLICY
    assert status(client, cid)["revert_available"]
    cold_reopen(database)
    assert observe(client, database, cid) == current
    assert upgrade_reread.run_pending()["reread"] == 0
    revert_current(client, cid).raise_for_status()
    assert observe(client, database, cid) == old
    assert facts(database, cid) == before and receipt(database, cid) == initial


@pytest.mark.parametrize("container", ["file", "zip"])
def test_reading_survives_original_binding_and_package_restore(client, database, make_case, container):
    cid = make_case("Synthetic return receipt")
    packet, net, _ = create("copied_triple", True)
    carrier = ("one.csv", packet) if container == "file" else ("set.zip", _zip("one.csv", packet))
    register(client, cid, carrier)
    initial = observe(client, database, cid)
    assert Decimal(initial["net"]) == net
    registered = receipt(database, cid)
    assert registered[return_interval.RECEIPT_KEY] == return_interval.POLICY
    _, restored = export_import(client, cid)
    assert observe(client, database, restored) == initial
    assert receipt(database, restored) == registered
    assert not upgrade_reread._eligible(int(restored))


@pytest.mark.parametrize("version", [None, 0, True, False, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0,
                                     "1", "2", "3", "4", "5", "6", -1, 7])
def test_return_versions_require_the_exact_registered_integer(version):
    assert not return_interval.saved(version)
    assert type(return_interval.saved(1)) is int and return_interval.saved(1) == 1
    assert type(return_interval.saved(2)) is int and return_interval.saved(2) == 2
    assert type(return_interval.saved(3)) is int and return_interval.saved(3) == 3
    assert type(return_interval.saved(4)) is int and return_interval.saved(4) == 4
    assert type(return_interval.saved(5)) is int and return_interval.saved(5) == 5
    assert return_interval.saved(6) is True
    stored = {imports.READINGS_KEY: {**imports._current_readings(), return_interval.RECEIPT_KEY: version}}
    assert imports._pending_readings(stored) == [return_interval.RECEIPT_KEY]
    with return_interval.reading(False):
        assert not return_interval.active()
        with return_interval.reading(True):
            assert return_interval.active()
        assert not return_interval.active()
    assert return_interval.active()
