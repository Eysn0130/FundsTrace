"""Rows written like a payment that may be none (0.2.1): balance lines, ditto marks, scaled number formats, split thousands.

Every file goes through the upload and the commit. All rows are invented; what each is worth was written down before the
program read it. Each rule has its near misses: what must wait, and what must go on counting."""
import asyncio
from decimal import Decimal
import io
import json

from fastapi import UploadFile
import pytest

from app.services import imports, upgrade_reread
from test_upgrade_reread import NEXT, load

OWN, OTHER = "6200990000000000001", "6200990000000000028"
PARTY = "6000990000000000011"
HEAD = ["账号", "交易时间", "交易金额", "借贷标志", "对方账号", "对方户名", "账户余额", "摘要"]


def day(number):
    return f"2024-03-{number:02d} 09:30:00"


def paid(number, amount, way, balance, remark="转账", own=OWN, party=PARTY, name="虚构公司"):
    return [own, day(number), amount, way, party, name, balance, remark]


def line(number, amount, balance, remark, way="进", own=OWN):
    return paid(number, amount, way, balance, remark, own, "", "")


ROWS = [paid(5, "100.00", "进", "5100.00"), paid(6, "40.00", "出", "5060.00"), paid(7, "250.00", "进", "5310.00")]


def csv_of(*lines):
    return "\n".join(",".join(cells) for cells in lines).encode()


@pytest.fixture
def book(database, make_case, monkeypatch):
    """What the upload path makes of a file: ({line: (own account, signed amount, other account)} of what will count,
    {line: (code, reason)} of what waits, the records by line)."""
    plans, real = [], imports._parse_read
    monkeypatch.setattr(imports, "_parse_read", lambda *a, **k: plans.append(real(*a, **k)) or plans[-1])
    cid = make_case()

    def read(blob, name="a.csv", head=HEAD):
        plans.clear()
        if not isinstance(blob, bytes):
            blob = csv_of(head, *blob)
        ready = asyncio.run(imports.upload(cid, UploadFile(file=io.BytesIO(blob), filename=name)))
        plan = next(found for item in (plans[-1] if isinstance(plans[-1], tuple) else plans[-1:])
                    if (found := item if isinstance(item, dict) else getattr(item, "attrs", {}).get("table_plan")))
        records = {int(record["source_row"]): record for record in plan["records"]}
        lines = {record["record_no"]: line for line, record in records.items()}
        counted = {}
        for row in plan["rows"]:
            out = row["payer_account"] == row["self_account"]
            counted[lines[row["_source_row"]]] = (
                row["self_account"], ("-" if out else "") + format(row["amount"], ".2f"), row["payee_account"] if out else row["payer_account"])
        waits = {line: (record["reason_code"], record["details"].get("reason", "")) for line, record in records.items()
                 if record["disposition"] == "unresolved"}
        assert ready["automatic"] is True or not counted
        return counted, waits, records
    return read


def booked(database, cid):
    rows = database.q_raw("""select r.source_row, r.disposition, r.reason_code, r.details_json, f.self_account, f.payer_account,
            f.payee_account, cast(f.amount as varchar) amount from import_records r
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        left join flows f on f.case_id=s.case_id and f.id=s.flow_id where r.case_id=? order by r.source_row""", [cid])
    counted = {}
    for row in rows:
        if row["disposition"] == "imported":
            out = row["payer_account"] == row["self_account"]
            counted[int(row["source_row"])] = (row["self_account"], ("-" if out else "") + str(Decimal(row["amount"]).quantize(Decimal("0.01"))),
                                               row["payee_account"] if out else row["payer_account"])
    waits = {int(row["source_row"]): (row["reason_code"], json.loads(row["details_json"]).get("reason", ""))
             for row in rows if row["disposition"] == "unresolved"}
    return counted, waits


def amounts(counted):
    return {at: amount for at, (_own, amount, _party) in counted.items()}


# Balance lines and carried-over balances -----------------------------------------------------------------------------

BALANCE_WORDS = ["期末余额", "期初余额", "承前页", "过次页", "本期结余", "上年结转", "转下页", "期末餘額", "月末余额：", "账户期末余额", "BALANCE B/F",
                 "Closing Balance", "Balance Brought Forward", "TOTAL", "Grand Total"]


def test_a_balance_line_waits_first_and_last(book):
    for word in BALANCE_WORDS:
        counted, waits, _ = book([line(1, "5000.00", "5000.00", word), *ROWS, line(9, "5310.00", "5310.00", word)])
        assert amounts(counted) == {3: "100.00", 4: "-40.00", 5: "250.00"}, word
        assert {at: code for at, (code, _) in waits.items()} == {2: "balance_line_pending", 6: "balance_line_pending"}, word
        assert all("待核" in reason and word in reason for _, reason in waits.values())


def test_a_balance_word_counts_where_the_balance_moves_by_the_amount(book):
    for word in ("期末余额", "过次页", "TOTAL", "结转"):
        counted, waits, _ = book([*ROWS, line(8, "60.00", "5370.00", word), paid(9, "10.00", "出", "5360.00")])
        assert amounts(counted) == {2: "100.00", 3: "-40.00", 4: "250.00", 5: "60.00", 6: "-10.00"} and not waits, word


def test_newest_first_the_older_row_below_proves_the_movement(book):
    rows = [paid(9, "10.00", "出", "5360.00"), line(8, "60.00", "5370.00", "期末余额"), *reversed(ROWS)]
    counted, waits, _ = book(rows)
    assert len(counted) == 5 and not waits
    counted, waits, _ = book([line(8, "5310.00", "5310.00", "期末余额"), *reversed(ROWS), line(1, "5000.00", "5000.00", "期初余额")])
    assert sorted(counted) == [3, 4, 5] and sorted(waits) == [2, 6]


def test_a_word_inside_a_longer_remark_changes_nothing(book):
    head = [*HEAD[:6], *HEAD[7:]]
    for remark in ["期末余额查询费", "支付期初余额款", "销户余额", "利息余额", "退余额", "补足余额", "收回余额", "归集余额", "余额支付", "TOTAL公司货款", "Total Energies", "合计货款返还",
                   "结转利息", "年终结转损益", "转账结余退回", "承前"]:
        counted, waits, _ = book([[*cells[:6], *cells[7:]] for cells in (*ROWS, line(8, "60.00", "", remark))], head=head)
        assert sorted(counted) == [2, 3, 4, 5] and not waits, remark


def test_a_row_that_only_names_a_balance_waits_where_no_column_holds_one(book):
    head = [*HEAD[:6], *HEAD[7:]]
    for remark in ("余额", "账户余额", "可用余额", "结余", "Available Balance", "Bal."):
        rows = [[*cells[:6], *cells[7:]] for cells in (*ROWS, line(8, "5310.00", "", remark))]
        counted, waits, _ = book(rows, head=head)
        assert sorted(counted) == [2, 3, 4] and sorted(waits) == [5], remark
    # Another party stands in the row: a payment, whatever the remark says.
    named = paid(8, "60.00", "进", "", "账户余额")
    counted, waits, _ = book([[*cells[:6], *cells[7:]] for cells in (*ROWS, named)], head=head)
    assert sorted(counted) == [2, 3, 4, 5] and not waits


def test_without_a_balance_column(book):
    head = [*HEAD[:6], *HEAD[7:]]
    for word, waiting in (("期末余额", True), ("TOTAL", True), ("BALANCE C/F", True), ("结转", False)):
        counted, waits, _ = book([[*cells[:6], *cells[7:]] for cells in (*ROWS, line(8, "5310.00", "", word))], head=head)
        assert (sorted(counted), sorted(waits)) == (([2, 3, 4], [5]) if waiting else ([2, 3, 4, 5], [])), word


def test_each_account_of_a_file_has_a_first_line(book):
    """The balance above belongs to another account: 5310.00 less 310.00 is no movement of this one."""
    second = [line(1, "310.00", "5000.00", "期初余额", "出", OTHER), paid(5, "1.00", "进", "5001.00", own=OTHER)]
    counted, waits, _ = book([*ROWS, *second])
    assert sorted(counted) == [2, 3, 4, 6] and sorted(waits) == [5]


def test_a_row_that_names_the_other_party_counts_whatever_the_remark_says(book):
    for word in ("期末余额", "承前页", "TOTAL", "结转"):
        for party, name in ((PARTY, ""), ("", "虚构公司")):
            counted, waits, _ = book([*ROWS, paid(8, "60.00", "出", "", word, party=party, name=name)])
            assert sorted(counted) == [2, 3, 4, 5] and not waits, word


def test_a_firm_named_total_is_paid(book):
    named = paid(8, "60.00", "出", "", "TOTAL", name="TOTAL")
    counted, waits, _ = book([*ROWS, named])
    assert sorted(counted) == [2, 3, 4, 5] and not waits


def test_a_balance_word_under_the_other_party(book):
    rows = [*ROWS, [OWN, day(9), "5310.00", "进", "期末余额", "", "5310.00", ""], [OWN, day(9), "5310.00", "进", "", "期末余额", "5310.00", ""]]
    counted, waits, _ = book(rows)
    assert sorted(counted) == [2, 3, 4] and sorted(waits) == [5, 6]


def carried(number, amount, balance, **more):
    return [*line(number, amount, balance, ""), "结转"] if not more else [*paid(number, amount, "进", balance, "", **more), "结转"]


TYPED = [*HEAD, "交易类型"]
FEW = [[*cells, "转账"] for cells in ROWS]


def test_a_carried_over_balance_waits_as_the_first_row_of_its_book(book):
    counted, waits, _ = book([carried(1, "5000.00", "5000.00"), *FEW], head=TYPED)
    assert sorted(counted) == [3, 4, 5] and list(waits) == [2] and "最早的一行" in waits[2][1]
    # The last row where the newest comes first, and the first of a second account.
    counted, waits, _ = book([*reversed(FEW), carried(1, "5000.00", "5000.00")], head=TYPED)
    assert sorted(counted) == [2, 3, 4] and list(waits) == [5]
    counted, waits, _ = book([*FEW, carried(1, "70.00", "70.00", own=OTHER, party="", name="")], head=TYPED)
    assert sorted(counted) == [2, 3, 4] and list(waits) == [5]


def test_a_real_posting_under_the_word_goes_on_counting(book):
    for rows in (
        # With another party; with a balance before it; the newest row of a newest-first file; in the middle at a zero balance.
        [carried(1, "5000.00", "5000.00", party=PARTY, name=""), *FEW],
        [carried(1, "5000.00", "5000.00", party="", name="虚构公司"), *FEW],
        [carried(1, "20.00", "5000.00"), *FEW],
        [carried(8, "20.00", "20.00"), [*paid(7, "5310.00", "出", "0.00"), "转账"], [*paid(7, "250.00", "进", "5310.00"), "转账"], *reversed(FEW[:2])],
        [*FEW, [*paid(8, "5310.00", "出", "0.00"), "转账"], carried(9, "20.00", "20.00")],
    ):
        counted, waits, _ = book(rows, head=TYPED)
        assert len(counted) == len(rows) and not waits, rows


def test_a_reread_takes_no_counted_line_out(client, database, make_case, monkeypatch):
    from app import table_import
    cid = make_case()
    with monkeypatch.context() as former:
        former.setattr(table_import, "_balance_line", lambda *_a, **_k: None)
        load(client, cid, csv_of(TYPED, carried(1, "5000.00", "5000.00"), *FEW), "a.csv")
    before = booked(database, cid)
    assert sorted(before[0]) == [2, 3, 4, 5]
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)
    upgrade_reread.run_pending()
    assert booked(database, cid) == before
    [waiting] = client.get(f"/api/v1/cases/{cid}/reread").json()["needs_review"]
    assert waiting["reason"] == upgrade_reread.LOSES


# Ditto marks -----------------------------------------------------------------------------------------------------------

DITTOS = ["同上", "〃", "同 上", "ditto", "Do.", "″", '"', "同前"]


def with_cells(cells, **marks):
    places = {"own": 0, "party": 4, "name": 5, "balance": 6}
    return [marks.get(next((name for name, at in places.items() if at == index), ""), cell) for index, cell in enumerate(cells)]


def xlsx_of(*lines, formats=()):
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    for cells in lines:
        sheet.append([cell if cell != "" else None for cell in cells])
    for (row, column), number_format in dict(formats).items():
        sheet.cell(row, column).number_format = number_format
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_a_ditto_mark_is_never_the_own_account(book):
    for mark in DITTOS:
        # The last row: no payment after it shows by its balance whose it is.
        counted, waits, _ = book(xlsx_of(HEAD, *ROWS[:2], with_cells(ROWS[2], own=mark)), "a.xlsx")
        assert sorted(counted) == [2, 3] and list(waits) == [4], mark
        assert waits[4][0] == "missing_identity" and "不是账号" in waits[4][1], mark


def test_balances_on_both_sides_may_give_a_ditto_row_its_account(book):
    counted, waits, _ = book([ROWS[0], with_cells(ROWS[1], own="同上"), ROWS[2]])
    assert counted[3] == (OWN, "-40.00", PARTY) and not waits
    # Between two accounts, and where the balances do not go on, it waits.
    other = paid(7, "250.00", "进", "5310.00", own=OTHER)
    for rows in ([ROWS[0], with_cells(ROWS[1], own="同上"), other], [ROWS[0], with_cells(ROWS[1], own="同上", balance="77.00"), ROWS[2]]):
        counted, waits, _ = book(rows)
        assert sorted(counted) == [2, 4] and list(waits) == [3]


def test_an_account_stated_above_does_not_stand_in_for_a_ditto(book):
    counted, waits, _ = book(csv_of(["账号：" + OTHER], HEAD, ROWS[0], with_cells(ROWS[1], own="同上", balance="")))
    assert list(counted) == [3] and list(waits) == [4]


def test_a_ditto_for_the_other_party_leaves_it_unknown(book):
    for mark in DITTOS:
        counted, waits, records = book(xlsx_of(HEAD, ROWS[0], with_cells(ROWS[1], party=mark, name="同上"), ROWS[2]), "a.xlsx")
        assert counted[3] == (OWN, "-40.00", "") and not waits, mark
        assert "未采用" in json.loads(records[3]["details"]["table_structure_basis"])["ditto"], mark
        assert "同上" not in json.dumps(records[3]["details"].get("identity_cells", "")), mark


def test_a_ditto_beside_a_name_keeps_the_name(book):
    counted, waits, records = book([ROWS[0], with_cells(ROWS[1], party="同上", name="虚构第二公司")])
    assert counted[3] == (OWN, "-40.00", "") and not waits


def test_cells_that_only_look_like_a_ditto_stay(book):
    for party, name in ((PARTY, "同上海虚构公司"), (PARTY, "同"), (PARTY, "Do"), ("TONGSHANG01", "虚构公司"), (PARTY, "上同里小卖部")):
        counted, waits, records = book([ROWS[0], with_cells(ROWS[1], party=party, name=name)])
        assert counted[3] == (OWN, "-40.00", party) and not waits, name
        assert "ditto" not in records[3]["details"].get("table_structure_basis", ""), name


# Number formats that show another number ----------------------------------------------------------------------------------

def scaled(heading, number_format, values=(100000, 400000), balance=False):
    """A workbook of numbers under one format; the balance runs on under the same one, else is blank."""
    head = [heading if name == "交易金额" else "账户余额" + heading[4:] if name == "账户余额" else name for name in HEAD]
    left, rows, formats = 5_000_000, [], {}
    for at, value in enumerate(values):
        left += value
        rows.append([OWN, day(at + 5), value, "进", PARTY, "虚构公司", left if balance else "", "转账"])
        formats.update({(at + 2, 3): number_format, **({(at + 2, 7): number_format} if balance else {})})
    return xlsx_of(head, *rows, formats=formats)


def test_a_format_that_shows_the_unit_of_the_heading_counts_what_the_cell_holds(book):
    for heading, number_format in (("交易金额(万元)", "0!.0000"), ("交易金额(万元)", '0"."0000'), ("交易金额(万元)", '0!.0,"万"'),
                                   ("交易金额", '0!.0,"万"'), ("交易金额", '[>=10000]0!.0,"万元";0.00"元"'), ("交易金额(千元)", "#,##0.00,")):
        for balance in (False, True):
            counted, waits, _ = book(scaled(heading, number_format, balance=balance), "a.xlsx")
            assert amounts(counted) == {2: "100000.00", 3: "400000.00"} and not waits, (heading, number_format, balance)


def test_ordinary_formats_change_nothing(book):
    for number_format in ("General", "0.00", "#,##0.00", '#,##0.00"元"', "#,##0.00_);[Red](#,##0.00)", '_ ¥* #,##0.00_ ;_ ¥* -#,##0.00_ ;_ ¥* "-"??_ ;_ @_ ',
                          '0"万"0000', "000,000.00"):
        counted, waits, _ = book(scaled("交易金额", number_format), "a.xlsx")
        assert amounts(counted) == {2: "100000.00", 3: "400000.00"} and not waits, number_format
    for number_format in ("0.00", '0.00"万"', '#,##0.00"万元"'):
        counted, waits, _ = book(scaled("交易金额(万元)", number_format, (10, 40)), "a.xlsx")
        assert amounts(counted) == {2: "100000.00", 3: "400000.00"} and not waits, number_format


def test_a_format_at_odds_with_the_heading_waits(book):
    for heading, number_format in (("交易金额", "0!.0000"), ("交易金额", "#,##0,"), ("交易金额", '0.00"万"'), ("交易金额(万元)", '0.00"元"'),
                                   ("交易金额(万元)", "#,##0,"), ("交易金额(千元)", '0!.0,"万"')):
        counted, waits, _ = book(scaled(heading, number_format), "a.xlsx")
        assert not counted and sorted(waits) == [2, 3], (heading, number_format)
        assert waits[2][0] == "unknown_unit" and "数字格式" in waits[2][1], (heading, number_format)


# A comma inside an amount that no quotes protect ------------------------------------------------------------------------------

SHORT = "交易时间,账号,借贷标志,对方账号,交易金额,"


def entry(number, tail, way="进", start=""):
    return f"{day(number)},{OWN},{way},{PARTY},{tail}"


def text_of(*lines):
    return ("\n".join(lines) + "\n").encode()


def test_an_amount_cut_at_its_comma_waits(book):
    counted, waits, _ = book(text_of(SHORT, entry(5, "100.00,"), entry(6, "1,250.50,", "出"), entry(7, "1,250,"), entry(8, "7,")))
    assert amounts(counted) == {2: "100.00", 5: "7.00"}
    assert {line: code for line, (code, _) in waits.items()} == {3: "row_width", 4: "row_width"}
    assert "「1」" in waits[3][1] and "「250.50」" in waits[3][1]
    # Every amount is one: no other row shows how wide a row is.
    counted, waits, _ = book(text_of(SHORT, entry(6, "1,250.50,"), entry(7, "3,400.00,")))
    assert not counted and sorted(waits) == [2, 3]


def test_a_figure_cut_before_the_balance_and_the_remark_waits(book):
    head = "交易时间,账号,借贷标志,对方账号,交易金额,账户余额,摘要"
    counted, waits, _ = book(text_of(head, entry(5, "100.00,900.00,"), entry(6, "1,250.50,2150.50,"), entry(7, "50.50,2,201.00,"), entry(8, "1.00,2202.00,转账")))
    assert amounts(counted) == {2: "100.00", 5: "1.00"} and sorted(waits) == [3, 4]


def test_quoted_amounts_and_plain_trailing_commas_count(book):
    counted, waits, _ = book(text_of(SHORT, entry(5, "100.00,"), entry(6, '"1,250.50",', "出"), entry(7, "100.00,,"), entry(8, "1250.50,")))
    assert amounts(counted) == {2: "100.00", 3: "-1250.50", 4: "100.00", 5: "1250.50"} and not waits
    # No comma at the end of the heading, one at the end of each row: as wide as they all are.
    head = "交易时间,账号,借贷标志,对方账号,交易金额,交易代码"
    counted, waits, _ = book(text_of(head, entry(5, "1,101,"), entry(6, "2,250,"), entry(7, "100.00,250,")))
    assert amounts(counted) == {2: "1.00", 3: "2.00", 4: "100.00"} and not waits
    counted, waits, _ = book(text_of(head, entry(5, "1,101,"), entry(6, "2,250,")))
    assert amounts(counted) == {2: "1.00", 3: "2.00"} and not waits


def test_small_sums_whose_balance_goes_on_count(book):
    head = "交易时间,账号,借贷标志,对方账号,交易金额,账户余额"
    counted, waits, _ = book(text_of(head, entry(5, "1,101,"), entry(6, "2,103,"), entry(7, "3,100,", "出")))
    assert amounts(counted) == {2: "1.00", 3: "2.00", 4: "-3.00"} and not waits


def test_a_remark_cut_at_its_comma_moves_no_account(book):
    head = "交易时间,账号,借贷标志,交易金额,摘要,对方账号,"
    rows = [f"{day(at)},{OWN},进,100.00,{remark},{PARTY}," for at, remark in ((5, "转账"), (6, "货款"), (7, "货款,三月"))]
    counted, waits, _ = book(text_of(head, *rows))
    assert sorted(counted) == [2, 3] and list(waits) == [4]


def test_a_line_wider_than_its_heading_waits_as_before(book):
    counted, waits, _ = book(text_of(SHORT, entry(5, "100.00,"), entry(6, "1,250.50,x"), entry(7, "50.00,")))
    assert sorted(counted) == [2, 4] and waits[3][0] == "row_width"


def test_a_closed_account_named_with_its_successor_is_not_chosen(book):
    head, rows = HEAD[1:], [cells[1:] for cells in ROWS]
    for title in (f"账号：{OTHER}（已销户） 新账号：{OWN}", f"账号：{OTHER} 变更后账号：{OWN}"):
        counted, waits, _ = book(csv_of([title], head, *rows))
        assert not counted and len(waits) >= 3, title
    for title in (f"账号：{OWN} 新账号：{OWN}", f"账号：{OWN}（新账户）", f"账号：{OWN}", f"账号：{OWN} 原账号：{OTHER}"):
        counted, waits, _ = book(csv_of([title], head, *rows))
        assert [own for own, _amount, _party in counted.values()] == [OWN] * 3, title


# Close relatives of the four faults (second review of PR 907) ---------------------------------------------------------

def test_a_balance_word_beside_a_day_a_year_a_unit_or_the_amount(book):
    for word in ("期末余额5310.00", "期末余额 5310.00元", "2024年期末余额", "3月末余额", "期初余额(元)", "期末余额（人民币）", "上年末余额",
                 "本期 期末余额", "截至3月12日余额", "Balance as at 12 Mar", "Ledger Balance", "余额"):
        counted, waits, _ = book([line(1, "5000.00", "5000.00", word.replace("5310", "5000")), *ROWS,
                                  line(9, "5310.00", "5310.00", word)])
        assert sorted(counted) == [3, 4, 5] and {code for code, _ in waits.values()} == {"balance_line_pending"} and len(waits) == 2, word


def test_other_text_beside_the_word_is_a_payment(book):
    head = [*HEAD[:6], *HEAD[7:]]
    for remark in ("期末余额不足扣款", "退2024年余额款", "3月货款余额", "期末余额500.00", "余额宝转入", "5月货款 期末余额", "2024年期末奖金"):
        counted, waits, _ = book([[*cells[:6], *cells[7:]] for cells in (*ROWS, line(8, "60.00", "", remark))], head=head)
        assert sorted(counted) == [2, 3, 4, 5] and not waits, remark
        # First line of a book, amount and balance alike: the opening payment of a new account.
        counted, waits, _ = book([line(1, "5000.00", "5000.00", remark), *ROWS])
        assert sorted(counted) == [2, 3, 4, 5] and not waits, remark


def asked(records):
    """{line: field} of the rows with a question."""
    return {at: json.loads(said)["field"] for at, record in records.items() if (said := record["details"].get("amount_sign_question"))}


def test_a_row_that_repeats_the_balance_and_names_nobody_counts_and_asks(book):
    """Figures alone leave no row out (ruling of 2026-12-29)."""
    for remark in ("月结", "", "账户核对"):
        counted, waits, records = book([*ROWS, line(9, "5310.00", "5310.00", remark)])
        assert amounts(counted)[5] == "5310.00" and not waits and asked(records) == {5: "status"}, remark
        assert "可能是结余行" in json.loads(records[5]["details"]["amount_sign_question"])["reason"]
    # Its own words decide: a balance waits, a kind of posting counts and asks nothing.
    counted, waits, _ = book([*ROWS, line(9, "5310.00", "5310.00", "余额")])
    assert sorted(counted) == [2, 3, 4] and waits[5][0] == "balance_line_pending"
    for remark in ("消费", "退货", "消费撤销/退货", "转账", "工资", "利息", "POS"):
        counted, waits, records = book([*ROWS, line(9, "5310.00", "5310.00", remark)])
        assert sorted(counted) == [2, 3, 4, 5] and not waits and not asked(records), remark
    # Named, or with a balance that moved or was printed otherwise, it stays.
    counted, waits, _ = book([*ROWS, paid(9, "5310.00", "进", "5310.00", "月结")])
    assert sorted(counted) == [2, 3, 4, 5] and not waits
    counted, waits, _ = book([*ROWS, paid(8, "5310.00", "出", "0.00"), line(9, "5310.00", "5310.00", "月结")])
    assert sorted(counted) == [2, 3, 4, 5, 6] and not waits


@pytest.mark.parametrize("word,typed", [("", ""), ("", "消费撤销/退货"), ("消费撤销/退货", ""), ("某某", "")])
@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("out_first", [False, True])
def test_payments_of_a_day_printed_in_another_order_all_count(book, word, typed, before, out_first):
    """A real table: in, in, out on one day without a clock, made as in, out, in. The second row repeats the first one's
    balance, and that is its amount."""
    came = [[OWN, "2024-03-08", "77.00", "进", "", "", "77.00", word, typed]] * 2
    paid_out = [OWN, "2024-03-08", "77.00", "出", PARTY, "虚构公司", "0.00", "", "消费"]
    above = [[OWN, "2024-03-05", "100.00", "进", PARTY, "虚构公司", "100.00", "转账", "转账"],
             [OWN, "2024-03-06", "100.00", "出", PARTY, "虚构公司", "0.00", "转账", "转账"]] if before else []
    rows = [*above, *([paid_out, *came] if out_first else [*came, paid_out])]
    after = [OWN, "2024-03-09", "50.00", "进", PARTY, "虚构公司", "127.00", "转账", "转账"]
    counted, waits, records = book([*rows, after], head=TYPED)
    assert not waits and len(counted) == len(rows) + 1 and not asked(records)
    # Without a balance after the day, or where the day ended at another one, nothing but its own word says it is a payment.
    for more in ([], [[*after[:6], "50.00", *after[7:]]]):
        counted, waits, records = book([*rows, *more], head=TYPED)
        assert not waits and len(counted) == len(rows) + len(more)
        assert [*asked(records).values()] == ["status"] * ("消费撤销" not in word + typed), more


def test_only_a_payment_of_the_same_book_day_and_amount_explains_such_a_balance(book):
    """Near misses: the row still counts, and asks."""
    again = [OWN, "2024-03-08", "77.00", "进", "", "", "77.00", ""]
    first = [OWN, "2024-03-08", "77.00", "进", PARTY, "虚构公司", "77.00", ""]
    out = [OWN, "2024-03-08", "77.00", "出", PARTY, "虚构公司", "0.00", ""]
    after = [OWN, "2024-03-10", "50.00", "进", PARTY, "虚构公司", "127.00", ""]
    assert not asked(book([first, again, out, after])[2])
    for other in ([OTHER, *out[1:]], [OWN, "2024-03-09", *out[2:]], [*out[:2], "76.00", *out[3:6], "1.00", ""], [*out[:6], "12.00", ""], [*out[:3], "进", *out[4:]]):
        counted, waits, records = book([first, again, other, after])
        assert 3 in counted and not waits and asked(records).get(3) == "status", other


def test_the_payments_of_a_day_must_lead_from_the_day_before_to_the_day_after(book):
    """77.00 stood there the evening before: out and in again leave 77.00, and the line below them is no second receipt."""
    def of(number, way, amount, balance, name="虚构公司"):
        return [OWN, f"2024-03-{number:02d}", amount, way, PARTY if name else "", name, balance, ""]
    rows = [of(7, "进", "77.00", "77.00"), of(8, "出", "77.00", "0.00"), of(8, "进", "77.00", "77.00"), of(8, "进", "77.00", "77.00", ""), of(9, "进", "50.00", "127.00")]
    for lines, at in ((rows, 5), (rows[::-1], 3)):
        counted, waits, records = book(lines)
        assert not waits and len(counted) == 5 and asked(records) == {at: "status"}


def test_a_printed_clock_fixes_the_order_of_a_day(book):
    def at(clock, way, balance, name="虚构公司"):
        return [OWN, f"2024-03-08 {clock}", "77.00", way, PARTY if name else "", name, balance, ""]
    after = [OWN, "2024-03-09 09:00:00", "50.00", "进", PARTY, "虚构公司", "127.00", ""]
    counted, waits, records = book([at("09:00:00", "进", "77.00"), at("10:00:00", "进", "77.00", ""), at("11:00:00", "出", "0.00"), after])
    assert not waits and len(counted) == 4 and asked(records) == {3: "status"}


@pytest.mark.parametrize("heading,cell", [("账户类型", "活期存款"), ("储种", "活期存款"), ("业务品种", "单位活期存款"), ("凭证种类", "转账支票"), ("交易渠道", "POS"),
                                          ("支取方式", "密码支取"), ("产品名称", "理财账户"), ("操作员", "费某")])
def test_only_the_kind_the_summary_and_the_remark_name_a_posting(book, heading, cell):
    head = [*HEAD, heading]
    for word in ("余额", "账户余额"):
        counted, waits, _ = book([[*line(1, "5000.00", "5000.00", word), cell], *([*cells, cell] for cells in ROWS), [*line(9, "5310.00", "5310.00", word), cell]], head=head)
        assert sorted(counted) == [3, 4, 5] and sorted(waits) == [2, 6], word
    counted, waits, records = book([*([*cells, cell] for cells in ROWS), [*line(9, "5310.00", "5310.00", ""), cell]], head=head)
    assert not waits and asked(records) == {5: "status"}


def test_a_cell_that_ends_in_a_balance_names_no_posting(book):
    for word in ("存款余额", "活期存款余额", "存款结余", "取款后余额", "费用结存"):
        counted, waits, _ = book([*ROWS, line(9, "5310.00", "5310.00", word)])
        assert sorted(counted) == [2, 3, 4] and waits[5][0] == "balance_line_pending" and word in waits[5][1], word


def test_a_purchase_paid_from_the_balance_is_no_balance_line(book):
    counted, waits, _ = book([[*line(1, "50.00", "50.00", "余额", "出"), "消费"], *FEW], head=TYPED)
    assert sorted(counted) == [2, 3, 4, 5] and not waits
    # Nothing but 余额, or 存入 as the side it stands on, names no kind of posting.
    for way in ("进", "存入"):
        counted, waits, _ = book([[*line(1, "50.00", "50.00", "余额", way), ""], *FEW], head=TYPED)
        assert sorted(counted) == [3, 4, 5] and sorted(waits) == [2], way


def test_a_payment_from_a_printed_zero_counts_under_any_word(book):
    for word in ("年初余额", "上月结转", "结转", "期初余额"):
        counted, waits, _ = book([*ROWS, paid(8, "5310.00", "出", "0.00"), line(9, "500.00", "500.00", word), paid(10, "20.00", "出", "480.00")])
        assert sorted(counted) == [2, 3, 4, 5, 6, 7] and not waits, word


def test_a_day_without_its_clock_is_not_older_than_the_payments_of_the_day(book):
    for word, held in (("余额", True), ("月结", False)):
        last = line(7, "5310.00", "5310.00", word)
        counted, waits, records = book([*ROWS, [last[0], "2024-03-07", *last[2:]]])
        assert sorted(waits) == [5] * held and asked(records) == {5: "status"}, word


def test_a_balance_word_or_total_is_never_an_account(book):
    for word in ("TOTAL", "期末余额", "BALANCE C/F", "合计"):
        counted, waits, _ = book([*ROWS, [word, *line(9, "5310.00", "5310.00", "")[1:]]])
        assert sorted(counted) == [2, 3, 4] and 5 in waits and {own for own, *_ in counted.values()} == {OWN}, word


def test_the_own_number_as_the_other_party_names_nobody(book):
    own = line(9, "5310.00", "5310.00", "期末余额")
    counted, waits, _ = book([*ROWS, [*own[:4], OWN, "", *own[6:]]])
    assert sorted(counted) == [2, 3, 4] and waits[5][0] == "balance_line_pending"
    counted, waits, _ = book([*ROWS, [*own[:4], OTHER, "", *own[6:]]])
    assert sorted(counted) == [2, 3, 4, 5] and not waits


def test_more_marks_for_as_above(book):
    for mark in ("同上账号", "同上户", "同上一笔", "同一账号", "同上。", "（同上）", "〃〃", "同左", "如前", "as above", "Same as above", "idem", "…", "↓"):
        counted, waits, _ = book([[*cells[:6], "", cells[7]] for cells in (ROWS[0], paid(6, "40.00", "出", "", own=mark), ROWS[2])])
        assert sorted(counted) == [2, 4] and waits[3][0] == "missing_identity", mark
        counted, waits, _ = book([ROWS[0], paid(6, "40.00", "出", "5060.00", party=mark, name=""), ROWS[2]])
        assert not waits and counted[3][2] in ("", None), mark


def test_names_that_begin_like_such_a_mark_stay(book):
    for name in ("同一堂药店", "同上海鲜店", "Same Day Ltd", "Do & Co"):
        counted, waits, records = book([ROWS[0], paid(6, "40.00", "出", "5060.00", party="", name=name), ROWS[2]])
        assert not waits and len(counted) == 3 and "ditto" not in records[3]["details"].get("table_structure_basis", ""), name


def test_a_unit_written_in_another_place_or_way_waits(book):
    for shown in ('General"万"', 'General"万元"', 'G/通用格式"万元"', '"万元"0.00', '0.00[$万元]', '0.00"W"', '0.00"万圆"', '0"分"', '0.00"万美元"'):
        counted, waits, _ = book(scaled("交易金额", shown), "a.xlsx")
        assert not counted and {code for code, _ in waits.values()} == {"unknown_unit"}, shown
    for shown in ('General', '0.00[$元]', '"¥"0.00', '[$¥-804]#,##0.00', '[$-804]0.00', '0.00"元整"', '0.00"贷"'):
        counted, waits, _ = book(scaled("交易金额", shown), "a.xlsx")
        assert counted and not waits, shown


def test_a_cut_amount_in_the_place_of_a_missing_last_column_waits(book):
    head = ["交易时间", "账号", "借贷标志", "对方账号", "交易金额", "摘要"]
    rows = [[day(5), OWN, "进", PARTY, "100.00"], [day(6), OWN, "出", PARTY, "1", "250.50"], [day(7), OWN, "进", PARTY, "40.00"]]
    counted, waits, _ = book(rows, head=head)
    assert 3 not in counted and waits[3][0] == "row_width"
    counted, waits, _ = book([[*rows[0], "货款"], rows[1], rows[2]], head=head)
    assert 3 not in counted and waits[3][0] == "row_width"
    # As wide as the others, three digits are a remark.
    counted, waits, _ = book([[day(5 + at), OWN, "进", PARTY, amount, "123"] for at, amount in enumerate(("7", "8", "9"))], head=head)
    assert sorted(counted) == [2, 3, 4] and not waits


def test_every_amount_cut_before_an_account_waits(book):
    head = ["交易时间", "账号", "借贷标志", "交易金额", "对方账号", "对方户名", ""]
    rows = [[day(5 + at), OWN, "进", *amount, PARTY, ""] for at, amount in enumerate((("2", "100.00"), ("1", "250.50"), ("3", "040.00")))]
    for some in (rows, rows[:1]):
        counted, waits, _ = book(some, head=head)
        assert not counted and {code for code, _ in waits.values()} == {"row_width"}


def test_a_balance_word_beside_a_kind_of_posting_in_one_cell(book):
    """The balance word wins where nothing else stands there; what is unclear counts and asks (ruling of 2026-12-29)."""
    for word in ("转账余额结转", "承前存款", "账户存款余额", "活期存款余额", "旧账转入余额", "旧卡余额结转"):
        counted, waits, _ = book([line(1, "5000.00", "5000.00", word), *ROWS, line(9, "5310.00", "5310.00", word)])
        assert sorted(counted) == [3, 4, 5] and sorted(waits) == [2, 6] and word in waits[2][1], word
        # A real movement stays one, whatever the cell says.
        counted, waits, records = book([*ROWS, line(9, "60.00", "5370.00", word)])
        assert sorted(counted) == [2, 3, 4, 5] and not waits and not asked(records), word
    counted, waits, records = book([line(1, "5000.00", "5000.00", "账户存款"), *ROWS, line(9, "5310.00", "5310.00", "账户存款")])
    assert not waits and asked(records) == {2: "status", 6: "status"}
    # Other words beside it: the first row of a book may be a payment, one that leaves the balance as it was is none.
    counted, waits, records = book([line(1, "5000.00", "5000.00", "3月货款余额"), *ROWS, line(9, "5310.00", "5310.00", "3月货款余额")])
    assert sorted(waits) == [6] and asked(records)[2] == "status"
    # The deposit that opens an account, a payment out of 余额宝 and a named payer say what they are.
    for first in (line(1, "5000.00", "5000.00", "开户存款"), line(1, "5000.00", "5000.00", "余额宝转入"), line(1, "5000.00", "5000.00", "存款"),
                  line(1, "5000.00", "5000.00", "转存"), line(1, "5000.00", "5000.00", "转账存入"), line(1, "5000.00", "5000.00", "现金存款"),
                  paid(1, "5000.00", "进", "5000.00", "转账余额结转")):
        counted, waits, records = book([first, *ROWS])
        assert len(counted) == 4 and not waits and not asked(records), first


def test_a_balance_word_beside_a_posting_in_another_column_or_newest_first(book):
    """What another column names stays; a list printed from the newest day ends with the first row of its book."""
    first = line(1, "5000.00", "5000.00", "账户存款余额")
    counted, waits, _ = book([*ROWS[::-1], first])
    assert sorted(counted) == [2, 3, 4] and sorted(waits) == [5]
    counted, waits, _ = book([[*first, "存款"], *([*cells, ""] for cells in ROWS)], head=TYPED)
    assert len(counted) == 4 and not waits
    # A long remark that only speaks of a 余额 says nothing of the row.
    counted, waits, records = book([line(1, "5000.00", "5000.00", "客户将理财账户的全部余额转回本人账户使用"), *ROWS])
    assert len(counted) == 4 and not waits and not asked(records)


def test_a_balance_moved_in_counts_on_the_first_row_and_asks(book):
    """The first payment onto a new card is a real receipt; where the balance stood already, the same words move nothing."""
    for word in ("旧卡余额转入", "旧折余额转存", "旧账余额转入", "余额转入", "余额转存", "账户余额转入", "存款余额转入", "定期余额转入", "旧卡余额转存。"):
        first = line(1, "5000.00", "5000.00", word)
        for lines, at in (([first, *ROWS], 2), ([*ROWS[::-1], first], 5)):
            counted, waits, records = book(lines)
            assert len(counted) == 4 and not waits and asked(records) == {at: "status"}, word
        counted, waits, _ = book([*ROWS, line(9, "5310.00", "5310.00", word)])
        assert sorted(counted) == [2, 3, 4] and sorted(waits) == [5], word
