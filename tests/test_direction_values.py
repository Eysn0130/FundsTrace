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


def test_words_on_a_card_whose_balance_is_owed_are_never_turned(client, make_case):
    # The bank's classes show that 甲 raises a debt: it pays, whatever the balances alone would say.
    flags, kinds = "甲乙甲乙甲甲甲", ["消费", "还款", "消费", "还款", "消费", "消费", "消费"]
    amounts, balance, lines = [50, 20, 30, 10, 40, 5, 6], 100, ["交易时间,交易卡号,本方户名,收支方向,交易金额,对方账号,对方户名,交易类型,余额"]
    for n, flag in enumerate(flags):
        balance += amounts[n] if flag == "甲" else -amounts[n]
        lines.append(f"2026-01-{n + 1:02d} 10:00:00,6200000000000701,合成甲,{flag},{amounts[n]}.00,SYN-B{n},合成乙{n},{kinds[n]},{balance}.00")
    for rows in (8, 5):  # Three classes or more prove the debt; fewer leave the book open.
        # Until 2027-01-02 the short table counted its three rows, each the wrong way round: a purchase as income, two repayments as payments.
        case = make_case(f"SYN-{rows}")
        view = preview(client, case, "\n".join(lines[:rows]).encode())
        complete(client, case, view, ready=True)
        kept = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
        for row in kept:
            paid = row["payer_account"] == "6200000000000701"
            assert paid == (int(row["trade_time"][8:10]) in (1, 3, 5, 6, 7))
        assert view["table_summary"]["accepted"] == (rows - 2 if rows == 8 else 0)
        asked = db.q_raw("""select count(*) n from import_records where case_id=? and disposition='unresolved' and reason_code='missing_direction'
            and contains(details_json,'amount_sign_question')""", [case])[0]["n"]
        assert asked == (0 if rows == 8 else rows - 1)


@pytest.mark.parametrize("flags, kind", [("甲乙甲乙甲甲甲", "消费"), ("乙甲乙甲乙乙乙", "还款"),
                                         ("甲乙甲乙甲甲甲", "透支取现"), ("甲乙甲乙甲甲甲", "贷款发放")])
@pytest.mark.parametrize("own", ["本方账号", "交易卡号"])
def test_a_class_against_the_meaning_of_the_words_keeps_the_first_row_open(client, make_case, flags, kind, own):
    amounts, balance, balances = [50, 20, 30, 10, 40, 5, 6], 500, []
    for flag, amount in zip(flags, amounts):
        balance += amount if flag == "甲" else -amount
        balances.append(balance)
    lines = table(flags, balances, amounts=amounts).decode().replace("本方账号", own).replace("SYN-A", "6200000000000701").splitlines()
    lines = [line + "," + text for line, text in zip(lines, ["交易类型", kind, *["转账"] * 6])]
    assert preview(client, make_case(), "\n".join(lines).encode())["table_summary"]["accepted"] == 6


def test_a_title_that_speaks_of_a_loan_gives_the_words_no_meaning(client, make_case):
    content = table("甲乙甲乙甲", [100, 80, 110, 100, 140], amounts=[50, 20, 30, 10, 40])
    view = preview(client, make_case(), "贷款账户明细\n".encode() + content)
    assert view["table_summary"]["accepted"] < 5


def test_a_finished_file_of_two_pages_with_an_open_word_can_still_be_reviewed(client, make_case):
    case, page = make_case(), table(["收", "付", "收"]).decode().splitlines()
    content = "\n".join([*page, page[0], *(line.replace("2026-01", "2026-02") for line in page[1:])]).replace(",付,", ",甲,", 1).encode()
    view = preview(client, case, content)
    assert view["automatic"] is False
    complete(client, case, view, ready=True)
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply", json={
        "manual_review": True, "ready_revision": view["ready_evidence"]["revision"], "preview_only": True})
    assert again.status_code == 200, again.text


def test_a_minus_beside_the_words_is_read_as_before(client, make_case):
    signs, balance, balances = [50, 20, 30, 10, 40, 5, 6], 100, []
    for flag, amount in zip("甲乙甲乙甲甲甲", signs):
        balance += amount if flag == "甲" else -amount
        balances.append(balance)
    view = preview(client, make_case(), table("甲乙甲乙甲甲甲", balances, amounts=[-a if f == "甲" else a for f, a in zip("甲乙甲乙甲甲甲", signs)]))
    assert view["table_summary"]["accepted"] == 7


def test_a_header_printed_again_heads_the_same_column(client, make_case):
    case, page = make_case(), table(["甲", "乙", "甲"]).decode().splitlines()
    view = preview(client, case, "\n".join([*page, page[0], *(line.replace("2026-01", "2026-02") for line in page[1:])]).encode())
    [column] = said(view)
    assert column["header_row"] == 1 and {item["value"]: item["waiting"] for item in column["values"]} == {"甲": 4, "乙": 2}
    assert view["automatic"] is False
    member = view["table_summary"]["documents"][0]["member_path"]
    told = reread(client, case, view, direction_values=values({"甲": "in", "乙": "out"}, member=member)).raise_for_status().json()
    assert told["table_summary"]["accepted"] == 6


def test_a_file_of_several_tables_waits_for_the_users_word(client, make_case):
    from io import BytesIO
    from zipfile import ZipFile
    packed = BytesIO()
    with ZipFile(packed, "w") as archive:
        archive.writestr("a.csv", table(["甲", "乙", "甲"]))
        archive.writestr("b.csv", table(["甲", "乙", "乙"]).replace(b"SYN-B", b"SYN-C"))
    case = make_case()
    view = preview(client, case, packed.getvalue(), filename="two.zip")
    assert view["automatic"] is False and len(said(view)) == 2
    members = [document["member_path"] for document in view["table_summary"]["documents"] if document.get("direction_values")]
    told = reread(client, case, view, direction_values=[*values({"甲": "in", "乙": "out"}, member=members[0]),
                                                        *values({"甲": "out", "乙": "in"}, member=members[1])]).raise_for_status().json()
    assert told["table_summary"]["accepted"] == 6
    assert preview(client, make_case("SYN-2"), table(["甲", "乙", "甲"]))["automatic"] is True


def test_two_writings_of_one_word_are_one_value(client, make_case):
    [column] = said(preview(client, make_case(), table(["Ab", "AB", "Zz"])))
    assert [(item["value"], item["rows"]) for item in column["values"]] == [("Ab", 2), ("Zz", 1)]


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


def test_the_words_of_a_finished_import_can_be_said_the_other_way_round(client, make_case):
    """What the import dialog offers after booking: the earlier batch stays until the new reading is confirmed, then it is replaced."""
    case = make_case()
    view = preview(client, case, table(["甲", "乙", "甲"]))
    member = view["table_summary"]["documents"][0]["member_path"]
    told = reread(client, case, view, direction_values=values({"甲": "in", "乙": "out"}, member=member)).raise_for_status().json()
    complete(client, case, told, ready=True)
    assert ways(client, case) == ["in", "out", "in"]
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply", json={
        "manual_review": True, "ready_revision": told["ready_evidence"]["revision"], "preview_only": True}).raise_for_status().json()["preview"]
    turned = reread(client, case, again, direction_values=values({"甲": "out", "乙": "in"}, member=member)).raise_for_status().json()
    assert ways(client, case) == ["in", "out", "in"]
    complete(client, case, turned, ready=True)
    assert ways(client, case) == ["out", "in", "out"]
    assert db.q_raw("select count(*) n from import_source_operations where case_id=? and active", [case]) == [{"n": 1}]
