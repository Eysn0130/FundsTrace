"""Every case the program can export can be restored, wherever a row's transaction number comes from.

Each layout holds one row for each source of a number: the serial, a voucher, a journal or business
serial beside a blank serial, nothing at all, and placeholders. Every row is synthetic.
"""
import pytest

from app import db, feedback_import, table_import, table_source_roles
from app.services import desktop_model_trial as model
from test_api_v1 import poll
from test_cases import import_package
from test_feedback31_reference import payload
from test_folder_evidence import transaction
from test_import_reference_trial import _PAYLOAD, _RIGHT, frozen_model_upload, original, trial  # noqa: F401
from test_package_round_trip import _forged
from test_trial_pair_comparison import complete, preview
from test_uniform35_reference import row, workbook

PLACEHOLDERS = ("0000", "0", "-", "无", "跨行转账", "NULL", "未知")
SERIAL, VOUCHER, JOURNAL = "交易流水号", "凭证号", "日志号"
SOURCES = {
    "serial": {SERIAL: "SYN-S1"},
    "serial and voucher": {SERIAL: "SYN-S2", VOUCHER: "SYN-V2"},
    "voucher": {VOUCHER: "SYN-V3"},
    "voucher in spaces": {VOUCHER: " SYN-V4 "},
    "voucher in full width": {VOUCHER: "ＳＹＮ－Ｖ５"},
    "journal": {JOURNAL: "7001"},
    "business serial": {"业务流水号": "SYN-B5"},
    "blank": {},
    **{f"placeholder {text}": {SERIAL: text} for text in PLACEHOLDERS},
    **{f"placeholder {text} beside a voucher": {SERIAL: text, VOUCHER: f"SYN-W{number}"}
       for number, text in enumerate(PLACEHOLDERS)},
    "serial beside a placeholder voucher": {SERIAL: "SYN-S7", VOUCHER: "0000"},
    "placeholders only": {SERIAL: "0000", VOUCHER: "无", JOURNAL: "0"},
}
BANK31 = [*feedback_import.COLUMNS, *sorted(table_import.BANK_FEEDBACK_31_COLUMNS - set(feedback_import.COLUMNS))]
PLAIN = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易余额", SERIAL, VOUCHER, JOURNAL, "业务流水号"]
LAYOUTS = {
    "bank28": list(feedback_import.COLUMNS), "bank31": BANK31, "bank32": sorted(table_import.BANK_FEEDBACK_32_COLUMNS),
    "bank39": sorted(table_import.BANK_FEEDBACK_39_COLUMNS), "uniform37": sorted(table_import.UNIFORM_FEEDBACK_37_COLUMNS), "plain": PLAIN,
    "business serial only": [name for name in PLAIN if name not in {SERIAL, VOUCHER, JOURNAL}],
    "voucher only": [name for name in PLAIN if name not in {SERIAL, JOURNAL, "业务流水号"}],
    "journal only": [name for name in PLAIN if name not in {SERIAL, VOUCHER, "业务流水号"}],
}


def _rows():
    held = 5000
    for number, changes in enumerate(SOURCES.values()):
        held -= 100 + number
        shared = {"交易时间": f"2037-02-01 11:{number:02d}:12", "交易金额": f"{100 + number}.00", "交易余额": f"{held}.00",
                  "收付标志": "出", SERIAL: "", VOUCHER: "", JOURNAL: "", "传票号": "", **changes}
        yield {**transaction(**shared), "本方账号": "SYN-A", "对方账号": "SYN-B", "借贷标志": "出", "币种": "CNY",
               "查询反馈结果原因": "成功", "查询账号": "SYN-A", "查询卡号": "SYN-C1", "本方卡号": "SYN-C1",
               "交易对方账号": "SYN-B", "交易对手账号": "SYN-B"}


FACTS = """select trade_no,amount,balance,currency,payer_account,payee_account,trade_time
    from {} where case_id=? order by all"""
RECORDS = """select r.record_no,f.trade_no,json_extract_string(r.details_json,'$.trade_no_basis') basis,
        json_extract_string(r.details_json,'$.source_field_evidence') cells,json_extract_string(r.details_json,'$.bank_posting_pair_evidence') pair
    from import_records r join flow_sources l on l.source_id=r.source_id and l.source_row=r.record_no
    join flows f on f.case_id=l.case_id and f.id=l.flow_id where f.case_id=? order by all"""


def _assert_restores(client, case):
    package = client.get(f"/api/cases/{case}/export")
    assert package.status_code == 200, package.text
    restored = import_package(client, package.content)
    assert restored.status_code == 200, restored.text
    copy = restored.json()["case_id"]
    for relation in ("flows", "effective_flows"):
        assert db.q_raw(FACTS.format(relation), [copy]) == db.q_raw(FACTS.format(relation), [case])
    records = db.q_raw(RECORDS, [case])
    assert records and db.q_raw(RECORDS, [copy]) == records


@pytest.mark.parametrize("serial", ["", "0000"])
def test_a_number_that_is_not_the_rows_own_voucher_is_refused(client, make_case, serial):
    """Refused though every digest in the package was worked out again: the original cell still says the voucher."""
    case = make_case("Synthetic forged voucher")
    line = {**next(_rows()), SERIAL: serial, VOUCHER: "SYN-V9", "交易金额": "10.00"}
    view = preview(client, case, payload([line], BANK31, "csv"), "book.csv")
    assert complete(client, case, view)["stage"] == "done"
    assert db.q_raw("select trade_no from flows where case_id=?", [case]) == [{"trade_no": "SYN-V9"}]
    content = client.get(f"/api/cases/{case}/export").content
    booked, other = r'\"trade_no\":\"SYN-V9\"', r'\"trade_no\":\"SYN-X9\"'

    def record(text):
        assert text.count(booked) == 1
        return text.replace(booked, other)
    answer = import_package(client, _forged(content, "trade_no='SYN-X9'", sealed=True, record=record))
    assert answer.status_code == 400 and "银行双侧过账契约与来源事实不一致" in answer.text, answer.text
    assert import_package(client, _forged(content, "amount=amount", sealed=True)).status_code == 200


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
@pytest.mark.parametrize("layout", LAYOUTS)
def test_every_number_source_survives_export_and_restore(client, make_case, layout, suffix):
    case = make_case("Synthetic number sources")
    view = preview(client, case, payload(list(_rows()), LAYOUTS[layout], suffix), f"book.{suffix}")
    assert complete(client, case, view)["stage"] == "done"
    assert db.q_raw("select count(*) n from flows where case_id=?", [case]) == [{"n": len(SOURCES)}]
    _assert_restores(client, case)


@pytest.mark.parametrize("first,second", [
    ({VOUCHER: "SYN-V0001"}, {VOUCHER: "SYN V0001"}), ({VOUCHER: "SYN-V0001"}, {VOUCHER: "ＳＹＮ－Ｖ０００１"}),
    ({VOUCHER: "SYN-V0001"}, {VOUCHER: "syn-v0001", SERIAL: "0000"}), ({SERIAL: "SYN-V0001"}, {VOUCHER: "SYN-V0001"}),
    ({VOUCHER: "SYN-V0001"}, {})])
def test_a_row_repeated_with_its_number_written_another_way_survives_export_and_restore(client, make_case, first, second):
    """The repeated row is booked under the number of the posting it prints, not under its own spelling."""
    case = make_case("Synthetic repeated voucher")
    for name, changes in (("first.csv", first), ("second.csv", second)):
        line = {**next(_rows()), SERIAL: "", VOUCHER: "", **changes}
        view = preview(client, case, payload([line], BANK31, "csv"), name)
        assert complete(client, case, view)["stage"] == "done"
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 1
    _assert_restores(client, case)
    # As upgrade_reread.own_retained_flows leaves them: the repeated row is the one that imported the posting.
    for relation in ("flow_sources", "import_records"):
        db.x(f"""update {relation} set disposition=case disposition when 'imported' then 'duplicate' else 'imported' end
            where case_id=? and disposition in ('imported','duplicate')""", [case])
    _assert_restores(client, case)


@pytest.mark.parametrize("headings", ["uniform35", "columns named apart"])
@pytest.mark.parametrize("number", ["", *PLACEHOLDERS])
def test_a_workbook_of_another_heading_survives_export_and_restore(client, make_case, monkeypatch, headings, number):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case("Synthetic headings")
    rows = [row(), row(**{SERIAL: number, VOUCHER: "SYN-ONLY-VOUCHER1", "交易时间": "2041-01-02 01:02:03"}),
            row(**{SERIAL: "", VOUCHER: "SYN-ONLY-VOUCHER2", "交易时间": "2041-01-03 01:02:03"})]
    raw = workbook(rows) if headings == "uniform35" else payload(rows, table_source_roles._TRANSACTION_EXPLICIT, "xlsx")
    view = preview(client, case, raw, "synthetic.xlsx")
    revision = {"ready_revision": view["layout_review"]["revision"]} if view["reference_policy_basis"] else {}
    commit = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json={
        "mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [], **revision})
    assert commit.status_code == 200, commit.text
    assert poll(client, case, view["import_id"])["stage"] == "done"
    assert db.q_raw("select count(*) n from flows where case_id=?", [case]) == [{"n": 3}]
    _assert_restores(client, case)


@pytest.mark.parametrize("number", ["", *PLACEHOLDERS])
def test_number_columns_a_model_told_apart_survive_export_and_restore(
        client, make_case, monkeypatch, frozen_model_upload, number):  # noqa: F811
    class Provider:
        def __init__(self, endpoints):
            pass

        def reference_policy(self, tag, view, questions, prior=None):
            return _RIGHT

    monkeypatch.setattr(client.app.state, "desktop_model_trial", ({},), raising=False)
    monkeypatch.setattr(model, "_LoopbackProvider", Provider)
    case = make_case("Synthetic number columns told apart")
    raw = _PAYLOAD.replace("SYN-VOUCHER-3,,".encode(), f"SYN-VOUCHER-3,{number},".encode())
    _, route, _, scope = original(client, case, raw, earlier=True)
    decided = trial(client, route, scope).raise_for_status().json()["prepared_preview"]
    assert client.post(route + "/commit", json={
        "mode": decided["mode"], "mapping": decided["mapping"], "mark_accounts": [],
        "ready_revision": decided["layout_review"]["revision"]}).status_code == 200
    assert poll(client, case, decided["import_id"])["result"]["ok"] == 3
    assert {row["trade_no"] for row in db.q_raw("select trade_no from flows where case_id=?", [case])} == {
        "SYN-TRANSACTION-1", "SYN-TRANSACTION-2", ""}
    _assert_restores(client, case)
