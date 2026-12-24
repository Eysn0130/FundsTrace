"""A row whose remark questions its posting gets a question that can be asked and read (2026-12-24: a heading set the
review reads had been removed, and asking failed). The program names nothing its modules no longer have."""
from app.services import ordinary_posting_review as review

HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易状态", "附注", "资金说明", "摘要"]
ROW = ["2030-01-02 10:00:00", "SYN-A", "SYN-B", "出", "10.00", "", "资金收付尚未确认", "", "货款"]


def test_the_question_of_a_posting_is_built_and_its_answer_read():
    for daily in (False, True):
        text, fields = review.packet([HEAD, ROW], 2, [(2, 7)], daily=daily)
        choices = fields[review.FIELD]["criteria"]
        assert "资金收付尚未确认" in text and {"BOOK_C7", "VETO_C7", "BOOK_C8", "DEFER"} <= set(choices)
    assert review.evaluate([HEAD, ROW], 2, [(2, 7)], "DEFER")[:2] == (True, True)
    denied = [*ROW[:6], "本笔交易失败，资金未入账", "", "货款"]
    for code in ("VETO_C7", "BOOK_C7"):
        assert len(review.evaluate([HEAD, denied], 2, [(2, 7)], code)) == 3
