"""A split return is a case finding. Keep the original rows and their registered readings."""
from hashlib import sha256

import pytest

from app import account_identity, mirror_pairs, table_amount_sign as sign
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_mirror_pending_groups import export_import
from test_reversal_rivals import HEAD, posted
from test_reversal_status_upgrade import previous
from test_signed_amount_direction import _csv


def split(copied):
    rows = [posted("09:10:01", "成功", day=12 if copied else 11),
            posted("09:15:01", "处理中"), posted("09:20:01", "", flag="出" if copied else "进", mark="冲正")]
    return {name: (_csv(HEAD[:8], [r[:8] for r in part]), part)
            for name, part in (("debits.csv", rows[:2]), ("return.csv", rows[2:]))}


def observed(client, database, cid, files, *, restored=False):
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    base = f"/api/v1/cases/{cid}"
    expected = {(name, pos): row for name, (_, rows) in files.items() for pos, row in enumerate(rows, 2)}
    amount = {1: "7.19", 2: "14.38", 3: "21.57"}[len(expected)]
    assert funds(client, cid) == (len(expected), [{"currency": "CNY", "amount": amount}])
    items = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    assert len(items) == len(expected)
    for item in items:
        [link] = client.get(f"{base}/flows/{item['id']}/sources").raise_for_status().json()["items"]
        key = link["filename"], link["member_row"]
        assert link["source_row"] == link["member_row"] - 1
        moment, own, peer, way, value, _, _, currency, *_ = expected.pop(key)
        assert (item["trade_time"], item["amount"], item["currency"]) == (moment, value, currency)
        assert (item["payer_account"], item["payee_account"]) == ((own, peer) if way == "出" else (peer, own))
        assert link["source_available"] is (not restored)
        assert link["sha256"] == sha256(files[key[0]][0]).hexdigest()
    assert not expected
    assert not database.q_raw("select * from case_reversals where case_id=?", [cid])


def receipt(client, cid, sid):
    page = client.get(f"/api/v1/cases/{cid}/imports/{sid}/records",
                      params={"include_preview": False}).raise_for_status().json()
    return page["readings"], [(r["source_row"], r["disposition"], r["details"]) for r in page["items"]]


@pytest.mark.parametrize("old,reverse,copied", [
    ((), True, False), ((), False, True), (("debits.csv",), False, False),
    (("return.csv",), True, False), (("return.csv", "debits.csv"), False, False),
])
def test_competitors_are_rechecked_across_files_without_reinterpreting_them(
        client, database, make_case, monkeypatch, old, reverse, copied):
    cid = make_case()
    files = split(copied)
    docs, frozen = {}, {}
    for name in reversed(files) if reverse else files:
        with monkeypatch.context() as context:
            if name in old:
                previous(context)
            doc = docs[name] = register(client, cid, (name, files[name][0]))
            assert account_identity.wait_idle(60)
            sid = doc["source_id"]
            readings, _ = frozen[sid] = receipt(client, cid, sid)
            assert readings["amount_sign"] == ("amount-sign-reading-v32" if name in old else "amount-sign-reading-v35")
            assert client.get(f"/api/v1/cases/{cid}/sources/{sid}/file").raise_for_status().content == files[name][0]
    observed(client, database, cid, files)
    for sid, original in frozen.items():
        assert receipt(client, cid, sid) == original
    _, restored = export_import(client, cid)
    observed(client, database, restored, files, restored=True)
    gone = "debits.csv" if reverse else "return.csv"
    assert withdraw(client, cid, docs[gone]) == 200
    observed(client, database, cid, {k: v for k, v in files.items() if k != gone})
    added = register(client, cid, (gone, files[gone][0]))
    assert added["batch_id"] != docs[gone]["batch_id"]
    observed(client, database, cid, files)
    observed(client, database, restored, files, restored=True)


def test_opening_a_v93_case_restores_the_two_excluded_rows_once(client, database, make_case, monkeypatch):
    cid = make_case()
    files, frozen = split(False), {}
    with monkeypatch.context() as old:
        old.setattr(mirror_pairs, "POLICY", "ledger-mirror-pairs-v93")
        check = sign._of_waiting

        def prior(*args, **kwargs):
            kwargs.pop("case_projection", None)
            return check(*args, **kwargs)

        old.setattr(sign, "_of_waiting", prior)
        for name, (raw, _) in files.items():
            sid = register(client, cid, (name, raw))["source_id"]
            assert account_identity.wait_idle(60)
            frozen[sid] = receipt(client, cid, sid)
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "7.19"}])
        assert len(database.q_raw("select * from case_reversals where case_id=? and paired", [cid])) == 2
    for _ in range(2):
        observed(client, database, cid, files)
        assert database.q_raw("select policy from mirror_state where case_id=?", [cid]) == [
            {"policy": "ledger-mirror-pairs-v100"}]
        for sid, original in frozen.items():
            assert receipt(client, cid, sid) == original
