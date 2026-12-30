"""A row whose words say more than a reversal, and its payment in another file of the case (ruling of 2026-12-30).

The reading before v25 took both out. Now both count, and the row asks. All data are invented."""
import itertools

import pytest

from test_reversal_cited_number import _dots, _gone, _load, _row, B, C, S

OPEN = _row("01-05 10:00:00", "进", "5.00", "105.00", C, S(1))
PAID = _row("01-10 10:00:00", "出", "20.00", "85.00", B, S(2))
LATER = _row("01-15 10:00:00", "进", "1.00", "106.00", C, S(4))


def back(text="冲正 第三季度货单", time="01-10 10:06:00", other=B, number=S(3), amount="20.00", balance="105.00"):
    return _row(time, "进", amount, balance, other, number, text)


def counted(client, make_case, amount="20.00", **files):
    """(rows of the amount that count, questions), the same in every order of the files."""
    found = set()
    for number, order in enumerate(itertools.permutations(files)):
        cid = make_case(f"两份文件 {number}")
        _load(client, cid, **{name: files[name] for name in order})
        found.add((len(_gone(client, cid, amount)), _dots(client, cid)))
    assert len(found) == 1, found
    return found.pop()


@pytest.mark.parametrize("text", ["冲正 第三季度货单", "某商户 冲正", "撤销/退款", "归还，冲销借款"])
def test_the_payment_in_another_file_is_asked_about(client, make_case, text):
    assert counted(client, make_case, a=[OPEN, PAID], b=[back(text), LATER]) == (2, 1)


@pytest.mark.parametrize("why,paid,row,dots", [
    ("another amount", PAID, back(amount="21.00", balance="106.00"), 0),
    ("eight days before", PAID, back(time="01-18 10:06:00"), 0),
    ("after the row", _row("01-12 10:00:00", "出", "20.00", "85.00", B, S(2)), back(), 0),
    ("another party", PAID, back(other=C), 1),
    ("no word of a reversal", PAID, back("第三季度货单"), 0),
])
def test_only_a_payment_that_may_be_the_one_is_asked_about(client, make_case, why, paid, row, dots):
    assert counted(client, make_case, a=[OPEN, paid], b=[row])[1] == dots


def test_the_banks_word_alone_still_takes_the_payment_of_another_file_back(client, make_case):
    assert counted(client, make_case, a=[OPEN, PAID], b=[back("冲正"), LATER]) == (0, 0)


def test_the_question_names_the_file_and_leaves_with_it(client, make_case):
    from app import case_reversals, db
    cid = make_case("留下的问题")
    _load(client, cid, a=[OPEN, PAID], b=[back(), LATER])
    [row] = db.q_raw("select flow_id,role,paired from case_reversals where case_id=?", [cid])
    assert (row["role"], row["paired"]) == ("worded_beside", False)
    assert "第 3 行金额相同" in case_reversals.note(cid, row["flow_id"])
    first = next(batch for batch in client.get("/api/batches", params={"case_id": cid}).json() if "a" in batch["filename"].split(".")[0])
    assert client.delete(f"/api/batches/{first['id']}", params={"case_id": cid}).status_code == 200
    assert not db.q_raw("select 1 from case_reversals where case_id=?", [cid]) and _dots(client, cid) == 0
