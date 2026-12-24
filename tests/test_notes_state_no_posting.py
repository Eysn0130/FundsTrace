"""What a transaction's summary or remark says never decides whether a row is counted.

The parties to a payment write its summary and remark, so the words there are
clues for a search or a review, never a statement that a row, another row or
the table was not posted (user ruling of 2026-12-24). One registered book lost
2,016 rows whose status read 成功 because a number in the note held an R and
digits, which was read as "row N".

Independent expectation: the ledger below is written by hand. Every balance is
the one before it plus the income or minus the payment of its own row, so each
row did move the account and all six count, whatever the note says.
"""
from datetime import datetime, timedelta
from decimal import Decimal
import io
import json

from openpyxl import Workbook
import pytest

from app import import_preview_cache, source_posting_scope, table_import
from app.services import upgrade_reread
from test_automatic_table_import import preview
from test_feedback_import_api import complete

OWN, PEER = "6200990000000001", "6200990000000002"
OPENING = Decimal("10000.00")
MOVES = [("进", "500.00"), ("出", "120.50"), ("出", "79.50"), ("进", "33.00"), ("出", "1200.00"), ("进", "8.25")]
BOOKED = [(PEER, OWN, "500.00"), (OWN, PEER, "120.50"), (OWN, PEER, "79.50"),
          (PEER, OWN, "33.00"), (OWN, PEER, "1200.00"), (PEER, OWN, "8.25")]
NOTES = [
    # Numbers with an R and digits inside, as gateways print them.
    "ABC20261224R20300107 货款", "网银R1023456789跨行转账", "代付X9R3 工资", "TR3-20261224 往来款", "R4C2 样品款", "R3 已拒付",
    # Words on some posting's effect, in the parties' mouths.
    "失败", "交易失败", "未入账", "已拒付", "银行已拒付", "本行未入账", "本笔为申请金额", "本笔交易不成功", "本笔已撤销",
    "上一笔已拒付", "上一笔交易已被拒绝", "原第3行已拒付", "第4行未入账", "下一行作废",
    "本表各行均未入账", "本表所列均为申请", "全表均未实际入账", "资金收付尚未确认", "实际入账待核",
]
NOTE_HEADINGS = ["摘要", "备注", "附言", "用途", "说明", "交易说明", "附注", "资金说明", "金额说明", "客户附言", "交易描述", "事由"]


def rows(notes, *, status=None):
    """The hand-written ledger, ``notes`` by its data row (from 1)."""
    balance, at, table = OPENING, datetime(2026, 7, 1, 9), []
    for number, (way, amount) in enumerate(MOVES, 1):
        balance += Decimal(amount) if way == "进" else -Decimal(amount)
        table.append([(at + timedelta(hours=number)).strftime("%Y-%m-%d %H:%M:%S"), OWN, PEER, way, amount,
                      str(balance), "CNY", *([status[number - 1]] if status else []), notes.get(number, "")])
    return table


def head(heading, *, status=None):
    return ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "账户余额", "交易币种", *([status] if status else []), heading]


def content(table):
    return ("\n".join(",".join(row) for row in table) + "\n").encode()


def read(raw, suffix=".csv"):
    return table_import.parse(raw, suffix=suffix, _ordinary_source_posting=True, _amount_sign=True)


def booked(plan):
    return [(row["payer_account"], row["payee_account"], str(row["amount"])) for row in plan["rows"]]


def outcomes(plan):
    return {record["source_row"]: (record["disposition"], record["reason_code"]) for record in plan["records"]}


@pytest.mark.parametrize("note", NOTES)
def test_the_note_of_one_row_changes_no_row(note):
    for heading in NOTE_HEADINGS:
        plan = read(content([head(heading), *rows({3: note})]))
        assert booked(plan) == BOOKED, (heading, outcomes(plan))


def test_a_note_in_every_row_changes_no_row():
    for note in NOTES:
        for status in (None, ["成功"] * 6):
            table = [head("摘要", status=status and "交易状态"), *rows(dict.fromkeys(range(1, 7), note), status=status)]
            assert booked(read(content(table))) == BOOKED, (note, status)


def test_a_workbook_and_a_wrapped_note_read_alike():
    """A summary wrapped onto a line of its own stands alone under its heading."""
    for note in NOTES:
        table = [head("摘要"), *rows({3: note})]
        table.insert(5, [""] * (len(table[0]) - 1) + [note])
        assert booked(read(content(table))) == BOOKED, note
    book = Workbook()
    for row in [head("摘要"), *rows({2: NOTES[0], 3: "本表各行均未入账", 5: "上一笔已拒付"})]:
        book.active.append(row)
    book.save(stream := io.BytesIO())
    assert booked(read(stream.getvalue(), ".xlsx")) == BOOKED


@pytest.mark.parametrize("cover", [
    "查询编号 CXR20261224 本方资料", "客户号KHR20001 对账单", "打印流水 A1R7 共一页"])
def test_a_number_above_the_header_is_no_row_and_withholds_nothing(cover):
    """These held the whole table: an R and digits inside a number, beside other words."""
    assert booked(read(content([[cover], head("摘要"), *rows({})]))) == BOOKED


@pytest.mark.parametrize("footnote,left", [
    ("注：第3行已拒付", {2, 4, 5, 6, 7}),       # the file's row 3, the second transaction
    ("注：本表各笔均未入账", set()),
    ("本表所列均为申请", set()),
    ("2026-07-02,制表,本表各笔均未入账", set()),   # printed with a date and a name
])
def test_a_footnote_outside_the_transactions_still_says_what_was_not_posted(footnote, left):
    """The counterexample kept: the source's own statement beside its table."""
    cells = footnote.split(",")
    plan = read(content([head("摘要"), *rows({}), [*cells, *[""] * (8 - len(cells))]]))
    assert {number for number, (disposition, _) in outcomes(plan).items() if disposition == "accepted"} == left


@pytest.mark.parametrize("heading,value", [("处理结果", "已拒付"), ("交易结果", "本笔未入账"), ("失败原因", "银行已拒付"),
                                           ("处理结果", "R4 拒付")])
def test_an_outcome_column_holds_its_own_row_only(heading, value):
    """The bank's column for the outcome is read. R4 there is its response code, not row 4."""
    status = ["", "", value, "", "", ""]
    held = read(content([head("摘要", status=heading), *rows({}, status=status)]))
    assert {number for number, (disposition, _) in outcomes(held).items() if disposition != "accepted" and number > 1} == {4}
    other = read(content([head("摘要", status=heading), *rows({}, status=[value, "", "", "", "", ""])]))
    assert {number for number, (disposition, _) in outcomes(other).items() if disposition != "accepted" and number > 1} == {2}


def totals(client, case):
    funds = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["funds"]
    return funds["count"]["upper"], funds["totals"][0]["upper"]


def test_the_case_counts_the_same_and_the_note_stays_on_its_flow(client, make_case):
    counts = []
    for notes in ({}, {2: NOTES[0], 3: "本表各行均未入账", 4: "失败", 6: "上一笔已拒付"}):
        case = make_case(f"Synthetic notes {len(notes)}")
        view = preview(client, case, content([head("摘要"), *rows(notes)]))
        assert complete(client, case, view)["stage"] == "done"
        counts.append(totals(client, case))
        records = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/records").json()["items"]
        assert [record["disposition"] for record in records if record["source_row"] > 1] == ["imported"] * 6
        summaries = {row["amount"]: row["summary"] for row in client.get(f"/api/v1/cases/{case}/flows").json()["items"]}
        assert [summaries[amount] for _, amount in MOVES] == [notes.get(number, "") for number in range(1, 7)]
    assert counts == [(6, "1941.25")] * 2


def former(monkeypatch):
    """The reading before generation 29: every text cell of a transaction row states postings."""
    real = source_posting_scope.PostingEvidence.__init__
    monkeypatch.setattr(source_posting_scope.PostingEvidence, "__init__",
                        lambda self, selection=None, *, notes=False: real(self, selection, notes=True))


def test_an_upgrade_counts_the_rows_again_and_one_click_restores_the_former_revision(
        client, database, make_case, monkeypatch):
    case = make_case("Synthetic case read before generation 29")
    with monkeypatch.context() as old:
        former(old)
        old.setattr(upgrade_reread, "REREAD_GENERATION", 26)
        view = preview(client, case, content([head("摘要"), *rows({2: NOTES[0], 5: NOTES[1]})]))
        assert complete(client, case, view)["stage"] == "done"
    assert totals(client, case) == (4, "620.75")  # 500.00 + 79.50 + 33.00 + 8.25
    before = database.q_raw("select id,amount,payer_account,payee_account from flows where case_id=? order by id", [case])
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert totals(client, case) == (6, "1941.25")
    current = client.get(f"/api/v1/cases/{case}/reread").json()
    assert current["state"] == "current" and current["generation"] == upgrade_reread.REREAD_GENERATION >= 29
    assert (current["summary"]["added"], current["summary"]["by_currency"][0]["added_amount"]) == (2, "1320.50")
    reverted = client.post(f"/api/v1/cases/{case}/reread/revert", json={"expected_revision": current["revert_revision"]})
    assert reverted.status_code == 200 and reverted.json()["state"] == "reverted", reverted.text
    assert database.q_raw("select id,amount,payer_account,payee_account from flows where case_id=? order by id", [case]) == before
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_a_preview_held_by_its_notes_asks_for_a_new_preview(client, database, make_case, monkeypatch):
    """A session prepared before this reading never commits rows its preview did not show."""
    case = make_case("Synthetic session prepared before generation 29")
    with monkeypatch.context() as old:
        former(old)
        view = preview(client, case, content([head("摘要"), *rows({2: NOTES[0]})]))
    assert view["table_summary"]["accepted"] == 5
    [stored] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    assert json.loads(stored["request_json"])[table_import.SOURCE_POSTING_HOLDS_KEY]["held"] == [[2, "unknown_status"]]
    import_preview_cache.discard()  # the program that kept the parsed preview has exited
    job = complete(client, case, view)
    assert (job["stage"], job["error_code"]) == ("error", "source_posting_repreview")
    assert database.q_raw("select count(*) n from flows where case_id=?", [case]) == [{"n": 0}]
    again = preview(client, case, content([head("摘要"), *rows({2: NOTES[0]})]))
    assert again["table_summary"]["accepted"] == 6
    assert complete(client, case, again)["stage"] == "done" and totals(client, case) == (6, "1941.25")
