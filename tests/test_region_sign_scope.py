"""One contrary ledger vetoes a column convention without lending its own direction."""
import pytest
from test_amount_direction_properties import _outcomes
from test_signed_amount_direction import _csv, _import

@pytest.mark.parametrize("reverse_blocks", [False, True])
@pytest.mark.parametrize("contrary", ["no-steps", "agrees", "contrary", "both"])
def test_region_contradiction_cannot_create_an_unsigned_income(client, make_case, reverse_blocks, contrary):
    columns = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种", "摘要"]
    def pair(own, amount, balance):
        return [["2030-03-01 09:00:00", own, "0000CPTY", "100.00", "1000.00", "CNY", "转账"],
                ["2030-03-01 10:00:00", own, "0000CPTY", amount, balance, "CNY", "转账"]]
    blocks = [pair("0000P000", "1.25", ""), pair("0000P001", "-10.00", "")]
    if contrary != "no-steps":
        blocks.append(pair("0000P002", "20.00", "1020.00" if contrary == "agrees" else "980.00"))
    if contrary == "both":
        blocks.append(pair("0000P003", "-30.00", "1030.00"))
    # Preserve each book's internal chronology while interchanging ledger blocks.
    if reverse_blocks:
        blocks.reverse()
    rows = [row for block in blocks for row in block]
    cid = make_case("Synthetic region conflict")
    view, job = _import(client, cid, "proof.csv", _csv(columns, rows))
    assert job["stage"] == "done"
    records = _outcomes(client, cid, view, rows)
    [observed] = records["0000P000"]
    # An unsigned amount can inherit a sign only with an uncontradicted convention.
    expected = ("question", ["in", "out"]) if contrary in ("contrary", "both") else ("in", "1.25")
    assert observed[:2] == expected
