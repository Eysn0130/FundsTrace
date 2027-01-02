"""Synthetic independent controls for the v35 sign and v39 clock readings."""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import io
import json

import pytest

from app import account_identity, table_amount_sign as sign
from app import table_import, table_structure_reading as structure, table_time_formats
from app.services import imports, upgrade_reread
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_mirror_pending_groups import export_import
from test_signed_amount_direction import _csv, _observations
from test_upgrade_reread import facts, revert_current, status
from test_row_direction_answer import source


COLUMNS = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种", "摘要"]


def pair(own, amount, balance, currency="CNY"):
    return [["2030-03-01 09:00:00", own, "0000CPTY", "100.00", "1000.00", currency, "转账"],
            ["2030-03-01 10:00:00", own, "0000CPTY", amount, balance, currency, "转账"]]


def region(reverse=False, negative="CNY", contrary="CNY", step=""):
    blocks = [pair("0000P000", "1.25", step), pair("0000P001", "-10.00", "", negative),
              pair("0000P002", "20.00", "980.00", contrary)]
    return _csv(COLUMNS, [row for block in (reversed(blocks) if reverse else blocks) for row in block])


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("negative,contrary,step,expected", [
    ("CNY", "CNY", "", None), ("CNY", "USD", "", "in"), ("USD", "USD", "", None),
    ("USD", "CNY", "", None), ("CNY", "CNY", "1001.25", "in"), ("CNY", "CNY", "998.75", "out"),
])
def test_only_its_own_balance_can_orient_a_disputed_row(reverse, negative, contrary, step, expected):
    raw = region(reverse, negative, contrary, step)
    doc = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True)
    position = 7 if reverse else 3
    [r] = [r for r in doc["records"] if r["source_row"] == position]
    targets = [f for f in doc["rows"] if f["_source_row"] == r["record_no"]]
    if expected is None:
        assert not targets and r["reason_code"] == "missing_direction"
        assert set(json.loads(r["details"][sign.QUESTION])["candidates"]) == {"in", "out"}
    else:
        [f] = targets
        assert f["currency"] == "CNY" and f["amount"] == Decimal("1.25")
        assert (f["payer_account"], f["payee_account"]) == (
            ("0000P000", "0000CPTY") if expected == "out" else ("0000CPTY", "0000P000"))
        assert f["trade_time"] == datetime(2030, 3, 1, 10)


def old_reading(old):
    old.setattr(upgrade_reread, "REREAD_GENERATION", 127)
    for module, version, field, tag in ((structure, 38, "POLICY", "table-structure"), (sign, 34, "READING", "amount-sign")):
        old.setattr(module, "VERSION", version)
        old.setattr(module, field, f"{tag}-reading-v{version}")
        old.setitem(imports._READING_GATES, module.RECEIPT_KEY, (version, module.REPREVIEW))


def test_disputed_direction_does_not_silently_remove_a_prior_posting(client, database, make_case, monkeypatch):
    cid = int(make_case("Synthetic sign upgrade"))
    raw = region()
    with monkeypatch.context() as old:
        old_reading(old)
        prior = register(client, cid, ("region.csv", raw))
        assert account_identity.wait_idle(60)
        frozen = imports.progress(cid, prior["source_id"])["result"]
        assert frozen["readings"]["amount_sign"] == "amount-sign-reading-v34"
        assert prior["rows"][3]["disposition"] == "imported"
        saved = facts(database, cid)
    assert upgrade_reread.run_pending()["reread"] == 1
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    [held] = status(client, cid)["needs_review"]
    assert held["source_id"] == prior["source_id"] and held["reason"] == "reread_loses_payments"
    assert facts(database, cid) == saved and imports.progress(cid, prior["source_id"])["result"] == frozen
    assert withdraw(client, cid, prior) == 200
    cold_reopen(database)
    assert not _observations(client, cid)


@pytest.mark.parametrize("reverse", [False, True])
def test_unknown_movement_preserves_its_question_across_an_append_and_package(client, database, make_case, reverse):
    cid = int(make_case("Synthetic rival income"))
    raw = region(reverse)
    blob = ("region.csv", raw)
    first = register(client, cid, blob)
    line = 7 if reverse else 3
    assert first["rows"][line]["disposition"] == "unresolved"
    assert not first["rows"][line].get("flow_id")
    side = ("other.csv", _csv(["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"],
                                  [["2030-03-02 09:13:00", "0000P009", "0000CPTY", "1.25", "进", "USD"]]))

    def verify(case, extra):
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        items = _observations(client, case)
        assert not any(q["amount"] == "1.25" and q["currency"] == "CNY" for q in items)
        assert sum(q["amount"] == "1.25" and q["currency"] == "USD" for q in items) == int(extra)
        [r] = database.q_raw("""select r.disposition,r.details_json from import_records r
            join import_sources i on i.case_id=r.case_id and i.source_id=r.source_id
            join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
            where r.case_id=? and op.active and i.sha256=? and r.source_row=?""",
            [case, hashlib.sha256(raw).hexdigest(), line])
        assert r["disposition"] == "unresolved"
        details = json.loads(r["details_json"])
        assert set(json.loads(details[sign.QUESTION])["candidates"]) == {"in", "out"}
        return sorted((v["currency"], v["amount"], v["payer_account"], v["payee_account"], v["trade_time"]) for v in items)

    original = verify(cid, False)
    extra = register(client, cid, side)
    combined = verify(cid, True)
    _, restored = export_import(client, cid)
    assert verify(restored, True) == combined
    assert withdraw(client, cid, extra) == 200
    assert verify(cid, False) == original
    register(client, cid, side)
    assert verify(cid, True) == combined
    assert withdraw(client, cid, first) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert funds(client, cid) == (1, [{"currency": "USD", "amount": "1.25"}])
    register(client, cid, blob)
    assert verify(cid, True) == combined


@pytest.mark.parametrize("spelling", ["2026-08-12 00:00+08:00", "2026-08-11T16:00Z", "2026-08-12T01:00+0900"])
def test_a_source_minute_remains_a_minute_across_utc_rollover(spelling):
    with structure.reading(38):
        assert table_time_formats.source_time_value(spelling)["utc"] is None
    with structure.reading(True):
        seen = table_time_formats.source_time_value(spelling)
        assert seen["utc"] == "2026-08-11T16:00:00.000000Z"
        assert seen["wall_clock"] == spelling[:16] and len(seen["wall_clock"]) == 16
        assert table_time_formats.source_time_value(spelling[:16] + "-00:00")["utc"] is None
        # Hours alone are a whole offset too (ISO 8601): the same moment as with the minutes written.
        beijing = datetime.fromisoformat(spelling[:16] + "+08:00").astimezone(timezone.utc)
        assert table_time_formats.source_time_value(spelling[:16] + "+08")["utc"] == f"{beijing:%Y-%m-%dT%H:%M:%S}.000000Z"
        assert table_time_formats.source_time_value(spelling[:16] + "+08:60")["utc"] is None


def test_a_zoned_minute_rereads_and_returns_without_rewriting_a_second(client, database, make_case, monkeypatch):
    cid = int(make_case("Synthetic clock precision upgrade"))
    header = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"]
    raw = _csv(header, [["2026-08-11 23:59:59+08:00", "0000P000", "0000CPTY", "7.19", "出", "CNY"],
                        ["2026-08-12 00:00+08:00", "0000P000", "0000CPTY", "1.25", "进", "CNY"]])
    with monkeypatch.context() as old:
        old_reading(old)
        prior = register(client, cid, ("minutes.csv", raw))
        assert account_identity.wait_idle(60)
        before = facts(database, cid)
        initial = imports.progress(cid, prior["source_id"])["result"]
        assert prior["rows"][3]["reason_code"] == "invalid_time"
        assert initial["readings"]["table_structure"] == "table-structure-reading-v38"
    assert upgrade_reread.run_pending()["reread"] == 1
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    sid = source(database, cid)
    assert sid != prior["source_id"]
    assert imports.progress(cid, sid)["result"]["readings"]["table_structure"] == "table-structure-reading-v39"
    assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "8.44"}])
    [minute] = database.q_raw("""select trade_time,trade_time_utc,trade_time_original from flows
        where case_id=? and amount=1.25""", [cid])
    assert minute == {"trade_time": datetime(2026, 8, 12), "trade_time_utc": datetime(2026, 8, 11, 16),
                      "trade_time_original": "2026-08-12 00:00+08:00"}
    _, restored = export_import(client, cid)
    assert funds(client, restored) == funds(client, cid)
    assert revert_current(client, cid).status_code == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert facts(database, cid) == before
    assert imports.progress(cid, prior["source_id"])["result"] == initial
