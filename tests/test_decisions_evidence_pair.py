"""Read-only evidence tools of the same-pair review steps on synthetic records (2+1)."""
from datetime import datetime

import pytest

from app import analysis_snapshot, db, mirror_pairs
from app.services.decisions import evidence, evidence_pair
from app.services.decisions.evidence_pair import Group, Record, compare_numbers, group_list, same_time
from test_ledger_mirror_pairs import ledger, pair_case


def _rec(id, side, stamp, amount="100.00", *, day_only=False, trade_no=None, summary="", balance=None, source=None,
         way=None):
    return Record(id=id, side=side, way=way or ("out" if side == "payer" else "in"),
                  account="SYN-A" if side == "payer" else "SYN-B", counterpart="SYN-B" if side == "payer" else "SYN-A",
                  time=stamp, day_only=day_only, utc=False, amount=amount, currency="CNY", balance=balance,
                  trade_no=trade_no, summary=summary, source=source or ("S" + id, int(id)), ends=("SYN-A", "SYN-B"))


_T = datetime(2026, 1, 1, 10, 0, 0)
_GROUP = Group((
    _rec("1", "payer", _T, trade_no="P0001", summary="转账 ORDER-20260001", balance="900.00"),
    _rec("2", "payee", _T.replace(second=5), trade_no="B9999", summary="ORDER-20260001 收款"),
    _rec("3", "payee", datetime(2026, 1, 1), day_only=True, summary="ORDER-20260002"),
), {0: (), 1: (_rec("9", "payee", _T.replace(second=5)), _rec("8", "payee", _T.replace(second=5), "5.00"),
               _rec("3", "payee", datetime(2026, 1, 1), day_only=True)), 2: ()})


def test_group_list_numbers_the_records_in_time_order_with_their_own_ledgers_reading():
    found = group_list(_GROUP)

    assert found.text == ('待判组3笔：付方账本"SYN-A"1笔，收方账本"SYN-B"2笔。'
                          '#1付方账本 2026-01-01 10:00:00 出100.00CNY 余额900.00 流水号"P0001" 摘要"转账 ORDER-20260001"；'
                          '#2收方账本 2026-01-01 10:00:05 入100.00CNY 流水号"B9999" 摘要"ORDER-20260001 收款"；'
                          '#3收方账本 2026-01-01（仅日期） 入100.00CNY 摘要"ORDER-20260002"。')
    assert found.numbers == {"records": 3, "payer_records": 1, "payee_records": 2, "other_records": 0,
                             "day_only": 1, "listed": 3}
    assert found.cited == (("S1", 1), ("S2", 2), ("S3", 3)) and not found.truncated


def test_same_time_splits_the_rows_of_the_ledger_into_group_like_and_other():
    found = same_time(_GROUP, 2)

    assert found.text == ("#2（收方账本，2026-01-01 10:00:05）本账本同一时刻（含只写日期的同日行）另有3笔：组内#3；"
                          "组外同额同向 2026-01-01 10:00:05 入100.00CNY；组外其它 2026-01-01 10:00:05 入5.00CNY。")
    assert found.numbers == {"same_instant": 3, "in_group": 1, "outside_same_amount": 1, "outside_other": 1,
                             "day_only": 0}
    assert found.cited == (("S2", 2), ("S9", 9), ("S8", 8))


def test_same_time_says_when_there_is_nothing_else():
    found = same_time(_GROUP, 1)

    assert found.text == "#1（付方账本，2026-01-01 10:00:00）本账本同一时刻（含只写日期的同日行）另有0笔。"


def test_compare_numbers_lists_shared_same_shape_and_one_side_numbers():
    shared = compare_numbers(_GROUP, 1, 2)
    differ = compare_numbers(_GROUP, 1, 3)

    assert shared.text == ('#1与#2号码比对：流水号不同；共同号码1个："ORDER-20260001"（摘要／摘要）；'
                           '仅#1有"P0001"（流水号）；仅#2有"B9999"（流水号）。')
    assert differ.text == ('#1与#3号码比对：仅#1有流水号；没有共同号码；'
                           '同形不同值："ORDER-20260001"（#1摘要）／"ORDER-20260002"（#3摘要）；仅#1有"P0001"（流水号）。')
    assert (differ.numbers["shared"], differ.numbers["same_shape_differ"], differ.numbers["only_record"]) == (0, 1, 1)


def test_dates_short_counters_and_end_accounts_are_no_numbers():
    group = Group((_rec("1", "payer", _T, summary="20260101 第12345号 转 SYN-B 账户 6222020200112233"),
                   _rec("2", "payee", _T, summary="6222020200112233")))
    group = group._replace(records=tuple(record._replace(ends=("SYN-B", "6222020200112233"))
                                         for record in group.records))

    assert compare_numbers(group, 1, 2).text == "#1与#2号码比对：两条都没有流水号；没有共同号码。"


def test_a_long_group_is_cut_whole_records_and_marked():
    group = Group(tuple(_rec(str(n), "payer" if n % 2 else "payee", _T.replace(minute=n), summary="X" * 40)
                        for n in range(1, 31)))

    found = group_list(group)

    assert len(found.text) <= evidence_pair.LIST and found.truncated
    assert found.text.endswith("笔未列）") and found.numbers["listed"] == evidence_pair.MAX_ITEMS
    assert group_list(group) == found


@pytest.mark.parametrize("name,target,message", [
    ("same_time", {}, "same_time 的参数须正好是：record。"),
    ("same_time", {"record": 4}, "record 须是 1 到 3 之间的记录号（见组内清单的 #号）。"),
    ("compare_numbers", {"record": 1, "other": True}, "other 须是 1 到 3 之间的记录号（见组内清单的 #号）。"),
    ("group_list", {"record": 1}, "group_list 的参数须正好是：（不带参数）。"),
    ("unknown", {}, "没有工具 unknown，可用：group_list、same_time、compare_numbers。"),
])
def test_a_wrong_argument_gets_one_actionable_line(name, target, message):
    with pytest.raises(evidence_pair.ArgumentError) as raised:
        evidence_pair.check(name, target, 3)

    assert str(raised.value) == message


def test_schema_closes_record_numbers_and_check_reads_digit_strings():
    assert evidence_pair.schema("compare_numbers", 3)["properties"]["other"] == {"type": "integer",
                                                                                "enum": [1, 2, 3]}
    assert evidence_pair.schema("compare_numbers", 1) is None
    assert evidence_pair.check("same_time", {"record": "2"}, 3) == {"record": 2}
    with pytest.raises(evidence_pair.ArgumentError):
        compare_numbers(_GROUP, 2, 2)


def _ids(cid):
    return [str(row["id"]) for row in db.q_raw(
        "select id from effective_flows where case_id=? order by coalesce(trade_time_utc,trade_time),id", [cid])]


def _bind(cid, members, **changed):
    return {"case_id": cid, "group_key": mirror_pairs.group_key(members), "member_ids": members,
            "analysis_revision": analysis_snapshot.revision(cid), "policy": mirror_pairs.POLICY, **changed}


def test_a_bound_group_reads_its_records_and_their_ledgers_from_the_case(client, make_case):
    cid, _sources = pair_case(client, make_case, ["2026-01-01 10:00:00", "2026-01-01 10:00:00"],
                              ["2026-01-01 10:09:00"])
    members = _ids(cid)
    binding = _bind(cid, members)

    listed = evidence_pair.TOOLS["group_list"].run(binding, {})
    around = evidence_pair.TOOLS["same_time"].run(binding, {"record": 1})

    assert listed.text.startswith('待判组3笔：付方账本"SYN-A-0001"2笔，收方账本"SYN-B-0002"1笔。#1付方账本 '
                                  '2026-01-01 10:00:00 出100.00CNY 余额900.00；#2付方账本 2026-01-01 10:00:00 出100.00CNY 余额800.00'
                                  '（与#1同刻，按原件位置排在后）；'), listed.text
    assert all(isinstance(source, tuple) and len(source) == 2 for source in listed.cited) and len(listed.cited) == 3
    assert around.numbers["same_instant"] == 1 and around.numbers["in_group"] == 1
    assert evidence_pair.TOOLS["group_list"].run(binding, {}) == listed


def test_a_moved_or_forged_binding_is_unavailable(client, make_case):
    cid, _sources = pair_case(client, make_case, ["2026-01-01 10:00:00"], ["2026-01-01 10:09:00"])
    members = _ids(cid)

    for binding, reason in (
            (_bind(cid, members, group_key="0" * 32), "binding_invalid"),
            (_bind(cid, members + ["999999"]), "stale"),
            (_bind(cid, members, case_id=str(cid)), "binding_invalid"),
            (_bind(cid, members, analysis_revision="0" * 32), "stale"),
            (_bind(cid, members, policy="ledger-mirror-pairs-v0"), "stale"),
            ({key: value for key, value in _bind(cid, members).items() if key != "policy"}, "binding_invalid"),
            (_bind(cid, members, case_id=cid + 10_000), "stale")):
        with pytest.raises(evidence.Unavailable) as raised:
            evidence_pair.TOOLS["group_list"].run(binding, {})
        assert raised.value.args == (reason,)


def test_each_tool_carries_its_description_and_target_schema():
    from app.services.decisions import evidence_trace

    for module in (evidence_pair, evidence_trace):
        for name, tool in module.TOOLS.items():
            assert tool.description == module.DESCRIPTIONS[name] and tool.limit == 1_500
            assert tool.target_schema["additionalProperties"] is False


def test_no_finding_number_is_none():
    for found in (group_list(_GROUP), same_time(_GROUP, 1), same_time(_GROUP, 2), compare_numbers(_GROUP, 1, 3)):
        assert all(value is not None for value in found.numbers.values())
