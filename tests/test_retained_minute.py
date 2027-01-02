"""The stored evidence must not gain finer chronology on a cold lookup or package return."""
import pytest

from app import account_identity, balance_chain
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import export_import
from test_signed_amount_direction import _csv


@pytest.mark.parametrize("later,closed", [("05:00:30Z", False), ("05:01:00Z", True)])
@pytest.mark.parametrize("reverse", [False, True])
def test_balance_chain_preserves_a_source_minute_on_cold_lookup_and_restoration(client, database, make_case,
                                                                             later, closed, reverse):
    rows = [["2025-03-01T13:00+08:00", "SYN-OWNER", "SYN-FIRST", "进", "10.00", "10.00", "CNY"],
            ["2025-03-01T" + later, "SYN-OWNER", "SYN-NEXT", "进", "20.00", "30.00", "CNY"]]
    blob = _csv(["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", "交易币种"],
                rows[::-1] if reverse else rows)
    cid = int(make_case("Synthetic source-minute readback"))
    first = register(client, cid, ("minute.csv", blob))

    def lookup(case):
        assert account_identity.wait_idle(60)
        cold_reopen(database)
        [member] = database.q_raw("""select distinct r.source_id, r.member_path from import_records r
            join import_source_operations o on r.case_id=o.case_id and r.source_id=o.source_id
            where r.case_id=? and o.active and r.disposition='imported'""", [case])
        data = database.q_raw("""select id,cast(amount as varchar) amount, trade_time_original,
                             currency, self_account=payee_account incoming from flows where case_id=? order by amount""", [case])
        assert [(v["amount"], v["trade_time_original"], v["currency"], v["incoming"]) for v in data] == [
            (r[4], r[0], "CNY", True) for r in rows]
        ranks, _, _ = balance_chain._member(case, member["source_id"], member["member_path"])
        before, after = (ranks[str(v["id"])] for v in data)
        return bool(before and after and before[0][0] == after[0][0] and before[0][1] < after[0][1])

    saved = lookup(cid)
    _, restored = export_import(client, cid)
    returned = lookup(restored)
    assert withdraw(client, cid, first) == 200
    register(client, cid, ("minute.csv", blob))
    replaced = lookup(cid)
    assert (saved, returned, replaced) == (closed, closed, closed)
