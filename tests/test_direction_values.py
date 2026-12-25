"""A direction column whose words no rule knows: the balances, a pair of opposite words, then the user's own word
for each value. Synthetic originals only."""
import json

import pytest

from app import db, table_amount_sign
from test_automatic_table_import import preview
from test_folder_evidence import complete


def table(flags, balances=None, heading="收支方向", amounts=None):
    amounts = amounts or [10 + n for n in range(len(flags))]
    head = f"交易时间,本方账号,本方户名,{heading},交易金额,对方账号,对方户名,摘要" + (",余额" if balances else "")
    return "\n".join([head, *(
        f"2026-01-{n + 1:02d} 10:00:00,SYN-A,合成甲,{flag},{amounts[n]}.00,SYN-B{n},合成乙{n},往来款"
        + (f",{balances[n]}.00" if balances else "") for n, flag in enumerate(flags))]).encode()


def reread(client, case, view, mapping=None, **extra):
    return client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": mapping or view["mapping"],
        "ready_revision": view["ready_evidence"]["revision"], **extra})


def said(view):
    return [item for document in view["table_summary"]["documents"] for item in document.get("direction_values", ())]


def values(way, column=4, member="table.csv"):
    return [{"member_path": member, "header_row": 1, "column": column, "values": way}]


def ways(client, case):
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    return ["out" if row["payer_account"] == "SYN-A" else "in"
            for row in sorted(rows, key=lambda row: row["trade_time"])]


@pytest.mark.parametrize("pair", table_amount_sign.WORD_PAIRS)
def test_two_opposite_words_and_nothing_else_mean_in_and_out(client, make_case, pair):
    case, (came, went) = make_case(), pair
    view = preview(client, case, table([came, went, went, came]))
    assert view["table_summary"]["accepted"] == 4 and not said(view)
    assert complete(client, case, view, ready=True)["result"]["ok"] == 4
    assert ways(client, case) == ["in", "out", "out", "in"]


@pytest.mark.parametrize("flags", [["来", "来", "来"], ["来", "去", "转"], ["来", "付", "来"]])
def test_one_word_of_a_pair_or_a_third_word_says_nothing(client, make_case, flags):
    view = preview(client, make_case(), table(flags))
    [column] = said(view)
    assert {item["value"]: item["waiting"] for item in column["values"]} == {
        flag: flags.count(flag) for flag in flags if flag != "付"}


def test_the_heading_chosen_by_the_user_reads_the_pair_too(client, make_case):
    case = make_case()
    view = preview(client, case, table(["来", "去", "去"], heading="标记"))
    assert view["table_summary"]["accepted"] == 0
    second = reread(client, case, view, {**view["mapping"], "direction": "标记"}).raise_for_status().json()
    assert second["table_summary"]["accepted"] == 3
    # Taking the confirmation back leaves nothing of it in the next preview.
    third = reread(client, case, second, {f: c for f, c in second["mapping"].items() if f != "direction"}).raise_for_status().json()
    assert third["table_summary"]["accepted"] == 0
    assert not [row for row in third["table_summary"]["mapping_evidence"] if row["field"] == "direction"]


def test_the_balances_of_the_whole_column_give_two_unknown_words_one_meaning(client, make_case):
    # 甲 raises the balance and 乙 lowers it; the first row has no balance before it.
    case = make_case()
    view = preview(client, case, table(["甲", "乙", "甲", "乙", "甲"], [100, 80, 110, 100, 140], amounts=[50, 20, 30, 10, 40]))
    assert view["table_summary"]["accepted"] == 5 and not said(view)
    complete(client, case, view, ready=True)
    assert ways(client, case) == ["in", "out", "in", "out", "in"]


def test_a_word_the_balances_show_once_keeps_the_first_row_open(client, make_case):
    view = preview(client, make_case(), table(["甲", "乙", "甲"], [100, 80, 110], amounts=[50, 20, 30]))
    [column] = said(view)
    assert {item["value"]: item["waiting"] for item in column["values"]} == {"甲": 1, "乙": 0}


def test_the_user_says_what_each_value_means_and_takes_it_back(client, make_case):
    case = make_case()
    view = preview(client, case, table(["甲", "乙", "乙", "甲"]))
    assert view["table_summary"]["accepted"] == 0
    [column] = said(view)
    assert (column["header_row"], column["column"], column["heading"]) == (1, 4, "收支方向")
    assert [(item["value"], item["rows"], item["waiting"], item["direction"]) for item in column["values"]] == [
        ("甲", 2, 2, None), ("乙", 2, 2, None)]
    member = view["table_summary"]["documents"][0]["member_path"]
    half = reread(client, case, view, direction_values=values({"甲": "in"}, member=member)).raise_for_status().json()
    assert half["table_summary"]["accepted"] == 2 and half["automatic"] is False
    both = reread(client, case, half, direction_values=values({"甲": "in", "乙": "out"}, member=member)).raise_for_status().json()
    assert both["table_summary"]["accepted"] == 4
    # An unrelated new preview keeps the user's word, and leaving it out takes it back.
    kept = reread(client, case, both).raise_for_status().json()
    assert kept["table_summary"]["accepted"] == 4
    none = reread(client, case, kept, direction_values=[]).raise_for_status().json()
    assert none["table_summary"]["accepted"] == 0 and [item["direction"] for item in said(none)[0]["values"]] == [None, None]
    last = reread(client, case, none, direction_values=values({"甲": "out", "乙": "in"}, member=member)).raise_for_status().json()
    assert complete(client, case, last, ready=True)["result"]["ok"] == 4
    assert ways(client, case) == ["out", "in", "in", "out"]
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
    assert request["_direction_values_v1"][0]["values"] == {"甲": "out", "乙": "in"}


@pytest.mark.parametrize("way,column", [({"丙": "in"}, 4), ({"甲": "in"}, 3), ({"收": "out"}, 4)])
def test_a_value_the_preview_does_not_leave_open_is_refused(client, make_case, way, column):
    case = make_case()
    view = preview(client, case, table(["甲", "收", "甲"]))
    member = view["table_summary"]["documents"][0]["member_path"]
    refused = reread(client, case, view, direction_values=values(way, column, member))
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "direction_values_invalid"


def test_another_direction_column_drops_the_words_said_for_the_first(client, make_case):
    case = make_case()
    view = preview(client, case, table(["甲", "乙", "甲"], heading="标记").replace("往来款".encode(), "收".encode()))
    first = reread(client, case, view, {**view["mapping"], "direction": "标记"}).raise_for_status().json()
    member = first["table_summary"]["documents"][0]["member_path"]
    told = reread(client, case, first, direction_values=values({"甲": "in", "乙": "out"}, member=member)).raise_for_status().json()
    assert told["table_summary"]["accepted"] == 3
    moved = {field: column for field, column in told["mapping"].items() if field != "summary"}
    reread(client, case, told, {**moved, "direction": "摘要"}).raise_for_status()
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
    assert "_direction_values_v1" not in request


def test_reviewing_a_finished_import_starts_from_the_words_said_for_it(client, make_case):
    case = make_case()
    view = preview(client, case, table(["甲", "乙", "甲"]))
    member = view["table_summary"]["documents"][0]["member_path"]
    told = reread(client, case, view, direction_values=values({"甲": "in", "乙": "out"}, member=member)).raise_for_status().json()
    complete(client, case, told, ready=True)
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply", json={
        "manual_review": True, "ready_revision": told["ready_evidence"]["revision"], "preview_only": True})
    assert again.status_code == 200, again.text
    assert again.json()["preview"]["table_summary"]["accepted"] == 3
