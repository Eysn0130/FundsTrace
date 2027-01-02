"""Literal ordinary headers are scoped to the transaction region and its actual values."""
import io
import json
import zipfile

import pytest

from app import table_import, table_structure_reading
from app.services import imports, upgrade_reread
from test_api_v1 import poll
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_table_structure_reading import assert_same_everywhere, carried, lines, workbook_bytes
from test_upgrade_reread import status


HEAD = ["交易时间", "本方账号", "对方账号", "借贷标志", "交易金额", "本方户名", "对方户名"]
ROW = ["2041-01-01 09:01:30", "001123450001", "009123450002", "借", "10.01", "合成甲", "合成乙"]
LITERAL = {
    (3, "direction"): ("出进标志", "借贷标志借借贷贷", "交易方向(D:借|C:贷)", "借贷方向“D”-借“C”-贷",
                       "资金收付标志", "借贷标识", "借贷方", "增减标志", "进出标识", "交易主体的出入账标识"),
    (1, "self_account"): ("核算账号", "我行账户", "客户帐号", "主账号", "开户账号", "本人账号"),
    (1, "self_card"): ("本人卡号",),
    (2, "counter_account"): ("对手账号", "对方帐户", "对方记账账号", "对方交易账号"),
    (5, "self_name"): ("本人户名", "本人姓名", "账户名称", "账户中文名", "账户姓名", "客户名称", "客户姓名", "交易方户名"),
    (6, "counter_name"): ("交易对方名称（对手方户名）", "对手户名", "对手方客户名称", "对方账号姓名", "对方账号名称",
                          "对方交易账号名", "对方客户名", "对手名", "交易对手姓名或名称"),
}
UNPROVED = {
    # v6 (user ruling of 2026-12-16): a joined own account/card column is read value
    # by value (tests/test_own_identity_headings.py); a product number still is not.
    1: ("产品号",),
    2: (),
    5: ("姓名(查询条件)", "企业名称(查询条件)", "企业名称/姓名(查询条件)", "查询对象名称", "查询账号姓名", "查询账户名称", "姓名"),
    6: ("对方户名2", "对方客户名备注"),
}


def _commit(client, cid, view):
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit", json=body).raise_for_status()
    return poll(client, cid, view["import_id"])


def test_ordinary_preview_only_recognizes_explicit_roles(client, make_case):
    cid = make_case("Synthetic ordinary headings")
    for (column, field), headings in LITERAL.items():
        for label in headings:
            header, body = HEAD.copy(), ROW.copy()
            header[column] = label
            if "D" in label:
                body[column] = "D"
            view = preview(client, cid, lines(header, body))
            assert view["mapping"].get(field) == label and view["stats"]["ok"] == 1, label
            assert view["stats"]["currency_totals"] == {"CNY": "10.01"}
            if field == "self_card":
                assert "self_account" not in view["mapping"]
    for column, headings in UNPROVED.items():
        for label in headings:
            header = HEAD.copy()
            header[column] = label
            view = preview(client, cid, lines(header, ROW))
            assert label not in view["mapping"].values(), label
    # Both halves say whose number the column holds (F93).
    header = [*HEAD[:2], "交易对方账卡号（对手方账号）", *HEAD[3:]]
    assert preview(client, cid, lines(header, ROW))["mapping"]["counter_account"] == header[2]


@pytest.mark.parametrize("own", ["本人账号", "查询账号"])
@pytest.mark.parametrize("heading", ["对方账号卡号", "交易对方账号卡号", "对手卡号/账号", "对方账卡号"])
def test_one_column_for_the_other_partys_account_or_card_keeps_each_number_as_written(client, make_case, own, heading):
    """对方账号卡号 says the same as 对方账卡号. No number is cut, joined or taken for another one."""
    written = ["12345678901234567", "12-123456789012345", "12345678 a", ""]
    header = ["交易时间", own, heading, "收支标志", "交易金额", "交易网点名称", "现金标志", "账号开户行"]
    rows = [[f"2041-01-0{day} 10:00:11", ROW[1], number, "借", f"{day}.01", "合成网点", "转账", "合成行"]
            for day, number in enumerate(written, 1)]
    view = preview(client, make_case("Synthetic joined heading"), lines(header, *rows))
    assert view["mapping"]["counter_account"] == heading and view["stats"]["ok"] == 4
    assert [row["payee_account"] for row in view["preview"]] == written


@pytest.mark.parametrize("heading", ["对方账号卡号", "对方账卡号"])
def test_a_joined_column_never_replaces_the_other_partys_own_account_column(client, make_case, heading):
    """Another number in it is asked about, as under 对方账卡号."""
    view = preview(client, make_case("Synthetic joined heading beside"), lines([*HEAD, heading], [*ROW, "009999999999"], [*ROW, ROW[2]]))
    assert [row["payee_account"] for row in view["preview"]] == [ROW[2]] * 2
    assert view["table_summary"]["question_counts"] == {"identity_conflict": 1}


@pytest.mark.parametrize("other,number", [("对方账号", "009123450002"), ("对方账号", ""), ("对方卡号", "009123450002"), ("交易对方账号卡号", "009123450002"),
    ("对方银行卡号", "009123450002"), ("对方银行账号", "009123450002"), ("往来账号", "009123450002"), ("对方编号", "009123450002")])
def test_a_joined_column_beside_another_number_waits_where_the_own_column_is_no_plain_one(client, make_case, other, number):
    """Under 本人账号 the two are not compared, so none is dropped in silence."""
    header = ["交易时间", "本人账号", other, "对方账号卡号", "收支标志", "交易金额", "交易网点名称"]
    view = preview(client, make_case("Synthetic joined heading waits"), lines(header, [ROW[0], ROW[1], number, "009999999999", "借", "5.00", "合成网点"]))
    assert not view["table_summary"].get("accepted")


def test_one_odd_cell_never_takes_its_role_from_a_heading(client, make_case):
    """The heading says what its column holds (user ruling of 2026-12-24): a cell nobody can read
    is that row's alone, and every other row keeps its direction, its owner and its counterparty."""
    cid = make_case("Synthetic odd cells")
    for index, heading, bad in [(3, "资金收付标志", "1"), (3, "资金收付标志", "冲"), (3, "交易方向(D:借|C:贷)", "C:借"),
                                (1, "本人账号", "****8888"), (1, "本人账号", "合成文字"), (1, "本人卡号", "00000000"),
                                (2, "对方交易账号", "合成乙"), (6, "对方账号姓名", "009123450002 合成乙")]:
        header, body, good = HEAD.copy(), ROW.copy(), ROW.copy()
        header[index], body[index] = heading, bad
        good[index] = "D" if "D" in heading else ROW[index]
        view = preview(client, cid, lines(header, good, body, good))
        assert heading in view["mapping"].values(), heading
        read = view["preview"][0]
        assert (read["payer_account"], read["payee_account"], read["amount"]) == (ROW[1], ROW[2], "10.01"), (heading, bad)
        # A direction or an owner that cannot be read leaves its own row open; another number is still counted, and so
        # is a flag whose letter and word part, by its word (ruling of 2026-12-24).
        assert view["stats"]["ok"] == (2 if index == 3 and bad != "C:借" or bad == "00000000" else 3), (heading, bad)
        assert {row["source_row"] for row in view["stats"]["bad_examples"]} <= {3}


def test_two_columns_of_one_role_fill_each_other_and_only_a_direction_can_conflict(client, make_case):
    cid = make_case("Synthetic columns of one role")
    header = [*HEAD[:6], "对手名", "对方客户名"]
    view = preview(client, cid, lines(header, [*ROW, "合成丙"], [*ROW, ""]))
    assert [row["payee_name"] for row in view["preview"]] == ["合成丙", "合成乙"]
    header = ["交易时间", "本人账号", "开户账号", "对方账号", "交易金额", "进出标识", "增减标志"]
    rows = [[ROW[0], "", ROW[1], ROW[2], "5.00", "借", ""], [ROW[0], ROW[1], "", ROW[2], "6.00", "", "贷"],
            [ROW[0], ROW[1], ROW[1], ROW[2], "7.00", "借", "贷"]]
    view = preview(client, cid, lines(header, *rows))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2, "conflicting_direction": 1}
    assert [(row["payer_account"], row["payee_account"]) for row in view["preview"]] == [(ROW[1], ROW[2]), (ROW[2], ROW[1])]


def test_two_account_and_card_pairs_retain_physical_rows(client, make_case):
    headings = ["辅助列" + str(n) for n in range(1, 44)]
    values = [""] * len(headings)
    for col, heading, value in [
            (1, "本人卡号", "0007111122"), (2, "本人户名", "合成甲"), (3, "对方卡号", "0008111122"),
            (5, "对方户名", "合成乙"), (6, "交易时间", "2041-01-01 10:00:11"), (7, "借贷标志", "借"),
            (8, "交易金额", "19.11"), (9, "余额", "510.00"), (10, "币种", "CNY"), (15, "本人账号", "0001111122"),
            (20, "对方账号", "0002111122")]:
        headings[col - 1], values[col - 1] = heading, value
    case = make_case("SYN multiple reported instruments")
    later = values.copy()
    later[5], later[6], later[8] = "2041-01-01 10:01:11", "贷", "529.11"
    raw = lines(headings, values, later)
    view = preview(client, case, raw)
    # v6 (user ruling of 2026-12-16): 本人账号 and 本人卡号 name the owner; the
    # counterparty account keys each row and its card is kept apart. v5 kept
    # this layout as a physical source only.
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    assert view["mapping"]["self_account"] == "本人账号" and view["mapping"]["self_card"] == "本人卡号"
    assert _commit(client, case, view)["result"]["ok"] == 2
    base = f"/api/v1/cases/{case}"
    assert client.get(base + f"/sources/{view['import_id']}/file").content == raw


def test_product_number_does_not_pick_the_ledger_owner(client, make_case):
    headings = ["核算账号", "产品号", "姓名", "交易时间", "交易金额", "借贷标志", "对方账号", "对方户名"]
    values = ["0011111111", "0099999999", "合成甲", "2041-01-01 10:00:11", "19.11", "借", "0002111122", "合成乙"]
    case = make_case("SYN product ledger")
    view = preview(client, case, lines(headings, values))
    # From v15 on the account number beside it is the own account; before, the reading took neither.
    assert view["mapping"]["self_account"] == "核算账号" and view["stats"]["ok"] == 1
    assert _commit(client, case, view)["result"]["ok"] == 1
    [flow] = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
    assert (flow["payer_account"], flow["payee_account"]) == ("0011111111", "0002111122")


def test_new_roles_keep_direction_and_separate_the_own_account_from_its_card(client, database, make_case):
    cid = make_case("SYN account and card")
    head = ["交易时间", "本人账号", "对方帐户", "交易方向(D:借|C:贷)", "交易金额", "本人姓名", "对手名", "本人卡号"]
    raw = lines(head, [*ROW[:3], "D", *ROW[4:], "000123452222"],
                ["2041-01-01 09:02:30", *ROW[1:3], "C", "17.39", *ROW[5:], "000123452222"])
    view = preview(client, cid, raw)
    assert view["mapping"]["self_account"] == "本人账号" and view["mapping"]["self_card"] == "本人卡号"
    job = _commit(client, cid, view)
    assert job["result"]["readings"]["table_structure"] == "table-structure-reading-v38"
    cold_reopen(database)
    base = f"/api/v1/cases/{cid}"
    rows = client.get(base + "/flows?granularity=observations").json()["items"]
    assert sorted((row["payer_account"], row["payer_name"], row["payee_account"], row["payee_name"],
                   row["amount"]) for row in rows) == [
        ("001123450001", "合成甲", "009123450002", "合成乙", "10.01"),
        ("009123450002", "合成乙", "001123450001", "合成甲", "17.39")]
    assert client.get(base + f"/sources/{view['import_id']}/file").content == raw


def test_role_evidence_is_local_to_the_physical_region_and_manual_remap_still_wins(client, make_case):
    cid = make_case("SYN alias remap")
    header = [*HEAD[:6], "对手名", "另列"]
    view = preview(client, cid, lines(header, [*ROW, "合成丙"]))
    assert view["mapping"]["counter_name"] == "对手名"
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    remapped = client.post(path + "/preview", json={"mode": view["mode"], "mapping": {
        **view["mapping"], "counter_name": "另列"}}).raise_for_status().json()
    assert remapped["mapping"]["counter_name"] == "另列"
    assert _commit(client, cid, remapped)["result"]["ok"] == 1
    [flow] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert flow["payee_name"] == "合成丙"

    second = [*ROW, "合成丙"]
    second[6] = ""
    plan = table_import.parse(lines(header, second, header, [*ROW, "合成丙"]), suffix=".csv", _structure_reading=True)
    assert [item["header_row"] for item in plan["mapping_evidence"] if item["field"] == "counter_name"] == [3]


def test_csv_archive_and_workbook_see_the_same_roles(client, make_case):
    header = ["交易时间", "本人账号", "对方帐户", "出进标志", "交易金额", "本人户名", "对方客户名"]
    assert_same_everywhere(carried(client, make_case, "ledger.csv", lines(header, ROW)), 1)
    assert_same_everywhere(carried(client, make_case, "ledger.xlsx", workbook_bytes([("SYN", [header, ROW])])), 1)


@pytest.mark.parametrize("archive", [False, True])
def test_v2_ready_is_compared_under_v2_before_v3_can_change_a_row(client, database, make_case, archive):
    cid = make_case("SYN frozen ready")
    raw = lines([*HEAD[:3], "进出标识", *HEAD[4:]], ROW)
    if archive:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as bundle:
            bundle.writestr("ledger.csv", raw)
        raw = output.getvalue()
    view = preview(client, cid, raw, "ledger.zip" if archive else "ledger.csv")
    [stored] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request["_readings"]["table_structure"] == table_structure_reading.VERSION
    request["_readings"]["table_structure"] = 2
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", table_structure_reading.REPREVIEW)
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0


def test_generation_ten_leaves_an_old_mapping_for_review_and_keeps_its_receipt(client, database, make_case, monkeypatch):
    cid = make_case("SYN frozen source")
    raw = lines([*HEAD[:6], "对手名"], ROW)
    with monkeypatch.context() as old:
        old.setattr(table_structure_reading, "role_headers", lambda: False)
        old.setattr(table_structure_reading, "POLICY", "table-structure-reading-v2")
        old.setattr(upgrade_reread, "REREAD_GENERATION", 9)
        old.setattr(imports, "_READING_GATES", {**imports._READING_GATES, "table_structure": (2, table_structure_reading.REPREVIEW)})
        view = preview(client, cid, raw)
        assert "counter_name" not in view["mapping"]
        receipt = _commit(client, cid, view)["result"]
    assert receipt["readings"]["table_structure"] == "table-structure-reading-v2"
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = status(client, cid)["needs_review"]
    assert held["source_id"] == view["import_id"] and held["reason"] == "reread_needs_review"
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + f"/imports/{view['import_id']}").json()["result"] == receipt
    [old] = client.get(base + "/flows").json()["items"]
    assert not old["payee_name"]
    assert preview(client, make_case("SYN current"), raw)["mapping"]["counter_name"] == "对手名"


@pytest.mark.parametrize("heading", ["交易方向(D:借|C:贷)", "借贷方向“D”-借“C”-贷"])
def test_literal_markers_must_agree_with_their_declared_codes(client, make_case, heading):
    cid = make_case("SYN declared codes")
    header = [*HEAD[:3], heading, *HEAD[4:]]
    rows = [[f"2041-01-01 09:01:{10 + index}", *ROW[1:3], code, f"{index + 1}.01", *ROW[5:]]
            for index, code in enumerate(["D:借", "C:贷", "C", "D"])]
    raw = lines(header, *rows)
    view = preview(client, cid, raw)
    assert view["mapping"]["direction"] == heading
    assert _commit(client, cid, view)["result"]["ok"] == 4
    base = f"/api/v1/cases/{cid}"
    flows = client.get(base + "/flows").json()["items"]
    assert {row["amount"]: row["payer_account"] for row in flows} == {
        "1.01": ROW[1], "2.01": ROW[2], "3.01": ROW[2], "4.01": ROW[1]}
    assert client.get(base + f"/sources/{view['import_id']}/file").content == raw
    for bad in ("D:贷", "C:借"):
        # The letter and the word part: the row counts by its word and is asked about (ruling of 2026-12-24).
        parted = preview(client, cid, lines(header, [*ROW[:3], bad, *ROW[4:]]))
        assert parted["mapping"]["direction"] == heading
        assert parted["table_summary"]["reason_counts"] == {"transaction_valid": 1}
        assert parted["table_summary"]["currency_direction_totals"]["CNY"] == (
            {"in": "10.01", "out": "0.00"} if bad == "D:贷" else {"in": "0.00", "out": "10.01"})
        assert _commit(client, cid, parted)["result"]["ok"] == 1
        [record] = client.get(f"/api/v1/cases/{cid}/imports/{parted['import_id']}/records").json()["items"]
        assert json.loads(record["details"]["amount_sign_question"])["field"] == "direction"


@pytest.mark.parametrize("other", ["本人账号", "本方账号", "本人账号/卡号"])
def test_repeated_header_rebinds_amount_before_sampling_any_ledger_values(client, make_case, other):
    cid = make_case("SYN later amount position")
    raw = lines(["交易时间", "本人账号", "对方账号", "借贷标志", "交易金额", "参考值"],
                [*ROW[:5], ""],
                ["交易时间", other, "对方账号", "借贷标志", "余额", "交易金额"],
                ["2041-01-01 09:02:30", *ROW[1:4], "985.50", "14.50"])
    view = preview(client, cid, raw)
    job = _commit(client, cid, view)
    assert job["stage"] == "done"
    base = f"/api/v1/cases/{cid}"
    # v6: the joined 本人账号/卡号 heading is an own column too, read value by value.
    assert client.get(base + "/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": "24.51"}]
    records = client.get(base + f"/imports/{view['import_id']}/records").json()["items"]
    assert records[1]["reason_code"] == "repeated_header"
    assert records[2]["flow_id"]


@pytest.mark.parametrize("extra,agree,disagree", [
    ("进出标识", "支", "贷"), ("交易方向(D:借|C:贷)", "D:借", "C:贷"),
    ("本人账号", ROW[1], "000123456790"), ("对方帐户", ROW[2], "009123450087"),
    ("本人户名", ROW[5], "合成丙"), ("对手名", ROW[6], "合成丁"),
])
def test_a_second_heading_of_one_role_withholds_only_a_direction(client, make_case, extra, agree, disagree):
    """Two directions that disagree leave the row without one, so it waits.

    An account or a name written differently in a second column of the same
    role changes no amount and no direction: the row counts by the first
    heading (user ruling of 2026-12-24) and names both cells.
    """
    direction = extra in ("进出标识", "交易方向(D:借|C:贷)")
    cid = make_case("SYN conflicting " + extra)
    header = HEAD.copy()
    if extra == "本人账号":
        header[3] = "资金收付标志"
    else:
        header[1] = "本人账号"
    second = ["2041-01-01 09:02:30", *ROW[1:4], "14.50", *ROW[5:], disagree]
    view = preview(client, cid, lines([*header, extra], [*ROW, agree], second))
    job = _commit(client, cid, view)
    assert job["stage"] == "done"
    base = f"/api/v1/cases/{cid}"
    records = client.get(base + f"/imports/{view['import_id']}/records").json()["items"]
    assert [row["reason_code"] for row in records] == [
        "transaction_valid", "conflicting_direction" if direction else "transaction_valid"]
    flows = client.get(base + "/flows").json()["items"]
    assert sorted((flow["payer_account"], flow["payee_account"], flow["payer_name"], flow["payee_name"], flow["amount"])
                  for flow in flows) == [(ROW[1], ROW[2], ROW[5], ROW[6], amount)
                                         for amount in ("10.01", "14.50")[:1 if direction else 2]]


def test_changed_amount_column_and_competing_direction_in_each_carrier(client, make_case):
    rows = [
        ["交易时间", "本人账号", "对方账号", "借贷标志", "交易金额", "进出标识"],
        [*ROW[:5], "借"], ["2041-01-01 09:02:30", *ROW[1:5], "贷"],
        ["交易时间", "本人账号", "对方账号", "借贷标志", "余额", "交易金额"],
        ["2041-01-01 09:03:30", *ROW[1:4], "985.50", "14.50"]]
    for name, raw in (("scoped.csv", lines(*rows)), ("scoped.xlsx", workbook_bytes([("Synthetic", rows)]))):
        results = carried(client, make_case, name, raw)
        assert_same_everywhere(results, 2)
        assert results["alone"][3] == {"CNY": "24.51"}
        assert results["alone"][2]["conflicting_direction"] == 1


def test_previous_structure_roles_and_an_explicit_name_remap_do_not_inherit_competition(client, make_case):
    raw = lines([*HEAD, "对手名"], [*ROW, "合成丙"])
    older = table_import.parse(raw, suffix=".csv", _structure_reading=2)
    assert older["rows"][0]["payee_name"] == ROW[6]
    cid = make_case("SYN choose a name")
    view = preview(client, cid, raw)
    # Two names that differ withhold nothing; the first heading is kept.
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    changed = client.post(path + "/preview", json={"mode": view["mode"], "mapping": {
        **view["mapping"], "counter_name": "对手名"}}).raise_for_status().json()
    assert _commit(client, cid, changed)["result"]["ok"] == 1
    [flow] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert flow["payee_name"] == "合成丙"


def test_same_class_card_claims_do_not_compete_with_the_account(client, make_case):
    cid = make_case("SYN two card columns")
    header = [*HEAD, "本方卡号", "本人卡号"]
    first = [*ROW, "0001077123", "0001077123"]
    second = ["2041-01-01 10:02:30", *ROW[1:], "0001077123", "0001077999"]
    view = preview(client, cid, lines(header, first, second))
    # Neither do two card columns that differ: the account names the own side.
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    assert _commit(client, cid, view)["result"]["ok"] == 2
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert {flow["payer_account"] for flow in flows} == {ROW[1]}


def test_one_competing_direction_cannot_be_outvoted_by_the_first_column(client, make_case):
    cid = make_case("SYN only one posting")
    raw = lines(["交易时间", "本人账号", "对方账号", "借贷标志", "交易金额", "进出标识"], [*ROW[:5], "贷"])
    view = preview(client, cid, raw)
    assert view["table_summary"]["reason_counts"] == {"conflicting_direction": 1}
    assert _commit(client, cid, view)["result"]["ok"] == 0
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["items"] == []


def test_two_header_words_in_extra_cells_do_not_discard_the_remaining_ledger():
    head = ["交易时间", "本人账号", "对方账号", "借贷标志", "交易金额", "备注", "摘要"]
    plan = table_import.parse(lines(head, ROW, ["", "", "", "", "", "交易时间", "交易金额"],
                                    ["2041-01-01 10:02:30", *ROW[1:4], "14.50", "", ""]),
                              suffix=".csv", _structure_reading=True)
    assert plan["documents"][0]["header_rows"] == [1]
    assert plan["stats"]["currency_totals"] == {"CNY": "24.51"}


@pytest.mark.parametrize("standalone_amount", [True, False])
def test_split_amounts_check_literal_directions_without_filling_or_mapping_them(client, make_case, standalone_amount):
    cid = make_case("SYN split amount directions")
    header = ["交易时间", "本人账号" if standalone_amount else "本方账号", "对方账号",
              "收入金额", "支出金额", "进出标识", "交易方向(D:借|C:贷)"]
    if standalone_amount:
        header.append("交易金额")
    rows = []
    for n, (incoming, marker, coded) in enumerate([
            (True, "借", ""), (False, "贷", ""), (True, "贷", "C:贷"),
            (False, "", ""), (True, "贷", "D:借"), (False, "", "D:借")], 1):
        value = f"{n}.01"
        values = [f"2041-01-01 09:01:{10 + n}", *ROW[1:3], value if incoming else "",
                  "" if incoming else value, marker, coded]
        rows.append([*values, value] if standalone_amount else values)
    view = preview(client, cid, lines(header, *rows))
    assert "direction" not in view["mapping"]
    assert view["table_summary"]["reason_counts"] == {"conflicting_direction": 3, "transaction_valid": 3}
    assert _commit(client, cid, view)["result"]["ok"] == 3
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert {r["amount"]: r["payer_account"] for r in flows} == {"3.01": ROW[2], "4.01": ROW[1], "6.01": ROW[1]}


def test_two_unmapped_direction_labels_can_only_contradict_a_signed_amount(client, make_case):
    cid = make_case("SYN multiple direction labels")
    header = ["交易时间", "本方账号", "对方账号", "交易金额", "进出标识", "资金收付标志"]
    raw = lines(header, [*ROW[:3], "-10.01", "借", "贷"], ["2041-01-01 09:02:30", *ROW[1:3], "-20.02", "借", ""])
    view = preview(client, cid, raw)
    assert "direction" not in view["mapping"]
    assert view["table_summary"]["reason_counts"] == {"conflicting_direction": 1, "transaction_valid": 1}
    assert _commit(client, cid, view)["result"]["ok"] == 1
    [flow] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert (flow["amount"], flow["payer_account"]) == ("20.02", ROW[1])


def test_split_positions_keep_v2_replay_and_explicit_direction_selection(client, make_case):
    header = ["交易时间", "本方账号", "对方账号", "交易金额", "收入金额", "支出金额", "进出标识", "另列"]
    raw = lines(header, [*ROW[:3], "10.01", "10.01", "", "借", "贷"])
    legacy = table_import.parse(raw, suffix=".csv", _structure_reading=2)
    assert legacy["stats"]["ok"] == 1 and "direction" not in legacy["mapping"]
    cid = make_case("SYN explicit direction")
    view = preview(client, cid, raw)
    assert view["stats"]["ok"] == 0
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    edited = client.post(path + "/preview", json={"mode": view["mode"], "mapping": {
        **view["mapping"], "direction": "另列"}}).raise_for_status().json()
    assert edited["mapping"]["direction"] == "另列"
    # Choosing a direction cannot erase independent monetary evidence.
    assert _commit(client, cid, edited)["result"]["ok"] == 0


def test_a_marker_beside_a_blank_one_gives_the_direction_and_two_that_differ_wait(client, make_case):
    """A blank cell is no record (user ruling of 2026-12-24): the other marker's word stands."""
    cid = make_case("SYN two direction labels")
    header = ["交易时间", "本方账号", "对方账号", "交易金额", "进出标识", "资金收付标志"]
    raw = lines(header, [*ROW[:3], "10.01", "借", "贷"],
                ["2041-01-01 09:02:30", *ROW[1:3], "20.02", "贷", ""])
    view = preview(client, cid, raw)
    assert view["table_summary"]["reason_counts"] == {"conflicting_direction": 1, "transaction_valid": 1}
    assert _commit(client, cid, view)["result"]["ok"] == 1
    [flow] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert (flow["amount"], flow["payee_account"]) == ("20.02", ROW[1])


def test_direction_check_uses_the_final_reading_of_a_negative_expense_column(client, make_case):
    cid = make_case("SYN negative expense notation")
    header = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "进出标识"]
    raw = lines(header, [*ROW[:3], "", "-10.01", "借"],
                ["2041-01-01 09:02:30", *ROW[1:3], "", "-20.02", "贷"])
    view = preview(client, cid, raw)
    assert view["table_summary"]["reason_counts"] == {"conflicting_direction": 1, "transaction_valid": 1}
    assert _commit(client, cid, view)["result"]["ok"] == 1
    [flow] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert (flow["amount"], flow["payer_account"]) == ("10.01", ROW[1])


def _query_ledger(label):
    header = [label, "证件号码(查询条件)", "查询账号", "本方账号", "本方卡号", "交易时间", "借贷标志",
              "交易金额", "交易余额", "交易对方账号", "交易对方卡号", "交易对方名称", "币种"]
    rows = [["合成甲", "SYN-ID", ROW[1], ROW[1], "005555550001", f"2041-01-01 09:0{n}:30", marker,
             amount, balance, f"00912345000{n}", f"00999999000{n}", "合成乙", "CNY"]
            for n, (marker, amount, balance) in enumerate([("借", "10.01", "89.99"), ("贷", "17.39", "107.38")], 1)]
    return header, rows


@pytest.mark.parametrize("label", ["查询账号姓名", "查询账户名称"])
def test_query_account_name_requires_the_same_independent_account_in_every_row(client, database, make_case, label):
    cid = make_case("SYN matching account")
    header, rows = _query_ledger(label)
    raw = lines(header, *rows)
    view = preview(client, cid, raw)
    assert view["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    assert view["mapping"]["self_name"] == label
    [proof] = [item for item in view["table_summary"]["mapping_evidence"] if item["field"] == "self_name"]
    assert (proof["member_path"], proof["header_row"], proof["column_index"], proof["basis"]) == (
        "table.csv", "1", "1", "matched_query_account_name")
    assert (proof["query_account_column"], proof["own_account_column"]) == ("3", "4")
    result = _commit(client, cid, view)["result"]
    assert result["ok"] == 2 and result["table_summary"]["currency_totals"] == {"CNY": "27.40"}
    cold_reopen(database)
    base = f"/api/v1/cases/{cid}"
    written = client.get(base + "/flows?granularity=observations").json()["items"]
    assert sorted((r["amount"], r["payer_name"], r["payee_name"]) for r in written) == [
        ("10.01", "合成甲", "合成乙"), ("17.39", "合成乙", "合成甲")]
    assert client.get(base + f"/imports/{view['import_id']}").json()["result"] == result
    assert client.get(base + f"/sources/{view['import_id']}/file").content == raw


def test_a_query_subject_is_a_located_choice_never_a_holder_by_repetition(client, make_case):
    cid = make_case("SYN query subject")
    for label in ("姓名(查询条件)", "企业名称(查询条件)", "企业名称/姓名（查询条件）", "查询对象名称"):
        header, rows = _query_ledger(label)
        view = preview(client, cid, lines(header, *rows))
        assert "self_name" not in view["mapping"]
        assert view["stats"]["ok"] == 2
        [document] = view["table_summary"]["documents"]
        [pending] = document["pending_mapping"]
        assert pending["field"] == "self_name"
        assert pending["cells"] == [{"row": 1, "column": 1, "value": label}]
        assert pending["reason_code"] == "query_name_unverified"
        assert not view["preview"][0]["payer_name"] and not view["preview"][1]["payee_name"]


def test_query_name_competition_and_unproved_ownership_never_fill_a_name(client, make_case):
    cid = make_case("SYN query conflicts")
    header, rows = _query_ledger("查询账号姓名")
    for column, replacement in [(0, "合成丙"), (0, "合成甲001"), (2, ""), (2, "01123450001"), (2, ROW[2]),
                                (3, ""), (3, "***1234"), (3, ROW[2]), (6, "未知")]:
        changed = [row.copy() for row in rows]
        changed[1][column] = replacement
        assert "self_name" not in preview(client, cid, lines(header, *changed))["mapping"]
    assert "self_name" not in preview(client, cid, lines(header, rows[0]))["mapping"]
    for extra in ("查询对象名称", "查询账户名称", "支付账号", "查询账号姓名"):
        view = preview(client, cid, lines([*header, extra], *[[*row, "合成丙"] for row in rows]))
        assert "self_name" not in view["mapping"]
    for direct in ("本方户名", "本人户名", "本端户名", "本方账户名", "本方账号名称"):
        view = preview(client, cid, lines([*header, direct], [*rows[0], "合成丙"], [*rows[1], ""]))
        assert view["mapping"]["self_name"] == direct
        assert view["preview"][0]["payer_name"] == "合成丙" and not view["preview"][1]["payee_name"]
        assert view["stats"]["ok"] == 2


def test_new_holder_labels_follow_their_physical_region_and_preserve_the_previous_reader(client, make_case):
    header = [*HEAD[:5], "本端户名", HEAD[6]]
    second = ["本方账号名称", *HEAD[1:4], "余额", "交易金额", "交易时间"]
    later = ["合成丙", ROW[1], ROW[2], "贷", "912.34", "13.50", "2041-01-02 10:03:04"]
    raw = lines(header, ROW, second, later)
    older = table_import.parse(raw, suffix=".csv", _structure_reading=3)
    assert "self_name" not in older["mapping"]
    assert table_structure_reading.readings_of(older) == {"table_structure": "table-structure-reading-v3"}
    view = preview(client, make_case(), raw)
    assert [(r["header_row"], r["column_index"]) for r in view["table_summary"]["mapping_evidence"]
            if r["field"] == "self_name"] == [("1", "6"), ("3", "1")]
    assert view["stats"]["currency_totals"] == {"CNY": "23.51"}
    assert [r["amount"] for r in view["preview"]] == ["10.01", "13.50"]


def test_a_later_region_cannot_change_an_existing_name_during_upgrade(client, database, make_case, monkeypatch):
    cid = make_case("SYN later holder scope")
    later = ["2041-01-02 10:03:04", *ROW[1:3], "贷", "13.50", "合成丙", ROW[6]]
    raw = lines(HEAD, ROW, [*HEAD[:5], "本端户名", HEAD[6]], later)
    with monkeypatch.context() as old:
        old.setattr(table_import, "_second_parts", lambda *args, card_header=None: ({}, set(), {}))  # v3 read on below a heading it did not know.
        old.setattr(table_structure_reading, "holder_names", lambda: False)
        old.setattr(table_structure_reading, "POLICY", "table-structure-reading-v3")
        old.setattr(upgrade_reread, "REREAD_GENERATION", 11)
        old.setattr(imports, "_READING_GATES", {**imports._READING_GATES, "table_structure": (3, table_structure_reading.REPREVIEW)})
        view = preview(client, cid, raw)
        receipt = _commit(client, cid, view)["result"]
    base = f"/api/v1/cases/{cid}"
    old_rows = client.get(base + "/flows?granularity=observations").json()["items"]
    assert {row["amount"]: row["payee_name"] for row in old_rows} == {"10.01": ROW[6], "13.50": ""}
    assert receipt["readings"]["table_structure"] == "table-structure-reading-v3"
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = status(client, cid)["needs_review"]
    assert (held["source_id"], held["reason"]) == (view["import_id"], "reread_needs_review")
    assert client.get(base + f"/imports/{view['import_id']}").json()["result"] == receipt
    assert client.get(base + "/flows?granularity=observations").json()["items"] == old_rows
    current = preview(client, make_case("SYN fresh holder scope"), raw)
    assert current["mapping"] == view["mapping"]
    assert current["preview"][1]["payee_name"] == "合成丙"


@pytest.mark.parametrize("archive", [False, True])
def test_v3_ready_with_a_new_holder_role_requires_a_fresh_preview(client, database, make_case, archive):
    cid = make_case("SYN v3 ready")
    raw = lines([*HEAD[:5], "本端户名", HEAD[6]], ROW)
    if archive:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as bundle:
            bundle.writestr("ledger.csv", raw)
        raw = output.getvalue()
    view = preview(client, cid, raw, "ledger.zip" if archive else "ledger.csv")
    [stored] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    request["_readings"]["table_structure"] = 3
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", table_structure_reading.REPREVIEW)
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0


def test_secondary_name_requires_independent_sources_and_no_instrument_conflict(client, make_case):
    cid = make_case("SYN conditional name")
    header, rows = _query_ledger("查询账号姓名")
    for extra, value in [("查询卡号", "002234560001"), ("商户号", "SYN-shop"), ("终端号", "SYN-terminal"),
                         ("代理人姓名", "合成乙")]:
        view = preview(client, cid, lines([*header, extra], *[[*row, value] for row in rows]))
        assert "self_name" not in view["mapping"]
    for index in (1, 2, 3):
        raw = lines(*(row[:index] + row[index + 1:] for row in [header, *rows]))
        assert "self_name" not in preview(client, cid, raw)["mapping"]
    other = rows[1].copy()
    other[2] = other[3] = "009876000012"
    assert "self_name" not in preview(client, cid, lines(header, rows[0], other))["mapping"]


def test_query_names_remain_bound_to_their_sheet_and_manual_choice(client, make_case):
    cid = make_case("SYN holder sheets")
    first, rows = _query_ledger("查询账号姓名")
    other = ["查询对象名称", *first[1:]]
    raw = workbook_bytes([("合成账户", [first, *rows]), ("合成查询", [other, *rows])])
    view = preview(client, cid, raw, "synthetic.xlsx")
    summary = view["table_summary"]
    [resolved, pending] = summary["documents"]
    assert resolved["mapping"]["self_name"] == "查询账号姓名"
    assert "self_name" not in pending["mapping"]
    assert pending["pending_mapping"][0]["cells"] == [{"row": 1, "column": 1, "value": "查询对象名称"}]
    assert not pending["pending_mapping"][0]["manual_choice"]
    assert [item["member_path"] for item in summary["mapping_evidence"] if item["field"] == "self_name"] == [
        resolved["member_path"]]
    single = preview(client, cid, lines([*HEAD[:5], "本端户名", HEAD[6], "另列"], [*ROW, "合成改选"]))
    assert single["mapping"]["self_name"] == "本端户名"
    path = f"/api/v1/cases/{cid}/imports/{single['import_id']}"
    changed = client.post(path + "/preview", json={"mode": single["mode"],
                          "mapping": {**single["mapping"], "self_name": "另列"}}).raise_for_status().json()
    assert changed["mapping"]["self_name"] == "另列"
    assert _commit(client, cid, changed)["result"]["ok"] == 1
    [written] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert written["payer_name"] == "合成改选"


def test_query_subject_requires_a_manual_mapping_and_current_preview(client, database, make_case):
    cid = make_case("SYN manual query name")
    header, rows = _query_ledger("姓名(查询条件)")
    raw = lines(header, *rows)
    view = preview(client, cid, raw)
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    [pending] = view["table_summary"]["documents"][0]["pending_mapping"]
    assert pending["manual_choice"] and view["automatic"]
    mapping = {**view["mapping"], "self_name": header[0]}
    body = {"mode": "B", "mapping": mapping, "ready_revision": view["ready_evidence"]["revision"]}
    changed = client.post(path + "/preview", json=body).raise_for_status().json()
    assert changed["mapping"]["self_name"] == header[0]
    assert not changed["table_summary"]["documents"][0].get("pending_mapping")
    assert [entry for entry in changed["table_summary"]["mapping_evidence"] if entry["basis"] == "manual_override"] == [
        entry for entry in changed["table_summary"]["mapping_evidence"] if entry["field"] == "self_name"]
    assert changed["preview"][0]["payer_name"] == changed["preview"][1]["payee_name"] == "合成甲"
    assert client.post(path + "/preview", json={**body, "mapping": view["mapping"]}).status_code == 409
    result = _commit(client, cid, changed)["result"]
    [evidence] = [entry for entry in result["table_summary"]["mapping_evidence"] if entry["field"] == "self_name"]
    assert (evidence["basis"], evidence["header_row"], evidence["column_index"]) == ("manual_override", "1", "1")
    assert not any(entry["field"] != "self_name" and entry["basis"] == "manual_override"
                   for entry in result["table_summary"]["mapping_evidence"])
    assert result["ok"] == 2
    cold_reopen(database)
    assert client.get(path).json()["result"] == result
    written = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations").json()["items"]
    assert sorted((r["amount"], r["payer_name"], r["payee_name"]) for r in written) == [
        ("10.01", "合成甲", "合成乙"), ("17.39", "合成乙", "合成甲")]


def test_automatic_import_keeps_the_query_column_unmapped_in_the_receipt(client, make_case):
    cid = make_case("SYN entry without accepting a query name")
    header, rows = _query_ledger("姓名(查询条件)")
    view = preview(client, cid, lines(header, *rows))
    assert view["automatic"]
    result = _commit(client, cid, view)["result"]
    assert result["ok"] == 2
    assert result["table_summary"]["documents"] == view["table_summary"]["documents"]
    assert not any(row["field"] == "self_name" for row in result["table_summary"]["mapping_evidence"])
    written = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations").json()["items"]
    assert sorted((r["amount"], r["payer_name"] or "", r["payee_name"] or "") for r in written) == [
        ("10.01", "", "合成乙"), ("17.39", "合成乙", "")]


@pytest.mark.parametrize("heading", ["本端户名", "查询账号姓名"])
def test_editing_other_fields_does_not_claim_a_user_selected_the_holder(client, make_case, heading):
    cid = make_case("SYN holder provenance")
    header, rows = _query_ledger(heading)
    view = preview(client, cid, lines([*header, "交易发生地"], *[[*row, "合成地点"] for row in rows]))
    assert view["mapping"]["self_name"] == heading
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview"

    def change(source, **override):
        return client.post(path, json={"mode": "B", "mapping": {**source["mapping"], **override},
                                      "ready_revision": source["ready_evidence"]["revision"]}).raise_for_status().json()

    def own(source):
        return [row for row in source["table_summary"]["mapping_evidence"] if row["field"].startswith("self_")]

    edited = change(view, summary="交易发生地")
    assert own(edited) == own(view)
    moved = change(edited, self_account="查询账号")
    assert [(row["field"], row["column_index"]) for row in own(moved) if row["basis"] == "manual_override"] == [
        ("self_account", "3")]


def test_two_pending_regions_cannot_change_each_other_through_a_whole_file_mapping(client, make_case):
    first = [*HEAD[:5], "姓名(查询条件)", HEAD[6]]
    second = ["查询对象名称", *HEAD[1:4], "余额", "交易金额", "交易时间"]
    later = ["合成丙", ROW[1], ROW[2], "贷", "912.34", "13.50", "2041-01-02 10:03:04"]
    view = preview(client, make_case(), lines(first, ROW, second, later))
    [document] = view["table_summary"]["documents"]
    assert [(item["cells"], item["manual_choice"]) for item in document["pending_mapping"]] == [
        ([{"row": 1, "column": 6, "value": first[5]}], False),
        ([{"row": 3, "column": 1, "value": second[0]}], False)]


@pytest.mark.parametrize("workbook", [False, True])
def test_query_subject_selection_cannot_spread_to_a_second_region(client, make_case, workbook):
    cid = make_case("SYN repeated query label")
    head = [*HEAD[:5], "姓名(查询条件)", HEAD[6]]
    later = ["2041-01-02 10:03:04", ROW[1], ROW[2], "贷", "13.50", "合成丙", ROW[6]]
    if workbook:
        raw = workbook_bytes([("合成表一", [head, ROW]), ("合成表二", [head, later])])
        view = preview(client, cid, raw, "synthetic.xlsx")
    else:
        view = preview(client, cid, lines(head, ROW, head, later))
    pending = [item for doc in view["table_summary"]["documents"] for item in doc["pending_mapping"]]
    assert len(pending) == 2 and all(not item["manual_choice"] for item in pending)
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    mapping = {**view["mapping"], "self_name": head[5]}
    rejected = client.post(path + "/preview", json={"mode": view["mode"], "mapping": mapping,
                           "ready_revision": view["ready_evidence"]["revision"]})
    assert rejected.status_code == 422
    assert _commit(client, cid, view)["result"]["ok"] == 2
    items = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert sorted((r["amount"], r["payer_name"] or "", r["payee_name"] or "") for r in items) == [
        ("10.01", "", "合成乙"), ("13.50", "合成乙", "")]


def test_overlapping_import_uses_registered_v3_roles(client, make_case, monkeypatch):
    from app.services import import_posting_overlap as overlap

    cid = make_case("SYN v3 overlap")
    head = ["交易时间", "本人账号", "对方账号", "进出标识", "交易金额", "余额", "摘要", "交易流水号", "未映射编号"]
    first = [*ROW[:5], "1000.00", "合成交易", "REF-9901", "序列-001"]
    second = ["2041-01-01 10:00:00", *first[1:4], "15.10", "984.90", "合成交易", "REF-9902", "序列-002"]
    policy = "table-structure-reading-v3"
    with monkeypatch.context() as old:
        old.setattr(table_structure_reading, "holder_names", lambda: False)
        old.setattr(table_structure_reading, "POLICY", policy)
        old.setattr(upgrade_reread, "REREAD_GENERATION", 11)
        old.setitem(imports._READING_GATES, "table_structure", (3, table_structure_reading.REPREVIEW))
        view = preview(client, cid, lines(head, first), "old.csv")
        assert _commit(client, cid, view)["result"]["readings"]["table_structure"] == policy
    seen = []
    original_rows = overlap._original_rows

    def observe(session, *args, **kwargs):
        originals = original_rows(session, *args, **kwargs)
        if session.get("import_id") == view["import_id"]:
            seen.extend(set(row[10]) for row in originals.values())
        return originals

    monkeypatch.setattr(overlap, "_original_rows", observe)
    later = preview(client, cid, lines(head, first, second), "later.csv")
    assert _commit(client, cid, later)["stage"] == "done"
    assert seen and all({1, 3} <= mapped for mapped in seen)
    saved = {"request_json": json.dumps({"_readings": {"table_structure": 3}})}
    assert overlap._registered_readings(saved)["table_structure"] == policy


@pytest.mark.parametrize("order", [("本人户名", "账户中文名"), ("账户中文名", "本人户名")])
def test_new_holder_rule_cannot_break_an_existing_role_tie(client, make_case, order):
    cid = make_case("SYN competing owner names")
    head = [*HEAD[:5], HEAD[6], *order]
    raw = lines(head, [*ROW[:5], ROW[6], "合成甲", "合成丙"])
    view = preview(client, cid, raw)
    assert "self_name" not in view["mapping"]
    assert _commit(client, cid, view)["result"]["ok"] == 1
    [written] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    # Two names differ: the row counts under the heading that writes 户名, in either order (2026-12-24).
    assert written["amount"] == "10.01" and written["payer_name"] == ("合成甲", "合成丙")[order.index("本人户名")]
    assert written["payee_name"] == ROW[6]


def _v4_reader(old):
    old.setattr(table_structure_reading, "summary_descriptions", lambda: False)
    old.setattr(table_structure_reading, "remark_columns", lambda: False)  # Read 摘要描述 too, since v26.
    old.setattr(table_structure_reading, "POLICY", "table-structure-reading-v4")
    old.setattr(upgrade_reread, "REREAD_GENERATION", 17)
    old.setitem(imports._READING_GATES, "table_structure", (4, table_structure_reading.REPREVIEW))


def test_isolated_trial_reads_the_summary_as_the_formal_entry_and_keeps_its_direction_proof(client, make_case, monkeypatch):
    from test_import_posting_role_trial import no_models
    no_models(client, monkeypatch)
    cid = make_case("SYN original direction")
    raw = lines([*HEAD, "摘要描述"], [*ROW, "转账"])
    view = preview(client, cid, raw)
    assert view["mapping"]["summary"] == "摘要描述"
    body = {"revision": view["layout_review"]["revision"], "member_path": "table.csv",
            "header_row": 1, "source_row": 2, "field": "own_direction_amount"}
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}/layout-review/model-trial"
    reply = client.post(path, json=body).raise_for_status().json()
    assert (reply["state"], reply["reason"]) == ("rule", "source_posting_roles_rule")
    proof = reply["packet"]["facts"]["source_posting_roles"]
    assert (proof["direction_column"], proof["amount_column"], proof["financial_admission"]) == (4, 5, False)
    assert proof["rows"] == [{"source_row": 2, "direction": "out", "amount_column": 5}]


@pytest.mark.parametrize("archive", [False, True])
def test_v4_ready_keeps_the_holder_and_rejects_a_changed_summary(client, make_case, monkeypatch, archive):
    cid = make_case("SYN v4 description ready")
    head = [*HEAD[:5], "本端户名", HEAD[6], "摘要描述"]
    raw = lines(head, [*ROW, "合成说明"])
    older = table_import.parse(raw, suffix=".csv", _structure_reading=4)
    assert older["mapping"]["self_name"] == "本端户名" and "summary" not in older["mapping"]
    assert table_structure_reading.readings_of(older) == {"table_structure": "table-structure-reading-v4"}
    if archive:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as bundle:
            bundle.writestr("ledger.csv", raw)
        raw = output.getvalue()
    name = "ledger.zip" if archive else "ledger.csv"
    with monkeypatch.context() as old:
        _v4_reader(old)
        view = preview(client, cid, raw, name)
    # An upgraded process has the durable v4 session but no old in-memory plan.
    imports.import_preview_cache.discard(view["import_id"])
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", table_structure_reading.REPREVIEW)
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0
    current = preview(client, cid, raw, name)
    assert _commit(client, cid, current)["result"]["ok"] == 1
    [row] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert (row["summary"], row["payer_name"], row["amount"]) == ("合成说明", ROW[5], "10.01")


@pytest.mark.parametrize("additional,restored", [(False, False), (True, False), (True, True)])
def test_an_older_description_cannot_book_the_same_row_again(
        client, database, make_case, monkeypatch, additional, restored):
    cid = make_case("SYN registered v4 description")
    head = [*HEAD, "摘要描述"]
    first = [*ROW, "合成说明甲"]
    raw = lines(head, first)
    with monkeypatch.context() as old:
        _v4_reader(old)
        view = preview(client, cid, raw)
        receipt = _commit(client, cid, view)["result"]
    assert receipt["readings"]["table_structure"] == "table-structure-reading-v4"
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = status(client, cid)["needs_review"]
    assert (held["source_id"], held["reason"]) == (view["import_id"], "reread_needs_review")
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + f"/imports/{view['import_id']}").json()["result"] == receipt
    if restored:
        package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
        cid = client.post("/api/cases/import", files={"file": ("old.fundcase", package)}).raise_for_status().json()["case_id"]
        base = f"/api/v1/cases/{cid}"
    if additional:
        raw = lines(head, first, ["2041-02-01 08:00:10", *ROW[1:], "合成说明乙"])
    later = preview(client, cid, raw, "later.csv")
    job = _commit(client, cid, later)
    assert job["stage"] == "done"
    # In another file the same cells are the same row, a repeat of the registered one (posting-identity-v14). The
    # very bytes the old reading registered are held, and name the source to withdraw (F75).
    assert (job["result"]["rows_dup"], job["result"]["table_summary"]["unresolved"]) == ((1, 0) if additional else (0, 1))
    rows = client.get(base + "/flows?granularity=observations").json()["items"]
    assert sorted((r["summary"], r["amount"]) for r in rows) == (
        [("", "10.01"), ("合成说明乙", "10.01")] if additional else [("", "10.01")])


@pytest.mark.parametrize("description", ["合成说明甲", ""])
def test_withdrawing_the_older_batch_keeps_only_agreeing_description_support(
        client, database, make_case, monkeypatch, description):
    cid = make_case("SYN description duplicate support")
    head = [*HEAD, "摘要描述"]
    first = [*ROW, description]
    raw = lines(head, first)
    with monkeypatch.context() as old:
        _v4_reader(old)
        original = _commit(client, cid, preview(client, cid, raw))["result"]
    assert original["readings"]["table_structure"] == "table-structure-reading-v4"
    base = f"/api/v1/cases/{cid}"

    def observations(case):
        return sorted((r["summary"], r["amount"]) for r in client.get(
            f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"])

    def restored():
        package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
        response = client.post("/api/cases/import", files={"file": ("old.fundcase", package)})
        assert response.status_code == 200, response.text
        return response.json()["case_id"]

    for attempt in range(2):
        repeat = _commit(client, cid, preview(client, cid, raw, "repeat.csv"))["result"]
        assert repeat["readings"]["table_structure"] == "table-structure-reading-v38"
        assert (repeat["ok"], repeat["rows_dup"], repeat["table_summary"]["unresolved"]) == (
            (0, 0, 1) if description else (0, 1, 0))
        assert observations(cid) == [("", "10.01")]
        if not attempt:
            client.delete(base + f"/sources/{repeat['source_id']}/operation",
                          params={"expected_batch_id": repeat["batch_id"]}).raise_for_status()
            assert observations(cid) == [("", "10.01")]
    assert observations(restored()) == [("", "10.01")]
    client.delete(base + f"/sources/{original['source_id']}/operation",
                  params={"expected_batch_id": original["batch_id"]}).raise_for_status()
    cold_reopen(database)
    assert observations(cid) == observations(restored()) == [(description, "10.01")]  # It waited because of the older file alone.
    expanded = lines(head, first, ["2041-02-01 08:00:10", *ROW[1:], "合成说明乙"])
    later = _commit(client, cid, preview(client, cid, expanded, "later.csv"))
    assert later["stage"] == "done"
    assert observations(cid) == observations(restored()) == sorted([(description, "10.01"), ("合成说明乙", "10.01")])


@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
def test_a_changed_description_does_not_lend_old_money_a_conflicting_summary(client, make_case, monkeypatch, carrier):
    from test_total_line_and_grouped_rows import _uploader
    cid = make_case(f"SYN joined description {carrier}")
    raw = lines([*HEAD, "摘要", "摘要描述"], [*ROW, "合成甲项", "合成补充"],
                ["2041-02-01", *ROW[1:], "合成乙项", "合成乙项"])
    with monkeypatch.context() as old:
        _v4_reader(old)
        _uploader(client, cid, carrier, "book.csv", raw)
    conflict, same = _uploader(client, cid, carrier, "book.csv", raw)
    assert (conflict["disposition"], conflict["reason_code"], conflict["flow_id"]) == (
        "unresolved", "conflicting_field", None)
    assert "摘要" in conflict["details"]["reason"]
    assert "source_ledger_evidence" not in conflict["details"]
    assert same["disposition"] == "duplicate" and same["flow_id"]
    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    restored = client.post("/api/cases/import", files={"file": ("old.fundcase", package)})
    assert restored.status_code == 200, restored.text
    rows = client.get(f"/api/v1/cases/{restored.json()['case_id']}/flows").json()["items"]
    assert sorted((r["summary"], r["amount"]) for r in rows) == [("合成乙项", "10.01"), ("合成甲项", "10.01")]


@pytest.mark.parametrize("texts", [("合成说明甲", "合成说明乙"), ("合成说明乙", "合成说明甲"), ("合成说明甲", "合成说明甲")])
def test_two_descriptions_without_a_balance_or_a_number_count_both_and_are_asked(client, make_case, texts):
    """Without a balance or a number nothing proves two rows with two descriptions one payment: both count, and one
    question is asked (ruling of 2026-12-25). A row written alike in both exports counts once, as the fuller export has it."""
    alike = texts[0] == texts[1]
    cid = make_case("SYN current descriptions")
    for text, counted in zip(texts, ((1, 0), (0, 1) if alike else (1, 0))):
        view = preview(client, cid, lines([*HEAD, "摘要描述"], [*ROW, text]))
        result = _commit(client, cid, view)["result"]
        assert (result["ok"], result["rows_dup"]) == counted
    result = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations").json()
    assert sorted((r["summary"], r["amount"]) for r in result["items"]) == sorted({(text, "10.01") for text in texts})
    asked = client.get(f"/api/v1/cases/{cid}/stats").json()["undecided_groups"]
    assert asked == ([] if alike else [{"currency": "CNY", "count": 1}])


@pytest.mark.parametrize("field,value", [("primary", ""), ("summary", ""), ("balance", "77.10"),
                                         ("counter_name", "合成丙"), ("channel", "合成柜面"), ("trade_no", "SYN-REF-123")])
def test_v4_record_and_changed_v5_manual_mapping_cannot_support_one_flow(
        client, database, make_case, monkeypatch, field, value):
    from test_mirror_pending_groups import export_import
    cid = make_case(f"SYN manual mapping {field}")
    raw = (lines([*HEAD, "备用列"], [*ROW, value]) if value else
           lines([*HEAD, "备注", "摘要"], [*ROW, "合成甲项", "合成乙项"]))
    with monkeypatch.context() as old:
        _v4_reader(old)
        original = _commit(client, cid, preview(client, cid, raw))["result"]
    assert original["readings"]["table_structure"] == "table-structure-reading-v4"
    base = f"/api/v1/cases/{cid}"
    view = preview(client, cid, raw)
    ready = view.get("ready_evidence") or view["layout_review"]
    body = {"mode": view["mode"], "mapping": view["mapping"], "ready_revision": ready["revision"]}
    if field == "primary":
        body["column_edits"] = [{"member_path": "table.csv", "header_row": 1, "column": 9,
                                 "fields": ["summary"], "primary": "summary"}]
    else:
        body["mapping"] = {**view["mapping"], field: "备用列" if value else "摘要"}
    updated = client.post(base + f"/imports/{view['import_id']}/preview", json=body).raise_for_status().json()
    job = _commit(client, cid, updated)
    assert job["stage"] == "done", job
    _, restored = export_import(client, cid)
    assert client.get(base + f"/imports/{original['source_id']}").json()["result"] == original
    assert job["result"]["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 0)
    for case in (cid, restored):
        [entry] = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
        assert (entry["summary"], entry["amount"]) == ("" if value else "合成甲项；合成乙项", "10.01")
        assert (entry["payee_name"], entry["balance"], entry["trade_no"], entry["channel"]) == (ROW[6], None, "", "")
    client.delete(base + f"/sources/{original['source_id']}/operation",
                  params={"expected_batch_id": original["batch_id"]}).raise_for_status()
    cold_reopen(database)
    # It waited because of the withdrawn file alone: now it counts, as it is mapped.
    _, restored = export_import(client, cid)
    for case in (cid, restored):
        [entry] = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
        assert entry["amount"] == "10.01"
        assert str(entry[{"counter_name": "payee_name", "primary": "summary"}.get(field, field)]) == (value or "合成乙项")


@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
@pytest.mark.parametrize("version,gate,column,label", [
    (2, "role_headers", 6, "对手名"), (3, "holder_names", 5, "本端户名")])
def test_v2_and_v3_keep_their_existing_duplicate_policy_for_later_holder_labels(
        client, make_case, monkeypatch, carrier, version, gate, column, label):
    from test_total_line_and_grouped_rows import _uploader
    cid = make_case(f"SYN historic duplicate {version} {carrier}")
    head = HEAD.copy()
    head[column] = label
    raw = lines(head, ROW)
    with monkeypatch.context() as old:
        old.setattr(table_structure_reading, gate, lambda: False)
        old.setattr(table_structure_reading, "POLICY", f"table-structure-reading-v{version}")
        old.setitem(imports._READING_GATES, "table_structure", (version, table_structure_reading.REPREVIEW))
        [original] = _uploader(client, cid, carrier, "book.csv", raw)
    [again] = _uploader(client, cid, carrier, "book.csv", raw)
    assert (again["disposition"], again["flow_id"]) == ("duplicate", original["flow_id"])
    [row] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert (row["amount"], row["payer_name" if column == 5 else "payee_name"]) == ("10.01", "")


def test_new_description_on_a_later_sheet_preserves_the_registered_reading(client, database, make_case, monkeypatch):
    cid = make_case("SYN later description")
    raw = workbook_bytes([("A", [HEAD, ROW]), ("B", [[*HEAD, "摘要描述"], ["2041-02-01", *ROW[1:], "合成附注"]])])
    with monkeypatch.context() as old:
        _v4_reader(old)
        view = preview(client, cid, raw, "statement.xlsx")
        receipt = _commit(client, cid, view)["result"]
    cold_reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = status(client, cid)["needs_review"]
    assert (held["source_id"], held["reason"]) == (view["import_id"], "reread_needs_review")
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + f"/imports/{view['import_id']}").json()["result"] == receipt
    assert [r["summary"] for r in client.get(base + "/flows").json()["items"]] == ["", ""]
    current = client.post(base + f"/reread/sources/{view['import_id']}/preview").raise_for_status().json()
    assert current["mapping"] == view["mapping"]
    assert [r["summary"] for r in current["preview"]] == ["", "合成附注"]
    assert _commit(client, cid, current)["stage"] == "done"
    cold_reopen(database)
    assert sorted(r["summary"] for r in client.get(base + "/flows").json()["items"]) == ["", "合成附注"]
    assert status(client, cid)["needs_review"] == []
