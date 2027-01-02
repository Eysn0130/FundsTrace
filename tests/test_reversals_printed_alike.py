"""A payment and what takes it back, printed alike: one flag, one amount and 0 in the place of a balance (rulings of
2026-12-30). The balances printed about the two tell whether money moved. Through the upload; every row is invented."""
import pytest

from app import table_amount_sign as sign
from test_statements_of_unseen_banks import OWN, PARTY, sums, upload  # noqa: F401

THIRD = "6000990000000000022"
HEAD = ["交易时间", "借贷标志", "交易金额", "账户余额", "对方账号", "对方户名", "交易流水号", "摘要说明"]
SHOP, NAMED = "某某超市", "交易对手:某某超市，"
ONE, TWO = "S20250302000001", "S20250302000002"
GONE, BOTH = {1: "1000.00", 4: "-100.00", 5: "-10.00"}, {1: "1000.00", 2: "-50.00", 3: "-50.00", 4: "-100.00", 5: "-10.00"}


def table(word, serial=TWO, after=900, blank="0.00", name=SHOP, first=False, original=NAMED + "货款", flag="出"):
    """1000.00 in, a payment of 50.00 and the row with ``word``, 100.00 out that leaves ``after``, 10.00 out."""
    paid = ["2025-03-02 10:00:01", "出", "50.00", blank, PARTY, SHOP, ONE, original]
    back = ["2025-03-02 10:00:01" if first else "2025-03-02 10:00:20", flag, "50.00", blank, PARTY if name == SHOP else THIRD, name, serial, word]
    return [HEAD, ["2025-03-01 09:00:00", "进", "1000.00", "1000.00", THIRD, "合成丙", "S20250301000001", "工资"], *([back, paid] if first else [paid, back]),
            ["2025-03-03 09:00:00", "出", "100.00", f"{after}.00", THIRD, "合成丙", "S20250303000001", "房租"],
            ["2025-03-04 09:00:00", "出", "10.00", f"{after - 10}.00", THIRD, "合成丙", "S20250304000001", "水费"]]


def dots(records):
    return {line: record["details"][sign.SUSPECT_REASON_FIELD] for line, record in records.items() if sign.SUSPECT_REASON_FIELD in record["details"]}


WORDS = [NAMED + "网上购物订单 冲正", NAMED + "冲销 货款", NAMED + "冲销 第三季度货单", "冲销 网银转帐", "冲销 第三季度货单", "冲正", "撤销/退款"]


@pytest.mark.parametrize("serial", [ONE, TWO])
@pytest.mark.parametrize("word", WORDS)
def test_the_pair_leaves_where_the_balances_run_on_without_it(upload, word, serial):
    for options in ({}, {"first": True}, {"blank": ""}):
        counted, waits, records = upload(*table(word, serial, **options))
        assert (sums(counted), waits, dots(records)) == (GONE, {}, {}), options


@pytest.mark.parametrize("serial", [ONE, TWO])
@pytest.mark.parametrize("word", WORDS)
def test_where_the_balances_show_that_money_moved_both_count_and_one_asks(upload, word, serial):
    for after in (800, 850):  # Both rows moved 50.00, or one of them.
        counted, waits, records = upload(*table(word, serial, after))
        assert (sums(counted), waits, len(dots(records))) == (BOTH, {}, 1), after


@pytest.mark.parametrize("word", WORDS)
def test_where_the_balances_do_not_tell(upload, word):
    """The bank's word alone settles it, whatever the serials (user, 2026-12-24), or one serial with any other word;
    otherwise both count and it asks (ruling of 2027-01-02)."""
    for serial in (ONE, TWO):
        pure = word in ("冲正", "冲销 网银转帐") or serial == ONE
        counted, waits, records = upload(*table(word, serial, 777))
        assert (sums(counted), waits, len(dots(records))) == ((GONE, {}, 0) if pure else (BOTH, {}, 1)), serial


def test_other_rows_between_are_added_up(upload):
    lines = table(WORDS[2], after=880)
    lines.insert(4, ["2025-03-02 11:00:00", "出", "20.00", "0.00", THIRD, "合成丙", "S20250302000009", "餐费"])
    counted, waits, records = upload(*lines)
    assert (sums(counted), waits, dots(records)) == ({1: "1000.00", 4: "-20.00", 5: "-100.00", 6: "-10.00"}, {}, {})


def test_several_pairs_between_two_balances_leave_together(upload):
    lines = table(WORDS[0])
    lines[4:4] = [["2025-03-02 12:00:00", "出", "7.00", "0.00", PARTY, SHOP, "S20250302000011", NAMED + "货款"],
                  ["2025-03-02 12:00:09", "出", "7.00", "0.00", PARTY, SHOP, "S20250302000012", NAMED + "货款 冲正"]]
    counted, waits, records = upload(*lines)
    assert (sums(counted), waits, dots(records)) == ({1: "1000.00", 6: "-100.00", 7: "-10.00"}, {}, {})


def test_two_named_parties_make_no_pair(upload):
    for word in ("交易对手:别的公司，冲销 第三季度货单", "冲销 第三季度货单"):
        counted, waits, records = upload(*table(word, name="别的公司"))
        assert (sums(counted), waits, len(dots(records))) == (BOTH, {}, 1), word


def test_only_the_banks_printed_label_is_taken_off(upload):
    """Words that merely mention the other party stay part of the text; two payments without any word are two payments."""
    for word, asks in (("与某某超市约定，借款冲销", 1), ("货款", 0), (NAMED + "货款", 0), ("交易对手:冲正机械厂，货款", 0)):
        counted, waits, records = upload(*table(word, after=800))
        assert (sums(counted), waits, len(dots(records))) == (BOTH, {}, asks), word


def after_a_payment(word, serial=ONE, flag="进", balance="1000.00", party=(PARTY, SHOP), day="02 10:00:31", paid=(PARTY, SHOP)):
    return [HEAD, ["2025-03-01 09:00:00", "进", "1000.00", "1000.00", THIRD, "合成丙", "S20250301000001", "工资"],
            ["2025-03-02 10:00:01", "出", "50.00", "950.00", *paid, ONE, "网上购物"], [f"2025-03-{day}", flag, "50.00", balance, *party, serial, word],
            ["2025-03-09 09:00:00", "出", "10.00", f"{float(balance) - 10:.2f}", THIRD, "合成丙", "S20250309000001", "水费"]]


@pytest.mark.parametrize("word", ["冲正 第三季度货单", "网上购物 冲正 某商户", "消费撤销/退货", "冲正"])
def test_one_serial_and_the_balance_moved_back_settle_it(upload, word):
    for options in ({}, {"flag": "出"}, {"party": ("", "")}, {"party": ("", ""), "paid": ("", "")}):
        counted, waits, records = upload(*after_a_payment(word, **options))
        assert (sums(counted), waits, dots(records)) == ({1: "1000.00", 4: "-10.00"}, {}, {}), options
    # Another party: both count and it asks.
    counted, waits, records = upload(*after_a_payment(word, party=(THIRD, "别的公司")))
    assert len(counted) == 4 and not waits and len(dots(records)) == 1
    if word == "消费撤销/退货":  # A word of two kinds needs the serial.
        counted, waits, records = upload(*after_a_payment(word, serial=TWO))
        assert len(counted) == 4 and not waits and [*dots(records)] == [3]


def test_a_sentence_about_a_balance_makes_no_line_of_it(upload):
    """余额 inside a longer remark on the first row of an account, whose amount is its balance."""
    told = "理财产品到期后本金及收益自动转入账户，余额不足时次日划付"
    head = [*HEAD, "备注"]
    for summary, way in (("取款", "进"), ("结息", "进"), ("存入", "进")):
        counted, waits, records = upload(head, ["2025-03-01 09:00:00", way, "500.00", "500.00", "", "", "S20250301000001", summary, told],
                                         ["2025-03-02 09:00:00", "出", "20.00", "480.00", PARTY, SHOP, "S20250302000001", "货款", told])
        assert (len(counted), waits) == (2, {}) and not any("amount_sign_question" in record["details"] for record in records.values()), summary
    # The words of a line itself still ask or wait.
    counted, waits, records = upload(head, ["2025-03-01 09:00:00", "进", "500.00", "500.00", "", "", "", "上期余额结转", ""],
                                     ["2025-03-02 09:00:00", "出", "20.00", "480.00", PARTY, SHOP, "S20250302000001", "货款", told])
    assert 1 in waits or "amount_sign_question" in records[1]["details"]
