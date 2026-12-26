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

# A heading counts only where it is made of nothing but these: whose the column is, and what of them it holds. Any
# other word ("代理", "经办", "原", "担保", "编号") may make it somebody else's, or another kind of number.
_HOLDS = ("(?:方|人|单位|对象|公司|户|户名|名|名称|全称|姓名|信息|资料|说明|账号|账户|账卡号|账号卡号|卡号|户号|账户名|账户名称|账户信息|及|和|与)*")
_THEIRS = {"": "(?:交易)?(?:对方|对手|对端)|往来|来往|交易方|交易对象|收付款|收付", "out": "收款|受款|收方|受益|汇入|转入", "in": "付款|来款|付方|汇出|转出"}
_ENGLISH = {"": "counterpart(?:y|ies)?|opponent|otherparty", "out": "payee|receiver|recipient|beneficiary|transferee|creditor",
            "in": "payer|payor|remitter|sender|originator|transferor|debtor"}
_HEADED = {way: re.compile(f"(?:{_THEIRS['']}|{_THEIRS[way]}){_HOLDS}|(?:{_ENGLISH['']}|{_ENGLISH[way]})(?:account|acct|name|number|no|info|information|details)*")
           for way in ("in", "out")}
_LABEL = "(?:户名|名称|全称|账号|账户|户号|卡号|账户名称)?"
_WORDS = {"out": f"转账给|转给|转至|转入|汇给|汇至|汇往|汇入|款入|付给|支付给|支付至|付至|(?:收款|受款)(?:方|人|单位|账号|账户|卡号)?{_LABEL}|收方{_LABEL}",
          "in": f"转自|汇自|来自|收自|(?:付款|来款|汇款)(?:方|人|单位|账号|账户|卡号)?{_LABEL}|付方{_LABEL}"}
_NEUTRAL = "(?:对方|对手)?(?:户名|名称|全称|账号|账户|户号|卡号)|对方|对手"
_SUFFIX = r"(?:有限责任公司|股份有限公司|有限公司|\((?:有限合伙|普通合伙|特殊普通合伙)\))"
_NAME = rf"[一-鿿A-Za-z][一-鿿A-Za-z0-9()·&]{{1,38}}?{_SUFFIX}"
_NUMBER = r"[0-9](?:[0-9 -]{6,30}[0-9])"
# A name in which one of these stands could be a sentence about somebody ("代…", "退…", "货款…"), not a name.
_SENTENCE = re.compile("[给付收代替由转汇退还欠非不原已至向从与或及为因按应请将把被款费租借贷寄存取垫帮托]|经手|经办|经由|定金|押金|保证金|合同|订单|单号|项目|户主|户名|名称|单位|客户|公司名|[账帐号]|见证|担保|介绍|联系")


# Somebody the money only passed, whose name is an earlier one, or who stands behind the party; no name begins so either.
_ANOTHER = re.compile("居间|中介|挂靠|平台|指定|曾用|更名|改名|法人|股东|控制|老板|工资|利息|通过|清算|结算|保理|人力资源|劳务|银行|信托|某|^(?:经|前|旧|同|即|via)", re.I)
_TRADE = re.compile("贸易|商贸|科技|实业|工程|建筑|材料|物流|运输|投资|管理|咨询|服务|发展|集团|控股|餐饮|文化|传媒|电子|网络|信息|技术|设备|制造")
# A telephone, a bank's own number, a number that begins with a day: accounts only where the original says so.
_OTHER_NUMBER = re.compile("1[3-9][0-9]{9}|[48]00[0-9]{7}|0[0-9]{9,11}|[0-9]{12}|(?:19|20)[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])[0-9]*")
_NUMBERED = re.compile("账号|账户|卡号|户号|账卡|account|acct")


# A name stands complete in a text only where the text itself shows both its ends: a mark or the edge of the cell. "收获农资
# 有限公司" may be 收 and a name or a name that begins so, "来自贡盐业有限公司" 来自 or 自贡, "…有限公司第二分公司" is more than its
# first half; no list of words can tell. A space is no mark: a line break may stand inside a name.
_MARKS = ",。、;:|"
# At the edge too the first word may be the sentence's: what was done, whose part somebody has, what did not come about.
_NOT_FIRST = re.compile("[(款付汇转交结缴收领支给予由向应为系至到往从自来与和及代替经按因受帮请再即是均现本该此其]|全部|"
                        "[甲乙丙丁买卖供需收付发出承租对]方|(?:厂|商|买|卖|店|上|下)家|(?:业|货|店|雇|户)主|房东|[房租乘]客|(?:客|商|用)户|对手|[上下]游|"
                        "(?:供应|[总分]?承包|分包|开发|经销|代理|制造|服务|运营)商|厂商|(?:合作|施工|发包|承包|出租|承租|委托|第三)方|(?:债权|债务|委托|申请|受益|联系)人|"
                        "工人|员工|职工|会计|出纳|老板|经理|[另第][一二三四五六七八九十]|[0-9一二三四五六七八九十两]+个?[月年期季日号]|[本上下当今去][月年期季]|"
                        "撤销|作废|取消|拒绝|停止|暂停|暂缓|禁止|否认|待|催|通知|须|责令|计划|若|如果|据|谎|假|冒|仿冒|伪造|盗用|挂名|化名|未|没|无(?!锡)|非|除|疑|另")


def whole(text, start, end):
    """Whether the name at ``start:end`` of this NFKC text begins and ends where the text shows it: the one test for every
    name taken from a text, by rule or for a question."""
    before, after = text[:start].rstrip(), text[end:].lstrip()
    in_brackets = before.endswith("(") and after.startswith(")")
    return (not _NOT_FIRST.match(text, start)
            and (not before or before[-1] in _MARKS or in_brackets)
            and (not after or after[0] in _MARKS or in_brackets or bool(re.match(rf"[(/]?\s*{_NUMBER}|\((?:个人|本人)\)", after))))


class Party(NamedTuple):
    """What the cell writes: the number as written, or None, and the company name, or None."""
    number: str | None
    name: str | None


def _narrow(text):
    return unicodedata.normalize("NFKC", text or "").strip()


def headed(heading, way):
    """Whether the column is headed as the other end of a row going ``way`` ("in"/"out"), and as nothing else."""
    return bool(_HEADED[way].fullmatch(_plain(heading)))


def _plain(heading):
    return re.sub(r"[\W_]+", "", _narrow(heading)).casefold().replace("帐", "账")


def may_be_another(name):
    """Whether a name says that it may be somebody other than the party."""
    return bool(_ANOTHER.search(_narrow(name)))


def is_name(name):
    """Whether the text can be one complete company name and nothing besides."""
    return not (_SENTENCE.search(name) or may_be_another(name) or len(_TRADE.sub("", re.sub(_SUFFIX, "", name))) < 2
                or len(re.findall("公司|合伙", name)) > 1 or name.count("(") != name.count(")") or counterparty_numbers.runs(name))


def is_other_number(heading, before, number):
    """Whether a number is shaped as a telephone, a bank's own or a dated one, and nothing calls it an account."""
    return bool(_OTHER_NUMBER.fullmatch(re.sub("[ -]", "", _narrow(number))) and not _NUMBERED.search(_plain(heading + before)))


def read(heading, value, way):
    """The party this cell names by itself, or None."""
    text = _narrow(value)
    if not headed(heading, way) or not text:
        return None
    if way == "in" and (inside := re.fullmatch(f"由({_NUMBER})(?:汇|转|付)(?:入|来)", text)):
        text = inside[1]  # A number shows its own ends; a name between two words does not.
    found = re.fullmatch(
        rf"(?:(?:{_WORDS[way]}|{_NEUTRAL})\s*:?\s*)?(?:(?P<a>{_NAME})(?:\s*[,;/:(]?\s*(?:{_NEUTRAL})?\s*:?\s*(?P<b>{_NUMBER})\s*\)?)?"
        rf"|(?P<c>{_NUMBER})(?:\s*[,;/:(]?\s*(?:{_NEUTRAL})?\s*:?\s*(?P<d>{_NAME})\s*\)?)?)", text)
    if not found:
        return None
    name, number = found["a"] or found["d"], found["b"] or found["c"]
    if name and not (is_name(name) and whole(text, *found.span("a" if found["a"] else "d"))):
        return None
    if number and is_other_number(heading, text[:found.start("b" if found["b"] else "c")], number):
        return None
    if number and (len(counterparty_numbers.runs(number)) != 1 or counterparty_numbers.multiple_accounts(number)):
        return None
    return Party(number, name)
