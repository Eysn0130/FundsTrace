"""Synthetic physical columns at the two loopback judges and the review boundary."""
import json

import pytest

from app import db
from app.services.decisions import import_columns, import_identity, import_queue, investigate, registry
from test_automatic_table_import import preview
from test_decisions_import_queue import DIRECTION, asked_column, by_field, models, staged  # noqa: F401
from test_decisions_review import Answers, runtime  # noqa: F401
from test_formula_results import _workbook
from test_official_review_tools import agent_review, calls, gate, hands_in


_HOLDER_ONLY = "收款人（单位或个人，不含产品）法定全称"
_HOLDER_SPACED = _HOLDER_ONLY.replace("，", " ")
_HOLDER_EXCLUSION = "收款人（单位或个人，不涉及产品）法定全称"
_HOLDER_FORMS = {
    "holder-only": _HOLDER_ONLY,
    "holder-spaced": _HOLDER_SPACED,
    "holder-exclusion": _HOLDER_EXCLUSION,
    "holder-exclusion-spaced": _HOLDER_EXCLUSION.replace("，", " "),
    "holder-exclusion-joined": _HOLDER_EXCLUSION.replace("，", ""),
}
_HOLDER_CASES = [pytest.param(label, id=key) for key, label in _HOLDER_FORMS.items()]
_COMPOUND_NAMES = [pytest.param("收款人（单位）全称", id="payee-unit"),
                   *_HOLDER_CASES,
                   pytest.param("Beneficiary Name", id="beneficiary"),
                   pytest.param("收款人（单位或个人）全称", id="joint-holder"),
                   pytest.param("Name of Beneficiary", id="reverse-holder"),
                   pytest.param("收款人（单位或个人）法定全称", id="legal-holder"),
                   pytest.param("收款人（单位或个人）的法定全称", id="possessive-holder"),
                   pytest.param("Beneficiary (Individual or Organization) Name", id="qualified-holder")]


@pytest.mark.parametrize("heading", ["对方名称", "对端名称", "对手单位名称", "收款人全称", "对方账户持有人",
                                     "汇款人全称", "收款人英文全称", *_COMPOUND_NAMES])
def test_unresolved_names_are_absent_even_when_values_veto_a_direction_target(client, make_case, models, heading):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.98)})
    case = make_case()
    data = f"交易时间,交易金额,标记,账号,{heading}\n" + "".join(
        f"2026-01-01 10:{i:02d}:00,{i}.00,J,SYN-A,SYN-NAME-{i}\n" for i in range(1, 9))
    view = preview(client, case, data.encode())
    assert import_queue.settle(client.app, 10)
    assert len({port for port, _ in seen}) == 2
    received = [(asked_column(text), heading in text, "SYN-NAME-" in text) for _, text in seen]
    assert received == [("C3", False, False)] * 2
    for _, text in seen:
        state = json.loads(text)["state"]
        assert "规则定位=本笔交易记入本方账户的发生金额" in state and "尚无唯一用途" in state
        assert 'R2C2="1.00"' in state and 'R2C3="J"' in state and "SYN-A" not in state
    result = staged(client, case, view).raise_for_status().json()
    assert [(d["column"], d["field"]) for d in result["decisions"]] == [(3, "direction")]
    assert not any(q.get("column") == 5 for q in result["questions"])


def test_physical_gaps_and_blanks_survive_filtering_before_both_requests(client, make_case, models):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.98)})
    headers = ["交易时间", "交易金额（分）", "标记", "账号", " 对 手／单位_名 称（查询条件）", "对端名称", "摘要", None, "附项"]
    rows = [[f"2026-01-01 10:0{i}:00", "00125", flag, "SYN-A", "SYN-X", "SYN-Y", "普通摘要", value, "尾格"]
            for i, (flag, value) in enumerate((("J", None), ("D", ""), ("J", " 00017 ")))]
    case = make_case()
    view = preview(client, case, _workbook([headers, rows[0], [], *rows[1:]]), "SYN-gaps.xlsx")
    assert import_queue.settle(client.app, 10)
    # Neither 00017 nor 尾格 can be a direction, the only use still open.
    assert {asked_column(text) for _, text in seen} == {"C3"}
    assert len({port for port, _ in seen}) == 2
    for _, text in seen:
        state = json.loads(text)["state"]
        assert all(token not in state for token in ("SYN-", "R1C4", "R1C5", "R1C6", "未命名列"))
        assert 'R1C2表头="交易金额（分）" 样值 R2C2="00125"' in state
        # A remark is no evidence of another column's use: it is named, never shown.
        assert 'R1C7表头="摘要" 样值 R2C7=〔有文字，未展示〕' in state and "普通摘要" not in state
        assert 'R1C8表头=null 样值 R2C8=null R4C8="" R5C8=" 00017 "' in state
    result = staged(client, case, view).raise_for_status().json()
    assert [(d["field"], d["column"]) for d in result["decisions"]] == [("direction", 3)]


def test_declared_roles_and_mixed_candidates_veto_even_opaque_labels():
    cells = {1: [{"column": i, "value": label} for i, label in enumerate(
        ("标记", "代号", "本方交易金额", "客户附言", "收支方向", "账户余额", "渠道名称", "币种名称"), 1)],
        2: [{"column": i, "value": f"value-{i}"} for i in range(1, 9)]}
    columns, sample = import_queue._columns(cells, 1, {2: ["summary", "reported_account_or_card"], 3: ["amount"]})
    packet = import_queue._question(1, columns, ("direction",), 1, sample)
    assert "代号" not in packet.text and "value-2" not in packet.text
    assert packet.shown_columns == {1, 3, 4, 5, 6, 7, 8}
    assert packet.review_columns == packet.open_columns == {1, 4, 5, 6, 7, 8}
    assert import_queue._question(2, columns, ("direction",), 1, sample) == import_queue.RULE_ONLY


def test_tied_columns_are_context_not_facts_or_grants():
    cells = {1: [{"column": n, "value": h} for n, h in enumerate(("标记", "余额", "余额"), 1)]}
    columns, sample = import_queue._columns(cells, 1, {2: ["balance"], 3: ["balance"]}, fixed={})
    packet = import_queue._question(1, columns, ("direction",), 1, sample)
    assert "并列候选 R1C2" in packet.text and "并列候选 R1C3" in packet.text
    assert "规则定位=" not in packet.text and packet.review_columns == {1}


def test_identity_variants_stay_out_of_the_packet_and_review_grant():
    labels = ["对端名称.1", "对手单位名称 [列3]", "对方客户名备注", "收／付 方 名称", "交易对手信息",
              "调单帐号", "本人账户名称", "对方历史银行账号", "企业名称/姓名(查询条件)", "查询账（卡）号",
              "交易方证件号码", "商户代码", "From-Name（备选）", "Recipient Name", "ＣＰＴＹ＿ＡＣＣＴ",
              "Self Account Holder Name", "Counterparty Card No.", "Payer Bank Account Number",
              "Sender Identity Document Number", "Account Identifier", "收 款 人／全称（备选）",
              "对方帐户／持有人", "付款方全称", "Payee Full Name",
              "付款人（个人）中文全名", "收款方（个人/单位）英文名称", "汇款人（单位）名称",
              "Beneficiary’s Full Name", "Beneficiary (Company) Name",
              "付款方（个人或机构）英文全名", "客户（单位及个人）名称", "对方单位或个人名称",
              "Full Name of the Payer", "NAME_OF_ACCOUNT_HOLDER", "Recipient (Individual or Company) Name",
              "付款人【个人或企业】法定中文名称", "收款方（自然人或法人）登记全名",
              "付款方（个人或单位）注册全称", "收款人（境内外主体）法定全称",
              "Payer [Business or Individual] Legal Name", "Full Name of the Recipient (Person or Organisation)",
              "付款方【企业或个人】之登记名称", "对方单位或个人的中文全名"]
    columns = [import_columns.Column(1, "标记", ("J",), None)]
    columns.extend(import_columns.Column(i, label, ("SYN-private",), None) for i, label in enumerate(labels, 2))
    packet = import_queue._question(1, columns, ("direction",), 1, [2])
    assert packet.shown_columns == packet.review_columns == {1}, packet.text
    assert "SYN-private" not in packet.text and packet.counts["columns_omitted"] == 0


def _wide(private="对手单位名称"):
    # The middle columns have three distinct non-flag values, so only C3 is
    # a direction question. C42 is a reference, beyond the real first budget.
    headers = ["交易时间", "交易金额", "标记", "账号", "对端名称", "摘要",
               *(f"附项{n}" for n in range(7, 42)), " 原参照 ", private]
    lines = [",".join(headers)]
    # Figures of sixty digits: a cell with words would be one short marker and fill no budget.
    for i, flag in enumerate(("J", "D", "J"), 1):
        lines.append(",".join([f"2026-01-01 10:0{i}:00", f"{i}.00", flag, "SYN-A", "SYN-X", "普通摘要",
                               *[str(i) * 60] * 35, f" 000{i}-" + "9" * 40 + " ", "SYN-Y"]))
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("heading", ["对手单位名称", "收款人全称", "对方账户持有人",
                                     "汇款人全称", "收款人英文全称", *_COMPOUND_NAMES])
def test_review_reads_only_omitted_granted_samples_through_the_gateway(client, make_case, runtime, heading):
    class Inspector(Answers):
        def review_counterparty(self, prompt, offers, read, fresh, binding, **kwargs):
            if not kwargs.get("tools"):
                self.blind = prompt
                return {"choice": "NONE"}
            self.bound = binding
            self.tools = {tool.name: tool for tool in kwargs["tools"]}
            return agent_review(self, [calls("column_samples", {"column": 42}), hands_in("NONE")],
                                prompt, offers, read, fresh, binding, **kwargs)

    provider = Inspector({"d1-2b": ("direction", .98), "d3-nano": ("NEW", .94)}, {})
    runtime(provider)
    case = make_case()
    view = preview(client, case, _wide(heading))
    assert import_queue.settle(client.app, 15)
    assert set(provider.bound["columns"]) == {3, *range(7, 43)}
    assert "declarations" not in provider.tools
    for name in ("column_profile", "compare_columns", "direction_balance"):
        for rule in provider.tools[name].input_schema["properties"].values():
            assert rule["enum"] == provider.bound["columns"]
    with pytest.raises(investigate.ReviewToolFailure, match="target_invalid"):
        provider.tools["column_profile"].run({"column": 43})
    sample = provider.tools["column_samples"]
    allowed = sample.input_schema["properties"]["column"]["enum"]
    assert 42 in allowed and set(allowed) <= set(range(7, 43))
    assert "原参照" not in provider.blind and "原参照" not in repr(provider.turns[0])
    assert all(value not in provider.blind + repr(provider.turns) for value in ("SYN-A", "SYN-X", "SYN-Y"))
    [reply] = [message for message in provider.turns[1]["messages"] if message["role"] == "tool"]
    # The omitted column is read back as written: leading zeros and the blanks around a value stay.
    assert reply["content"] == '参照 R1C42表头=" 原参照 " 样值 ' + " ".join(
        f'R{i+1}C42=" 000{i}-' + "9" * 40 + ' "' for i in range(1, 4))
    receipt, handed = provider.official_review_receipt["tool_calls"]
    assert handed["tool"] == "submit_verdict"
    assert receipt["target"] == {"column": 42} and receipt["mcp_method"] == "tools/call"
    assert [place[1:] for place in receipt["summary"]["cited"]] == [[i, 42] for i in range(1, 5)]
    assert "原参照" not in repr(receipt) and "0001-" not in repr(receipt)
    for denied in (3, 4, 5, 6, 7, 43, 44, True, "42"):
        with pytest.raises(investigate.ReviewToolFailure, match="target_invalid"):
            sample.run({"column": denied})
    with pytest.raises(investigate.ReviewToolFailure, match="target_invalid"):
        provider.tools["compare_columns"].run({"column": 42, "other": 43})
    with pytest.raises(investigate.ReviewToolFailure, match="target_invalid"):
        sample.run({"column": 42, "row": 5})
    provider.bound["columns"].append(43)
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        sample.run({"column": 42})
    provider.bound["columns"].pop()
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                json={"mode": view["mode"], "mapping": {**view["mapping"], "direction": "标记"}}).raise_for_status()
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        sample.run({"column": 42})


def test_same_visible_question_retries_after_a_grant_or_version_change(client, make_case, models, monkeypatch):
    seen, _ = models
    case = make_case()
    view = preview(client, case, _wide())
    assert import_queue.settle(client.app, 10)
    position = next(q["position"] for q in staged(client, case, view).json()["questions"] if q.get("column") == 3)
    assert len(seen) == 2 and "原参照" not in seen[0][1]
    original = import_identity.private
    monkeypatch.setattr(import_identity, "private",
                        lambda label, roles=(): label.strip() == "原参照" or original(label, roles))
    assert import_queue.enqueue(client.app, case, view["import_id"], view) == 1
    assert import_queue.settle(client.app, 10)
    assert import_queue.enqueue(client.app, case, view["import_id"], view) == 0
    monkeypatch.setattr(import_columns, "COLUMN_VERSION", "synthetic-next")
    assert import_queue.enqueue(client.app, case, view["import_id"], view) == 1
    assert import_queue.settle(client.app, 10)
    assert len(seen) == 6 and len({text for _, text in seen}) == 1
    rows = db.q_raw("select binding_sha256,material_sha256 from model_attempts where case_id=? and position=?",
                    [case, position])
    assert len(rows) == len({row["material_sha256"] for row in rows}) == 3
    for row in rows:
        assert registry.terminal(case, "import", position, row["binding_sha256"])["reason"] == "first_abstained"


def test_first_packet_keeps_physical_rows_when_only_an_identity_cell_is_written(client, make_case, models):
    seen, _ = models
    data = ("交易时间,交易金额,标记,账号,对端名称\n"
            ",,,,SYN-FIRST1\n"
            "2026-01-01 10:00:00,1.00,J,SYN-A,SYN-X\n"
            "2026-01-01 10:01:00,2.00,J,SYN-A,SYN-X\n"
            "2026-01-01 10:02:00,3.00,D,SYN-A,SYN-X\n").encode()
    preview(client, make_case(), data)
    assert import_queue.settle(client.app, 10)
    assert len(seen) == 2
    for _, text in seen:
        state = json.loads(text)["state"]
        assert "SYN-" not in state and "对端名称" not in state
        assert 'R2C3="" R3C3="J" R4C3="J"' in state and 'R5C3="D"' in state


@pytest.mark.parametrize("extra", [False, True])
def test_empty_fields_and_terminal_metadata_do_not_offer_a_missing_direction(
        client, make_case, models, extra):
    seen, rule = models
    rule["answer"] = lambda role, text: ("direction", .97)
    # No receipt confirms the direction. A dash in a device address is not a debit.
    labels = ["交易时间", "交易金额", "账号", "余额", "外部编号", "交易机构名称",
              "柜员IP地址", "终端MAC地址", "设备网络地址", "其他编号", "交易参考编号"]
    if extra:
        labels.append("标记")
    lines = [",".join(labels)]
    for i in range(4):
        values = [f"2026-01-01 10:0{i}:00", "12.00", "SYN-A", str(500 + i), "",
                  "SYN-branch", "-", "-", "-", "", ""]
        lines.append(",".join(values + (["J" if i % 2 else "D"] if extra else [])))
    cid = make_case()
    view = preview(client, cid, ("\n".join(lines) + "\n").encode())
    assert view["table_summary"]["reason_counts"] == {"missing_direction": 4}
    assert import_queue.settle(client.app, 20)
    assert [asked_column(text) for _, text in seen] == (["C12", "C12"] if extra else [])
    for _, text in seen:
        assert "SYN-branch" not in text and all(label not in text for label in labels[5:9])
        assert 'R2C12="D" R3C12="J" R4C12="D"' in json.loads(text)["state"]
    response = staged(client, cid, view).raise_for_status().json()
    assert len(response["questions"]) == view["column_questions"]
    assert response["pending"] == 0
    assert "direction" not in view["mapping"]
    assert not db.q_raw("select 1 from flows where case_id=?", [cid])


def test_empty_prefix_never_proves_a_column_is_empty(client, make_case, models):
    seen, _ = models
    lines = ["交易时间,交易金额,账号,标记"] + [
        f"2026-01-01 10:{i:02}:00,12.00,SYN-A,{'' if i < 10 else 'D'}" for i in range(11)]
    preview(client, make_case(), ("\n".join(lines) + "\n").encode())
    assert import_queue.settle(client.app, 20)
    assert [asked_column(text) for _, text in seen] == ["C4", "C4"]


@pytest.mark.parametrize("heading", [
    "IP 地址（来源）", "MAC地址", "终端网络地址", "交易机构名称", "交易网点名", "开户机构名称",
    "客户联系地址", "预留手机号", "设备识别号", "电子邮箱", "交易终端IP", "device_id",
    "地址", "住址", "终端物理地址", "单位地址（原文）", "IPV6地址", "设备MAC地址", "联系地址1",
    "通讯住址", "付款人开户人", "经办人联系电话", "收款方联系地址", "家庭详细住址",
])
def test_contact_device_and_institution_columns_are_outside_both_grants(heading):
    cols = [import_columns.Column(1, "标记", ("J",), None),
            import_columns.Column(2, heading, ("SYN-private",), None)]
    material = import_queue._question(1, cols, ("direction",), 1, [2])
    assert material.shown_columns == material.review_columns == {1}
    assert "SYN-private" not in material.text
    assert import_queue._question(2, cols, ("direction",), 1, [2]) == import_queue.RULE_ONLY


@pytest.mark.parametrize("heading", ["渠道名称", "交易摘要", "机构备注", "账户余额", "交易金额(分)", "手续费",
                                     "客户附言", "收款人渠道名称", "Name of Payment Channel", "Beneficiary Bank Fee",
                                     "收款人（单位或个人）付款渠道名称", "收款人（渠道）名称",
                                     "客户（产品）名称", "Beneficiary (Product) Name",
                                     "收款人（单位或个人）的付款渠道名称", "客户的产品名称", "客户的附言",
                                     pytest.param("客户（个人产品）的名称", id="qualified-product"),
                                     pytest.param("客户（个人产品，不含渠道）的名称", id="product-only"),
                                     pytest.param("客户（不动产信托产品）的名称", id="trust-product"),
                                     pytest.param("客户（个人 不动产信托产品）的名称", id="qualified-trust-product"),
                                     "Beneficiary (Payment Channel) Name", "Beneficiary (Individual) Channel Name"])
def test_business_context_is_not_filtered_as_identity(heading):
    assert not import_identity.private(heading)


@pytest.mark.parametrize("heading,role", [("交易摘要信息", "summary"), ("辅助通道信息", "channel")])
@pytest.mark.parametrize("posted,with_balance,accepted", [(False, False, 0), (True, False, 1)])
@pytest.mark.usefixtures("former_amount_sign_reading", "remark_headings_left_open")  # Replay both former readings.
def test_optional_note_waits_for_an_unreadable_status_only_if_every_row_is_blocked(
        client, make_case, models, posted, with_balance, accepted, heading, role):
    _ask_of_a_note_beside_an_unreadable_status(client, make_case, models, posted, with_balance, accepted, heading, role)


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("heading,role", [("交易摘要信息", "summary"), ("辅助通道信息", "channel")])
@pytest.mark.parametrize("posted", [False, True])
@pytest.mark.parametrize("with_balance", [False, True])
def test_a_status_nobody_can_read_blocks_no_row_and_no_question_of_a_note(client, make_case, models, posted, with_balance, heading, role):
    _ask_of_a_note_beside_an_unreadable_status(client, make_case, models, posted, with_balance, 4, heading, role)


def test_a_recognized_summary_needs_no_model_even_beside_an_opaque_status(client, make_case, models):
    from test_import_summary_agreement import _ledger
    from test_folder_evidence import complete

    seen, _ = models
    texts = ["货款", "代发工资", "水电费", "交通费"]
    rows = _ledger("交易摘要信息", texts).decode().splitlines()
    raw = ("\n".join(row + (",交易状态" if not pos else ",尚未判明")
                     for pos, row in enumerate(rows)) + "\n").encode()
    cid = make_case()
    view = preview(client, cid, raw)
    assert view["mapping"]["summary"] == "交易摘要信息"
    assert import_queue.settle(client.app, 20) and not seen
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == len(texts)
    assert [row["summary"] for row in db.q_raw(
        "select summary from flows where case_id=? order by trade_time", [cid])] == texts
    assert not seen


def _ask_of_a_note_beside_an_unreadable_status(client, make_case, models, posted, with_balance, accepted, heading, role):
    from test_import_summary_agreement import _ledger
    from test_folder_evidence import complete

    seen, rule = models
    rule["answer"] = lambda *_: (role, .96)
    # Without a closing balance step, a row with an opaque status
    # has no independent proof that it was posted.
    lines = [",".join(c for i, c in enumerate(line.split(",")) if with_balance or i != 7)
             for line in _ledger(heading).decode().splitlines()]
    text = [lines[0] + ",交易状态"] + [
        line + (",成功" if posted and index == 1 else ",尚未判明") for index, line in enumerate(lines[1:])]
    cid = make_case()
    raw = ("\n".join(text) + "\n").encode()
    view = preview(client, cid, raw)
    summary = view["table_summary"]
    assert summary["record_total"] == 4 and summary["reason_counts"].get("unknown_status", 0) == 4 - accepted
    assert import_queue.settle(client.app, 20)
    assert [asked_column(packet) for _, packet in seen] == (["C9" if with_balance else "C8"] * 2 if accepted else [])
    if not accepted:
        assert not staged(client, cid, view).raise_for_status().json()["decisions"]
        [outcome] = db.q_raw("select outcome,reason from model_attempts where case_id=? and position like '%:c8'", [cid])
        assert outcome == {"outcome": "undecided", "reason": "status_unresolved"}
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == accepted
    assert client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/file").raise_for_status().content == raw


@pytest.mark.parametrize("heading", ["对方名称", "汇款人全称", "收款人英文全称", *_COMPOUND_NAMES])
def test_reviewer_can_check_last_marker_by_physical_row_without_exposing_its_neighbours(
        client, make_case, runtime, heading):
    class Inspector(Answers):
        def review_counterparty(self, prompt, offers, read, fresh, binding, **kwargs):
            if not kwargs.get("tools"):
                self.blind = prompt
                return {"choice": "direction"}
            self.inquiry = prompt
            self.bound = binding
            self.tools = {tool.name: tool for tool in kwargs["tools"]}
            return agent_review(self, [calls("column_cell", {"column": 3, "row": 6}), hands_in("NONE")],
                                prompt, offers, read, fresh, binding, **kwargs)

    provider = Inspector({"d1-2b": ("direction", .98), "d3-nano": ("NEW", .94)}, {})
    runtime(provider)
    case = make_case()
    data = (f"交易时间,交易金额,标记,账号,{heading}\n"
            "2026-01-01 10:01:00,1.00,J,SYN-A,SYN-X\n\n"
            "2026-01-01 10:02:00,2.00,D,SYN-A,SYN-Y\n"
            "2026-01-01 10:03:00,3.00,J,SYN-A,SYN-Z\n"
            "2026-01-01 10:04:00,4.00, 000X ,SYN-A,SYN-T\n")
    view = preview(client, case, data.encode())
    assert import_queue.settle(client.app, 15)
    from app.services.decisions import procedures
    assert procedures.BEGIN not in provider.blind
    assert heading not in provider.blind + provider.inquiry
    assert "SYN-" not in provider.blind
    assert provider.inquiry.count(procedures.block("import-column")) == 1
    assert procedures.block("trace-counterparty") not in provider.inquiry
    tool = provider.tools["column_cell"]
    assert tool.input_schema["properties"]["row"] == {"type": "integer", "minimum": 6, "maximum": 6}
    # The one cell of the whole column that is no direction is stated with its place, to every model alike.
    assert '第3列有值4格，其中1格读不成direction，如 R6C3=" 000X "' in provider.blind
    assert "SYN-" not in repr(provider.turns)
    [reply] = [m for m in provider.turns[1]["messages"] if m["role"] == "tool"]
    assert reply["content"] == '参照 R1C3表头="标记" 样值 R6C3=" 000X "'
    receipt, handed = provider.official_review_receipt["tool_calls"]
    assert handed["tool"] == "submit_verdict"
    assert receipt["mcp_method"] == "tools/call"
    assert "000X" not in repr(receipt)
    assert [place[1:] for place in receipt["summary"]["cited"]] == [[1, 3], [6, 3]]
    for col, row in ((4, 6), (5, 6), (2, 6), (3, 1), (3, 2), (3, 4), (3, 5), (3, 7), (3, True), (3, "6")):
        with pytest.raises(investigate.ReviewToolFailure, match="target_invalid"):
            tool.run({"column": col, "row": row})
    with pytest.raises(investigate.ReviewToolFailure):
        tool.run({"column": 3, "row": 3})
    provider.bound["columns"].append(5)
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        tool.run({"column": 3, "row": 6})
    provider.bound["columns"].pop()
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                json={"mode": view["mode"], "mapping": {**view["mapping"], "direction": "标记"}}).raise_for_status()
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        tool.run({"column": 3, "row": 6})


def test_corrupt_column_procedure_does_not_send_investigation(client, make_case, runtime, monkeypatch):
    from app.services.decisions import procedures

    class Inspector(Answers):
        def review_counterparty(self, prompt, offers, read, fresh, binding, **kwargs):
            self.calls.append(bool(kwargs.get("tools")))
            return {"choice": "NONE"}

    provider = Inspector({"d1-2b": ("direction", .98), "d3-nano": ("NEW", .94)}, {})
    provider.calls = []
    runtime(provider)
    case = make_case()
    monkeypatch.setitem(procedures.REGISTRY, "import-column", "0" * 64)
    view = preview(client, case, _wide())
    assert import_queue.settle(client.app, 15)
    assert provider.calls == [False]
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    assert db.q_raw("select reason from model_attempts where case_id=? and position like '%:c3'", [case]) == [
        {"reason": "investigation_tool_failed"}]


@pytest.mark.parametrize("cn,en", [("收款人（单位）全称", "Beneficiary Name"),
                                   ("收款人（单位或个人）全称", "Name of Beneficiary"),
                                   ("收款人（单位或个人）法定全称", "Beneficiary (Individual or Organization) Name"),
                                   ("收款人（单位或个人）的法定全称", "Beneficiary (Individual or Organization) Name"),
                                   *((label, "Beneficiary (Individual or Organization) Name")
                                     for label in _HOLDER_FORMS.values())],
                         ids=["original", "joint-reverse", "legal-qualified", "possessive-holder", *_HOLDER_FORMS])
def test_compound_names_are_absent_from_both_native_packets_and_review_turns(client, make_case, runtime, cn, en):
    from test_official_review_transport import _model, _reply

    def vote(choice):
        body = {"usage": {"input_tokens": 100, "output_tokens": 0},
                "answers": {"choice": {"choice": choice, "confidence": .98}}}
        return _reply(json.dumps(body).encode(), mime="application/json")

    data = f"交易时间,交易金额,标记,账号,{cn},{en}\n" + "".join(
        f"2026-01-01 10:0{i}:00,{i}.00,J,SYN-A,SYN-CN-{i},SYN-EN-{i}\n" for i in range(1, 9))
    replies = [gate.says({"choice": "NONE"}), calls("column_profile", {"column": 3}), hands_in("NONE")]
    with (gate._model([vote("direction")]) as (one, first), gate._model([vote("NEW")]) as (two, second),
          _model(replies, {"d1-2b": ("127.0.0.1", one), "d3-nano": ("127.0.0.1", two)}) as (provider, seen)):
        runtime(provider)
        preview(client, make_case(), data.encode())
        assert import_queue.settle(client.app, 15)
        assert len(first.raw) == 1 and first.raw == second.raw
        assert len(seen) == 3 and provider.official_review_receipt
        assert 'R2C3="J"' in first[0]["state"]
        for packet in [*first.raw, *second.raw, *seen.raw]:
            body = json.dumps(json.loads(packet), ensure_ascii=False)
            assert all(word not in body for word in (cn, en, "SYN-CN-", "SYN-EN-"))


@pytest.mark.parametrize("heading", [pytest.param("收款人（单位或个人）的法定全称", id="possessive-holder"),
                                     *_HOLDER_CASES])
def test_a_holders_name_is_never_a_direction_question_even_with_binary_values(client, make_case, models, heading):
    from test_decisions_import_queue import NO_DIRECTION

    seen, rule = models
    rule["answer"] = lambda *_: ("direction", .97)
    case = make_case()
    view = preview(client, case, NO_DIRECTION.replace("标记".encode(), heading.encode()))
    assert import_queue.settle(client.app, 10)
    result = staged(client, case, view).raise_for_status().json()
    assert not seen and not result["decisions"]
    assert not any(q.get("column") == 3 for q in result["questions"])
    assert "direction" not in view["mapping"]
    assert not db.q_raw("select 1 from import_column_memory")


@pytest.mark.parametrize("heading", _HOLDER_CASES)
def test_private_direction_memory_cannot_displace_an_open_column(client, make_case, models, heading):
    seen, rule = models
    rule["answer"] = lambda *_: ("direction", .97)
    headings = ["交易时间", "交易金额", heading, "账号", "标记"]
    data = ",".join(headings) + "\n" + "".join(
        f"2026-01-01 10:0{i}:00,{i}.00,{flag},SYN-A,{flag}\n" for i, flag in enumerate("JDJD", 1))
    # A prior confirmation under this exact header survives for history.
    db.x("insert into import_column_memory values (?, 'direction', 3, ?, current_timestamp)",
         [import_queue._header_digest(dict(enumerate(headings, 1))), import_queue._heading_digest(heading)])
    before = db.q_raw("select * from import_column_memory")
    case = make_case()
    view = preview(client, case, data.encode())
    assert import_queue.settle(client.app, 10)
    result = staged(client, case, view).raise_for_status().json()
    assert [(d["column"], d["basis"]) for d in result["decisions"]] == [(5, "model_header_choice")]
    assert [asked_column(text) for _, text in seen] == ["C5", "C5"]
    assert len({port for port, _ in seen}) == 2
    assert all("R1C3" not in text and heading not in text for _, text in seen)
    assert db.q_raw("select * from import_column_memory") == before


@pytest.mark.parametrize("tool,target", [
    ("column_cell", {"column": 3, "row": 6}),
    ("column_cell", {"column": 3, "row": 5}),
    ("column_profile", {"column": 3}),
    ("column_samples", {"column": 42}),
])
def test_pending_investigation_can_finish_after_rule_commit(client, make_case, runtime, tool, target):
    import threading
    from contextlib import contextmanager

    from app.services.decisions import evidence_import
    from test_decisions_review import Runtime
    from test_folder_evidence import complete

    started, resume = threading.Event(), threading.Event()

    class Inspector(Answers):
        def single_choice(self, tag, material, question, options):
            if target.get("row") != 5:
                return super().single_choice(tag, material, question, options)
            from app.services.desktop_model_trial import Choice
            assert question.startswith("第3列") and "待判 R1C3表头=null" in material
            assert "self_account" not in options and DIRECTION in options["direction"]
            return Choice(*self.firsts[tag])

        def review_counterparty(self, prompt, offers, read, fresh, binding, **kwargs):
            if not kwargs.get("tools"):
                return {"choice": "direction"}
            self.bound = binding
            self.grant = {t.name: t for t in kwargs["tools"]}
            started.set()
            assert resume.wait(15)
            return agent_review(self, [calls(tool, target), hands_in("NONE")],
                                prompt, offers, read, fresh, binding, **kwargs)

    provider = Inspector({"d1-2b": ("direction", .98), "d3-nano": ("NEW", .94)}, {})

    class Leases(Runtime):
        @contextmanager
        def lease(self, roles):
            leases.append(tuple(roles))
            yield self.provider

    leases = []
    client.app.state.model_runtime = Leases(provider)
    case = make_case()
    data = ("交易时间,交易金额,标记,账号,对方名称\n"
            "2026-01-01 10:01:00,1.00,J,SYN-A,SYN-X\n\n"
            "2026-01-01 10:02:00,2.00,D,SYN-A,SYN-Y\n"
            "2026-01-01 10:03:00,3.00,J,SYN-A,SYN-Z\n"
            "2026-01-01 10:04:00,4.00, 000X ,SYN-A,SYN-T\n")
    if target.get("row") == 5:
        formula = '=IF(B5=4,"出","入")'
        rows = [["交易时间", "交易金额", None, "账号", "对方名称"]]
        rows.extend([f"2026-01-01 10:0{i}:00", i, value, "SYN-A", "SYN-X"]
                    for i, value in enumerate(("J", "D", "J", formula), 1))
        view = preview(client, case, _workbook(rows, {"C5": ("str", "出")}), "synthetic.xlsx")
    else:
        view = preview(client, case, _wide() if tool == "column_samples" else data.encode())
    try:
        assert started.wait(10)
        job = complete(client, case, view, ready=True)
        assert job["stage"] == "done" and job["result"]["ok"] == 0
    finally:
        resume.set()
    assert import_queue.settle(client.app, 15)
    assert leases == [("d1-2b", "d3-nano"), ("qwen35-9b",)]
    assert len(provider.turns) == 2
    [reply] = [m for m in provider.turns[1]["messages"] if m["role"] == "tool"]
    assert "SYN-" not in repr(provider.turns)
    if target.get("row") == 5:
        assert reply["content"] == '参照 R1C3表头=null 样值 R5C3=' + json.dumps(formula, ensure_ascii=False)
    elif tool == "column_cell":
        assert reply["content"] == '参照 R1C3表头="标记" 样值 R6C3=" 000X "'
    if tool == "column_samples":
        assert 'R1C42表头=" 原参照 "' in reply["content"] and 'R4C42=" 0003-' in reply["content"]
    receipt, handed = provider.official_review_receipt["tool_calls"]
    assert handed["tool"] == "submit_verdict"
    assert receipt["mcp_method"] == "tools/call"
    if target.get("row") == 5:
        assert [place[1:] for place in receipt["summary"]["cited"]] == [[1, 3], [5, 3]]
        assert receipt["summary"]["original_cells"] == 1
    assert not db.q_raw("select 1 from import_column_decisions where case_id=?", [case])

    # The retained original is not a new grant. Both the retired loan
    # and an ordinary preview tool must refuse the committed source.
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        provider.grant[tool].run(target)
    with pytest.raises(evidence_import.Unavailable, match="stale"):
        evidence_import.TOOLS["column_profile"].run(provider.bound, {"column": 3})
