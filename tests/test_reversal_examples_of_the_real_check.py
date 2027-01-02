"""Invented tables with the faults that the check on real statements found in the one reversal decision (2027-01-02)."""
import pytest

from app import db
from test_fee_back_with_its_transfer import HEADS, _left
from test_reversal_ruling_all import _commit, preview

ONE, TWO = "622200000000000045,虚构乙建材有限公司", "622200000000000078,虚构丙贸易有限公司"
ORDER = "跨行转账给虚构乙建材有限公司订单货款"


def _rows(*rows):
    """A text with a code in brackets is the type of its row, any other its remark."""
    lines = [HEADS]
    for at, amount, balance, way, party, text, number in rows:
        remark, kind = ("货款", text) if "（" in text else (text, "转账")
        lines.append(f"100000000011,{at},{amount},{balance},{way},{party},{remark},人民币,成功,{number},{kind}")
    return "\n".join(lines).encode()


def _between(*rows):
    return _rows(("2024-02-24 10:00:00", "200.00", "10000.00", "出", ONE, "货款", "311200000"), *rows,
                 ("2024-03-20 10:00:00", "100.00", "9600.00", "进", TWO, "收款", "311200009"))


@pytest.mark.parametrize("said,clock", (("冲正311200002001跨行转账", "03-07 09:23:45"), ("冲正" + ORDER, "03-07 09:23:45"), ("冲正" + ORDER, "03-07 09:00:01")))
@pytest.mark.parametrize("swapped", (False, True))
def test_the_nearest_of_two_equal_payments_leaves(client, make_case, said, clock, swapped):
    rows = [("2024-03-06 11:20:00", "500.00", "9500.00", "出", ONE, ORDER, "311200001"),
            ("2024-03-07 09:00:00", "500.00", "9000.00", "出", ONE, ORDER, "311200002"),
            (f"2024-{clock}", "500.00", "9500.00", "出", ONE, said, "311200003")]
    if swapped:
        rows[1:] = rows[:0:-1]
    counted, asked = _left(client, make_case, _between(*rows))
    assert [number for number, _ in counted] == ["311200000", "311200001", "311200009"] and not asked


def test_the_name_of_a_kind_of_posting_asks_only_beside_an_equal_payment(client, make_case):
    kind, balance, rows = "账务冲正（ABCDE）/往来转账及补记（FGHIJ）", 10000, [("2024-01-01 09:00:00", "1.00", "10000.00", "进", ONE, "利息", "5000000")]
    for at in range(24):
        way, amount = ("进", 31 + at) if at % 3 else ("出", 71 + at)
        balance += amount if way == "进" else -amount
        rows.append((f"2024-02-{at + 1:02d} 10:00:00", f"{amount}.00", f"{balance}.00", way, ONE, kind, f"60000{at:02d}"))
    counted, asked = _left(client, make_case, _rows(*rows))
    assert len(counted) == 25 and not asked
    # Beside an equal payment one of them asks, and the same words on a few rows speak of those rows.
    rows.append(("2024-03-01 09:00:00", "300.00", f"{balance - 300}.00", "出", TWO, "货款", "7000001"))
    rows.append(("2024-03-01 10:00:00", "300.00", f"{balance}.00", "进", TWO, kind, "7000002"))
    counted, asked = _left(client, make_case, _rows(*rows))
    assert len(counted) == 27 and len(asked) == 1
    few = rows[:4]
    assert len(_left(client, make_case, _rows(*few))[1]) == 3


@pytest.mark.parametrize("before", (False, True))
def test_a_type_name_on_six_rows_asks_only_beside_an_equal_payment(client, make_case, before):
    name, balance, rows = "账务冲正（ABCDE）/往来转账（FGHIJ）", 1000, []
    for at, (way, amount, kind) in enumerate((("进", 300, "转账"), ("出", 120, name), ("进", 450, name), ("出", 80, "转账"), ("出", 210, name), ("进", 999, name),
                                              ("出", 35, "转账"), ("进", 620, name), ("出", 75, name), ("进", 80 if before else 140, name if before else "转账"))):
        balance += amount if way == "进" else -amount
        rows.append(f"100000000011,2024-03-{at + 4:02d} 10:00:00,{amount}.00,{balance}.00,{way},{ONE},货款,人民币,成功,3112000{at:02d},{kind}")
    counted, asked = _left(client, make_case, "\n".join([HEADS, *rows]).encode())
    assert len(counted) == 10 and len(asked) == before


PAID = ("2024-03-07 09:00:00", "500.00", "9500.00", "出", ONE, "货款", "311200001")
BACK = ("2024-03-07 09:23:45", "500.00", "10000.00", "进", ONE, "冲正货款", "311200002")
AFTER = ("2024-03-08 10:00:00", "100.00", "9900.00", "出", TWO, "货款", "311200003")


@pytest.mark.parametrize("field,value", ((5, "冲正"), (5, "货款退回"), (6, "311200099"), (4, TWO)))
@pytest.mark.parametrize("swapped", (False, True))
def test_a_print_of_the_return_in_another_file_leaves_with_the_pair(client, make_case, field, value, swapped):
    print_ = list(BACK)
    print_[field] = value
    files = [[PAID, BACK, AFTER], [tuple(print_), AFTER]]
    counted, _asked = _left(client, make_case, *(_rows(*rows) for rows in (files[::-1] if swapped else files)))
    assert [number for number, _ in counted] == ["311200003"]


@pytest.mark.parametrize("swapped", (False, True))
def test_a_payment_made_again_on_one_day_is_no_print_of_the_first(client, make_case, swapped):
    day = [(row[0][:10], *row[1:]) for row in (PAID, BACK, AFTER)]
    again = ("2024-03-07", "500.00", "9500.00", "出", ONE, "货款", "311200055")
    files = [day, [again]]
    counted, _asked = _left(client, make_case, *(_rows(*rows) for rows in (files[::-1] if swapped else files)))
    assert "311200055" in [number for number, _ in counted]


@pytest.mark.parametrize("text,number", (("冲销货款", "311200001"), ("冲正 原交易流水号：311200001", "311200077")))
@pytest.mark.parametrize("balances", (True, False))
def test_the_number_proves_a_return_of_the_next_day_with_other_rows_between(client, make_case, text, number, balances):
    rows = [PAID, ("2024-03-07 15:00:00", "40.00", "9460.00", "出", TWO, "货款", "311200005"),
            ("2024-03-08 09:00:00", "500.00", "9960.00", "进", ONE, text, number), ("2024-03-09 10:00:00", "100.00", "9860.00", "出", TWO, "货款", "311200009")]
    counted, asked = _left(client, make_case, _rows(*((*row[:2], row[2] if balances else "", *row[3:]) for row in rows)))
    assert [number for number, _ in counted] == ["311200005", "311200009"] and not asked


@pytest.mark.parametrize("fees", ("one", "another"))
@pytest.mark.parametrize("swapped", (False, True))
def test_a_transfer_and_its_fee_leave_together_past_a_nearer_equal_transfer(client, make_case, fees, swapped):
    fee, back = "企业网银跨行转账手续费", [("2024-03-07 15:00:00", "3000.00", "", "进", ONE, "冲正", "311200009"), ("2024-03-07 15:00:00", "10.50", "", "进", "," , "冲正企业网银跨行转账手续费", "311200009")]
    rows = [("2024-03-07 09:00:00", "3000.00", "", "出", ONE, "货款", "311200001"), ("2024-03-07 09:00:00", "10.50", "", "出", ",", fee, "311200001"),
            ("2024-03-07 11:00:00", "3000.00", "", "出", ONE, "货款", "311200002"),
            *([("2024-03-07 11:00:00", "15.00", "", "出", ",", fee, "311200002")] if fees == "another" else []), *(back[::-1] if swapped else back)]
    counted, _asked = _left(client, make_case, _rows(*rows))
    assert {number for number, _ in counted} == {"311200002"}


CANCELLED_HEADINGS = "交易卡号,交易账号,交易时间,交易金额,交易余额,收付标志,交易对手账卡号,对手户名,摘要说明,交易币种,交易是否成功,交易流水号"
RECEIPTS = {"company": "100000000011,测试甲建材有限公司,手机转账 货款", "clearing": "10000000000000033,待处理代销基金业务清算资金,交易卡号10000000000000033基金赎回",
            "nobody": ",,转账收入"}


@pytest.mark.parametrize("alone", (False, True))
@pytest.mark.parametrize("receipt", RECEIPTS)
def test_a_cancelled_order_of_another_person_never_takes_back_a_receipt(client, make_case, receipt, alone):
    """An equal amount paid right after a receipt always restores the balance. The row itself names whom it paid."""
    own = ["2024-03-05 09:00:00,700.00,10700.00,进,6222000000000000789,李测试,收款,人民币,成功,41120001",
           f"2024-03-07 09:00:00,5000.00,15700.00,进,{RECEIPTS[receipt]},人民币,成功,41120002",
           "2024-03-07 09:09:53,5000.00,10700.00,出,6222000000000000456,张测试,交易卡号6222000000000000456撤单,人民币,成功,41120003",
           "2024-03-09 10:00:00,100.00,10600.00,出,6222000000000000789,李测试,手续费,人民币,成功,41120004"]
    company = ["2024-03-06 09:00:00,200.00,20000.00,进,6222000000000000789,李测试,收款,人民币,成功,31120001",
               "2024-03-07 09:00:00,5000.00,15000.00,出,100000000022,测试乙商贸有限公司,手机转账 货款,人民币,成功,31120002",
               "2024-03-10 09:00:00,300.00,14700.00,出,6222000000000000789,李测试,货款,人民币,成功,31120003"]
    lines = [f",100000000022,{line}" for line in own] + ([] if alone else [f",100000000011,{line}" for line in company])
    case = make_case()
    _commit(client, case, preview(client, case, "\n".join([CANCELLED_HEADINGS, *lines, ""]).encode()))
    numbers = {row["trade_no"] for row in db.q_raw("select trade_no from effective_flows where case_id=?", [case])}
    assert {"41120001", "41120003", "41120004"} <= numbers and numbers & {"41120002", "31120002"}
    asked = db.q_raw("select details_json from import_records where case_id=? and contains(details_json,'41120003') and contains(details_json,'possible_reversal_reason')", [case])
    assert asked


def _named_by_number(number, batch=0, clearing=False):
    party = "10000000000000033,待清算网银资金" if clearing else ","
    lines = [f",100000000022,2024-03-05 09:00:00,700.00,10700.00,进,6222000000000000789,李测试,收款,人民币,成功,41120001",
             *(f",100000000022,2024-03-06 09:0{at}:00,{at + 1}.00,{10700 - sum(range(1, at + 2))}.00,出,6222000000000000789,李测试,货款,人民币,成功,{number}" for at in range(batch))]
    left = 10700 - sum(range(1, batch + 1))
    return lines, [f",100000000022,2024-03-07 09:00:00,300.00,{left - 300}.00,出,{party},货款,人民币,成功,{number}",
                   f",100000000022,2024-03-07 09:30:00,300.00,{left}.00,进,6222000000000000456,张测试,冲正,人民币,成功,{number}",
                   f",100000000022,2024-03-09 10:00:00,100.00,{left - 100}.00,出,6222000000000000789,李测试,手续费,人民币,成功,41120004"]


@pytest.mark.parametrize("clearing", (False, True))
@pytest.mark.parametrize("number,batch,leaves", (("K20240307118", 0, True), ("K20240307118", 2, False), ("7001", 0, False), ("20240307", 0, False)))
@pytest.mark.parametrize("files", ("one", "batch apart", "batch first"))
def test_only_a_number_of_these_two_ties_a_payment_of_nobody_to_another_party(client, make_case, number, batch, leaves, clearing, files):
    """A batch or a counter of the day names no payment, and its other rows may stand in another file."""
    before, pair = _named_by_number(number, batch, clearing)
    case = make_case()
    for lines in {"one": [[*before, *pair]], "batch apart": [[before[0], *pair], before], "batch first": [before, [before[0], *pair]]}[files]:
        _commit(client, case, preview(client, case, "\n".join([CANCELLED_HEADINGS, *lines, ""]).encode()))
    counted = db.q_raw("select count(*) n from effective_flows where case_id=? and amount=300", [case])[0]["n"]
    assert counted == (0 if leaves else 2)


@pytest.mark.parametrize("files", ("one", "payments first", "returns first"))
def test_of_three_equal_payments_the_two_whose_text_the_returns_repeat_leave(client, make_case, files):
    """Table 2.7: the third names another terminal and stands nearest to both returns."""
    head = CANCELLED_HEADINGS.replace("摘要说明,", "摘要说明,交易类型,")
    shop, other = "C0012345-100200300400500-测试便利店门店有限责任公司", "C0098345-100200300400500-测试便利店门店有限责任公司"

    def line(clock, amount, left, way, text, kind, number, party=","):
        return f",100000000022,2024-03-{clock},{amount},{left},{way},{party},{text},{kind},人民币,成功,{number}"
    first = line("05 09:00:00", "9000.00", "10000.00", "进", "收款", "转账", "41120001", "6222000000000000789,李测试")
    paid = [line("06 10:00:00", "500.00", "9500.00", "出", shop, "POS消费", "41230002"), line("06 10:00:29", "500.00", "9000.00", "出", shop, "POS消费", "41340003"),
            line("06 10:01:01", "500.00", "8500.00", "出", other, "POS消费", "41450004")]
    back = [line("06 10:01:18", "500.00", "9000.00", "出", shop, "冲正", "41560005"), line("06 10:05:11", "500.00", "9500.00", "出", shop, "冲正", "41670006"),
            line("07 09:00:00", "100.00", "9400.00", "出", "转账", "转账", "41780007", "6222000000000000789,李测试")]
    case = make_case()
    for lines in {"one": [[first, *paid, *back]], "payments first": [[first, *paid], back], "returns first": [back, [first, *paid]]}[files]:
        _commit(client, case, preview(client, case, "\n".join([head, *lines, ""]).encode()))
    assert [row["summary"][:8] for row in db.q_raw("select summary from effective_flows where case_id=? and amount=500", [case])] == ["C0098345"]


@pytest.mark.parametrize("swapped", (False, True))
@pytest.mark.parametrize("half", (0, 1))
@pytest.mark.parametrize("field,value", ((2, "minute"), (11, "K20240307999")))
def test_a_second_print_of_a_pair_the_case_makes_leaves_with_it(client, make_case, field, value, half, swapped):
    """The payment names nobody, so only the whole case takes it back. The print written to the minute, or under another number, is
    no third posting under the number and no half left behind."""
    before, pair = _named_by_number("K20240307118")
    cells = pair[half].split(",")
    cells[field] = cells[field][:-2] + "00" if value == "minute" else value
    pair = [line.replace("09:00:00", "09:00:07").replace("09:30:00", "09:30:08") for line in pair]
    if value == "minute":
        cells[field] = ("2024-03-07 09:00:00", "2024-03-07 09:30:00")[half]
    else:
        cells[2] = ("2024-03-07 09:00:07", "2024-03-07 09:30:08")[half]
    again = [*pair]
    again[half] = ",".join(cells)
    case, files = make_case(), [[*before, *pair], again]
    for lines in files[::-1] if swapped else files:
        _commit(client, case, preview(client, case, "\n".join([CANCELLED_HEADINGS, *lines, ""]).encode()))
    assert not db.q_raw("select id from effective_flows where case_id=? and amount=300", [case])


@pytest.mark.parametrize("split", (None, 0, 1))
@pytest.mark.parametrize("name,remain", (("", 2), ("张测试", 6)))
def test_a_name_cell_that_repeats_the_summary_names_nobody(client, make_case, name, remain, split):
    """Table 3: the bank prints terminal and shop of the payment in the summary and in the name cell of its return. A person named
    there is another party, and both count."""
    head = CANCELLED_HEADINGS.replace("摘要说明,", "摘要说明,交易类型,")
    shop = "12345678-100200300400500-20240306测试市测试便利店12门店部(测"

    def line(clock, amount, left, way, party, text, kind, number):
        return f",100000000022,2024-03-{clock},{amount},{left},{way},{party},{text},{kind},人民币,成功,{number}"
    paid = lambda clock, left, number: line(clock, "500.00", left, "出", ",银联测试", shop, "消费支出", number)
    back = lambda clock, left, number: line(clock, "500.00", left, "出", f",{name or shop}", shop, "冲正", number)
    rows = [line("05 09:00:00", "9000.00", "10000.00", "进", "6222000000000000789,李测试", "收款", "转账", "41120001"),
            paid("06 10:00:00", "9500.00", "41230002"), paid("06 10:01:05", "9000.00", "41300003"), back("06 10:03:11", "9500.00", "41340004"),
            paid("06 10:04:50", "9000.00", "41450005"), back("06 10:07:12", "9500.00", "41460006"), paid("06 10:08:36", "9000.00", "41470007"),
            line("07 09:00:00", "100.00", "8900.00", "出", "6222000000000000789,李测试", "转账", "转账", "41780008")]
    files = [rows] if split is None else [[row for row in rows if "冲正" not in row], [row for row in rows if "冲正" in row]]
    case = make_case()
    for lines in files[::-1] if split else files:
        _commit(client, case, preview(client, case, "\n".join([head, *lines, ""]).encode()))
    assert db.q_raw("select count(*) n from effective_flows where case_id=? and amount=500", [case])[0]["n"] == remain


@pytest.mark.parametrize("files", ("one", "payments first", "returns first"))
@pytest.mark.parametrize("named,balances,remain", (
    ("", True, ["甲", "丙"]), ("", False, ["甲", "丙"]), ("6222000000000000003,丙地测试商行", True, ["甲", "乙"])))
def test_of_equal_payments_to_different_people_the_one_whose_text_is_repeated_leaves(client, make_case, files, named, balances, remain):
    """The return names nobody: its text chooses, before the nearest. Where it names a payee, that payee's payment leaves, whatever
    its text repeats."""
    head = CANCELLED_HEADINGS.replace("摘要说明,", "摘要说明,交易类型,")

    def line(clock, amount, left, party, text, kind, number, way="出"):
        return f",100000000022,2024-03-{clock},{amount},{left if balances else ''},{way},{party},{text},{kind},人民币,成功,{number}"
    first = line("05 09:00:00", "1000.00", "1000.00", "6222000000000000789,李测试", "收款", "转账", "41120001", "进")
    paid = [line(f"06 10:0{at}:07", "100.00", f"{900 - 100 * at}.00", f"622200000000000000{at + 1},{place}地测试商行", f"购货款{place}地{at + 1}号店", "转账", f"4123000{at}")
            for at, place in enumerate("甲乙丙")]
    back = [line("06 10:05:11", "100.00", "800.00", named or ",", "购货款乙地2号店", "冲正", "41670006"),
            line("07 09:00:00", "50.00", "750.00", "6222000000000000789,李测试", "转账", "转账", "41780007")]
    case = make_case()
    for lines in {"one": [[first, *paid, *back]], "payments first": [[first, *paid], back], "returns first": [back, [first, *paid]]}[files]:
        _commit(client, case, preview(client, case, "\n".join([head, *lines, ""]).encode()))
    left = [row["summary"][3] for row in db.q_raw("select summary from effective_flows where case_id=? and amount=100 order by trade_time", [case])]
    assert left == remain
