"""A serial cell that holds a placeholder states no number: it proves no pair, and it breaks no proof or package.

Every row is synthetic.
"""
import pytest

from app import analysis_snapshot, db, feedback_import, table_import
from app.services import trial_pair_comparison
from test_cases import import_package
from test_feedback31_reference import payload
from test_folder_evidence import transaction
from test_trial_pair_comparison import _native32_short_competition, complete, preview

PAYER, PAYEE, PAYER_CARD, PAYEE_CARD = "000000011", "000000012", "000000021", "000000022"


def _transfer(client, case, reference, columns):
    """Two books of one table that state one transfer with ``reference``, between rows that prove both balances."""
    def row(account, card, peer, amount, balance, second, side, number):
        return transaction(**{
            "交易账号": account, "交易卡号": card, "交易对手账卡号": peer, "交易金额": amount, "交易余额": balance,
            "对手交易余额": "999.00", "收付标志": side, "交易时间": f"2037-02-01 11:12:{second:02d}",
            "交易流水号": number, "交易币种": "CNY", "交易是否成功": "09", "查询反馈结果原因": "成功",
            "凭证号": "", "日志号": "", "传票号": ""})
    rows = [row(PAYER, PAYER_CARD, PAYEE_CARD, "18.73", "76.27", 20, "出", reference),
            row(PAYEE, PAYEE_CARD, "000000773", "7.00", "65.73", 23, "进", "SYN-B-NEXT1"),
            row(PAYER, PAYER_CARD, "000000770", "18.73", "95.00", 18, "进", "SYN-S1"),
            row(PAYEE, PAYEE_CARD, PAYER_CARD, "18.73", "58.73", 20, "进", reference),
            row(PAYER, PAYER_CARD, "000000771", "5.00", "71.27", 22, "出", "SYN-A-NEXT1"),
            row(PAYEE, PAYEE_CARD, "000000772", "24.00", "40.00", 17, "进", "SYN-B-P1")]
    view = preview(client, case, payload(rows, columns), "books.csv")
    assert complete(client, case, view)["stage"] == "done"
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    records = {item["source_row"]: item for item in client.get(
        url + "/records", params={"member_path": "table.csv"}).raise_for_status().json()["items"]}
    return url, [records[number] for number in (2, 5)]


@pytest.mark.parametrize("reference,booked", [
    ("SYN-MIRROR1", "SYN-MIRROR1"), ("跨行转账", ""), ("暂无", ""), ("00/00", ""), ("０００", ""), ("0000", "")])
def test_a_word_both_rows_carry_proves_no_pair(client, make_case, monkeypatch, reference, booked):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case("Synthetic shared serial")
    url, selected = _transfer(client, case, reference, feedback_import.COLUMNS)
    ids = [int(item["flow_id"]) for item in selected]
    assert {row["trade_no"] for row in db.q_raw(
        "select trade_no from flows where case_id=? and id in (select unnest(?::bigint[]))", [case, ids])} == {booked}
    with analysis_snapshot.case_read_snapshot(case):
        pairs = trial_pair_comparison.canvas_ledger_pairs(case, ids)
    answer = client.post(url + "/review/compare", json={
        "member_path": "table.csv", "record_nos": [item["record_no"] for item in selected]}).raise_for_status().json()
    assert (len(pairs), bool(answer.get("observation_correspondence"))) == ((1, True) if booked else (0, False))


def test_zeros_beside_a_journal_number_leave_its_proof(client, make_case):
    case = make_case("Synthetic journal numbers beside zeros")
    _native32_short_competition(client, case, "supported")
    assert {row["trade_no"] for row in db.q_raw("select trade_no from flows where case_id=?", [case])} == {""}
    ids = [row["flow_id"] for row in db.q_raw("select flow_id from flow_sources where case_id=?", [case])]
    with analysis_snapshot.case_read_snapshot(case):
        assert trial_pair_comparison.canvas_ledger_pairs(case, ids)


@pytest.mark.parametrize("reference", ["SYN-MIRROR1", "跨行转账", "0000"])
def test_a_package_with_a_placeholder_serial_can_be_restored(client, make_case, reference):
    case = make_case("Synthetic package")
    columns = [*feedback_import.COLUMNS,
               *sorted(table_import.BANK_FEEDBACK_31_COLUMNS - set(feedback_import.COLUMNS))]
    _transfer(client, case, reference, columns)
    package = client.get(f"/api/cases/{case}/export")
    assert package.status_code == 200, package.text
    restored = import_package(client, package.content)
    assert restored.status_code == 200, restored.text
    facts = "select trade_no,amount,payer_account,payee_account,trade_time from flows where case_id=? order by all"
    assert db.q_raw(facts, [restored.json()["case_id"]]) == db.q_raw(facts, [case])
