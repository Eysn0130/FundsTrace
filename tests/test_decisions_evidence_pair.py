"""Read-only evidence tools of the same-pair review steps on synthetic records (2+1)."""
from datetime import datetime
import json
import re

import pytest

from app import analysis_snapshot, db, mirror_pairs
from app.services.decisions import evidence, evidence_pair, shown_text
from app.services.decisions.evidence_pair import Group, Record, compare_numbers, group_list, same_time
from test_cross_source_support import register
from test_ledger_mirror_pairs import ledger, pair_case


def _rec(id, side, stamp, amount="100.00", *, day_only=False, trade_no=None, summary="", balance=None, source=None,
         way=None):
    return Record(id=id, side=side, way=way or ("out" if side == "payer" else "in"),
                  account="SYN-A" if side == "payer" else "SYN-B", counterpart="SYN-B" if side == "payer" else "SYN-A",
                  time=stamp, day_only=day_only, utc=False, amount=amount, currency="CNY", balance=balance,
                  trade_no=trade_no, summary=summary, source=source or ("S" + id, int(id)), ends=("SYN-A", "SYN-B"),
                  wall=stamp)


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
                          '#1付方账本 2026-01-01 10:00:00 出100.00CNY 余额900.00 流水号"P0001" 摘要〔有文字，未展示〕；'
                          '#2收方账本 2026-01-01 10:00:05 入100.00CNY 流水号"B9999" 摘要〔有文字，未展示〕；'
                          '#3收方账本 2026-01-01（仅日期） 入100.00CNY 摘要"ORDER-20260002"。')
    # A remark is words the question is not about: named, not shown. One written number alone is shown, and
    # a question about the remark reads it as quoted data.
    with shown_text.about(("summary",)):
        assert '摘要"转账 ORDER-20260001"' in group_list(_GROUP).text
    assert found.numbers == {"records": 3, "payer_records": 1, "payee_records": 2, "other_records": 0,
                             "day_only": 1, "listed": 3}
    assert found.cited == (("S1", 1), ("S2", 2), ("S3", 3)) and not found.truncated


def test_same_time_splits_the_rows_of_the_ledger_into_group_like_and_other():
    found = same_time(_GROUP, 2)

    assert found.text == ("#2（收方账本，2026-01-01 10:00:05）本账本同一时刻（含只写日期的同日行）另有3笔：组内#3；"
                          "组外同额同向 2026-01-01 10:00:05 入100.00CNY；组外其它 2026-01-01 10:00:05 入5.00CNY。")
    assert found.numbers == {"same_instant": 3, "in_group": 1, "outside_same_amount": 1, "outside_other": 1,
                             "other_basis": 0, "day_only": 0}
    assert found.cited == (("S2", 2), ("S9", 9), ("S8", 8))


def test_same_time_says_when_there_is_nothing_else():
    found = same_time(_GROUP, 1)

    assert found.text == "#1（付方账本，2026-01-01 10:00:00）本账本同一时刻（含只写日期的同日行）另有0笔。"


def test_compare_numbers_lists_shared_same_shape_and_one_side_numbers():
    shared = compare_numbers(_GROUP, 1, 2)
    differ = compare_numbers(_GROUP, 1, 3)

    assert shared.text == '#1与#2号码比对：流水号不同；共同号码1个："ORDER-20260001"（摘要／摘要）。'
    assert differ.text == ('#1与#3号码比对：仅#1有可比的流水号；没有共同号码；'
                           '同前缀同长不同值："ORDER-20260001"（#1摘要）／"ORDER-20260002"（#3摘要）。')
    assert (differ.numbers["shared"], differ.numbers["same_shape_differ"], differ.numbers["only_record"]) == (0, 1, 0)


def test_dates_short_counters_and_end_accounts_are_no_numbers():
    group = Group((_rec("1", "payer", _T, summary="20260101 第12345号 转 SYN-B 账户 6222020200112233"),
                   _rec("2", "payee", _T, summary="6222020200112233")))
    group = group._replace(records=tuple(record._replace(ends=("SYN-B", "6222020200112233"))
                                         for record in group.records))

    assert compare_numbers(group, 1, 2).text == "#1与#2号码比对：两条都没有可比的流水号；没有共同号码。"


@pytest.mark.parametrize("left,right", [
    ("转账 1000.00 元", "收款 1000.00"), ("2026-01-01 转账", "2026-01-01 入账"), ("2026.01.01", "2026.01.01"),
    ("20260101100000", "20260101100000"), ("202601011000", "202601011000"), ("2026/1/1", "2026/1/1"),
    ("转 6222-0202-0011-2233", "6222 0202 0011 2233"), ("金额100000", "100000"),
])
def test_dates_times_amounts_and_end_accounts_written_any_way_are_no_numbers(left, right):
    group = Group(tuple(_rec(id, side, _T, "100000.00" if "100000" in left else "1000.00", summary=text)._replace(
        ends=("SYN-A", "6222020200112233")) for id, side, text in (("1", "payer", left), ("2", "payee", right))))

    found = compare_numbers(group, 1, 2)

    assert found.numbers["shared"] == found.numbers["only_record"] == found.numbers["only_other"] == 0, found.text


@pytest.mark.parametrize("serial,expected", [
    ("-", "两条都没有可比的流水号"), ("无", "两条都没有可比的流水号"), ("0000", "两条都没有可比的流水号"),
    ("12", "流水号相同（短号，不计为共同号码）"), ("SN123456", "流水号相同"),
])
def test_placeholder_and_short_serials_are_not_shared_numbers(serial, expected):
    group = Group((_rec("1", "payer", _T, trade_no=serial), _rec("2", "payee", _T, trade_no=serial)))

    found = compare_numbers(group, 1, 2)

    assert found.numbers["serial"] == expected
    assert found.numbers["shared"] == (1 if serial == "SN123456" else 0)


def test_bare_digit_numbers_of_one_length_are_not_paired_and_each_number_pairs_once():
    group = Group((_rec("1", "payer", _T, summary="13800000001 PAY-000001 PAY-000002"),
                   _rec("2", "payee", _T, summary="13900000002 PAY-000003")))

    found = compare_numbers(group, 1, 2)

    assert found.numbers == {"shared": 0, "same_shape_differ": 1, "only_record": 2, "only_other": 1,
                             "shared_datelike": 0, "serial": "两条都没有可比的流水号"}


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
    ("unknown", {}, "没有这个工具，可用：group_list、same_time、compare_numbers、interval_closure、"
                     "compare_cells、counterpart_cells、same_amount_rivals。"),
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

    # Each record carries its handle: the source's number in the case, then its record number.
    assert listed.text.startswith('待判组3笔：付方账本"SYN-A-0001"2笔，收方账本"SYN-B-0002"1笔。#1付方账本 @1.1 '
                                  '2026-01-01 10:00:00 出100.00CNY 余额900.00；#2付方账本 @1.2 2026-01-01 10:00:00 出100.00CNY 余额800.00'
                                  '（与#1同刻，原件写明在其后）；#3收方账本 @2.1 '), listed.text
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
            assert tool.description == module.DESCRIPTIONS[name]
            assert tool.limit == (300 if name in ("compare_numbers", "interval_closure") else 1_500)
            assert tool.target_schema["additionalProperties"] is False


def test_no_finding_number_is_none():
    for found in (group_list(_GROUP), same_time(_GROUP, 1), same_time(_GROUP, 2), compare_numbers(_GROUP, 1, 3)):
        assert all(value is not None for value in found.numbers.values())


def test_a_record_under_the_other_time_basis_is_counted_apart_never_dropped(client, make_case):
    cid = make_case("Synthetic pair mixed basis")
    register(client, cid, ledger("a1.csv", ["2026-01-01T10:00:00+08:00,SYN-A-0001,SYN-B-0002,借,100.00,900.00"]))
    register(client, cid, ledger("a2.csv", ["2026-01-01 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,800.00"]))
    register(client, cid, ledger("b.csv", ["2026-01-01 10:00:05,SYN-B-0002,SYN-A-0001,贷,100.00,600.00"]))
    members = _ids(cid)
    offset = next(str(row["id"]) for row in db.q_raw(
        "select id from effective_flows where case_id=? and trade_time_utc is not null", [cid]))
    group = evidence_pair._read(_bind(cid, members))
    number = next(index for index, record in enumerate(group.records, 1) if record.id == offset)

    found = evidence_pair.TOOLS["same_time"].run(_bind(cid, members), {"record": number})

    assert (found.numbers["same_instant"], found.numbers["other_basis"]) == (0, 1), found.text
    assert "同日另有1笔时间基准不同（不带时区），先后不可比" in found.text and "基准不同、组内#" in found.text


def test_ties_are_named_only_within_one_ledger_and_several_accounts_of_a_side_are_shown():
    group = Group((_rec("1", "payer", _T), _rec("2", "payee", _T),
                   _rec("3", "payer", _T)._replace(account="SYN-Z")))

    found = group_list(group)

    assert '付方账本"SYN-A"、"SYN-Z"2笔' in found.text and "按原件位置" not in found.text, found.text
    tied = group_list(Group((_rec("1", "payer", _T), _rec("2", "payee", _T), _rec("3", "payer", _T))))
    assert "#3付方账本 2026-01-01 10:00:00 出100.00CNY（与#1同刻，先后不定）" in tied.text, tied.text


@pytest.mark.parametrize("text", ["2026-01-01T10", "20260101T100000", "2026-01", "202601", "01-01-2026",
                                  "31.12.2025", "12-31-2026", "2026-01-01-10", "2026.01.01.10"])
def test_more_date_forms_are_no_numbers(text):
    group = Group((_rec("1", "payer", _T, summary=text), _rec("2", "payee", _T, summary="X")))

    assert compare_numbers(group, 1, 2).numbers["only_record"] == 0


def test_a_shared_bare_date_like_string_is_shown_apart_not_dropped():
    group = Group((_rec("1", "payer", _T, summary="转账 20260101000123"), _rec("2", "payee", _T,
                                                                          summary="20260101000123 收款 2026-01-01")))

    found = compare_numbers(group, 1, 2)

    assert (found.numbers["shared"], found.numbers["shared_datelike"]) == (0, 1), found.text
    assert '形似日期的相同数字串1个（可能是日期，也可能是以日期开头的号码）："20260101000123"（摘要／摘要）' in found.text
    assert "2026-01-01" not in found.text


def test_repeated_character_summary_tokens_are_no_numbers():
    group = Group((_rec("1", "payer", _T, summary="单号 000000"), _rec("2", "payee", _T, summary="000000")))

    assert compare_numbers(group, 1, 2).numbers["shared"] == 0


def test_mixed_bases_are_flagged_and_other_basis_rows_show_their_written_time():
    zoned = _rec("2", "payee", datetime(2026, 1, 1, 2), source=("S2", 2))._replace(
        utc=True, wall=datetime(2026, 1, 1, 10))
    group = Group((_rec("1", "payer", _T), zoned), {0: (), 1: ()}, {0: (zoned,), 1: ()})

    assert "编号不代表两种之间的先后" in group_list(group).text
    assert "（原件写2026-01-01 10:00:00）" in same_time(group, 1).text
    assert "编号不代表" not in group_list(_GROUP).text


def test_a_case_deleted_between_checks_is_stale(monkeypatch):
    from fastapi import HTTPException

    def gone(_case_id):
        raise HTTPException(404, "案件不存在")

    monkeypatch.setattr(db, "q_raw", lambda *_args: [(1,)])
    monkeypatch.setattr(analysis_snapshot, "revision", gone)
    with pytest.raises(evidence.Unavailable) as raised:
        evidence_pair._revision(1)

    assert raised.value.args == ("stale",)


@pytest.mark.parametrize("serial", ["20260101000123", "20260101-103000", "2026.01.15", "2026-01-01T10"])
def test_a_serial_the_other_side_writes_in_its_summary_is_never_one_side_only(serial):
    group = Group((_rec("1", "payer", _T, trade_no=serial), _rec("2", "payee", _T, summary="收款 " + serial)))

    found = compare_numbers(group, 1, 2)

    assert (found.numbers["shared_datelike"], found.numbers["only_record"], found.numbers["only_other"]) == (1, 0, 0)
    assert f"{json.dumps(serial)}（流水号／摘要）" in found.text, found.text


@pytest.mark.parametrize("number", ["20260101-103000", "20260101.0042"])
def test_a_dated_order_number_both_summaries_write_is_listed(number):
    group = Group((_rec("1", "payer", _T, summary=number), _rec("2", "payee", _T, summary="单号" + number)))

    found = compare_numbers(group, 1, 2)

    assert found.numbers["shared_datelike"] == 1 and f"{json.dumps(number)}（摘要／摘要）" in found.text, found.text


def test_a_handle_names_a_seen_record_by_its_source_number_and_record_number(client, make_case):
    cid, _sources = pair_case(client, make_case, ["2026-01-01 10:00:00"], ["2026-01-01 10:09:00"])
    binding = _bind(cid, _ids(cid))
    listed = evidence_pair.TOOLS["group_list"].run(binding, {})
    numbers = evidence.source_numbers(cid)
    place = listed.cited[1]

    assert sorted(numbers.values()) == [1, 2] and evidence.handle(numbers, place) == "@2.1"
    assert evidence.place_of(cid, "@2.1") == place and evidence.place_of(cid, "@3.1") is None
    assert evidence.place_of(cid, "R1") is None
    assert all(re.fullmatch(evidence.HANDLE_PATTERN, text) for text in ("R0", "R12", "#3", "@2.1", "@12.345678"))
    assert not any(re.fullmatch(evidence.HANDLE_PATTERN, text) for text in ("@0.1", "@1.0", "@1", "R", "@1.1 "))
    # Only a record the review has seen may be named; the question's own by their codes.
    codes = {"#1": "first"}
    assert evidence_pair.named(cid, binding, "#1", codes) == "first"
    with pytest.raises(evidence_pair.ArgumentError):
        evidence_pair.named(cid, binding, "@2.1", codes)
    found = evidence_pair.named(cid, {**binding, "seen": frozenset({place})}, "@2.1", codes)
    assert found.source == place and found.handle == "@2.1"
    with pytest.raises(evidence_pair.ArgumentError):
        evidence_pair.named(cid, binding, "#9", codes)


def test_the_seen_records_stop_at_their_limit_and_say_so():
    seen = evidence.Seen()
    assert seen.add([("S", n) for n in range(1, evidence.SEEN_LIMIT + 1)]) is False
    assert seen.add([("S", 1), ("S", 2, 3)]) is False and len(seen.frozen()) == evidence.SEEN_LIMIT
    assert seen.add([("S", evidence.SEEN_LIMIT + 1)]) is True and ("S", evidence.SEEN_LIMIT + 1) not in seen
    assert ("S", 1, 7) in seen
