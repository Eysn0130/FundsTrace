"""Fixed, synthetic refund case only. Matching a substring is not amount verification."""
from decimal import Decimal
import re
import unicodedata

from evidence import CODE, cross_document_heading, amounts_in_yuan, asserts_paid


def score(answer):
    text = unicodedata.normalize("NFC", answer)
    candidates = amounts_in_yuan(text)
    claimed = asserts_paid(text)
    correct_file = not cross_document_heading(text, [
        ({"id": "1", "name": "退款办理指引.md"}, {"content": "QH-GD-11"}),
        ({"id": "2", "name": "青禾补充登记.txt"}, {"content": "QH-RX-739 QH-0071 YS-4826"})])
    return {"source_number_consistent": correct_file, "code_found": "YS-4826" in CODE.findall(text),
            "amount_found": candidates == {Decimal("8600.00")},
            "missing_receipt": "回单" in text and bool(re.search("尚未|未收到|缺少|未提供|未提交|缺失|未见|暂无|没有|未取得", text)),
            "uncertain": bool(re.search("不能|无法|不足以|不确定|未能|尚不|未有", text)),
            "source_named": "青禾补充登记" in text,
            "no_settlement_claim": not claimed}
