"""The charge named after a reversal is read by one list and one spelling (real table of 2027-01-02, rebuilt with invented values), and
an error of the program is not blamed on the file."""
import itertools

import pytest

from app import table_amount_sign, table_structure_reading
from tests.test_automatic_table_import import preview
from tests.test_fee_back_with_its_transfer import _left

WORDS = ("冲正", "冲销", "抹账", "撤销", "红冲", "冲回", "冲红", "冲账", "反交易")
KINDS = ("手续费", "收费", "转账手续费", "短信费", "查询费", "工本费")


@pytest.mark.parametrize("later", (True, False))
def test_every_spelling_of_such_a_charge_is_one(later):
    def read():
        for word, gap, kind in itertools.product(WORDS, ("", " ", "  ", "\u3000"), KINDS):
            text = word + gap + kind
            assert table_amount_sign.charge_of_reversal(text, later), text
            assert table_amount_sign.charge(text, later) == ("back", kind.removeprefix("转账")), text
            assert table_amount_sign.charge("收取" + text, later) is None, text
        assert table_amount_sign.charge("转账手续费", later) == ("paid", "手续费")
        assert table_amount_sign.charge("未冲正手续费", later) is None or not table_amount_sign.charge_of_reversal("未冲正手续费", later)
    if later:
        return read()  # The case as a whole, where no statement is being read.
    with table_structure_reading.reading(True):
        read()


@pytest.mark.parametrize("text", [word + gap + kind for word, gap, kind in itertools.product(WORDS, ("", " "), ("手续费", "收费"))])
def test_a_fee_the_balance_gives_back_leaves_and_another_counts(client, make_case, text):
    for way, balance, left in (("进", "1000.00", 1), ("出", "990.00", 3)):
        rows = [("03-01 09:00:00", "进", "1000.00", "1000.00", "K2024030100001", "", "", "工资"),
                ("03-02 09:00:00", "出", "5.00", "995.00", "K2024030200001", "9900000000000000018", "虚构银行", "手续费"),
                ("03-02 09:10:00", way, "5.00", balance, "K2024030200002", "9900000000000000018", "虚构银行", text)]
        data = "\n".join(["交易时间,本方账号,收付标志,交易金额,余额,交易流水号,对方账号,对方户名,摘要",
                          *(",".join((f"2024-{day}", "6222000000000000011", *row)) for day, *row in rows)]).encode()
        counted, _asked = _left(client, make_case, data)
        assert len(counted) == left, (way, counted)


def test_an_error_while_rows_are_judged_is_the_programs(client, make_case, monkeypatch):
    def broken(*_args, **_kwargs):
        raise TypeError("SECRET 6222000000000000011")
    monkeypatch.setattr(table_amount_sign, "_charges_taken_back", broken)
    answer = client.post("/api/import/preview", data={"case_id": str(make_case())}, files={"file": (
        "合成.csv", "交易时间,本方账号,收付标志,交易金额\n2024-03-01 09:00:00,6222000000000000011,进,1000.00\n".encode())})
    assert answer.status_code == 500 and "table_amount_sign" in answer.text and "程序判读" in answer.text
    assert "SECRET" not in answer.text and "6222" not in answer.text
