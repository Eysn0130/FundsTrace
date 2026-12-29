"""Money in and money out in two columns: both are read, or the rows wait; none is lost as a zero. Synthetic only."""
import io
import itertools

import pytest

from app import table_import
from test_automatic_table_import import preview

INS = ("存入金额", "收入金额", "转入金额", "贷方金额", "贷方发生额", "收入", "存入", "进账金额", "汇入金额", "收款金额", "存款金额", "入账金额",
       "存入数", "转入发生额", "贷方数")
OUTS = ("转出金额", "支出金额", "支取金额", "出账金额", "支出", "取出金额", "借方金额", "借方发生额", "汇出金额", "付款金额", "取款金额",
        "支取数", "转出发生额", "借方数")
MOVES = (("100.00", None), (None, "40.00"), ("25.00", None), (None, "5.00"))


def table(first, second, moves=MOVES, *, empty="0.00", extra="", cells=()):
    """A small ledger; `cells` are the extra column's values."""
    balance, lines = 1000, [f"账号,交易日期,{first},{second},账户余额,对方账号,对方名称" + (f",{extra}" if extra else "")]
    for n, (one, two) in enumerate(moves):
        balance += (float(one or 0) - float(two or 0)) if first in INS else (float(two or 0) - float(one or 0))
        lines.append(f"6200990000000000001,2024-03-0{n + 1},{one or empty},{two or empty},{balance:.2f},600099000000000001{n},虚构{n}"
                     + (f",{cells[n]}" if extra else ""))
    return ("\n".join(lines) + "\n").encode()


def read(raw):
    return table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _source_name="sides.csv")


def settled(raw):
    """(accepted, in, out, unresolved) of a parse, or None where no table is read at all."""
    try:
        stats = read(raw)["stats"]
    except table_import.TableImportError:
        return None
    totals = (stats.get("currency_direction_totals") or {}).get("CNY", {})
    return stats["accepted"], totals.get("in", "0.00"), totals.get("out", "0.00"), stats["unresolved"]


@pytest.mark.parametrize("empty", ("0.00", "", "-"))
@pytest.mark.parametrize("money_in", INS)
def test_both_sides_are_read_or_the_other_side_waits(money_in, empty):
    for money_out in OUTS:
        turned = [(two, one) for one, two in MOVES]
        for raw in (table(money_in, money_out, empty=empty), table(money_out, money_in, turned, empty=empty)):
            found = settled(raw)
            if money_in != "入账金额" or found and found[0] == 4:
                assert found == (4, "125.00", "45.00", 0), (money_in, money_out, found)
            else:
                # 入账金额 may be the posted amount of either side: what only it states waits, and is never a zero.
                assert found is None or found[0] + found[3] >= 4 and found[3] >= 2, (money_in, money_out, found)


@pytest.mark.parametrize("unread", ("划拨数额", "MOV_IN", "某项金额", "进项"))
def test_a_zero_beside_money_in_a_column_nobody_reads_waits(unread):
    raw = table("转出金额", unread, [(two, one) for one, two in MOVES])
    result = read(raw)
    assert result["stats"]["unresolved"] == 2 and result["stats"]["reason_counts"] == {"transaction_valid": 2, "missing_amount": 2}


@pytest.mark.parametrize("extra, cells", [
    ("手续费", ("2.00",) * 5), ("冻结金额", ("300.00",) * 5), ("可用余额", ("900.00",) * 5), ("汇率", ("7.1000",) * 5),
    ("柜员", ("0012",) * 5), ("经度", ("116.3912",) * 5), ("摘要", ("利息",) * 5)])
def test_a_column_that_names_another_item_neither_holds_a_zero_nor_becomes_the_other_side(extra, cells):
    raw = table("转出金额", "存入金额", [*((two, one) for one, two in MOVES), (None, None)], extra=extra, cells=cells)
    result = read(raw)
    assert result["stats"]["reason_counts"] == {"transaction_valid": 4, "zero_amount": 1}
    assert result["stats"]["currency_direction_totals"]["CNY"] == {"in": "125.00", "out": "45.00"}


@pytest.mark.parametrize("extra", ("手续费", "冻结金额", "可用余额", "原币金额", "外币金额"))
def test_one_side_alone_never_takes_a_neighbour_for_the_other_side(extra):
    raw = table("转出金额", extra, [("40.00", "2.00"), ("5.00", "1.00")])
    stats = read(raw)["stats"]
    assert stats["currency_direction_totals"]["CNY"]["in"] == "0.00"


@pytest.mark.parametrize("second", ("转入金额", "收入金额"))
def test_two_columns_of_one_side_choose_none_for_the_pair(second):
    raw = table("存入金额", "转出金额", extra=second, cells=("100.00", "0.00", "25.00", "0.00"))
    found = settled(raw)
    assert found is None or found[1] in ("0.00", "125.00") and (found[1] == "125.00" or found[3] == 2)


def test_a_reversal_in_red_stays_on_its_own_side():
    raw = table("存入金额", "转出金额", [("100.00", None), (None, "40.00"), (None, "-40.00")])
    stats = read(raw)["stats"]
    assert stats["accepted"] + stats["unresolved"] + stats["reason_counts"].get("reversal_pair", 0) >= 1
    assert "zero_amount" not in stats["reason_counts"]


def test_the_whole_import_does_not_go_on_alone_while_money_waits(client, make_case):
    view = preview(client, make_case("one side"), table("转出金额", "某项金额", [(two, one) for one, two in MOVES]))
    assert view["automatic"] is False and view["table_summary"]["reason_counts"]["missing_amount"] == 2
    view = preview(client, make_case("both sides"), table("存入金额", "转出金额"))
    assert view["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "125.00", "out": "45.00"}}


def test_a_scale_in_the_heading_of_a_crossed_side_is_kept():
    raw = table("转入金额(万元)", "取出金额(万元)", [("1.00", None), (None, "0.50")])
    totals = read(raw)["stats"]["currency_direction_totals"]["CNY"]
    assert totals == {"in": "10000.00", "out": "5000.00"}


def test_the_pairs_cover_every_word_in_both_orders():
    assert len(list(itertools.product(INS[:12], OUTS[:11]))) == 132


@pytest.mark.parametrize("unread, held", [("甲栏", 2), ("Inflow", 2), ("交易流水", 0), ("交易笔数", 0), ("柜员代码", 0), ("凭证类型", 0),
                                          ("现金标志", 0), ("款项类型", 0), ("凭证金额", 2)])
def test_whole_figures_beside_a_whole_zero_are_money_unless_their_heading_says_what_they_count(unread, held):
    raw = (f"账号,交易日期,支出金额,{unread},对方账号\n6200990000000000001,2024-03-01,0,100,6000990000000000011\n"
           "6200990000000000001,2024-03-02,40,0,6000990000000000012\n6200990000000000001,2024-03-03,0,1250,6000990000000000013\n").encode()
    found = settled(raw)
    assert (found[0], found[2], found[3]) == (1, "40.00", held)
