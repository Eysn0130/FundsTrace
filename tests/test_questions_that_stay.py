"""A question about a counted row is still there after the program is closed and started again, and after its case is
exported and opened again (version 25 of the reading). Every row is invented."""
import pytest
from fastapi.testclient import TestClient

from app import db, source_ledger, table_amount_sign as sign, table_status
from app.main import app
from test_package_round_trip import _package, _restore
from test_reselect_unread_column import commit
from test_reversal_spellings import purchase, statement
from test_statements_of_unseen_banks import ABOVE, OWN, PARTY, coded, reversed_book, two_ways, workbook

SIDES = [["交易时间", "付款户名", "付款账号", "收款户名", "收款账号", "交易金额", "摘要"],
         ["2025-03-01 09:00:00", "合成甲", OWN, "合成乙", PARTY, "10.00", "货款"], ["2025-03-02 09:00:00", "合成乙", PARTY, "合成甲", OWN, "25.00", "货款"]]
SHEETS = {
    "a word nobody's remark writes": (reversed_book("转账", "已取消", heading="柜员备注"), "有一列写有撤销字样"),
    "a reversal in an unread column": (reversed_book("转账", "冲正", heading="XQ", back=("", "10.01", "1000.01")), table_status.UNREAD_REVERSAL_REASON),
    "a payer's own sentence": (reversed_book("转账", "归还，冲销往来", heading="附言", back=("", "10.01", "1000.01")), table_status.SENTENCE_REASON),
    "an order called off": (two_ways("摘要", "撤销婚礼预订的违约金"), "有一列写有撤销字样"),
    "codes without a legend": (coded(("A", "D", "A")), ""),
    "whose book it is": (SIDES, ""),
    **{said: (statement(said), sign.UNDOES_BESIDE.split("{}")[0]) for said in ("账务调整", "冲借", "撤销/退款")},
    "冲账": (purchase("冲账"), sign.UNDOES_BESIDE.split("{}")[0]),
    # Payment and reversal printed alike, with 0 for a balance, and the balances about them don't tell.
    "two rows printed alike": ([["交易时间", "借贷标志", "交易金额", "账户余额", "对方账号", "对方户名", "交易流水号", "摘要说明"],
                                ["2025-03-01 09:00:00", "进", "1000.00", "1000.00", PARTY, "合成乙", "S20250301000001", "货款"],
                                ["2025-03-02 10:00:00", "出", "50.00", "0.00", PARTY, "合成乙", "S20250302000001", "货款"],
                                ["2025-03-02 10:00:20", "出", "50.00", "0.00", PARTY, "合成乙", "S20250302000002", "交易对手:合成乙，冲销 第三季度货单"],
                                ["2025-03-03 09:00:00", "出", "1.00", "777.00", PARTY, "合成乙", "S20250303000001", "餐费"]], sign.ONCE_BESIDE.split("{}")[0]),
    "every purchase it may mean": (purchase("消费撤销/退货", *["10.00"] * 30), sign.UNDOES_BESIDE.split("{}")[0]),
}


def questions(case):
    """{(amount, time) of a counted row: what is asked about it, with no number of the store in it}."""
    rows = {str(row["id"]): row for row in db.q("select id,amount,trade_time,summary from flows where case_id=?", [case])}
    asked = {item["flow_id"] for item in source_ledger.open_questions(case, list(rows))}
    marked = source_ledger.reversal_suspects(case, list(rows))
    note = lambda key: (source_ledger.direction_question_note(case, key) if key in asked else None,
                        source_ledger.reversal_suspect_note(case, key) if key in marked else None)
    return {(str(rows[key]["amount"]), str(rows[key]["trade_time"]), rows[key]["summary"]): note(key) for key in {*map(str, asked), *map(str, marked)}}


@pytest.mark.parametrize("name", SHEETS)
def test_a_question_outlives_the_program_and_the_package(client, make_case, name):
    lines, words = SHEETS[name]
    case = make_case()
    above = [] if name == "whose book it is" else ABOVE
    lines = [*above, *(line for line in lines if line not in ABOVE)]
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.xlsx", workbook(*lines))})
    assert answer.status_code == 200, answer.text
    if answer.json().get("ready_evidence"):
        commit(client, case, answer.json())
    before = questions(case)
    assert before and words in str(before), before
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert questions(restored.json()["case_id"]) == before
    with db._lock:
        db._con.close()
        db._con, db._closed = None, False
        db.con()
    with TestClient(app):
        from app.services import upgrade_reread
        upgrade_reread.wait_idle(30)
        assert questions(case) == before
