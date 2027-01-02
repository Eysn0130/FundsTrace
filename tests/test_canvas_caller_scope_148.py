"""A question names an account independently of a document or older answer."""
import re

from app.services import canvas_library
from test_canvas_query import desktop  # noqa: F401
from test_canvas_selection_91 import statement, shown
from test_canvas_scoped_sources_104 import TEN, NINETY, OTHER, PAYER, PAYEE, NUMBER, collision, exported
from test_cross_source_support import register


def test_library_numbers_respect_explicit_role():
    text = "收款账号为“SYN-041”，对照合同 SYN-042，流水号 SYN-210"
    assert canvas_library.contracts(text) == ["SYN-042"]
    assert canvas_library.contracts("账号 SYN-041，对照合同 SYN-041") == ["SYN-041"]


def test_conditional_question_cannot_add_a_document_search(client, make_case, desktop):
    case = make_case("Synthetic conditional account")
    card = "SYN-041"
    third = statement(card, "70.00", card, 3).decode().replace(PAYEE, OTHER)
    register(client, case, ("records.csv", collision(card) + third.split("\n", 1)[1].encode()))
    said = shown(client, desktop, case, "不含账号 SYN-041，其余的付款有几笔？", extra={"payer": "本方"})
    assert re.findall(r"ftrow:(\d+)", said) == ["2", "3"], said
    assert "160.00" in said and "合同" not in said and "知识库" not in said, said
    said = shown(client, desktop, case, "收款账号:SYN-041，超过 20 元的有几笔？", extra={"payee": card, "over": "20"})
    assert "没有查到符合条件的流水" in said and "ftrow:" not in said and "合同" not in said and "知识库" not in said, said
    assert "金额超过 20" in said and "没有用作查询条件" not in said, said


def test_omitted_card_must_enter_endpoint_check(client, make_case, desktop):
    case = make_case("Synthetic ambiguous explicit card")
    card = "6222000000000042"
    for name, row, account in (("one.csv", TEN, PAYER), ("two.csv", NINETY, OTHER)):
        data = row.decode().replace("本方账号,", "本方账号,本方卡号,").replace(PAYER, f"{account},{card}")
        register(client, case, (name, data.encode()))
    words = f"查流水号 SYN-210，付款卡号 {card}"
    ambiguous = exported(client, desktop, case, words, trade_no=NUMBER, payer=card)
    assert "多个账户" in ambiguous["refused"] and "rows" not in ambiguous
    scoped = exported(client, desktop, case, words, trade_no=NUMBER, file="one.csv")
    assert [(r[2],r[6]) for r in scoped["rows"]] == [(PAYER,"10.00")], scoped
    selected = exported(client, desktop, case, words, trade_no=NUMBER)
    assert "多个账户" in selected.get("refused","") and "rows" not in selected and not selected.get("empty"), selected


def test_missing_account_does_not_inherit_a_prior_name_note(client, make_case, desktop):
    from test_canvas_confirmed import office
    case = make_case("Synthetic name cache")
    first = TEN.decode().replace(PAYEE, OTHER).replace("合成乙", "合成商户SYN-041号")
    second = NINETY.decode().replace(PAYEE,OTHER).replace("合成乙","其他合成商户")
    register(client, case, ("names.csv",(first+second.split("\n",1)[1]).encode()))
    names = office(client,desktop,case,payee="SYN-041")
    assert [row[6] for row in names["rows"]] == ["10.00"]
    answer = shown(client, desktop, case, "付给账号 SYN-041 的有几笔？", extra={"payee": "SYN-041"})
    assert "没有查到符合条件的流水" in answer and "ftrow:" not in answer
    assert "90.00" not in answer and "10.00" not in answer and "用的账号" not in answer, answer
