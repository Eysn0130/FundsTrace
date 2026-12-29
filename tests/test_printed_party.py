"""The other party a table prints elsewhere than in a column of its own (0.2.1): beside a payment company, in one column
for the payer and one for the payee, on the line below the payment, or behind its label in the payment's text.

All rows are invented. Each form has its near misses, where the table keeps what it said and names the column it did not
use. The amounts, directions and number of rows are the same with and without a party, in every case."""
import re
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
        notes = {line: record["details"].get("table_structure_basis", "") for line, record in records.items()}
        return said, unread, notes
    return read


# Beside a payment company ---------------------------------------------------

@pytest.mark.parametrize("heading", ["商户名称", "二级商户", "特约商户名称", "Merchant", "Merchant Name", "实际收付方", "真实对手方名称", "实际交易对手"])
def test_the_real_party_stands_beside_the_payment_company(printed, heading):
    said, unread, notes = printed([*HEAD, heading], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构小店{n}"]))
    assert said == {n: (f"虚构小店{n}", "") for n in MONEY}  # Never with the company's number.
    assert unread == []
    assert all(COMPANY in notes[n] and ITS_NUMBER in notes[n] and heading in notes[n] for n in MONEY)


@pytest.mark.parametrize("company", ["支付宝（中国）网络技术有限公司", "网联清算有限公司", "中国银联股份有限公司", "待清算商户消费款项", "客户备付金", "拉卡拉支付股份有限公司", "Alipay"])
def test_companies_and_clearing_accounts(printed, company):
    said, _unread, _notes = printed([*HEAD, "商户名称"], *book(lambda n: [company, ITS_NUMBER, "消费", f"虚构小店{n}"]))
    assert {name for name, _number in said.values()} == {f"虚构小店{n}" for n in MONEY}


def test_a_name_that_only_sounds_like_a_company_stays(printed):
    for name in ("虚构富友商贸有限公司", "虚构连连服饰店", "虚构乙", "虚构快捷酒店", "虚构清算师事务所"):
        said, unread, _notes = printed([*HEAD, "商户名称"], *book(lambda n: [name, ITS_NUMBER, "消费", f"虚构小店{n}"]))
        assert set(said.values()) == {(name, ITS_NUMBER)}, name
        assert unread == ["商户名称"], name


def test_the_real_partys_own_number(printed):
    said, unread, _notes = printed([*HEAD, "实际收付方名称", "实际收付方账号"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构甲{n}", number(n)]))
    assert said == {n: (f"虚构甲{n}", number(n)) for n in MONEY}
    assert unread == []


def test_some_rows_name_a_company_and_others_the_party(printed):
    said, unread, _notes = printed([*HEAD, "商户名称"], *book(
        lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构小店{n}"] if n % 2 else [f"虚构乙{n}", number(n), "转账", ""]))
    assert said == {n: (f"虚构小店{n}", "") if n % 2 else (f"虚构乙{n}", number(n)) for n in MONEY}
    assert unread == []


def test_the_nearer_merchant_goes_before_the_wider(printed):
    said, _unread, _notes = printed([*HEAD, "商户名称", "二级商户名称"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构商城{n % 2}", f"虚构小店{n}"]))
    assert {name for name, _number in said.values()} == {f"虚构小店{n}" for n in MONEY}


def left(printed, headings, cells, passed, **options):
    """The company stays the party on every row, and the columns passed over are named."""
    said, unread, _notes = printed([*HEAD, *headings], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", *cells(n)], **options))
    assert set(said.values()) == {(COMPANY, ITS_NUMBER)}
    assert unread == passed


def test_two_real_parties_that_differ_are_not_chosen_from(printed):
    left(printed, ["实际收付方", "真实对手方"], lambda n: [f"虚构甲{n}", f"虚构乙{n}"], ["实际收付方", "真实对手方"])


def test_the_holder_itself_is_no_other_party(printed):
    left(printed, ["实际收付方"], lambda n: ["合成甲"], ["实际收付方"])


def test_a_further_payment_company_is_no_real_party(printed):
    left(printed, ["实际收付方"], lambda n: ["网联清算有限公司"], ["实际收付方"])


def test_codes_and_kinds_of_merchants_are_no_names(printed):
    for heading, cell in (("商户号", "898000000000001"), ("商户类别", "餐饮"), ("商户编号", "M0001"), ("商户地址", "虚构市一路")):
        said, _unread, _notes = printed([*HEAD, heading], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", cell]))
        assert set(said.values()) == {(COMPANY, ITS_NUMBER)}, heading


def test_a_real_payer_belongs_to_money_received(printed):
    """实际收款人 on money received may be the holder: only the rows it fits are read, and the column is named."""
    said, unread, _notes = printed([*HEAD, "实际收款人"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构甲{n}"]))
    assert said == {n: (COMPANY, ITS_NUMBER) if n in (4, 8) else (f"虚构甲{n}", "") for n in MONEY}
    assert unread == ["实际收款人"]


SHOP = {n: f"{10 * n}.00" for n in MONEY}


def test_a_shops_own_collections_name_the_shop(printed):
    """A shop that collects through a payment company prints its own branches under 商户名称."""
    for names in (["虚构一店"], ["虚构一店", "虚构二店", "虚构三店"]):
        said, unread, _notes = printed([*HEAD, "商户名称"], *book(
            lambda n: [COMPANY, ITS_NUMBER, "结算", names[n % len(names)]], incoming=tuple(MONEY)), money=SHOP)
        assert set(said.values()) == {(COMPANY, ITS_NUMBER)} and unread == ["商户名称"]


def test_a_buyers_own_shop_is_not_taken_for_a_payer(printed):
    """Six purchases, and two collections of the holder's own shop: only the purchases have the merchant as party."""
    for text, shops in (("消费", ("虚构自家店", "虚构自家店")), ("扫码收款", ("虚构自家店", "虚构自家二店"))):
        said, unread, _notes = printed([*HEAD, "商户名称"], *book(
            lambda n: [COMPANY, ITS_NUMBER, text, shops[n // 8] if n in (4, 8) else f"虚构小店{n}"]))
        assert said == {n: (COMPANY, ITS_NUMBER) if n in (4, 8) else (f"虚构小店{n}", "") for n in MONEY}
        assert unread == ["商户名称"]


def test_a_refund_comes_from_the_merchant(printed):
    said, unread, _notes = printed([*HEAD, "商户名称"], *book(lambda n: [COMPANY, ITS_NUMBER, "退款" if n in (4, 8) else "消费", "虚构小店4" if n == 8 else f"虚构小店{n}"]))
    assert said[8] == ("虚构小店4", "") and said[4] == ("虚构小店4", "") and unread == []


# A merchant without any column of the party ----------------------------------

def test_a_merchant_is_the_party_where_no_other_column_names_one(printed):
    said, unread, notes = printed([*BARE, "商户名称"], *book(lambda n: ["消费", f"虚构小店{n}"]))
    assert said == {n: (f"虚构小店{n}", "") for n in MONEY} and unread == []
    assert "对方取自" not in notes[1]


def test_a_merchant_is_not_joined_to_a_number_that_may_be_anothers(printed):
    said, unread, _notes = printed([*BARE, "对方账号", "商户名称"], *book(lambda n: ["消费", ITS_NUMBER, f"虚构小店{n}"]))
    assert set(said.values()) == {("", ITS_NUMBER)} and unread == ["商户名称"]


def test_one_merchant_on_every_row_may_be_the_holder(printed):
    said, unread, _notes = printed([*BARE, "商户名称"], *book(lambda n: ["消费", "虚构小店"]))
    assert set(said.values()) == {("", "")} and unread == ["商户名称"]


# One column for the payer and one for the payee --------------------------------

@pytest.mark.parametrize("payer, payee", [("缴存人", "收款受益人"), ("存入方", "支取方"), ("交款单位", "领款单位"), ("来款方名称", "领款方名称")])
def test_the_filled_one_of_payer_and_payee(printed, payer, payee):
    said, unread, _notes = printed([*BARE, payer, payee], *book(lambda n: ["货款", *((f"虚构甲{n}", "") if n in (4, 8) else ("", f"虚构甲{n}"))]))
    assert said == {n: (f"虚构甲{n}", "") for n in MONEY} and unread == []


def test_payer_and_payee_against_the_direction_stay_unread(printed):
    """The payee of money received is the holder, whatever name stands there; both filled name the holder too."""
    for cells in (lambda n: ("", f"虚构甲{n}"), lambda n: (f"虚构甲{n}", ""), lambda n: ("虚构丙", f"虚构甲{n}"),
                  lambda n: ("合成甲", "") if n in (4, 8) else ("", f"虚构甲{n}")):
        said, unread, _notes = printed([*BARE, "缴存人", "收款受益人"], *book(lambda n: ["货款", *cells(n)]))
        assert set(said.values()) == {("", "")} and set(unread) <= {"缴存人", "收款受益人"} and unread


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


@pytest.mark.parametrize("party", [
    lambda n: ["", "", "", "", "", f"虚构乙{n} {number(n)}"], lambda n: ["", f"{number(n)} 虚构乙{n}"],
    lambda n: ["", "", "", "", "", f"户名：虚构乙{n} 账号：{number(n)}"], lambda n: ["", f"虚构乙{n}", "", "", "", number(n)]])
def test_name_and_number_on_the_line_below(printed, party):
    said, _unread, _notes = printed(*below(BARE, party), money=doubled())
    assert said == {2 * n - 1: (f"虚构乙{n}", number(n)) for n in MONEY}


def test_lines_below_under_headings_of_the_party(printed):
    rows = book(lambda n: ["", "", "货款"])
    said, unread, _notes = printed(*below(HEAD, lambda n: ["", "", "", "", "", f"虚构乙{n}", number(n), ""], rows), money=doubled())
    assert said == {2 * n - 1: (f"虚构乙{n}", number(n)) for n in MONEY} and unread == []


def test_lines_below_go_on_over_the_pages(printed):
    party = lambda n: ["", "", "", "", "", f"户名：虚构乙{n} 账号：{number(n)}"]
    lines = below(BARE, party)
    lines[9:9] = [BARE]
    said, _unread, _notes = printed(*lines, money={line + (line > 8): money for line, money in doubled().items()})
    assert sorted(said.values()) == [(f"虚构乙{n}", number(n)) for n in MONEY]


def test_interest_has_no_line_below(printed):
    rows = book(lambda n: ["结息" if n == 4 else "货款"])
    said, _unread, _notes = printed(*below(BARE, lambda n: ["", "", "", "", "", f"虚构乙{n} {number(n)}"], rows, skip=(4,)), money=doubled((4,)))
    assert sorted(said.values()) == sorted([("", ""), *((f"虚构乙{n}", number(n)) for n in MONEY if n != 4)])
    assert said[7] == ("", "")


def lines_left(printed, party, skip=(), head=BARE, rows=None, first=()):
    lines = below(head, party, rows, skip)
    lines[1:1] = first
    money = {line + len(first): amount for line, amount in doubled(skip).items()}
    waits = set(range(1, len(lines) - (len(rows or MONEY) not in skip))) - set(money)  # The last line of all reads as a footer.
    said, unread, _notes = printed(*lines, money=money, waits=waits)
    assert set(said.values()) == {("", "")}
    return unread


def test_lines_that_do_not_hold_through_the_table_are_named(printed):
    party = lambda n: ["", "", "", "", "", f"虚构乙{n} {number(n)}"]
    assert "摘要" in lines_left(printed, party, skip=(3,))  # A payment without its line, and nothing says why.
    assert "摘要" in lines_left(printed, party, skip=(8,), first=[party(9)])  # The lines may stand above their payments.


def test_a_line_that_repeats_the_holder_or_one_party_is_none(printed):
    assert "摘要" in lines_left(printed, lambda n: ["", "", "", "", "", f"合成甲 {OWN}"])
    assert "摘要" in lines_left(printed, lambda n: ["", "", "", "", "", f"虚构乙 {number(1)}"])


# In the payment's text ------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "对方:{name} 账号:{number} 用途:货款", "用途：货款；对方户名：{name}；对方账号：{number}", "对方名称:{name}/卡号:{number}", "对方:{name}({number}) 附言:货款"])
def test_the_party_behind_its_label(printed, text):
    said, unread, _notes = printed(BARE, *book(lambda n: [text.format(name=f"虚构乙{n}", number=number(n))]))
    assert said == {n: (f"虚构乙{n}", number(n)) for n in MONEY} and unread == []


def test_payer_and_payee_behind_their_labels_follow_the_direction(printed):
    said, _unread, _notes = printed(BARE, *book(lambda n: [f"{'付款人' if n in (4, 8) else '收款人'}:虚构乙{n} 账号:{number(n)}"]))
    assert said == {n: (f"虚构乙{n}", number(n)) for n in MONEY}
    said, unread, _notes = printed(BARE, *book(lambda n: [f"收款人:虚构乙{n} 账号:{number(n)}"]))
    assert said == {n: ("", "") if n in (4, 8) else (f"虚构乙{n}", number(n)) for n in MONEY} and unread == ["摘要"]


@pytest.mark.parametrize("text", [
    "对方:{name} 货款 账号:{number}", "对方:{name} 对方:虚构丙", "对方:合成甲 账号:{number}", "对方:{name} 账号:" + OWN, "对方:{name} 账号:见附件"])
def test_a_label_whose_words_are_not_plain_is_named(printed, text):
    said, unread, _notes = printed(BARE, *book(lambda n: [text.format(name=f"虚构乙{n}", number=number(n))]))
    assert set(said.values()) == {("", "")} and unread == ["摘要"]


def test_a_number_of_something_else_is_not_the_partys(printed):
    said, _unread, _notes = printed(BARE, *book(lambda n: [f"对方:虚构乙{n} 订单号:{number(n)}"]))
    assert said == {n: (f"虚构乙{n}", "") for n in MONEY}


def test_a_name_without_a_label_is_never_read(printed):
    for text, named in (("货款 虚构乙{n}有限公司", ["摘要"]), ("房租 {who}", ["摘要"]), ("货款", []), ("手机 转账", []), ("消费 超市", [])):
        said, unread, _notes = printed(BARE, *book(lambda n: [text.format(n="一二三四五六七八"[n - 1], who="虚甲 虚乙 虚丙 虚丁 虚戊 虚己 虚庚 虚辛".split()[n - 1])]))
        assert set(said.values()) == {("", "")} and unread == named, text


def test_a_partys_column_goes_before_its_text(printed):
    said, unread, _notes = printed(HEAD, *book(lambda n: [f"虚构丁{n}", number(n), f"对方:虚构乙{n} 账号:{number(n + 10)}"]))
    assert said == {n: (f"虚构丁{n}", number(n)) for n in MONEY} and unread == []


def test_no_word_for_a_company_is_part_of_a_common_name():
    assert not any(map(table_printed_party.clearer, ("虚构信息技术有限公司", "虚构网络科技有限公司", "虚构数据服务有限公司", "虚构结算员", "合成甲")))
    assert re.search("支付", COMPANY) and table_printed_party.clearer(COMPANY)


# One book in two files --------------------------------------------------------------

def without_balance(lines):
    return [[*line[:4], *line[5:]] for line in lines]


def books():
    """The same eight payments as four exports print them: the payment company, the shop, both, the shop's own number."""
    through = [HEAD, *book(lambda n: [COMPANY, ITS_NUMBER, "消费"])]
    return {"company": through, "both": [[*HEAD, "商户名称"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", f"虚构小店{n}"])],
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


@pytest.mark.parametrize("one, other", [("company", "shop"), ("both", "company")])
def test_so_does_a_book_without_balances(commit, one, other):
    assert commit(*map(without_balance, (books()[one], books()[other]))) == [(f"虚构小店{n}", "") for n in MONEY]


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


@pytest.mark.parametrize("lines, line, said", [
    ([line[:-1] for line in books()["numbered"][:3]] + [[*books()["company"][3], "合成甲"]] + [line[:-1] for line in books()["numbered"][4:]], 3, "「实际收付方名称」写有「合成甲」，未读作对方"),
    ([[*HEAD, "商户名称"], *book(lambda n: [COMPANY, ITS_NUMBER, "消费", "虚构小店"])], 2, "「商户名称」写有「虚构小店」，未读作对方"),
    ([[*BARE, "缴存人", "收款受益人"], *book(lambda n: ["货款", "虚构甲", "虚构乙"])], 1, "「缴存人」写有「虚构甲」、「收款受益人」写有「虚构乙」，未读作对方"),
    ([BARE, *book(lambda n: [f"对方:虚构乙{n} 对方:虚构丙{n}"])], 4, "「摘要」里写有对方的标签，未能读出对方"),
    ([BARE, *book(lambda n: [f"房租 虚{'甲乙丙丁戊己庚辛'[n - 1]}"])], 2, "「摘要」末尾写有「虚乙」，没有标明是对方，未读作对方")])
def test_a_party_that_is_not_read_is_named_on_its_payment(printed, lines, line, said):
    """The list of a table's unread columns stays with its import; a case that is exported takes only its records along."""
    parties, unread, notes = printed(*lines)
    assert said in notes[line] and unread and said.split("」")[0][1:] in unread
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
