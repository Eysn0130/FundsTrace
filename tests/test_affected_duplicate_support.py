"""An active posting can invalidate an earlier serial-only duplicate proof."""
import pytest

from app import import_validation
from app.services import duplicate_support, imports
from test_cross_source_support import CNY_USD, base_rows, cold_reopen, funds, register, withdraw
from test_posting_citation_scope import _export, _links, _row


def _ledger(client, cid, wide, cited):
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    if cited:
        rows[2]["备注"] = "SLIP-3003只供查询上一笔"
    first = register(client, cid, _export(rows, "first", wide))
    excerpt = register(client, cid, _export([rows[1]], "excerpt", wide))
    a = first["rows"][3]["flow_id"]
    assert a and _row(client, cid, excerpt, 2) == ("duplicate", "transaction_valid", a)
    return first, excerpt, _export([dict(rows[1], 传票号="SLIP-3004")], "rival", wide)


@pytest.mark.parametrize("wide", [False, True], ids=["narrow", "empty-summary"])
@pytest.mark.parametrize("cited", [True, False], ids=["cited", "clean"])
def test_later_posting_rechecks_existing_support_once(client, database, make_case, monkeypatch, wide, cited):
    cid = make_case()
    first, excerpt, rival_file = _ledger(client, cid, wide, cited)
    a = first["rows"][3]["flow_id"]
    sid = excerpt["source_id"]
    url = f"/api/v1/cases/{cid}/imports/{sid}"
    receipt = client.get(url).raise_for_status().json()["result"]
    changed = []
    check = duplicate_support.recheck_affected

    def observe(*args, **kwargs):
        result = check(*args, **kwargs)
        changed.extend(result)
        return result

    monkeypatch.setattr(duplicate_support, "recheck_affected", observe)
    rival = register(client, cid, rival_file)
    b = rival["rows"][2]["flow_id"]
    assert b and b != a
    # Read the actual commit result before any explicit recovery or retry.
    assert changed == ([sid] if cited else [])
    with database.transaction():
        assert not check(cid, [rival["source_id"]])
    expected = ("unresolved", "conflicting_field", None) if cited else ("duplicate", "transaction_valid", a)
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
        assert _row(client, cid, excerpt, 2) == expected
        assert _links(client, cid, a) == sorted([(first["source_id"], 3, a)] + ([] if cited else [(sid, 2, a)]))
        assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
        assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}])
        assert client.get(url).raise_for_status().json()["result"] == receipt
        history = database.q_raw("select source_id,record_no,flow_id from retired_duplicate_support where case_id=?", [cid])
        assert history == ([dict(source_id=sid, record_no=1, flow_id=int(a))] if cited else [])
    assert withdraw(client, cid, rival) == 200
    cold_reopen(database)
    assert funds(client, cid) == (4, CNY_USD)
    assert _row(client, cid, excerpt, 2) == expected


def test_inflight_rival_needs_the_writers_bound_receipt(client, database, make_case):
    cid = make_case()
    first, excerpt, rival_file = _ledger(client, cid, True, False)
    rival = register(client, cid, rival_file)
    sid = rival["source_id"]
    receipt = client.get(f"/api/v1/cases/{cid}/imports/{sid}").raise_for_status().json()["result"]
    # Recreate the writer's pre-receipt instant, then roll back the fixture.
    with pytest.raises(RuntimeError, match="fixture rollback"), database.transaction():
        database.x("""update import_sessions set stage='importing',result_json=null,owner_token=?
                      where case_id=? and import_id=?""", [imports.OWNER_TOKEN, cid, sid])
        session = imports._session(cid, sid)
        check = duplicate_support.recheck_affected
        with pytest.raises(import_validation.IntegrityError):
            check(cid, [sid])
        for wrong in (dict(session, case_id=cid + 1), dict(session, sha256="0" * 64),
                      dict(session, size_bytes=session["size_bytes"] + 1)):
            with pytest.raises(import_validation.IntegrityError):
                check(cid, [sid], session=wrong, receipt=receipt)
        for wrong in (dict(receipt, source_id=first["source_id"]), dict(receipt, table_summary={})):
            with pytest.raises(import_validation.IntegrityError):
                check(cid, [sid], session=session, receipt=wrong)
        assert check(cid, [sid], session=session, receipt=receipt) == set()
        raise RuntimeError("fixture rollback")
    assert _row(client, cid, excerpt, 2) == ("duplicate", "transaction_valid", first["rows"][3]["flow_id"])


def test_recheck_uses_active_origins_and_leaves_unrelated_links_alone(
        client, database, make_case, monkeypatch, tmp_path):
    cid, other = make_case(), make_case("Other synthetic case")
    first, excerpt, rival_file = _ledger(client, cid, False, False)
    rival = register(client, cid, rival_file)
    # An independent physical copy and a claim about a different payment.
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    copy = register(client, cid, _export(rows, "copy"))
    neighbour = register(client, cid, _export(rows[:1], "neighbour"))
    sid = rival["source_id"]
    a = first["rows"][3]["flow_id"]
    separate = first["rows"][2]["flow_id"]
    assert _row(client, cid, neighbour, 2) == ("duplicate", "transaction_valid", separate)
    before = _links(client, cid, separate)
    opened = []
    read = imports._source

    def record(session, **kwargs):
        opened.append(session["import_id"])
        return read(session, **kwargs)

    monkeypatch.setattr(imports, "_source", record)
    check = duplicate_support.recheck_affected
    # At withdrawal the retiring link still locates the posting, but
    # its registration cannot supply a competing observation anymore.
    with pytest.raises(RuntimeError, match="withdraw rollback"), database.transaction():
        assert not check(other, [sid])
        database.x("update import_source_operations set active=false where case_id=? and source_id=?", [cid, sid])
        assert not check(cid, [sid])
        assert not opened
        raise RuntimeError("withdraw rollback")

    path = imports._path(sid, ".csv")
    moved = path.rename(tmp_path / path.name)
    try:
        with pytest.raises(RuntimeError, match="proof rollback"), database.transaction():
            assert check(cid, [sid]) == {excerpt["source_id"]}
            raise RuntimeError("proof rollback")
        assert _row(client, cid, excerpt, 2) == ("duplicate", "transaction_valid", a)
        assert not database.q_raw("select 1 from retired_duplicate_support where case_id=?", [cid])
        with database.transaction():
            assert check(cid, [sid]) == {excerpt["source_id"]}
    finally:
        moved.rename(path)
    assert set(opened) == {first["source_id"], excerpt["source_id"], sid}
    with database.transaction():
        assert not check(cid, [sid])
    cold_reopen(database)
    assert _links(client, cid, separate) == before
    assert _links(client, cid, a) == sorted((s["source_id"], 3, a) for s in (first, copy))
    assert _row(client, cid, excerpt, 2) == ("unresolved", "registered_original_unreadable", None)
