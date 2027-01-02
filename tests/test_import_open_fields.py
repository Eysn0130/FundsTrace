"""New column choices on ordinary registered regions, using synthetic originals only."""
import json

import pytest

from app import db, table_import
from app.services.decisions import import_agreement, import_columns, import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, attempts, models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_column_decision import repreview


def _replies(rule, choices):
    def answer(_role, text):
        field = choices.get(asked_column(text), "NEW")
        options = json.loads(text)["questions"]["choice"]["criteria"]
        return (field if field in options else "NONE"), 0.98
    rule["answer"] = answer


def _decisions(client, case, view):
    assert import_queue.settle(client.app, 10)
    return staged(client, case, view).raise_for_status().json()["decisions"]


def _confirm(decisions):
    return [{"receipt_id": d["position"], "confirmed_by_user": True} for d in decisions]


def _ledger(tail, rows):
    return ("交易日期,交易金额,借贷标志,本方账号,对方账号,对方户名," + tail + "\n" + "".join(
        f"2026-01-{i:02d},100.25,借,SYN-A,SYN-B,合成乙,{row}\n" for i, row in enumerate(rows, 1))).encode()


# These proposal and memory tests need the remark columns left open, as before structure reading v28.
@pytest.mark.usefixtures("remark_headings_left_open")
def test_unmapped_fields_are_individually_confirmed_in_the_same_region(client, database, make_case, models):
    seen, rule = models
    # C9, a serial number, is left to the user: no answer about it could be checked.
    # C10, 交易时点, is no question either: the rule reads it as the clock of the day beside it.
    choices = {"C7": "summary", "C8": "channel", "C11": "currency", "C12": "balance"}
    _replies(rule, {**choices, "C10": "time_part"})
    case = make_case()
    data = _ledger("业务附言,办理渠道,交易流水标识,交易时点,记账币别,本次账面余额（分）,无关附项",
                   ["合成说明一,网银,70000017,10:01:02,USD,21035,测试", "合成说明二,分行,70000005,10:02:03,USD,11010,测试"])
    view = preview(client, case, data)
    decisions = _decisions(client, case, view)
    assert {f"C{d['column']}": d["field"] for d in decisions} == choices
    assert view["column_questions"] == len(choices) + 1
    assert sorted(asked_column(text) for _, text in seen) == sorted(list(choices) * 2)
    for _, text in seen:
        assert set(json.loads(text)["questions"]["choice"]["criteria"]) == {choices[asked_column(text)], "NEW", "NONE"}
        # Every heading is in every question; a column's own text only in the question about that column.
        assert "无关附项" in text and ("合成说明一" in text) == (asked_column(text) == "C7")
    assert all(d["admission"] == "confirm_required" and d["proof"] == {"kind": "none"}
               and d["gate"]["material_version"] == "import-column-use-v16" for d in decisions)
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0
    refused = repreview(client, case, view, column_decisions=[{"receipt_id": decisions[0]["position"]}])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    revised = repreview(client, case, view, column_decisions=_confirm(decisions)).raise_for_status().json()
    assert not revised["automatic"] and revised["table_summary"]["currency_totals"] == {"USD": "200.50"}
    assert {item["field"]: (int(item["column_index"]), item["unit_factor"])
            for item in revised["table_summary"]["mapping_evidence"] if item["basis"] == "manual_override"} == {
        field: (int(column[1:]), "0.01" if field == "balance" else "1") for column, field in choices.items()}
    assert {d["field"] for d in _decisions(client, case, revised) if d["status"] == "frozen"} == set(choices.values())
    assert repreview(client, case, view, column_decisions=_confirm(decisions)).status_code == 409
    assert client.get("/api/v1/import-column-memory").raise_for_status().json()["entries"] == []
    job = complete(client, case, revised, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert {d["field"] for d in job["result"]["model_mapping"] if d["basis"] == "manual_override"
            and d["model_suggested"] and d["decided_by"] == "two_plus_one"} == set(choices.values())
    with database._lock:
        database._con.close()
        database._con = None
    base = f"/api/v1/cases/{case}"
    rows = client.get(base + "/flows?granularity=observations").raise_for_status().json()["items"]
    assert sorted((r["trade_no"], r["summary"], r["channel"], r["trade_time"], r["balance"], r["currency"],
                   r["amount"]) for r in rows) == [
        ("", "合成说明一", "网银", "2026-01-01 10:01:02", "210.35", "USD", "100.25"),
        ("", "合成说明二", "分行", "2026-01-02 10:02:03", "110.10", "USD", "100.25")]
    readback = client.get(base + f"/imports/{view['import_id']}/review",
                          params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [[cell["value"] for cell in record["original"]] for record in readback] == [
        line.split(",") for line in data.decode().splitlines()[1:]]
    assert {(cell["column"], role) for cell in readback[0]["original"] if cell["column"] >= 7
            for role in cell["fields"]} == {(int(c[1:]), field) for c, field in choices.items()} | {(10, "trade_time")}
    client.delete(base + f"/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert client.get(base + "/flows").raise_for_status().json()["total"] == 0


def test_a_serial_number_no_model_is_asked_about_is_taken_on_the_users_choice(client, make_case, models):
    seen, _ = models
    case = make_case()
    view = preview(client, case, _ledger("交易流水标识", ["70000017", "70000005"]))
    assert not _decisions(client, case, view) and not [text for _, text in seen if asked_column(text) == "C7"]
    revised = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": {**view["mapping"], "trade_no": "交易流水标识"},
        "ready_revision": view["ready_evidence"]["revision"]}).raise_for_status().json()
    complete(client, case, revised, ready=True)
    assert db.q_raw("select trade_no from flows where case_id=? order by trade_time", [case]) == [
        {"trade_no": "70000017"}, {"trade_no": "70000005"}]


@pytest.mark.usefixtures("remark_headings_left_open")
def test_notes_about_other_subjects_stay_open_and_preserve_competing_originals(client, make_case, models):
    seen, rule = models
    _replies(rule, {f"C{n}": "summary" for n in range(7, 14)})
    case = make_case()
    data = _ledger("上一笔交易摘要,网点备注,开卡用途,金额备注,开户用途,业务附言,客户附言",
                   ["货款,营业点,日常支出,含税,代发工资,交通费,夜间", "水电费,分行,存款,税后,理财,房租,转账"])
    view = preview(client, case, data)
    decisions = _decisions(client, case, view)
    assert {(d["column"], d["field"], d["admission"]) for d in decisions} == {
        (12, "summary", "confirm_required"), (13, "summary", "confirm_required")}
    assert sorted(asked_column(text) for _, text in seen) == ["C12", "C12", "C13", "C13"]
    # The competing columns are there with their headings; their remarks are named, not shown.
    assert all("上一笔交易摘要" in text and "客户附言" in text and "货款" not in text for _, text in seen)
    state = staged(client, case, view).raise_for_status().json()
    assert state["pending"] == 0 and view["column_questions"] == len(state["questions"]) == 7
    assert {q["column"] for q in state["questions"] if q["state"] == "undecided"
            and (q["reason"], q["reason_class"]) == ("column_role_conflict", "improvable")} == set(range(7, 12))
    assert "summary" not in view["mapping"]
    assert complete(client, case, view, ready=True)["result"]["ok"] == 2
    base = f"/api/v1/cases/{case}"
    readback = client.get(base + f"/imports/{view['import_id']}/review",
                          params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [[cell["value"] for cell in row["original"]] for row in readback] == [
        line.split(",") for line in data.decode().splitlines()[1:]]
    assert not any("summary" in cell["fields"] for row in readback for cell in row["original"])


@pytest.mark.usefixtures("remark_headings_left_open")
def test_only_this_postings_notes_and_channels_can_be_suggested(client, make_case, models):
    seen, rule = models
    _replies(rule, {"C7": "summary", "C8": "summary", "C9": "channel", "C10": "channel",
                    "C11": "summary", "C12": "summary", "C13": "channel"})
    case = make_case()
    data = _ledger("原交易摘要,账户用途,开户渠道,原交易渠道,客户附言,业务附言,办理渠道",
                   ["货款,工资,网点,网银,代办,差旅费,柜面", "房租,结算,柜面,手机银行,加急,退款,网银"])
    view = preview(client, case, data)
    decisions = _decisions(client, case, view)
    assert {(d["column"], d["field"], d["admission"]) for d in decisions} == {
        (11, "summary", "confirm_required"), (12, "summary", "confirm_required"), (13, "channel", "confirm_required")}
    assert sorted(asked_column(text) for _, text in seen) == ["C11", "C11", "C12", "C12", "C13", "C13"]
    assert all("原交易摘要" in text and "账户用途" in text and "开户渠道" in text for _, text in seen)
    state = staged(client, case, view).raise_for_status().json()
    assert state["pending"] == 0 and view["column_questions"] == len(state["questions"]) == 7
    assert {q["column"] for q in state["questions"]
            if q["state"] == "undecided" and q["reason"] == "column_role_conflict"} == {7, 8, 9, 10}


@pytest.mark.parametrize("heading, expected", [
    ("原 交易 说明", ()), ("个人帐户用途", ()), ("上一笔交易渠道", ()), ("开卡渠道名称", ()),
    ("原文摘要", ("summary",)), ("账户交易摘要", ("summary",)), ("本笔交易渠道名称", ("channel",)),
])
def test_subject_limits_only_apply_to_the_complete_heading(heading, expected):
    profile = table_import.VOUCHER_REFERENCE_PROFILE
    assert table_import._model_confirm_headings(heading, profile)
    assert import_queue._column_roles(heading, profile) == expected


@pytest.mark.usefixtures("remark_headings_left_open")
def test_a_party_column_left_open_keeps_its_place_once_the_marker_is_remembered(client, make_case, models):
    _, rule = models
    _replies(rule, {"C4": "direction", "C3": "NONE", "C6": "counter_account"})
    data = ("交易日期,交易金额,业务附言,标记,本方账号,往来方编号,对方户名\n" + "".join(
        f"2026-01-{n:02d},{n}.00,货款,{'收付'[n % 2]},SYN-A,SYN-{n},合成{n}\n" for n in range(1, 13))).encode()
    case = make_case()
    view = preview(client, case, data)
    direction = [d for d in _decisions(client, case, view) if d["column"] == 4]
    before = attempts(case)["c6"]
    repreview(client, case, view, column_decisions=_confirm(direction)).raise_for_status()
    other = make_case("Synthetic party column")
    assert [d["basis"] for d in _decisions(client, other, preview(client, other, data)) if d["column"] == 4] == [
        "remembered_confirmation"]
    assert attempts(other)["c6"] == before


@pytest.mark.usefixtures("remark_headings_left_open")
def test_a_remembered_marker_is_offered_again_behind_a_column_with_fewer_choices(client, make_case, models):
    seen, rule = models
    _replies(rule, {"C4": "direction", "C3": "NONE"})
    data = ("交易日期,交易金额,业务附言,标记,本方账号,对方账号,对方户名\n"
            "2026-01-01,10.00,货款,借,SYN-A,SYN-B,合成乙\n2026-01-02,20.00,餐费,贷,SYN-A,SYN-B,合成乙\n").encode()
    case = make_case()
    view = preview(client, case, data)
    decisions = _decisions(client, case, view)
    assert [(d["column"], d["field"]) for d in decisions] == [(4, "direction")]
    revised = repreview(client, case, view, column_decisions=_confirm(decisions)).raise_for_status().json()
    assert complete(client, case, revised, ready=True)["result"]["ok"] == 2
    other = make_case("Synthetic remembered behind")
    assert import_queue.settle(client.app, 10)
    seen.clear()
    [remembered] = _decisions(client, other, preview(client, other, data))
    assert (remembered["column"], remembered["basis"]) == (4, "remembered_confirmation")
    assert {asked_column(text) for _, text in seen} <= {"C3"}


@pytest.mark.usefixtures("remark_headings_left_open")
def test_unknown_direction_keeps_its_question_when_an_optional_role_is_excluded(client, make_case, models):
    seen, rule = models
    _replies(rule, {"C3": "direction", "C8": "NONE"})
    case = make_case()
    data = _ledger("网点备注,业务附言", ["柜面,货款", "大厅,餐费"]).replace("借贷标志".encode(), "标记".encode())
    view = preview(client, case, data)
    decisions = _decisions(client, case, view)
    assert [(d["column"], d["field"], d["admission"]) for d in decisions] == [(3, "direction", "confirm_required")]
    # 柜面 and 货款 are no directions: that use is offered of the markers alone, and the branch note is not asked about.
    assert sorted(asked_column(text) for _, text in seen) == ["C3", "C3", "C8", "C8"]
    for _, text in seen:
        roles = {"summary" if asked_column(text) == "C8" else "direction", "NEW", "NONE"}
        assert set(json.loads(text)["questions"]["choice"]["criteria"]) == roles
        assert "SYN-A" not in text and "SYN-B" not in text
    assert attempts(case)["c7"] == ("undecided", import_queue.SHAPE_VETO)
    assert attempts(case)["c8"][0] == "undecided" and not db.q_raw("select 1 from flows")
    # A remembered marker takes only its own question on the next preview.
    revised = repreview(client, case, view, column_decisions=_confirm(decisions)).raise_for_status().json()
    assert complete(client, case, revised, ready=True)["result"]["ok"] == 2
    other = make_case("Synthetic remembered direction")
    assert import_queue.settle(client.app, 10)
    seen.clear()
    later = preview(client, other, data)
    [remembered] = _decisions(client, other, later)
    assert (remembered["column"], remembered["basis"]) == (3, "remembered_confirmation")
    assert [asked_column(text) for _, text in seen] == ["C8", "C8"]
    for _, text in seen:
        packet = json.loads(text)["state"]
        assert "记忆待确认 R1C3" in packet and "已定 R1C3" not in packet
        assert "规则定位=本笔交易记入本方账户的发生金额" in packet
    assert attempts(other)["c7"] == ("undecided", import_queue.SHAPE_VETO)


def test_two_unknown_words_reach_the_models_and_their_answer_books_nothing(client, make_case, models):
    seen, rule = models
    _replies(rule, {"C3": "direction"})
    case = make_case()
    data = _ledger("附项", ["甲"] * 4).decode().replace("借贷标志", "标记").replace("借", "来")
    data = data.replace("02,100.25,来", "02,100.25,去").replace("04,100.25,来", "04,100.25,去").encode()
    view = preview(client, case, data)
    assert not [item for item in _decisions(client, case, view) if item["field"] == "direction"]
    assert [asked_column(text) for _, text in seen].count("C3") >= 2
    assert attempts(case)["c3"] == ("undecided", import_queue.SHAPE_VETO) and not db.q_raw("select 1 from flows")


def test_missing_half_of_split_amount_uses_the_original_unit_and_direction(client, make_case, models):
    seen, rule = models
    _replies(rule, {"C6": "expense_amt"})
    case = make_case()
    data = ("交易时间,收入金额,本方账号,对方账号,对方户名,本方出账数额（分）\n"
            "2026-01-01 10:00:00,100.25,SYN-A,SYN-B,合成乙,\n"
            "2026-01-02 10:00:00,,SYN-A,SYN-B,合成乙,3025\n").encode()
    view = preview(client, case, data)
    decisions = _decisions(client, case, view)
    assert [(d["field"], d["column"]) for d in decisions] == [("expense_amt", 6)]
    assert all(not {"direction", "income_amt", "amount"}.intersection(
        json.loads(text)["questions"]["choice"]["criteria"]) for _, text in seen)
    revised = repreview(client, case, view, column_decisions=_confirm(decisions)).raise_for_status().json()
    assert revised["table_summary"]["currency_totals"] == {"CNY": "130.50"}
    assert complete(client, case, revised, ready=True)["stage"] == "done"
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    assert sorted((r["payer_account"], r["payee_account"], r["amount"]) for r in rows) == [
        ("SYN-A", "SYN-B", "30.25"), ("SYN-B", "SYN-A", "100.25")]


def test_unrelated_columns_and_covered_roles_do_not_open_optional_questions(client, make_case, models):
    seen, _ = models
    case = make_case()
    tail = ["摘要", "备注", "业务附言", "余额", "账面余额", "可用余额", "对方余额", "业务编号",
            "账户币种", "独立凭证号", "开户日期", "折算金额", "交易前余额", *[f"附项{n}" for n in range(45)]]
    values = ["用途", "说明", "额外说明", "101", "112", "301", "912", "123", "CNY", "45", "2025-06-01",
              "12.25", "313", *(["其他"] * 45)]
    view = preview(client, case, _ledger(",".join(tail), [",".join(values)]))
    assert view["table_summary"]["accepted"] == 1
    assert _decisions(client, case, view) == [] and not seen and "column_questions" not in view
    assert attempts(case) == {}

    # The current reader joins only this payment's remarks, in source order, without asking either judge.
    other = make_case("SYN current remarks")
    raw = _ledger("原交易摘要,网点备注,客户附言,业务附言,汇款附注",
                  ["货款,柜面,代办,差旅费,合成一", "房租,大厅,加急,退款,合成二"])
    current = preview(client, other, raw)
    assert [(r["summary"], r["amount"]) for r in current["preview"]] == [
        ("代办；差旅费；合成一", "100.25"), ("加急；退款；合成二", "100.25")]
    assert _decisions(client, other, current) == [] and not seen and not attempts(other)


def test_unsampled_values_cannot_supply_a_financial_choice_or_an_account_as_money(client, make_case, models):
    seen, rule = models
    _replies(rule, {"C7": "balance", "C8": "currency", "C9": "time_part", "C10": "balance"})
    data = _ledger("本次账面余额,记账币别,交易时点,客方卡号", [
        *[f"101.21,CNY,10:30:00,622200001234000{n}" for n in range(3)],
        "6222000012345678,???,25:61:00,6222000012340004"])
    # A missing direction never makes an unrecognized card an eligible
    # question or a source of samples for another field.
    data = data.replace("借贷标志".encode(), "收支符".encode())
    case = make_case()
    view = preview(client, case, data)
    assert _decisions(client, case, view) == []
    assert not any("6222000012345678" in text for _, text in seen)
    # The rule reads the day and 交易时点 (C9) together, so that column is no question; its unreadable time stays a row of its own.
    assert {key: reason for key, (_, reason) in attempts(case).items() if key != "c3"} == {
        f"c{n}": import_queue.SHAPE_VETO for n in (7, 8)}
    read = table_import.parse(data, suffix=".csv", _auto_event_profile=True, _ordinary_source_posting=True, _structure_reading=True, _amount_sign=True)
    assert [record["reason_code"] for record in read["records"]] == ["missing_direction"] * 3 + ["invalid_time"]
    assert not any(asked_column(text) in ("C9", "C10") or "622200001234000" in text for _, text in seen)
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0


def test_scalar_amounts_and_missing_dates_need_an_established_region():
    # Do not infer a ledger boundary or date from a body of numbers.
    hints = {"trade_time", "amount"}
    assert not import_queue._open_fields({}, {"missing_amount", "missing_time"}, hints=hints)
    assert import_queue._open_fields({2: ["amount"]}, {"missing_time"}, hints=hints) == ["trade_time"]
    assert import_queue._open_fields({1: ["trade_time"]}, {"missing_amount"}, hints=hints) == ["amount"]
    assert not import_queue._open_fields({1: ["trade_time"]}, {"missing_amount"}, {"expense_amt"}, hints=hints)


def test_historical_question_material_is_reproducible_and_separate_from_v3(monkeypatch):
    args = (1, [import_columns.Column(1, " 试验列 ", ("0001", None), None)], ("self_name", "direction"))
    rows = dict(header_row=3, sample_rows=[4, 6])
    previous = import_columns.column_material(*args, **rows, version=import_columns.FIVE_FIELD_VERSION)
    assert previous.sha256 == "8ad5a5b2f6ba59169a1da83027d30cfaddc4109c67fccd52739ca002f8e0ecf1"
    v3 = import_columns.column_material(*args, **rows, version="import-column-use-v3")
    assert v3.sha256 == "a24b639fb7c78c08d3e1de48c80b7fae9f7d55d7adcc22aa9d4116f8545beb3b"
    current = import_columns.column_material(*args, **rows)
    v4 = import_columns.column_material(*args, **rows, version="import-column-use-v4")
    assert v4.sha256 == "5bc8875d20d5c45a1de1f46a70cba538e96749571235eb990513e564eca0c569"
    assert v4.text == v3.text == previous.text
    assert "尚无唯一用途" in current.text and current.text != v4.text
    assert current.sha256 not in {v4.sha256, v3.sha256, previous.sha256}
    with pytest.raises(ValueError):
        import_columns.column_material(*args[:2], ("amount",), **rows, version=import_columns.FIVE_FIELD_VERSION)
    packet = import_columns.column_material(*args[:2], import_columns.COLUMN_TARGETS, **rows)
    assert set(packet.options) == {*table_import.MODEL_COLUMN_FIELDS, "NEW", "NONE", "amount", "trade_time",
                                   "time_part", "income_amt", "expense_amt", "balance", "currency", "trade_no",
                                   "summary", "channel"}
    additional = set(import_columns.COLUMN_TARGETS) - table_import.MODEL_COLUMN_FIELDS
    assert additional <= table_import.MAPPING_FIELDS


@pytest.mark.parametrize("heading", ["客户账号", "对方余额", "可用余额", "账面余额(-分)", "账面余额(分]",
                                      "账面余额(未知)", "账面余额/厘", "账面余额(百元)"])
def test_a_malformed_unit_or_another_role_never_replays_as_a_balance(heading):
    with pytest.raises(table_import.ModelColumnError):
        table_import._inject_model_columns({}, [heading], [heading], {"balance": (1, "manual_override")},
                                           table_import.VOUCHER_REFERENCE_PROFILE, False)


@pytest.mark.usefixtures("remark_headings_left_open")
def test_new_fields_cannot_enter_through_auto_or_memory_or_a_rule_only_exception(client, make_case, models, monkeypatch):
    seen, rule = models
    monkeypatch.setattr(import_queue, "RULE_ONLY_FIELDS", frozenset({"summary"}))
    _replies(rule, {"C7": "summary", "C8": "balance"})
    case = make_case()
    view = preview(client, case, _ledger("业务附言,本次账面余额", ["合成一,12.34", "合成二,19.01"]))
    [d] = _decisions(client, case, view)
    assert (d["field"], d["column"]) == ("balance", 8)
    assert seen and all(asked_column(text) == "C8" and "summary" not in
                        json.loads(text)["questions"]["choice"]["criteria"] for _, text in seen)
    assert attempts(case)["summary"] == ("undecided", "field_rule_only")
    for basis in ("model_agreed", "model_verified"):
        with pytest.raises(table_import.ModelColumnError):
            table_import._inject_model_columns({}, ["本次账面余额"], ["本次账面余额"], {"balance": (1, basis)},
                                               table_import.VOUCHER_REFERENCE_PROFILE, False)
    [stored] = db.q_raw("select decision_json from import_column_decisions where position=?", [d["position"]])
    for hostile in ({"basis": "remembered_confirmation"}, {"admission": "auto", "proof": {"kind": "legacy"}}):
        changed = {**json.loads(stored["decision_json"]), **hostile}
        db.x("update import_column_decisions set decision_json=? where position=?", [json.dumps(changed), d["position"]])
        refusal = repreview(client, case, view, column_decisions=_confirm([d]))
        assert refusal.status_code == 422 and refusal.json()["error"]["code"] == "column_decision_invalid"
    assert not db.q_raw("select * from import_column_memory") and not db.q_raw("select * from flows")


def test_unknown_or_conflicting_scales_and_currencies_are_not_confirmable(client, make_case, models):
    _, rule = models
    _replies(rule, {"C7": "balance", "C9": "currency", "C10": "currency"})
    data = _ledger("本次账面余额（分）,余额单位,记账币别,交易金额币种", [
        "12000,分,CNY,CNY", "11000,分,CNY,CNY", "10000,分,CNY,CNY", "9000,元,USD,EUR"])
    case = make_case()
    view = preview(client, case, data)
    assert _decisions(client, case, view) == []
    assert attempts(case) == {f"c{n}": ("undecided", import_queue.SHAPE_VETO) for n in (7, 9, 10)}


def test_a_late_split_movement_never_contradicts_the_other_amount_or_a_written_flag(client, make_case, models):
    _, rule = models
    _replies(rule, {"C7": "expense_amt"})
    head = "交易日期,收入金额,借贷标志,本方账号,对方账号,对方户名,本方出账数额\n"
    data = head + "".join(f"2026-01-{n:02d},,借,SYN-A,SYN-B,合成乙,101.11\n" for n in range(1, 4))
    for i, conflict in enumerate(("100,借", ",贷")):
        case = make_case(f"Synthetic split conflict {i}")
        view = preview(client, case, (data + f"2026-01-04,{conflict},SYN-A,SYN-B,合成乙,105.22\n").encode())
        assert _decisions(client, case, view) == []
        assert attempts(case)["c7"] == ("undecided", import_queue.SHAPE_VETO)


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("tail", ["", "   ", "\u3000"])
def test_complete_blank_optional_column_stays_visible_without_spending_a_model_question(
        client, make_case, models, tail):
    seen, rule = models
    _replies(rule, {"C7": "summary", "C8": "channel"})
    case = make_case()
    raw = _ledger("业务附言,办理渠道," + ",".join(f"补充项{i}" for i in range(73)),
                  [f"{tail},手机银行," + ",".join("合成" for _ in range(73))] * 4)
    view = preview(client, case, raw)
    records = _decisions(client, case, view)
    assert [asked_column(text) for _, text in seen] == ["C8", "C8"]
    assert [(r["column"], r["field"]) for r in records] == [(8, "channel")]
    state = staged(client, case, view).raise_for_status().json()
    assert view["column_questions"] == len(state["questions"]) == 2
    assert state["pending"] == 0
    [empty] = [q for q in state["questions"] if q["column"] == 7]
    assert (empty["reason"], empty["reason_class"]) == (import_queue.SHAPE_UNTOLD, "undecidable")
    assert attempts(case)["c7"] == ("undecided", import_queue.SHAPE_UNTOLD)
    assert not db.q_raw("select 1 from flows")


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("count", [4, 10, 11])
def test_a_missing_sample_never_proves_an_empty_column(client, make_case, models, count):
    seen, rule = models
    _replies(rule, {"C7": "summary"})
    case = make_case()
    view = preview(client, case, _ledger("业务附言,备用", [" ,合成"] * (count - 1) + ["货款,合成"]))
    decisions = _decisions(client, case, view)
    assert [asked_column(text) for _, text in seen] == ["C7", "C7"]
    assert [(item["column"], item["field"]) for item in decisions] == [(7, "summary")]
    assert not db.q_raw("select 1 from flows")


@pytest.mark.usefixtures("remark_headings_left_open")
def test_ruled_out_and_blank_roles_do_not_exhaust_the_question_budget(client, make_case, models, monkeypatch):
    seen, rule = models
    monkeypatch.setattr(import_queue, "MAX_ITEMS", 1)
    _replies(rule, {"C9": "summary", "C10": "channel"})
    case = make_case()
    view = preview(client, case, _ledger("网点备注,汇款附注,业务附言,办理渠道", ["分行,,货款,网银", "支行,,水电费,手机银行"]))
    decisions = _decisions(client, case, view)
    assert [asked_column(text) for _, text in seen] == ["C9", "C9"]
    assert [(d["column"], d["field"]) for d in decisions] == [(9, "summary")]
    assert attempts(case) == {
        "c7": ("undecided", import_queue.COLUMN_ROLE_CONFLICT),
        "c8": ("undecided", import_queue.SHAPE_UNTOLD),
        "c9": ("suggested", None),
        "c10": ("undecided", import_queue.QUESTION_LIMIT),
    }
    result = staged(client, case, view).raise_for_status().json()
    assert result["pending"] == 0 and len(result["questions"]) == view["column_questions"] == 4


@pytest.mark.usefixtures("remark_headings_left_open")
def test_a_possessive_does_not_change_the_subject_of_a_note(client, make_case, models):
    seen, rule = models
    _replies(rule, {"C7": "summary", "C8": "channel", "C9": "summary"})
    cid = make_case()
    view = preview(client, cid, _ledger("原交易的摘要,原交易的渠道,客户附言", ["代扣,网银,货款", "缴费,柜面,退款"]))
    decisions = _decisions(client, cid, view)
    assert [asked_column(text) for _, text in seen] == ["C9", "C9"]
    assert [(d["column"], d["field"]) for d in decisions] == [(9, "summary")]
    assert all(attempts(cid)[c] == ("undecided", import_queue.COLUMN_ROLE_CONFLICT) for c in ("c7", "c8"))


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("second, accepted", [("记账日期", True), ("交易日", False)])
def test_two_date_columns_do_not_close_the_rest_of_the_table(client, make_case, models, second, accepted):
    """Tied dates stay with the rules, while unrelated unread columns are still asked."""
    seen, rule = models
    _replies(rule, {"C8": "summary", "C9": "balance"})
    case = make_case()
    data = (f"交易日期,{second},交易金额,借贷标志,本方账号,对方账号,对方户名,业务附言,本次账面余额（分）\n" + "".join(
        f"2026-01-{i:02d},2026-01-{i + 1:02d},100.25,借,SYN-A,SYN-B,合成乙,说明{i},{90000 - i * 10025}\n"
        for i in range(1, 4))).encode()
    view = preview(client, case, data)
    times = [p for p in view["table_summary"]["mapping_evidence"] if p["field"] == "trade_time"]
    assert {(int(p["column_index"]), int(p["candidate_count"])) for p in times} == {(1, 2), (2, 2)}
    assert bool(view["table_summary"]["reason_counts"].get("transaction_valid")) is accepted
    decisions = _decisions(client, case, view)
    assert {(d["column"], d["field"], d["admission"]) for d in decisions} == {
        (8, "summary", "confirm_required"), (9, "balance", "confirm_required")}
    for _, text in seen:
        # Neither date is offered as a target, nor shown as settled.
        assert "trade_time" not in json.loads(text)["questions"]["choice"]["criteria"]
        assert text.count("并列候选 R1C") == 2
    if accepted:
        revised = repreview(client, case, view, column_decisions=_confirm(decisions)).raise_for_status().json()
        assert complete(client, case, revised, ready=True)["result"]["ok"] == 3
        rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
        assert sorted((r["trade_time"][:10], r["summary"], r["balance"], r["amount"]) for r in rows) == [
            ("2026-01-01", "说明1", "799.75", "100.25"), ("2026-01-02", "说明2", "699.50", "100.25"),
            ("2026-01-03", "说明3", "599.25", "100.25")]


def test_the_amount_question_asks_for_the_posted_amount_and_keeps_earlier_wording():
    """X06: the posted amount is counted once, the transaction amount stays evidence."""
    columns = [import_columns.Column(1, "交易日期", ("2026-01-01",), "trade_time"),
               import_columns.Column(2, "交易款额", ("10.00",), None),
               import_columns.Column(3, "入账款额", ("71.20",), None)]
    texts, digests = {}, set()
    for version in ("import-column-use-v12", import_columns.COLUMN_VERSION):
        asked = import_columns.column_material(3, columns, ("amount",), header_row=1, sample_rows=(2,), version=version)
        texts[version] = asked.options["amount"]
        digests.add(asked.sha256)
    assert "以入账金额为准" in texts[import_columns.COLUMN_VERSION]
    assert texts["import-column-use-v12"] == "原币交易发生金额，不含余额、费用和折算额"
    assert len(digests) == 2
