"""The other party an original writes in a column the import did not map: a complete number, a complete company name or
both, filling the whole cell.

The heading says whose the column is, and the cell must say nothing else but, at most, whom the money went to or came
from, in words that fit the way of the row. Anything more ("由…代办", "原收款户…已停用", "…门店消费", two names) may
name somebody else, and a person's or a shortened name does not show that it is complete: those stay open. A refusal
costs a question; a wrong party would be a wrong finding, so whatever a name could hide a word in is refused too."""
import re
from typing import NamedTuple
import unicodedata

from . import counterparty_numbers

_PAYEE = "收款|受款|收方|收票|受益|汇入|转入|payee|receiver|recipient|benefici|transferee|creditor"
_PAYER = "付款|来款|付方|出票|汇出|转出|payer|payor|remit|sender|originator|transferor|debtor"
# A heading of the other end whichever way the money went, or one that states the way.
_OTHER = re.compile("对方|对手|对端|往来|来往|交易方|交易对象|counterpart|opponent|otherparty")
_HEADED = {"out": re.compile(_PAYEE), "in": re.compile(_PAYER)}
# Written by either party as it likes, or no holder: a lead, never an identity.
_NOT_HOLDER = re.compile("备注|附言|用途|摘要|留言|标识|标志|类型|类别|渠道|方式|商户|开户行|银行|网点|机构|地区|地址|证件|电话|手机"
                         "|remark|memo|note|purpose|narrat|summary|merchant|bank|phone|address")
_LABEL = "(?:户名|名称|全称|账号|账户|户号|卡号|账户名称)?"
_WORDS = {"out": f"转账给|转给|转至|转入|汇给|汇至|汇往|汇入|款入|付给|支付给|支付至|付至|(?:收款|受款)(?:方|人|单位|账号|账户|卡号)?{_LABEL}|收方{_LABEL}",
          "in": f"转自|汇自|来自|收自|(?:付款|来款|汇款)(?:方|人|单位|账号|账户|卡号)?{_LABEL}|付方{_LABEL}"}
_NEUTRAL = "(?:对方|对手)?(?:户名|名称|全称|账号|账户|户号|卡号)|对方|对手"
_SUFFIX = r"(?:有限责任公司|股份有限公司|有限公司|\((?:有限合伙|普通合伙|特殊普通合伙)\))"
_NAME = rf"[一-鿿A-Za-z][一-鿿A-Za-z0-9()·&]{{1,38}}?{_SUFFIX}"
_NUMBER = r"[0-9](?:[0-9 -]{6,30}[0-9])"
# A name in which one of these stands could be a sentence about somebody ("代…", "退…", "货款…"), not a name.
_SENTENCE = re.compile("[给付收代替由转汇退还欠非不原已至向从与或及为因按应请将把被款费租借贷寄存取垫帮托]|经手|经办|经由|定金|押金|保证金|合同|订单|单号|项目|户主|户名|名称|单位|客户|公司名|[账帐号]|见证|担保|介绍|联系")


class Party(NamedTuple):
    """What the cell writes: the number as written, or None, and the company name, or None."""
    number: str | None
    name: str | None


def _narrow(text):
    return unicodedata.normalize("NFKC", text or "").strip()


def headed(heading, way):
    """Whether the column is headed as the other end of a row going ``way`` ("in"/"out")."""
    heading = re.sub("收付款|收付", "交易方", "".join(_narrow(heading).split()).casefold())
    if _NOT_HOLDER.search(heading) or re.search("本方|本人|本端|本行|我方|我行|己方|查询", heading):
        return False
    other = _HEADED["in" if way == "out" else "out"]
    return not other.search(heading) and bool(_OTHER.search(heading) or _HEADED[way].search(heading))


def read(heading, value, way):
    """The party this cell names by itself, or None."""
    text = _narrow(value)
    if not headed(heading, way) or not text:
        return None
    if way == "in" and (whole := re.fullmatch("由(.+?)(?:汇|转|付)(?:入|来)", text)):
        text = whole[1].strip()  # "由…汇入" stands around the party instead of before it.
    found = re.fullmatch(
        rf"(?:(?:{_WORDS[way]}|{_NEUTRAL})\s*:?\s*)?(?:(?P<a>{_NAME})(?:\s*[,;/:(]?\s*(?:{_NEUTRAL})?\s*:?\s*(?P<b>{_NUMBER})\s*\)?)?"
        rf"|(?P<c>{_NUMBER})(?:\s*[,;/:(]?\s*(?:{_NEUTRAL})?\s*:?\s*(?P<d>{_NAME})\s*\)?)?)", text)
    if not found:
        return None
    name, number = found["a"] or found["d"], found["b"] or found["c"]
    if name and (_SENTENCE.search(name) or len(re.findall("公司|合伙", name)) > 1 or name.count("(") != name.count(")")
                 or counterparty_numbers.runs(name)):
        return None
    if number and (len(counterparty_numbers.runs(number)) != 1 or counterparty_numbers.multiple_accounts(number)):
        return None
    return Party(number, name)
