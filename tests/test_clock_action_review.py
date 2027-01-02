"""Technical readback of two independent findings on the isolated v35 trial."""
import json

import pytest
from fastapi import HTTPException

from app import account_identity, case_packages
from test_adjustment_questions import HEADER, posting, membership, plan
from test_cross_source_support import cold_reopen, register
from test_feedback_package import _archive, _members, _mutate
from test_signed_amount_direction import _csv
from test_region_sign_lifecycle import old_reading


@pytest.mark.parametrize("first,last,expected", [
    ("2025-03-01T13:00+08:00", "2025-03-01T05:00:30Z", False),
    ("2025-03-01T13:00+0800", "2025-03-01T05:00:59.999999Z", False),
    ("2025-03-02T00:01+08:00", "2025-03-01T16:01:01Z", False),
    ("2025-03-01T13:00:00+08:00", "2025-03-01T05:00:30Z", True),
    ("2025-03-01T13:00+08:00", "2025-03-01T05:01:00Z", True),
    ("2025-03-01T05:00:00Z", "2025-03-01T13:00+08:00", False),
])
def test_adjustment_must_follow_the_complete_prior_interval(first, last, expected):
    original, adjustment = posting("09:00:00", "出"), posting("09:01:00", "进", "調賬")
    original[0], adjustment[0] = first, last
    for rows, position in (([original, adjustment], 2), ([adjustment, original], 1)):
        result = plan(_csv(HEADER, rows), ".csv")
        assert membership(result, 2) == ((1, 2), (position,) if expected else ())
        assert [(str(r["amount"]), r["currency"]) for r in result["rows"]] == [("10.00", "CNY")] * 2


@pytest.mark.parametrize("earlier,wrong", [(False, "out"), (False, "unknown"), (True, "in")])
def test_card_confirmation_must_agree_with_its_reading_and_posted_facts(client, database, make_case, monkeypatch, tmp_path, earlier, wrong):
    cid = int(make_case("Synthetic card evidence round trip"))
    raw = _csv(["信用卡账单（合成）"] + [""] * 6, [["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要", "余额"],
               ["2030-01-01 10:00:00", "0000CARD", "0000SHOP", "75.00", "CNY", "消费", "75.00"],
               ["2030-01-02 10:00:00", "0000CARD", "0000DEBIT", "-20.00", "CNY", "还款", "55.00"],
               ["2030-01-03 10:00:00", "0000CARD", "0000SHOP", "31.00", "CNY", "消费", "86.00"]])
    with monkeypatch.context() as old:
        if earlier:
            old_reading(old)
        reg = register(client, cid, ("card.csv", raw))
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        assert reg["rows"][4]["disposition"] == "imported"
        assert reg["rows"][4]["details"].get("source_card_action_side") == (None if earlier else "in")
        original = case_packages.export_package(cid)[0]
    # The unchanged package must be accepted. Change just the recorded side.
    restored = case_packages.import_package(original)["case_id"]
    assert restored != cid
    assert account_identity.wait_idle(60)
    members = _members(original)
    data = json.dumps({"source_card_action_side": wrong})
    _mutate(members, "import_records", f"update entries set details_json=json_merge_patch(details_json,'{data}') where source_row=4", tmp_path)
    before = database.q("select id from cases order by id")
    with pytest.raises(HTTPException) as exc:
        case_packages.import_package(_archive(members))
    assert exc.value.status_code == 400
    assert database.q("select id from cases order by id") == before


@pytest.mark.parametrize("seconds,allowed", [(0, False), (1, False), (30, False), (59, False), (60, True)])
def test_a_minute_and_a_more_precise_observation_cannot_prove_order_inside_the_minute(seconds, allowed):
    from datetime import datetime, timedelta
    from decimal import Decimal
    from app import balance_chain as chain

    then = datetime(2025, 3, 1, 16, 0)
    amount = Decimal("10.00")
    minute = chain.Entry(amount, (amount,), chain.clock(then, True, minute=True))
    exact = chain.Entry(amount * 2, (amount,), chain.clock(then + timedelta(seconds=seconds), True))
    assert (chain._closes(minute, exact) == amount) is allowed
    assert chain._clock_pieces([minute, exact], [0, 1]) == ([[0, 1]] if allowed else [[0], [1]])
    assert not chain.clock_allows(exact.clock, minute.clock)
    assert chain.clock_allows(chain.clock(then, True), exact.clock)
