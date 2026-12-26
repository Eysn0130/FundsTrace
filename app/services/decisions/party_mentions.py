"""Where a sentence in the other party's column names somebody: the candidates a question may mark, each a span of the
cell as written. Finding one says nothing about its part in the payment; what cannot be cut out cleanly is not asked."""
import re
from typing import NamedTuple
import unicodedata

from . import counterparty_numbers, party_text

_SUFFIX = "(?:股份有限公司|有限责任公司|有限公司|（(?:有限|普通|特殊普通)合伙）|\\((?:有限|普通|特殊普通)合伙\\))"
_COMPANY = re.compile(f"[一-鿿A-Za-z0-9（）()·&]{{2,60}}?{_SUFFIX}")
# What a sentence says before it comes to a name: whom, on whose behalf, for what.
_MONEY = "(?:货|运|租|房|工程|设备|材料|劳务|服务|加工|咨询|装修|维修|广告|物流)?(?:款项?|费用?|租?金|尾款|余款|定金|押金)"
_PAPER = "(?:合同|协议|订单|单号|发票|项目|编号)(?:编?号)?[:：]?[A-Za-z0-9-]{4,30}(?:项下|号)?"
_LEAD = re.compile(f"(?:{_PAPER}|{_MONEY}|尾款|原订|原定|原先?|有人|收款人|付款人|经办人|本人|本次|本笔|该笔|此笔|这笔|已经?|均|现|全部|直接|统一|"
                   "(?:支付|缴纳|[付汇转交结缴])[予于往]|转账给|转给|转至|转交给?|结给|结至|结付给?|汇给|汇至|付给|支付给|支付至|交给|退还?给?|来自|收自|转自|汇自|"
                   "再|到|向|应|由|代|替|给|为|自|从|至|与|和|经|按|因|受|帮|请|是|系|即|付|收)+")
_SURNAME = party_text.SURNAME
# What a sentence says right after a person's name.
_AFTER = re.compile(_MONEY + "|$|[，。、；：！？,.;:!?\\s（()）/|—-]|已|按|应|因|向|由|给|代|替|为|与|和|本人|个人|本户|确认|要求|收|付|转|垫|欠|退|领|交|汇|提|预|所|的|"
                    "先生|女士|同志|名下|处|支|来|自|将|于|再|结|在|报|经|取|另|打|划|汇|开")
# Words that begin like a surname.
_NO_NAME = re.compile("[款金费]$|^付[清款货运设租材工劳服加给出讫现至]|^别[家人处]|[款票]人$|^应[付收]|^付的|^支[付出取]|^单位|^水电|^劳务|^安装|^施工|^利息")
_SEPARATORS = re.compile("[，。、；：！？,.;:!?\\s/|—“”\"']+")


# Somebody stands between, or the payment went another way than first meant: no name in such a cell is asked about.
_BETWEEN = re.compile("见证|担保|介绍|联系人|报备|备案|经手|经办|转交|转付|代收|代付|代缴|代扣|代办|代理|代领|委托|垫|改付|改由|改汇|另付|另行|再到"
                      "|他方|别家|别人|他人|第三方|取消|退货|退出|退款|退回|冲正|撤销|作废|欠|原订|原定|原收款|原付款|停用|注销"
                      "|居间|中介|中间人|牵线|授权|指示|指定|安排|让|帮忙|过手|受托|本应|本该|先付|后转|再转|转到|未收|没收|没有收|拒收|暂收|尚未|未付|没付|误|冒充|疑似|[不勿别]付")
# An organisation the cutting does not know by its ending: whoever is named beside it may not be the only one.
_ORGANISED = re.compile("店|厂|经营部|门市|中心|合作社|事务所|商行|超市|工作室|学校|医院|公司|集团|银行|支行|分行|餐厅|农场|基地|协会|委员会|政府")
# No name ends so: the word belongs to what the sentence says next ("张三未收到").
_NOT_LAST = re.compile("[未没拒暂不无仍还尚已曾能可会让使叫被把将说称安授误刚也签实先后又都现原全正只共今亲等妻夫儿子女父母兄弟姐妹哥嫂媳婿侄叔舅姨姑孙家"
                       "找是在有要去到来进出入收付给退转汇交领拿取借欠还代替帮托请约跟同和与及或且并就才再另其该此本每各均皆总计约即便则因故为由从自向对于之者的地得了着过吗呢"
                       "催补多少几次笔月日年元账款钱货单户行店厂处所存提兑刷扫打划缴结清核查确承经办理做买卖租住送接发寄开写认知告问答应该需须想愿肯敢好]$")
_NOT_INSIDE = re.compile("打到|打给|打入|误|冒充|疑似|安排|让|指示|授权|要求|确认|的|找|是|^进")
# A person of the company, not the company: "…公司的张三", "…公司会计张三".
_OF_COMPANY = re.compile(f"^的(?:{_SURNAME})[一-鿿]|会计|出纳|财务|老板|经理|员工|业务员|司机|股东|法人|负责人")
_FOR = re.compile("(?:代|替|代表|经|经由|通过)$")


def between(value, mention, found):
    """Whether the cell holds one of the listed words for a payment somebody handles for another, or one that did not
    come about so, or an organisation besides those ``found``. That it holds none proves nothing of the sentence."""
    text = unicodedata.normalize("NFKC", value)
    # A number beside a name must not hide what stands before or after both.
    before, after = _without(text, found, 0, mention.start), _without(text, found, mention.end, len(text))
    if mention.kind == "company" and _OF_COMPANY.search(after):
        return True
    said = before + "\n" + after
    return bool(_BETWEEN.search(said) or _ORGANISED.search(said) or _FOR.search(before))


def _without(text, found, low, high):
    """This part of the text without the names and numbers found there, and the signs and spaces around it."""
    kept, at = "", low
    for item in sorted(found, key=lambda item: item.start):
        if low <= item.start and item.end <= high:
            kept, at = kept + text[at:max(at, item.start)] + " ", max(at, item.end)
    return re.sub("^[\\W_]+|[\\W_]+$", "", kept + text[at:high])


class Mention(NamedTuple):
    kind: str  # "number", "company" or "person"
    start: int
    end: int


# Money of a company that somebody else receives as often as the company: its people's wages, the rent of its rooms, the
# freight of its goods, a deposit it owes.
_NOT_ITS_OWN = re.compile("工资|薪|奖金|报酬|佣金|提成|补贴|利息|租|运费|运输|物流|水费|电费|水电|燃气|押金|保证金|劳务|搬运|装卸|仓储|物业|保洁")


def is_placed(value, mention):
    """Whether the cell itself shows that what is marked is one party's whole name. A person is called one in the cell: a
    heading does not make "水泥，货款" or "温州，货款" a person. Before a company something ends at a mark: at the edge of the
    cell a remark may have grown together with the name. A number is what it is."""
    text = unicodedata.normalize("NFKC", value)
    before, after = text[:mention.start].rstrip(" ("), text[mention.end:]
    if mention.kind == "person":
        return bool(re.search("(?:人|户名|姓名) *: *$", before) or re.match(r" *\((?:个人|本人)\)", after))
    return mention.kind == "number" or bool(before) and not _NOT_ITS_OWN.search(before + "\n" + after)


def mentions(value):
    """Every complete number, company name and person's name the cell writes, in its order; None where the text
    cannot be cut by position (a sign that stands for several)."""
    value = value or ""
    if len(unicodedata.normalize("NFKC", value)) != len(value):
        return None
    text = unicodedata.normalize("NFKC", value)
    found = [Mention("number", start, end) for start, end in _numbers(text)]
    taken = []
    for match in _COMPANY.finditer(text):
        start = match.start()
        if taken:
            start = max(start, taken[-1][1])
        start += len(lead[0]) if (lead := _LEAD.match(text, start, match.end() - 4)) else 0
        name = text[start:match.end()]
        if len(re.sub(_SUFFIX, "", name)) >= 2 and name.count("(") == name.count(")"):
            if _NOT_INSIDE.search(name) or not party_text.is_name(name):
                return []  # Where the name begins is not certain.
            taken.append((start, match.end()))
            found.append(Mention("company", start, match.end()))
    for low, high in _between(text, taken):
        found += [Mention("person", low + start, low + end) for start, end in _people(text[low:high], text[high:high + 1])]
    # One name whose ends the text does not show, and nothing is certain about the others beside it either.
    if any(not (party_text.is_one_number(text[item.start:item.end]) if item.kind == "number"
                else party_text.whole(text, item.start, item.end, item.kind == "company")) for item in found):
        return []
    return sorted(found, key=lambda item: (item.start, item.end))


# Not a part of a masked number, an amount or the number of a paper.
_WHOLE_NUMBER = r"(?<![0-9A-Za-z*×•_#])(?<![0-9][ -])(?<![A-Za-z]-)(?<![0-9][.,/])[0-9](?:[0-9 -]{6,30}[0-9])(?![0-9A-Za-z*×•_]|[.,/-][0-9A-Za-z]| *[*×•]|[ -]*[0-9])"


# What stands beside a number that is none of an account: a paper's, or an amount. A short one may be either whatever
# stands there, so it has to be called an account.
_NO_ACCOUNT_BEFORE = re.compile(f"(?:合同|协议|订单|单|票据?|凭证|收据|项目|(?<![账帐卡户])编?号|第|共|计|人民币|[¥$￥]|{_MONEY})[编号码为 :(]*$")
_NO_ACCOUNT_AFTER = re.compile(" *(?:[元万亿角分号笔份个件吨]|圆|块|%|人民币)")
_ACCOUNT_BEFORE = re.compile("(?:[账帐卡户]号|[账帐]户)[ :(]*$")


def _numbers(text):
    return [match.span() for match in re.finditer(_WHOLE_NUMBER, text) if len(counterparty_numbers.runs(match[0])) == 1
            and (sum(map(str.isdigit, match[0])) > 11 or _ACCOUNT_BEFORE.search(text[:match.start()]))
            and not _NO_ACCOUNT_BEFORE.search(text[:match.start()]) and not _NO_ACCOUNT_AFTER.match(text, match.end())]


def _between(text, taken):
    at = 0
    for start, end in [*taken, (len(text), len(text))]:
        if at < start:
            yield at, start
        at = end


def _people(text, following):
    """Persons' names at the start of a clause or after its lead. Two and three signs may both be read: both are given."""
    at = 0
    for piece in [*_SEPARATORS.finditer(text), None]:
        clause_end = piece.start() if piece else len(text)
        clause, base = text[at:clause_end], at
        places = {0} | {match.end() for match in _LEAD.finditer(clause)}
        for start in sorted(places):
            surname = re.match(_SURNAME, clause[start:])
            for size in (1, 2) if surname else ():
                end = start + surname.end() + size
                if end <= len(clause) and re.fullmatch("[一-鿿]+", clause[start:end]) and not _NO_NAME.search(
                        clause[start:end]) and not _NOT_LAST.search(clause[start:end]) and not (
                        # "张三速收": the last sign may belong to the verb.
                        size == 2 and clause[end:end + 1] in {"收", "付"}) and _AFTER.match(clause[end:] or (
                        text[clause_end:clause_end + 1] or following)):
                    yield base + start, base + end
        at = piece.end() if piece else len(text)
