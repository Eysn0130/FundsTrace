"""The other party a table prints elsewhere than in a column of its own (0.2.1): read from a column whose heading names it,
beside a payment company or as payer and payee, and else noted on the payment: a merchant, a bracket, the payment's text, the
line below it. Nobody is read who may be the holder (rulings of 2026-12-29).

All rows are invented. The amounts, directions and number of rows are the same with and without a party, in every case."""
import json
import time

import pytest

from app import case_packages, db, table_printed_party, table_unseen_headings
from app.services import import_reprints
from test_statements_of_unseen_banks import ABOVE, OWN, upload, workbook  # noqa: F401

COMPANY, ITS_NUMBER = "财付通支付科技有限公司", "2088000000000000019"
HEAD = ["交易日期", "交易时间", "支出金额", "收入金额", "余额", "对方户名", "对方账号", "摘要"]
BARE = ["交易日期", "交易时间", "支出金额", "收入金额", "余额", "摘要"]
MONEY = {1: "-10.00", 2: "-20.00", 3: "-30.00", 4: "40.00", 5: "-50.00", 6: "-60.00", 7: "-70.00", 8: "80.00"}


def number(n):
    return f"62009900000000003{n:02d}"


def book(cells, incoming=(4, 8), lines=8):
    """Payments of 10, 20, 30 ... with a running balance, each followed by ``cells(n)``."""
    rows, balance = [], 1000
    for n in range(1, lines + 1):
        balance += 10 * n if n in incoming else -10 * n
        rows.append([f"2025-03-{n:02d}", f"10:{n:02d}:07", "" if n in incoming else f"{10 * n}.00",
                     f"{10 * n}.00" if n in incoming else "", f"{balance}.00", *cells(n)])
    return rows


@pytest.fixture
def printed(upload, monkeypatch):  # noqa: F811
    """({line: (name, number) of the other party}, headings named as unread, notes by line), with the amounts checked."""
    plans, finish = [], table_unseen_headings.Unsaid.finish
    monkeypatch.setattr(table_unseen_headings.Unsaid, "finish", lambda self, plan, write: (finish(self, plan, write), plans.append(plan))[0])

    def read(*lines, money=MONEY, waits=(), **options):
        counted, waiting, records = upload(*lines, **options)
        other = {line: "payer" if row["payee_account"] == row["self_account"] else "payee" for line, row in counted.items()}
        assert [("" if other[line] == "payer" else "-") + format(row["amount"], ".2f") for line, row in counted.items()] == list(money.values())
        assert set(waiting) == set(waits)
        said = {line: (row.get(other[line] + "_name") or "", row.get(other[line] + "_account") or "") for line, row in counted.items()}
        unread = [column["heading"] for document in plans[-1]["documents"] for column in document.get("unread_columns", ())]
        notes = {line: record["details"].get(table_printed_party.NOTE, "") for line, record in records.items()}
        return said, unread, notes
    return read


# Beside a payment company ---------------------------------------------------

REAL = "实际收付方"


@pytest.mark.parametrize("heading", ["实际收付方", "真实对手方名称", "实际交易对手", "最终收付方名称"])
def test_the_real_party_stands_beside_the_payment_company(printed, heading):
    said, unread, notes = printed([*HEAD, heading], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构小店{n}"]))
    assert said == {n: (f"虚构小店{n}", "") for n in MONEY}  # Never with the company's number.
    assert unread == []
    assert all(COMPANY in notes[n] and ITS_NUMBER in notes[n] and heading in notes[n] for n in MONEY)


@pytest.mark.parametrize("company", ["支付宝（中国）网络技术有限公司", "网联清算有限公司", "中国银联股份有限公司", "待清算商户消费款项", "客户备付金",
                                     "拉卡拉支付股份有限公司", "Alipay", "上海汇付支付有限公司", "财付通支付科技有限公司客户备付金", "支付宝-微信支付"])
def test_companies_and_clearing_accounts(printed, company):
    said, _unread, _notes = printed([*HEAD, REAL], *book(lambda n: [company, ITS_NUMBER, "消费", f"虚构小店{n}"]))
    assert {name for name, _number in said.values()} == {f"虚构小店{n}" for n in MONEY}


NO_COMPANIES = ("财付通-虚构小店", "支付宝-虚构乙", "支付宝(虚构小店)", "虚构小店(支付宝)", "虚构支付宝贝母婴店", "快钱来便利店", "虚构网联五金店", "虚构县国库支付中心",
                "虚构医保支付专户", "Planets Union Ltd", "虚构富友商贸有限公司", "虚构连连服饰店", "澜付网络", "虚构乙", "中国", "有限公司")


def test_a_company_is_one_by_its_whole_name(printed):
    """A company word in a longer name makes a shop, a treasury or the party behind the company no payment company."""
    assert not any(map(table_printed_party.clearer, NO_COMPANIES)) and not table_printed_party.clearer("")
    for name in NO_COMPANIES[:4]:
        said, unread, notes = printed([*HEAD, REAL], *book(lambda n: [name, ITS_NUMBER, "消费", f"虚构平台{n}"]))
        assert set(said.values()) == {(name, ITS_NUMBER)} and unread == [REAL], name
        assert all(f"「{REAL}」写有「虚构平台{n}」，未读作对方" in notes[n] for n in MONEY), name


def test_the_real_partys_own_number(printed):
    said, unread, _notes = printed([*HEAD, "实际收付方名称", "实际收付方账号"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构甲{n}", number(n)]))
    assert said == {n: (f"虚构甲{n}", number(n)) for n in MONEY} and unread == []


@pytest.mark.parametrize("cell", [ITS_NUMBER, OWN, "202503011000000001", "13800000000", "见附件", "620099*****0302"])
def test_a_number_that_is_not_plainly_the_partys_is_noted(printed, cell):
    """The company's own number again, the holder's, a serial that begins with a day, a telephone."""
    said, unread, notes = printed([*HEAD, "实际收付方名称", "实际收付方账号"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构甲{n}", cell]))
    assert said == {n: (f"虚构甲{n}", "") for n in MONEY}
    if cell != ITS_NUMBER:  # That one stands in the note on the company.
        assert unread == ["实际收付方账号"] and all(f"「实际收付方账号」写有「{cell}」" in note for note in notes.values() if note)


def test_a_bracket_behind_the_name_is_a_note(printed):
    said, unread, notes = printed([*HEAD, REAL], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构甲{n}({number(n)})"]))
    assert said == {n: (f"虚构甲{n}", "") for n in MONEY} and unread == [REAL]
    assert all(number(n) in notes[n] for n in MONEY)


def test_some_rows_name_a_company_and_others_the_party(printed):
    said, unread, _notes = printed([*HEAD, REAL], *book(
        lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构小店{n}"] if n % 2 else [f"虚构乙{n}", number(n), "转账", ""]))
    assert said == {n: (f"虚构小店{n}", "") if n % 2 else (f"虚构乙{n}", number(n)) for n in MONEY} and unread == []


def left(printed, headings, cells, passed, noted=lambda n: True, **options):
    """The company stays the party on every row, the columns passed over are named, and what they say stands on each payment."""
    said, unread, notes = printed([*HEAD, *headings], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", *cells(n)]), **options)
    assert set(said.values()) == {(COMPANY, ITS_NUMBER)} and unread == passed
    assert all(cell in notes[n] for n in MONEY for cell in cells(n) if cell)


def test_what_is_no_plain_other_party_is_noted(printed):
    left(printed, ["实际收付方", "真实对手方"], lambda n: [f"虚构甲{n}", f"虚构乙{n}"], ["实际收付方", "真实对手方"])
    for cell in ("合成甲", "合*甲", "*成甲", "网联清算有限公司", "货款", "冲正", "POS消费", "其他", "转账 消费", "待确认", "见备注", "暂收款", "内部户", "部门2", "*先生"):  # The holder, a company, no name.
        left(printed, [REAL], lambda n: [cell], [REAL])


def test_a_masked_holder_is_the_holder(printed):
    for above in ("*成甲", "合**", "合*甲"):
        said, unread, notes = printed([*HEAD, REAL], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", "合成甲" if n % 2 else f"虚构乙{n}"]), above=[ABOVE[0], [f"户名：{above}", "", f"账号：{OWN}"]])
        assert said == {n: (COMPANY, ITS_NUMBER) if n % 2 else (f"虚构乙{n}", "") for n in MONEY} and unread == [REAL], above
        assert "「实际收付方」写有「合成甲」，未读作对方" in notes[1]


def test_without_a_known_holder_nobody_is_read(printed):
    """The one name may be the holder's: 存款人 and 取款人 alike, or 实际收付方 on a withdrawal at the counter."""
    above = [ABOVE[0], [f"账号：{OWN}"]]
    said, unread, notes = printed([*HEAD, REAL], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构乙{n}"]), above=above)
    assert set(said.values()) == {(COMPANY, ITS_NUMBER)} and unread == [REAL] and all("虚构乙" in notes[n] for n in MONEY)
    said, unread, notes = printed([*BARE, "存款人", "取款人"], *book(lambda n: ["现金", *(("虚构乙", "") if n in (4, 8) else ("", "虚构乙"))]), above=above)
    assert set(said.values()) == {("", "")} and unread == ["存款人", "取款人"] and all("虚构乙" in notes[n] for n in MONEY)


def test_codes_and_kinds_of_merchants_are_no_names(printed):
    for heading, cell in (("商户号", "898000000000001"), ("商户类别", "餐饮"), ("商户编号", "M0001"), ("商户地址", "虚构市一路")):
        said, _unread, _notes = printed([*HEAD, heading], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", cell]))
        assert set(said.values()) == {(COMPANY, ITS_NUMBER)}, heading


def test_a_real_payer_belongs_to_money_received(printed):
    """实际收款人 on money received may be the holder: only the rows it fits are read, and the others say what stands there."""
    said, unread, notes = printed([*HEAD, "实际收款人"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构甲{n}"]))
    assert said == {n: (COMPANY, ITS_NUMBER) if n in (4, 8) else (f"虚构甲{n}", "") for n in MONEY}
    assert unread == ["实际收款人"] and "「实际收款人」写有「虚构甲4」，未读作对方" in notes[4]


# A merchant ----------------------------------------------------------------------

@pytest.mark.parametrize("cell", ["虚构小店{n}", "特约:虚构小店{n}", "虚构小店;分店", "7-11", "茶", "虚构小店-订单20250301001", "898000000000001", "POS消费", "虚构小店{n}(898000000000001)"])
def test_a_merchant_is_a_note_on_the_payment(printed, cell):
    """The holder's own shop, a platform and a kind of payment stand under the same heading."""
    left(printed, ["商户名称"], lambda n: [cell.format(n=n)], ["商户名称"])
    said, unread, notes = printed([*BARE, "Merchant Name"], *book(lambda n: ["消费", cell.format(n=n)]))
    assert set(said.values()) == {("", "")} and unread == ["Merchant Name"] and all(cell.format(n=n) in notes[n] for n in MONEY)


def test_a_number_without_a_name_and_a_masked_name_are_noted(printed):
    said, unread, notes = printed([*HEAD, "实际收付方账号"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", number(n)]))
    assert set(said.values()) == {(COMPANY, ITS_NUMBER)} and unread == ["实际收付方账号"] and all(number(n) in notes[n] for n in MONEY)


# One column for the payer and one for the payee --------------------------------

@pytest.mark.parametrize("payer, payee", [("缴存人", "收款受益人"), ("存入方", "支取方"), ("交款单位", "领款单位"), ("来款方名称", "领款方名称")])
def test_the_filled_one_of_payer_and_payee(printed, payer, payee):
    said, unread, _notes = printed([*BARE, payer, payee], *book(lambda n: ["货款", *((f"虚构甲{n}", "") if n in (4, 8) else ("", f"虚构甲{n}"))]))
    assert said == {n: (f"虚构甲{n}", "") for n in MONEY} and unread == []


def test_payer_and_payee_against_the_direction_stay_unread(printed):
    """The payee of money received is the holder, whatever name stands there; both filled name the holder too."""
    for cells in (lambda n: ("", f"虚构甲{n}"), lambda n: (f"虚构甲{n}", ""), lambda n: ("虚构丙", f"虚构甲{n}"), lambda n: ("现金", "") if n in (4, 8) else ("", f"虚构甲{n}"),
                  lambda n: ("合成甲", "") if n in (4, 8) else ("", f"虚构甲{n}")):
        said, unread, notes = printed([*BARE, "缴存人", "收款受益人"], *book(lambda n: ["货款", *cells(n)]))
        assert set(said.values()) == {("", "")} and set(unread) <= {"缴存人", "收款受益人"} and unread
        assert all(cell in notes[n] for n in MONEY for cell in cells(n) if cell and cell != "合成甲")


# On the line below -------------------------------------------------------------

def below(head, party, rows=None, skip=()):
    return [head, *(line for n, row in enumerate(rows or book(lambda n: ["货款"]), 1) for line in ([row] if n in skip else [row, party(n)]))]


def doubled(skip=()):
    """MONEY by line where a second line stands below each payment but ``skip``."""
    at, found = 0, {}
    for n, money in MONEY.items():
        found[at + 1] = money
        at += 1 if n in skip else 2
    return found


def noted_below(printed, *lines, name=lambda n: f"虚构乙{n}", money, **options):
    """No payment has a party, and each says what stands on the line below it."""
    said, unread, notes = printed(*lines, money=money, **options)
    assert set(said.values()) == {("", "")} and unread
    return [notes[line] for line in money]


@pytest.mark.parametrize("party", [
    lambda n: ["", "", "", "", "", f"虚构乙{n} {number(n)}"], lambda n: ["", f"{number(n)} 虚构乙{n}"],
    lambda n: ["", "", "", "", "", f"户名：虚构乙{n} 账号：{number(n)}"], lambda n: ["", f"虚构乙{n}", "", "", "", number(n)]])
def test_name_and_number_on_the_line_below_are_a_note(printed, party):
    notes = noted_below(printed, *below(BARE, party), money=doubled())
    assert notes == [f"下一行写有「虚构乙{n}」和号码 {number(n)}，未读作对方" for n in MONEY]


def test_lines_below_go_on_over_the_pages(printed):
    lines = below(BARE, lambda n: ["", "", "", "", "", f"户名：虚构乙{n} 账号：{number(n)}"])
    lines[9:9] = [BARE]
    notes = noted_below(printed, *lines, money={line + (line > 8): money for line, money in doubled().items()})
    assert all(number(n) in note for n, note in enumerate(notes, 1))


def test_interest_has_no_line_below(printed):
    rows = book(lambda n: ["结息" if n == 4 else "货款"])
    notes = noted_below(printed, *below(BARE, lambda n: ["", "", "", "", "", f"虚构乙{n} {number(n)}"], rows, skip=(4,)), money=doubled((4,)))
    assert [bool(note) for note in notes] == [n != 4 for n in MONEY]


def lines_left(printed, party, skip=(), first=()):
    """The lines hold no other party's: they wait to be seen, as without this reading."""
    lines = below(BARE, party, None, skip)
    lines[1:1] = first
    money = {line + len(first): amount for line, amount in doubled(skip).items()}
    waits = set(range(1, len(lines) - (8 not in skip))) - set(money)  # The last line of all reads as a footer.
    said, unread, _notes = printed(*lines, money=money, waits=waits)
    assert set(said.values()) == {("", "")}
    return unread


def test_lines_that_do_not_hold_through_the_table_wait(printed):
    party = lambda n: ["", "", "", "", "", f"虚构乙{n} {number(n)}"]
    assert "摘要" in lines_left(printed, party, skip=(3,))  # A payment without its line, and nothing says why.
    assert "摘要" in lines_left(printed, party, skip=(8,), first=[party(9)])  # The lines may stand above their payments.
    assert "摘要" in lines_left(printed, lambda n: ["", "", "", "", "", f"合成甲 {OWN}"])
    assert "摘要" in lines_left(printed, lambda n: ["", "", "", "", "", f"虚构乙 {number(1)}"])
    lines_left(printed, lambda n: ["", "", "", "", "", f"冲正 {number(n)}"])  # A reversal stays to be seen.


# In the payment's text ------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "对方:{name} 账号:{number} 用途:货款", "对方名称:{name}/卡号:{number}", "对方:货款 用途:采购", "对方:冲正", "对方:已收到请发货", "交易对方:{name} 收款账号:{number}",
    "收款人:{name} 账号:{number}", "Payee: John Smith Ref: 12", "对方户名 {name} 账号 {number}", "对手信息:{name} {number}", "商户:{name}"])
@pytest.mark.parametrize("beside", [[], [COMPANY, ITS_NUMBER]], ids=["no party", "a company"])
def test_a_label_in_the_text_is_a_note(printed, text, beside):
    """What stands behind a label may be a purpose, a sentence, or another card's number."""
    wording = lambda n: text.format(name=f"虚构乙{n}", number=number(n))
    said, unread, notes = printed(HEAD if beside else BARE, *book(lambda n: [*beside, wording(n)]))
    assert set(said.values()) == {tuple(beside) or ("", "")} and unread == ["摘要"]
    assert all(f"「摘要」写有「{wording(n)}」，未读作对方" in notes[n] for n in MONEY)


def test_a_card_named_before_the_label_is_in_the_note(printed):
    said, _unread, notes = printed(BARE, *book(lambda n: [f"卡号:6200990000000000777 对方:虚构甲{n}"]))
    assert set(said.values()) == {("", "")} and all(f"对方:虚构甲{n}" in notes[n] for n in MONEY)


def test_a_name_without_a_label_is_never_read(printed):
    for text, named in (("货款 虚构乙{n}有限公司", ["摘要"]), ("房租 {who}", ["摘要"]), ("货款", []), ("手机 转账", []), ("消费 超市", [])):
        said, unread, _notes = printed(BARE, *book(lambda n: [text.format(n="一二三四五六七八"[n - 1], who="虚甲 虚乙 虚丙 虚丁 虚戊 虚己 虚庚 虚辛".split()[n - 1])]))
        assert set(said.values()) == {("", "")} and unread == named, text


def test_a_partys_column_goes_before_its_text(printed):
    said, unread, _notes = printed(HEAD, *book(lambda n: [f"虚构丁{n}", number(n), f"对方:虚构乙{n} 账号:{number(n + 10)}"]))
    assert said == {n: (f"虚构丁{n}", number(n)) for n in MONEY} and unread == []


# One book in two files --------------------------------------------------------------

def without_balance(lines):
    return [[*line[:4], *line[5:]] for line in lines]


def books():
    """The same eight payments as four exports print them: the payment company, the shop, both, the shop's own number."""
    through = [HEAD, *book(lambda n: [COMPANY, ITS_NUMBER, "消费"])]
    return {"company": through, "both": [[*HEAD, "实际收付方"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构小店{n}"])],
            "shop": [HEAD, *book(lambda n: [f"虚构小店{n}", "", "消费"])],
            "numbered": [[*HEAD, "实际收付方名称", "实际收付方账号"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构小店{n}", number(n)])],
            "another company": [HEAD, *book(lambda n: ["支付宝（中国）网络技术有限公司", "2088000000000000555", "消费"])]}


@pytest.fixture
def commit(client, make_case):
    """The (name, number) of the other party of every payment that counts once these files are in one case."""
    def load(*files, done=lambda cid: None):
        cid = make_case()
        for at, lines in enumerate(files):
            preview = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (f"{at}.xlsx", workbook(*ABOVE, *lines))}).json()
            body = {"mode": preview["mode"], "mapping": preview["mapping"], "mark_accounts": []}
            if ready := preview.get("ready_evidence") or preview.get("layout_review"):
                body["ready_revision"] = ready["revision"]
            place = f"/api/v1/cases/{cid}/imports/{preview['import_id']}"
            assert client.post(place + "/commit", json=body).status_code == 200
            end = time.monotonic() + 60
            while (job := client.get(place).json())["stage"] not in ("done", "error") and time.monotonic() < end:
                time.sleep(.02)
            assert job["stage"] == "done", job
        rows = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 50, "sort": "time_asc"}).json()["items"]
        rows = [row for row in rows if row.get("same_side_role") != "folded"]
        assert len(rows) == int(client.get(f"/api/v1/cases/{cid}/stats").json()["flows"])
        done(cid)
        ends = [(row, "payee" if row["payer_account"] == row["self_account"] else "payer") for row in rows]
        return [(row[end + "_name"] or "", row[end + "_account"] or "") for row, end in ends]
    return load


@pytest.mark.parametrize("one, other", [("company", "both"), ("both", "company"), ("company", "shop"), ("shop", "company"), ("shop", "both"),
                                        ("company", "numbered"), ("numbered", "company")])
def test_one_book_counts_once_whether_a_file_names_the_company_or_the_shop(commit, one, other):
    """Before, two exports of one book counted every payment twice, without a question, where one named the company."""
    found = commit(books()[one], books()[other])
    assert found == [(f"虚构小店{n}", number(n) if "numbered" in (one, other) else "") for n in MONEY]


@pytest.mark.parametrize("one, other", [("company", "shop"), ("shop", "company")])
def test_second_and_amount_alone_make_no_two_files_one(commit, one, other):
    """Both count; the question about them is asked by the rule on two counterparties (test_two_named_parties)."""
    assert len(commit(*map(without_balance, (books()[one], books()[other])))) == 16


@pytest.mark.parametrize("name", ["财付通-虚构小店", "虚构县国库支付中心", "虚构网联五金店", "Planets Union Ltd"])
def test_a_payment_to_somebody_else_is_never_lost(commit, name):
    """Two payees of 10.00 in one second, one name holding a company's word: four payments, not three."""
    rows = lambda party, n, at: [["2025-03-01", "10:00:07", "10.00", "", *party, "消费"], [f"2025-03-0{n}", at, f"{n}0.00", "", f"虚构丙{n}", number(n), "转账"]]
    head = [column for column in HEAD if column != "余额"]
    assert len(commit([head, *rows([name, number(3)], 4, "10:04:07")], [head, *rows(["虚构书店", number(2)], 5, "10:05:07")])) == 4


def test_one_transaction_number_beside_company_and_shop_is_one_payment(commit):
    def numbered(name):
        return [[*line, "交易流水号" if at == 0 else str(815_000_000_000_000_000 + 7_919_000_033 * at)] for at, line in enumerate(without_balance(books()[name]))]
    assert len(commit(numbered("company"), numbered("shop"))) == 8


def test_so_do_more_equal_payments_of_one_moment_than_are_compared_one_by_one(commit, monkeypatch):
    monkeypatch.setattr(import_reprints, "PAIR_LIMIT", 10)
    def listed(party):
        return [HEAD, *(["2025-03-01", "10:00:00", "10.00", "", f"{990 - 10 * n}.00", *party(n + 1), "消费"] for n in range(4))]
    assert commit(listed(lambda n: [COMPANY, ITS_NUMBER]), listed(lambda n: [f"虚构小店{n}", number(n)])) == [(f"虚构小店{n}", number(n)) for n in range(1, 5)]


def test_two_companies_stay_two_payments(commit):
    assert len(commit(books()["company"], books()["another company"])) == 16


def test_two_shops_stay_two_payments(commit):
    assert len(commit(books()["shop"], [HEAD, *book(lambda n: [f"虚构书店{n}", "", "消费"])])) == 16


def test_another_balance_beside_the_company_is_another_payment(commit):
    other = [HEAD, *([*row[:4], f"{float(row[4]) + 5000:.2f}", *row[5:]] for row in books()["shop"][1:])]
    assert len(commit(books()["company"], other)) == 16


LONG = ["实际收付方名称", "真实对手方名称", "最终收付方名称", "商户名称", "二级商户名称", "门店名称"]


@pytest.mark.parametrize("lines, line, said", [
    ([line[:-1] for line in books()["numbered"][:3]] + [[*books()["company"][3], "合成甲"]] + [line[:-1] for line in books()["numbered"][4:]], 3, "「实际收付方名称」写有「合成甲」，未读作对方"),
    ([[*HEAD, "商户名称"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", "虚构小店"])], 2, "「商户名称」写有「虚构小店」，未读作对方"),
    ([[*HEAD, *LONG], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", *(f"虚构{'很长的名称' * 6}{at}" for at in range(6))])], 2, "等 6 栏，未读作对方"),
    ([[*BARE, "缴存人", "收款受益人"], *book(lambda n: ["货款", "虚构甲", "虚构乙"])], 1, "「缴存人」写有「虚构甲」、「收款受益人」写有「虚构乙」，未读作对方"),
    ([BARE, *book(lambda n: [f"对方:虚构乙{n} 对方:虚构丙{n}"])], 4, "「摘要」写有「对方:虚构乙4 对方:虚构丙4」，未读作对方"),
    ([BARE, *book(lambda n: [f"房租 虚{'甲乙丙丁戊己庚辛'[n - 1]}"])], 2, "「摘要」末尾写有「虚乙」，没有标明是对方，未读作对方")])
def test_a_party_that_is_not_read_is_named_on_its_payment(printed, lines, line, said):
    """The list of a table's unread columns stays with its import; a case that is exported takes only its records along."""
    parties, unread, notes = printed(*lines)
    assert said in notes[line] and unread and (said[0] != "「" or said.split("」")[0][1:] in unread)
    assert all(len(note.encode("utf-8")) <= table_printed_party.NOTE_BYTES for note in notes.values())
    assert parties[line][0] in ("", COMPANY)


@pytest.mark.parametrize("again", ["the program is closed and started", "the case is exported and opened"])
def test_party_note_and_unread_column_are_still_there_after(commit, client, again):
    def shown(cid):
        rows = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 50, "sort": "time_asc"}).json()["items"]
        printed, sources = [], set()
        for row in rows:
            origin = client.get(f"/api/v1/cases/{cid}/flows/{row['id']}/sources").json()
            sources |= {source["source_id"] for source in origin["items"]}
            printed.append((row["trade_time"], row["payee_name"], row["payee_account"], row["amount"], origin["account_readings"]))
        [source] = sources
        result = client.get(f"/api/v1/cases/{cid}/imports/{source}").json().get("result") or {"table_summary": {"documents": []}}
        return printed, [column["heading"] for document in result["table_summary"]["documents"] for column in document.get("unread_columns", ())]

    def check(cid):
        before = shown(cid)
        assert before[1] == ["实际收付方名称"] and sum("财付通" in str(row[-1]) for row in before[0]) == 7
        assert "「实际收付方名称」写有「合成甲」，未读作对方" in str(before[0][2])
        if again == "the case is exported and opened":
            cid = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
            before = before[0], []  # The list by columns stays with the import, as for every table.
        else:
            db.close(5)
            db._closed = False
        assert shown(cid) == before

    lines = [line[:-1] for line in books()["numbered"]]
    lines[3][-1] = "合成甲"  # The holder's own name is no other party: the column is named beside it.
    commit(lines, done=check)


def test_a_case_with_long_notes_in_chinese_can_be_exported(commit):
    """A package keeps 1,024 bytes of a note, and a Chinese character takes three."""
    head = [["记账日期", "发生时间", *HEAD[2:], *(f"{name}（{'原表的说明' * 12}）" for name in LONG)],]
    lines = head + book(lambda n: [COMPANY, ITS_NUMBER, "对方:" + "虚构很长的摘要" * 60, *(f"虚构{'很长的名称' * 30}{at}{n}" for at in range(6))])

    def check(cid):
        said = [json.loads(row["details_json"]).get(table_printed_party.NOTE, "") for row in db.q_raw("select details_json from import_records where case_id=? and disposition='imported'", [cid])]
        assert len(said) == 8 and all("…" in note and 300 < len(note.encode("utf-8")) <= 1024 for note in said)
        again = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
        assert said == [json.loads(row["details_json"])[table_printed_party.NOTE] for row in db.q_raw("select details_json from import_records where case_id=? and disposition='imported'", [again])]
    assert len(commit(lines, done=check)) == 8
