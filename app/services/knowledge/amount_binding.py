"""Bind a monetary assertion to a record before comparing any values."""
from decimal import Decimal, localcontext
from html import unescape
import operator
import re
from typing import NamedTuple
import unicodedata


CODE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z]{2,}(?:-[A-Za-z0-9]+)*-\d{2,}(?![A-Za-z0-9_-])")


def visible_text(text):
    """Read inline emphasis without changing identifier spelling or the stored source offsets."""
    text = re.sub(r"</?(?:em|strong|i|b|code)>", "", unescape(text), flags=re.I)
    text = re.sub(r"\[([^\[\]\r\n]+)\]\([^()\r\n]*\)", r"\1", text)
    text = re.sub(r"(\*{1,3}|\x60{1,3})(?!\s)([^\x60*\r\n]+?)\1", r"\2", text)
    return re.sub(r"(?<![A-Za-z0-9_])(_{1,3})([^_\r\n]+?)\1(?![A-Za-z0-9_])", r"\2", text)


class Subject(NamedTuple):
    kind: str
    number: str

    def matches(self, other):
        if not self.number or (self.kind and other.kind and self.kind != other.kind):
            return False
        # Only the original CODE format has a case-insensitive query and
        # unique-spelling check in verified_answer. Never fold other ID fields.
        return self.number == other.number or (
            bool(CODE.fullmatch(self.number)) and self.number.casefold() == other.number.casefold())


def same_subject(wanted, found):
    return len(wanted) == len(found) == 1 and next(iter(wanted)).matches(next(iter(found)))


class Fact(NamedTuple):
    owners: frozenset[Subject]
    role: str
    currency: str | None
    value: Decimal | None
    uncertain: bool
    parties: frozenset[tuple[str, str]] = frozenset()
    revision: str = ""
    comparison: str = ""
    completed: bool = False
    when: str = ""
    allocation: str = ""


# Labelled fields can contain purely numeric IDs. Keep their original spelling
# and offsets. A date, amount or the numeric suffix of a longer ID is not an ID.
_LABEL = (r"(?P<kind>合同|协议|订单|登记(?=[ \t]*(?:编[号码]|号))|流水(?=号)|单据)"
          r"(?:[ \t　]*(?:编号|编码|号码?|ID))?|编号|单号|文号")
_CHINESE = r"(?:(?!合同|协议|订单|编号)[\u4e00-\u9fff]){0,10}第[〇零一二三四五六七八九十百千万两0-9]+号"
_ID = r"[A-Za-z0-9]+(?:[-_./#\u2010-\u2015][A-Za-z0-9]+)*"
_KEY = rf"(?:{_CHINESE}|{_ID}|[甲乙丙丁戊己庚辛壬癸])(?=$|[\s，,。；;！!？?：:=、（）()|\u4e00-\u9fff])"
_RECORD = re.compile(
    rf"(?P<label>{_LABEL})[ \t　:：为是]*(?P<key>{_KEY})?"
    rf"|(?<![A-Za-z0-9_./#-])(?P<leading>{_KEY})[ \t　]*号?[ \t　]*的?[ \t　]*(?P<ending>合同|协议|订单)"
    rf"|(?:[、与及和或]|以及|或者|连同|加上|[+＋])[ \t]*(?P<additional>{_KEY})"
    rf"|(?<![A-Za-z0-9_-])(?P<bare>[A-Za-z](?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]*|{_CHINESE})(?![A-Za-z0-9_-])"
    r"|(?:^|(?<=[，,；;。\n])|请问)[ \t]*(?P<short>\d+|[A-Za-z])"
    r"(?=[ \t　]*(?:$|[，,]?[ \t　]*的?\s*(?:金额|余额|支付|退款|到账|转入|转出|开票|实收|总额"
    r"|(?:是否|已经?|尚未|未)?(?:审批|批准|到账|入账|收款|付款?|签署|签订|[在于][^，,。；;\n]{0,32}签[署订]))))"
)

# Match the carrier prefix even on a single-cell row. The worksheet reader
# permits up to 100 columns (CV) and 500 rows.
_CELL = re.compile(r"(?:^| \| )(?:(?:[A-Z]|[AB][A-Z]|C[A-V])(?:[1-9]\d?|[1-4]\d\d|500)|第 [1-9]\d* 列)　", re.M)


def mentions(text):
    """Skip physical coordinates once, preserving offsets in the original."""
    start = 0
    for marker in _CELL.finditer(text):
        yield from _mentions(text[start:marker.start()], start)
        start = marker.end()
    yield from _mentions(text[start:], start)


def _mentions(text, offset=0, *, phrases=False):
    """Yield (start, end, subject). An unresolved label must still end the previous record."""
    previous_end, previous_kind = -1, ""
    for m in _RECORD.finditer(text):
        kind = m["kind"] or ""
        if m["label"]:
            if not m["key"]:
                field = text[m.end():m.end()+4]
                generic = (re.match(r"的?(?:金额|价款|余额|款|支付|退款|到账)", field)
                           or (m["label"] == kind and re.match(r"的?总额", field)))
                # A qualified but unresolved record ("另一份合同金额",
                # "B 号补充合同金额") cannot inherit the preceding record.
                prefix = text[max(0, previous_end):m.start()].strip()
                if not generic or not re.fullmatch(r"(?:的|该|本|[，,：:\s])*", prefix):
                    yield offset + m.start(), offset + m.end(), Subject(kind, "")
                continue
            field = "key"
        elif m["leading"]:
            field, kind = "leading", m["ending"]
        elif m["additional"]:
            field = "additional"
            if previous_end < 0 or not _listing_gap(text[previous_end:m.start(field)]):
                continue
            kind = previous_kind
        elif m["bare"]:
            field = "bare"
            if re.fullmatch(r"[A-Za-z]{3}\d+", m[field]) and (
                    m[field][:3].upper() in _UNITS.values() or _PREFIX.search(text, max(0, m.start()-48), m.start())):
                continue
        else:
            field = "short"
        # "合同900元" states a value, whereas "合同001 USD 100" names a record.
        suffix = _SUFFIX.match(text, m.end()) if _NUMBER.fullmatch(m[field]) else None
        if suffix and not re.match(r"\s*[+-]?\d", text[suffix.end():suffix.end()+12]):
            continue
        previous_end, previous_kind = m.end(), kind
        if field != "leading" and (marker := re.match(r"[ \t]*号", text[previous_end:])):
            previous_end += marker.end()
        # Navigation highlights just the identifier. For attribution remove
        # its label too, leaving only the actual gap between two records.
        start, end = (m.start(), previous_end) if phrases else m.span(field)
        if field == "additional":
            start = m.start(field)  # retain the explicit connector in the gap
        yield offset + start, offset + end, Subject(kind, m[field])


def subjects(text):
    return frozenset(owner for _, _, owner in mentions(visible_text(text)))


def _segments(clause):
    """Split before a new record, not at arbitrary numbers within the record."""
    last, owner = 0, None
    for start, end, current in _mentions(clause, phrases=True):
        yield owner, clause[last:start]
        last, owner = end, current
        separator = re.match(r"\s*[:：]\s*", clause[last:])
        if separator:
            last += separator.end()
    yield owner, clause[last:]


_UNITS = {"人民币": "CNY", "元": "CNY", "¥": "CNY", "RMB": "CNY", "美元": "USD", "美金": "USD",
          "港币": "HKD", "港元": "HKD", "欧元": "EUR", "€": "EUR", "英镑": "GBP", "日元": "JPY"}
_CURRENCY = r"人民币|美元|美金|港币|港元|欧元|英镑|日元|[A-Z]{3}|[¥$€£]"
_UNIT = rf"(?:{_CURRENCY}|元)"
# A prefix can give the currency while the suffix gives only the scale.
_SUFFIX = re.compile(rf"\s*(?=[万亿]|{_UNIT})([万亿]?)\s*({_UNIT})?", re.I)
_NUMBER = re.compile(r"(?<![\d.+-])[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\d|[.,]\d)")
_UNITLESS = re.compile(r"\s*[，,]\s*[+-]?\d+(?:\.\d+)?(?=\s*(?:[。；;（(]|$))")
_TOTAL = re.compile(r"合计|共计|共(?!同)|总计|之和|合并")
_GROUP_AMOUNT = re.compile(rf"{_TOTAL.pattern}|总额|总金额|总价")
_EACH = re.compile(r"每一?[份笔项单个]|各|分别")
_LIST_GAP = re.compile(r"(?:\s|[:：、与及和或]|以及|或者|还有|连同|加上|并列|跟|同|[+＋])*")
_NOTE = re.compile(r"[（(]([^()（）]*)[）)]")
_RECORD_STATUS = re.compile(r"\s*[（(]\s*((?:已经?|尚未|未)?(?:签署|签订|批准))\s*[）)]")


def record_statuses(row):
    """A status in a record's own parentheses belongs only to that record."""
    if "(" not in row and "（" not in row:
        return row, ()
    notes, parts = [], []
    start = 0
    for _, end, owner in _mentions(row, phrases=True):
        if note := _RECORD_STATUS.match(row, end):
            notes.append((note[1], frozenset({owner})))
            parts.append(row[start:end])
            start = note.end()
    parts.append(row[start:])
    return " ".join(parts), notes


def _listing_gap(text):
    # Only inspect the outer grammar here. Parenthetical facts remain
    # visible to the amount and outcome readers at their original positions.
    outer = _NOTE.sub("", text)
    if _LIST_GAP.fullmatch(outer) and outer.strip(" \t　:："):
        return True

    def descriptor(match):
        note = match[1]
        if _DOUBT.search(note) or _RELATION.search(note) or re.search(r"签署|签订|批准|履行|金额|价款|\d", note):
            return match[0]
        return ""

    return bool(_LIST_GAP.fullmatch(_NOTE.sub(descriptor, text)))


def _allocation(owners, field):
    """An identical list of IDs does not imply an identical basis for the sum."""
    if len(owners) < 2:
        return ""
    each = bool(_EACH.search(field))
    total = bool(_GROUP_AMOUNT.search(field))
    if each == total:
        return "unknown"
    return "each" if each else "total"


EXTENT = r"全额|全部|足额|悉数|全数|部分|一部分|一半"
WHEN = (r"(?:今天|今日|昨日|昨天|前天|前日|去年|[本上这](?:个?月|周|季度|年度?)"
        r"|(?:\d{2,4}年)?\d{1,2}月\d{1,2}[日号]|\d{4}[-/.]\d{1,2}[-/.]\d{1,2})")


def period(label):
    return {"今天": "今日", "昨天": "昨日", "前天": "前日"}.get(label, label)


PAYMENT_MODIFIER = rf"(?:成功|实际|确认|完成|{EXTENT}|[在于]?{WHEN})"
_CORRECTION = re.compile(r"原金额|更正前|更正后|更正(?:为|成)?")
_RELATION = re.compile(
    r"申请退款|退款申请|申请|登记|到账|入账|未支付|未付款|未付|应当?支付|应付款?|应收款?|支付预付款|支付|退还预付款|返还预付款|预付款"
    r"|偿还(?:借款|贷款)?|归还借款|还款|(?<!退)还给|借给|借出|借入|借款|违约金"
    r"|收到(?=\s*(?:了?[该这此]?笔?(?:预付款|退款|货款|款项|款)(?!申请|通知|回单|凭证|材料|单据|证明|信息)|\d))"
    r"|付款(?!人|方|单位)|已付|实付|尚欠|扣款"
    rf"|退款(?!(?:是否|已经?)?{PAYMENT_MODIFIER}{{0,3}}[到入]账)|退回(?!的?设备)"
    r"|余额|手续费|本金|利息|保证金|约定金额|定金"
    r"|转入|转出|开票|实际收款(?!人|方|单位|账户)|实收|收款(?!人|方|单位|账户)")
_METADATA = re.compile(r"\s*(?:编号|编码|号码?|日期|时间|日)")
_PREFIX = re.compile(rf"(?:({_CURRENCY})|金额|总额|价款|合同款|{_RELATION.pattern}|{_CORRECTION.pattern})[\s:=为是约合计共了]*"
                     rf"(?:\(\s*(?:单位\s*[:=]?\s*)?([万亿]?)\s*({_UNIT})\s*\)[\s:=为是]*)?$", re.I)
_ROLES = {"申请退款": "申请", "退款申请": "申请", "登记": "申请", "入账": "到账",
          "应支付": "应付", "应当支付": "应付", "应付款": "应付", "应收款": "应收",
          "偿还借款": "还款", "偿还贷款": "还款", "归还借款": "还款", "偿还": "还款", "还给": "还款",
          "借给": "借出", "收到": "收款",
          "返还预付款": "退还预付款",
          "付款": "支付", "已付": "支付", "实付": "支付", "退回": "退款",
          "未支付": "未付", "未付款": "未付", "实际收款": "实收"}


def _revision(text):
    marker = _CORRECTION.search(text)
    if not marker:
        return ""
    return "更正前" if marker[0] in ("原金额", "更正前") else "更正后"


_CURRENCY_FIELD = r"(?:币种|货币(?:代码)?)\s*[:=为是]?\s*"
_DENOMINATION = re.compile(rf"{_CURRENCY_FIELD}({_UNIT})(?![A-Z])", re.I)
_AFTER_VALUE = re.compile(rf"\s*(?:\(\s*(?:{_CURRENCY_FIELD})?({_UNIT})\s*\)|({_CURRENCY})(?![A-Z]))", re.I)


def _currency(word):
    return _UNITS.get(word.upper(), word.upper())


def _declared_currencies(text):
    units = set()
    for match in _DENOMINATION.finditer(text):
        units.add(_currency(match[1]))
        if re.match(rf"\s*(?:或|、|/|和|及)\s*{_UNIT}", text[match.end():], re.I):
            units.add(None)
    return units


def _roles(text):
    # A refund date or application ID says nothing about what the next sum measures.
    text = text.replace("帐", "账")
    for match in _RELATION.finditer(text):
        if not _METADATA.match(text, match.end()):
            yield _ROLES.get(match[0], match[0])


def _role(text):
    roles = list(_roles(text))
    return roles[-1] if roles else ""


def _covers_role(observed, requested):
    return observed == requested or (observed == "支付预付款" and requested == "支付")


FAILURE = r"(?:失败|(?:未能?|没有|不)(?:成功|完成)|未遂)"
_DOUBT = re.compile(r"未|不能|是否|无法|并非|不是|不为|不属|没有|否认|无证据|待核|待确认|不确定|不代表|拟|计划|(?<![签履违合])约(?!定金额)|存疑"
                    r"|可能|如果|若|假如"
                    r"|不超过|不低于|不少于|至多|至少|上限|下限|预计|估算|预估|有误")
_QUALIFIER = r"(?:尚|仍)?(?:未经?(?:获|能)?(?:确认|核实|证实)|待核(?:实)?|待确认|存疑|有误|不详)"
RESERVATION = r"(?:的说法|与否)?(?:尚|仍)?(?:未经?(?:获|能)?(?:确认|核实|证实)|待核(?:实)?|待确认|不详|存疑)"
_RESERVED_QUOTE = re.compile(rf'(?:“[^”]*”|‘[^’]*’|「[^」]*」|"[^"]*")\s*[，,]?\s*{RESERVATION}')


def assertion_lines(text):
    """A reserved quotation neither proves its contents nor connects its neighbours."""
    for line in text.splitlines():
        yield from _RESERVED_QUOTE.split(line)


_OUTCOME_TAIL = re.compile(rf"(?:但|却)?(?:{_QUALIFIER}|{FAILURE})\s*[）)]?\s*$")
_ACTION_REFERENCE = re.compile(rf"(?:该|此|这|上述)笔?(支付|付款|退款|入账|到账)\s*({_QUALIFIER}|{FAILURE})")
_NO_VALUE = re.compile(r"(?:未|没有|无法)(?:记载|注明|列明|确认|核实)(?:该)?金额|没有金额|金额(?:未|不详|无记录|待核)"
                       rf"|^\s*{_QUALIFIER}\s*$")


def qualified_outcome(text):
    # A subsequent role label or date does not undo a reservation on
    # the action. Independent actions are split by payment_clauses.
    return any(_OUTCOME_TAIL.search(part) for part in re.split(r"[,，、]", text))

# Compare a bound as a bound, including strictness. A single endpoint is
# never an exact value, even when the digits and denomination are identical.
_COMPARISON = re.compile(
    r"(?P<le>不(?:得)?(?:超[过出]?|逾|高于|大于|多于)|至多|最多|最高|上限|限额|限价|仅限|限于|封顶|≤|<=|以内|以下)"
    r"|(?P<ge>不(?:得)?(?:低于|小于|少于)|至少|最少|最低|下限|≥|>=|以上|起(?:步|算)?)"
    r"|(?P<ne>并?不(?:等于|是|为)|并非|≠|!=)"
    r"|(?P<lt>低于|小于|不足|不到|不满|不及|少于|<)"
    r"|(?P<gt>高于|大于|超[过出]?|多于|不止|>)"
    r"|(?P<near>将近|接近|近)|(?P<approx>大约|约莫|(?<![签履违合])约(?!定)|左右|上下|≈)")


_BOUND_LEAD = re.compile(r"\s*(?:\(\s*)?(?:(?:该|此|这|上述)(?:笔)?(?:金额|款项)?)?(?:仅|只)?(?:是|为|作(?:为)?)?\s*")


def _bound_end(text, marker):
    """Read the whole bound, including adjacent markers such as 最高 + 限额."""
    end = marker.end()
    while following := _COMPARISON.match(text, end):
        if following.lastgroup != marker.lastgroup:
            break
        end = following.end()
    return end


def _bound_clause(text):
    field = text.rstrip(" )")
    first = _COMPARISON.match(field, _BOUND_LEAD.match(field).end())
    if not first:
        return False
    # Bind even incompatible limits so _comparison can flag the conflict.
    end = first.end()
    while marker := _COMPARISON.match(field, end):
        end = marker.end()
    return end == len(field) or field[end:].lstrip().startswith("(")


def _comparison(before, tail):
    prefix = _COMPARISON.search(before)
    lead = _BOUND_LEAD.match(tail)
    suffix = _COMPARISON.match(tail, lead.end())
    if prefix:
        before = before[:prefix.start()] + before[_bound_end(before, prefix):]
    marker = prefix or suffix
    ambiguous = (prefix and ((suffix and prefix.lastgroup != suffix.lastgroup) or _COMPARISON.search(before))
                 or re.search(r"介于|[\d元]\s*[-~—至到与和]\s*$", before)
                 or re.match(r"\s*(?:[-~—至到与和]\s*\d|之间)", tail)
                 or "为限" in tail)
    direction = marker.lastgroup if marker else ""
    if suffix:
        tail = tail[_bound_end(tail, suffix):].lstrip(" )")
        ambiguous = ambiguous or _COMPARISON.match(tail)
    if boundary := re.match(r"\s*\(\s*(不?)含本数\s*\)", tail):
        if boundary[1]:
            direction = {"le": "lt", "ge": "gt"}.get(direction, direction)
            ambiguous = ambiguous or direction not in ("lt", "gt")
        else:
            ambiguous = ambiguous or direction not in ("le", "ge")
        tail = tail[boundary.end():]
    elif "不含本数" in tail or (suffix and tail.startswith("(")):
        ambiguous = True
    return direction, before, tail, bool(ambiguous)


# A payer and a recipient are different fields, regardless of word order.
_NAME = r"[\u4e00-\u9fff]{1,24}?"
_SIDE = r"[甲乙丙丁戊己庚辛壬癸]方?"
_ENTITY = rf"(?:[甲乙丙丁戊己庚辛壬癸][方某]|{_NAME}(?:公司|银行|企业|单位))"
_NEGATION = r"(?:尚未|未[能曾]?|没有|不曾|并非)"
_PAYMENT = (rf"(?:已经?|实际|{_NEGATION}|应当?)?{PAYMENT_MODIFIER}{{0,3}}"
            r"(?:支付|实付|(?<!预)付款?|转入|转出|收到|收款|退还|返还|退款|[到入]账|借[入出款]|还款|偿还|应收)")
_NONPERFORMANCE = re.compile(rf"{_NEGATION}(?={_PAYMENT}|向)|{FAILURE}")
_END_NAME = rf"(?=款项|金额|已|{_PAYMENT}|[\s，,。（(）)\d]|$)"
_LABELLED = rf"(?:实际)?(?P<side>[收付])款(?:人|方|单位)\s*[:：为是]?\s*(?P<name>{_NAME}){_END_NAME}"
_DESTINATION = rf"(?:付给|给|至(?!多|少)|向)\s*(?P<to>{_NAME}){_END_NAME}"
_PARTY = re.compile(
    rf"{_LABELLED}|{_DESTINATION}"
    rf"|(?P<first>{_NAME})(?P<via>借给|还给|[向从给])(?P<second>{_NAME})(?={_PAYMENT}|$)"
    rf"|(?P<actor>{_SIDE})(?=\s*{_PAYMENT})"
    rf"|(?P<subject>{_ENTITY})")
_PARTY_LABEL = r"(?:[收付]款|支付)(?:人|方|单位)"
_NAMED_ROLE = rf"({_NAME})\s*(?:是|为|系)((?:实际)?{_PARTY_LABEL})"
_PARTY_FIELD = rf"(?:实际|最终)?(?:{_PARTY_LABEL}|付给|给|向|至)"
_REFERENCE = r"(?:(?:该笔|这笔|此笔|该|其|上述)(?:款项|付款|支付|钱)?的?|款项)?"
_POSTPOSED = re.compile(rf"(?:由)?(?P<name>{_NAME})(?P<verb>收取|收款|支付|付款)")
_PARTY_CLAUSE = re.compile(rf"[ \t]*{_REFERENCE}(?:{_PARTY_FIELD}|支付给"
                           rf"|(?:{_NAMED_ROLE}|(?:由)?{_NAME}(?:收取|收款))(?=[，,。；;\s]|$))")
_ACTOR = re.compile(rf"^(?:由)?(?P<who>[^，,：:\s]{{1,64}}?)\s*(?={_PAYMENT}|已经?[把将])")
_IMPERSONAL = re.compile(rf"(?:的|该笔|这笔|上述|本次|其|款项|货款|退款|预付款|金额|已|经|实际?|尚|仍|并|曾|未|没有|应当?|是否|{EXTENT}|{_TOTAL.pattern})*")


def _party_field(part, *, annotation=False):
    """Keep party labels separate from the predicate of the payment they describe."""
    field = re.sub(rf"^\s*{_REFERENCE}\s*(?:最终)?", "", part).strip()
    if match := re.fullmatch(_NAMED_ROLE, field):
        field = match[2] + "：" + match[1]
    if match := _POSTPOSED.fullmatch(field):
        if (annotation or match["verb"].startswith("收")) and not re.search(
                rf"已|实际|应|未|没有|{WHEN}", match["name"]):
            return ("收" if match["verb"].startswith("收") else "付") + "款人：" + match["name"]
    if _PARTY_CLAUSE.match(field):
        return re.sub(r"^(实际)?支付(?=人|方|单位)", r"\1付款", re.sub("^支付给", "给", field))
    return None


def _parties(text, *, standalone=False):
    # A name is an opaque subject of the verb, not just a known company
    # suffix or a single 甲/乙. Strip timing separately, not as part of a name.
    text = re.sub(rf"[在于]?{WHEN}", "", text).strip()
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(rf"(?:已经?|实际|{_NEGATION})(?=[向给从])", "", text)
    # “支付给乙” ends the action before the destination. Otherwise the
    # generic “甲给乙” pattern can take the verb as part of the payer's name.
    text = re.sub(r"(支付|付款|已付)(?=给)", r"\1 ", text)
    named = set()
    role = _role(text)
    side = "收" if role in ("实收", "收款", "转入", "到账", "应收", "借入", "借款") else "付"
    actor = None if re.match(_PAYMENT, text) else _ACTOR.match(text)
    if actor and not (_IMPERSONAL.fullmatch(actor["who"]) or _DOUBT.search(actor["who"])
                      or _CORRECTION.search(actor["who"])
                      or (standalone and not re.search(rf"已|实际|{_NEGATION}|{FAILURE}|成功|完成", text[actor.end():])
                          and not _POSTPOSED.fullmatch(text))
                      or _RELATION.search(actor["who"]) or re.search(_PARTY_FIELD + r"|从|借给|还给", actor["who"])
                      or re.match(r"[收付]款(?:人|方|单位|账户)", text[actor.end():])):
        named.add((side, actor["who"]))
        text = text[actor.end():]
    for item in _PARTY.finditer(text):
        if "谁" in item[0]:
            continue
        if item["side"]:
            if item["name"].endswith(("回单", "凭证", "通知", "材料", "信息")):
                continue
            named.add((item["side"], item["name"]))
        elif item["to"]:
            if standalone and re.fullmatch(r"另一方的(?:财务)?行为", item["to"]):
                # A definition ("返还给另一方的行为") names no recipient.
                continue
            named.add(("收", item["to"]))
        elif item["via"]:
            first, second = item["first"], item["second"]
            reverse = item["via"] == "从" or (item["via"] == "向" and _role(text) in ("借款", "借入"))
            payer, recipient = (second, first) if reverse else (first, second)
            named.update({("付", payer), ("收", recipient)})
        else:
            # A bare institution in a description of missing paperwork
            # does not assert that the institution paid or received funds.
            tail = text[item.end():].lstrip()
            if standalone and (not re.match(_PAYMENT, tail) or re.match(r"[到入]账(?:回单|凭证|通知)", tail)):
                continue
            named.add((side, item["actor"] or item["subject"]))
    return frozenset(named)


def action_facts(clause):
    """Use the same record and amount boundaries for outcomes and amounts.

    In “甲已支付100元给乙”, the unit ends the amount. Parsing the entire
    string as names would invent a second payer “元” from “元给乙”.
    """
    return tuple(_clause_facts(clause, frozenset(), False, action=True))


def _named_sides(segment):
    """Resolve the labels before parsing a parenthesized action or amount."""
    if not re.search(_PARTY_LABEL, segment):
        return segment, False
    segment = re.sub(rf"(?:^|(?<=[，、]))\s*{_NAMED_ROLE}(?=\s*(?:[（(，、]|$))",
                     lambda m: _party_field(m[0]) or m[0], segment)
    # An enumeration separates labelled fields only when the next field
    # has its own role. Never certify a list of names by its first member.
    segment = re.sub(rf"、(?=\s*(?:实际)?{_PARTY_LABEL})", "，", segment)
    for part in segment.split("，"):
        label = re.split("[（(]", part, maxsplit=1)[0].strip()
        if re.search(rf"(?:是|为|系)\s*(?:实际)?{_PARTY_LABEL}\s*$", label):
            return segment, True
        if re.match(rf"(?:实际)?{_PARTY_LABEL}", label) and (
                "、" in label or not _parties(_party_field(label) or label)):
            return segment, True
    return segment, False


def action_scope(prefix):
    """Identify the actor and time of a predicate without its record label."""
    segment = list(_segments(prefix))[-1][1]
    return frozenset(re.findall(WHEN, segment)), _parties(segment)


def payment_clauses(row):
    """Keep adjacent trailing party fields with their payment, before emitting any amount."""
    clauses = []
    row = re.sub(r"[（(][^()（）]{0,80}[）)]", lambda m: re.sub("[，,]", "、", m[0]), row)
    for part in re.split(r"，|,(?!\d{3}(?!\d))|但是|然而|实际上|并且|且", row):
        field = _party_field(part)
        tail = unicodedata.normalize("NFKC", part.strip())
        if clauses and (ref := _ACTION_REFERENCE.fullmatch(tail)):
            # The reference qualifies this action, not the last attached
            # name or an unrelated predicate on the same record.
            if _covers_role(_role(clauses[-1].partition("，")[0]), _role(ref[1])):
                part = tail = ref[2]
        if clauses and (_OUTCOME_TAIL.fullmatch(tail.lstrip("(")) or _bound_clause(tail)):
            # Put the qualifier on the predicate, before any attached roles.
            action, comma, fields = clauses[-1].partition("，")
            clauses[-1] = action + part.strip() + comma + fields
        elif clauses and field and not _role(field) and not subjects(field):
            clauses[-1] += "，" + field
        else:
            clauses.append(part)
    return clauses


_DIGITS = "零一二三四五六七八九"
_ALTERNATES = "〇两壹贰貳叁參肆伍陆陸柒捌玖拾佰仟萬億"
_COMMON = str.maketrans(_ALTERNATES, "零二一二二三三四五六六七八九十百千万亿")
_HAN = _DIGITS + "十百千万亿" + _ALTERNATES
_SIGNS = str.maketrans("−➖➕圆圓", "--+元元")
_VALUE = re.compile(rf"{_NUMBER.pattern}|(?<![\d.+-])(?P<han>[+-]?(?![万亿萬億])[{_HAN}]+)")
_MINOR = re.compile(r"(?:([一二三四五六七八九])角)?(?:零?([一二三四五六七八九])分)?[整正]?")


def _han_value(word, minor):
    """Parse explicit Chinese place values only. Never guess whether 一百二 means 102 or 120."""
    sign = "-" if word.startswith("-") else ""
    whole = word.lstrip("+-").translate(_COMMON)
    total = 0
    last = 10**12
    for group in re.finditer(r"([^亿万]*)([亿万]|$)", whole):
        section, unit = group.groups()
        scale = {"亿": 10**8, "万": 10**4, "": 1}[unit]
        if not section and not unit:
            break
        if not section or scale >= last:
            return None
        if section.startswith("十"):
            section = "一" + section
        if section == "零" and whole == "零":
            break
        for item in re.finditer(r"零?[一二三四五六七八九][千百十]?|.", section):
            value = item[0].lstrip("零")
            if not value or value[0] not in _DIGITS:
                return None
            place = scale * {"千": 1000, "百": 100, "十": 10, "": 1}[value[1:]]
            gap = total > 0 and place * 10 < last
            if place >= last or gap != item[0].startswith("零"):
                return None
            total += _DIGITS.index(value[0]) * place
            last = place
    fraction = _MINOR.fullmatch(minor.translate(_COMMON))
    if not fraction:
        return None
    jiao, fen = (_DIGITS.index(d or "零") for d in fraction.groups())
    return Decimal(f"{sign}{total}.{jiao}{fen}")


def _amounts(segment, has_owner, *, column_currency=None, column_scale=None):
    plain = unicodedata.normalize("NFKC", segment).upper().translate(_SIGNS)
    plain = re.sub(rf"([-+负])\s*({_CURRENCY})?\s*(?=[\d{_HAN}])", r"\2\1", plain)
    plain = re.sub(rf"负(?=[\d{_HAN}])", "-", plain)
    declared = _declared_currencies(plain)
    start = 0
    for number in _VALUE.finditer(plain):
        if number.start() < start:
            continue
        before = plain[max(start, number.start()-128):number.start()]
        after = plain[number.end():number.end()+128]
        left, right = _PREFIX.search(before), _SUFFIX.match(after)
        if not right and re.match(WHEN, plain[number.start():number.start()+16]):
            continue
        # A classifier after a numeral ("登记：一种流程") counts kinds.
        # Explicit currency or unit declarations still require verification.
        if number["han"] and re.match(r"\s*种", after) and not (left and (left[1] or left[3])):
            continue
        if not left and not right:
            # Neither an unrecognised parenthesized unit nor a bare
            # record-value pair can bypass verification as ordinary prose.
            if not (before.strip() in (":", "=") or (has_owner and not before.strip())
                    or re.search(r"(?:为|是|系|等于|价|共|合计|总计)\s*[:=]?\s*$", before)
                    or _COMPARISON.search(before)
                    or re.search(r"金额\s*\([^)]{0,12}\)[\s:=为是]*$", before)):
                continue
        units = [x for x in (left and left[1], left and left[3], right and right[2]) if x]
        currencies = declared | {_currency(x) for x in units}
        if column_currency:
            currencies.add(column_currency)
        bracket, suffix = left and left[2], right and right[1]
        scales = {unit for unit in (bracket, suffix, column_scale) if unit is not None}
        scale = {"万": 4, "亿": 8}.get(next(iter(scales)), 0) if len(scales) == 1 else 0
        tail = after[right.end():] if right else after
        start = number.end() + (right.end() if right else 0)
        if extra := _AFTER_VALUE.match(tail):
            currencies.add(_currency(extra[1] or extra[2]))
            start += extra.end()
            tail = tail[extra.end():]
        currency = next(iter(currencies)) if len(currencies) == 1 else None
        if number["han"]:
            minor = re.match(rf"[{_HAN}角分整正]*", tail)[0] if right and right[2] == "元" else ""
            start += len(minor)
            tail = tail[len(minor):]
            value = _han_value(number[0], minor) if not scale else None
        else:
            value = Decimal(number[0].replace(",", "") + "e" + str(scale))
        predicate = re.match(r"\s*(?:款项)?(?:已|尚未|未|已经|实际)?"
                             r"(?:到账|入账|退款|支付|转入|转出|开票|实收)(?!\s*(?:金额|\d))", tail)
        roles = set(_roles(predicate[0] if predicate else before))
        role = next(iter(roles)) if len(roles) == 1 else ""
        # "未付" is itself a named balance. Other qualifications still apply.
        context = re.sub(r"未(?:付款?|支付)", "", before, count=1) if role == "未付" else before
        comparison, context, tail, ambiguous = _comparison(context, tail)
        # A total is scoped by the record list, not a new payment type.
        # For a single owner both word orders describe the same field.
        scalar = _TOTAL.sub("", context)
        # Only a scalar field can default to an exact nominal amount.
        # Unknown text between a monetary label and its value may be an
        # unparsed qualifier. Never strip it and compare just the digits.
        field = re.search(r"金额|总额|价款|合同款", scalar)
        if field and not _revision(scalar) and not re.fullmatch(
                rf"[\s:=为是系]*(?:等于)?\s*(?:\([^()]*\)\s*[:=为是]?\s*)?(?:{_CURRENCY})?\s*",
                scalar[field.end():]):
            ambiguous = True
        if re.search(r"额度|限额|限价", context):
            ambiguous = True
        uncertain = (value is None or len(roles) > 1 or len(scales) > 1 or ambiguous
                     or re.search(FAILURE, context) or qualified_outcome(tail)
                     or re.match(rf"\s*(?:[百千万亿佰仟萬億]|[{_HAN}\d]+[角分])", tail)
                     or _DOUBT.search(context) or _DOUBT.match(tail.lstrip(" (尚仍")))
        # Field normalization must never shorten a payer's or recipient's name.
        named = _parties(before if role == "未付" else context)
        times = set(re.findall(WHEN, before))
        # Bind labels and subject-verb annotations to this scalar. Never
        # recover a missing counterparty from a different payment.
        performed = frozenset()
        for field in re.split(r"[,、()]", tail):
            if label := _party_field(field, annotation=True):
                attached = _parties(label)
                uncertain = uncertain or not attached
                named |= attached
                if label.startswith("实际"):
                    performed |= attached
            elif re.fullmatch(rf"\s*[在于]?{WHEN}\s*", field):
                times.update(re.findall(WHEN, field))
            elif re.search(rf"{_PARTY_LABEL}|{_PAYMENT}|{_COMPARISON.pattern}", field) and not predicate:
                uncertain = True
        completed = bool(_COMPLETED.search(before) or (predicate and _COMPLETED.search(predicate[0])))
        yield Fact(frozenset(), role, currency, value, bool(uncertain or len(currencies) > 1 or len(times) > 1),
                   named, _revision(before), comparison, completed, next(iter(times), ""))
        if performed:
            yield _party_fact(frozenset(), "", performed, bool(uncertain), completed=True)
    # A malformed money expression is not ordinary prose. It must also veto
    # another, well-formed value on the same record when found in the original.
    rest = plain[start:]
    if re.search(rf"(?:金额|价款|合同款|人民币)[\s:=为是]*[^\n]{{0,20}}(?:\d|[{_ALTERNATES}]|元)|[+-]{{2,}}[\d{_HAN}]", rest):
        yield Fact(frozenset(), _role(rest), None, None, True, revision=_revision(rest))


def _attach_parties(text, *, carrier):
    """Only an adjacent, unambiguous payment can own a detached party field."""
    previous = 0

    def boundary(match):
        nonlocal previous
        start, previous = previous, match.end()
        if (re.fullmatch(r"[。；;]?(?:\r?\n)?", match[0]) and not (carrier and "\n" in match[0])
                and _PARTY_CLAUSE.match(text, previous)
                and len(subjects(text[start:match.start()])) <= 1):
            return "，"
        return match[0]

    return re.sub(r"[。；;！？!?\r\n]+", boundary, text)


# A return of goods is the prerequisite, not a transfer of money. Keep this
# obligation distinct from both a payment and an unconditional refund.
_RETURN_ROLE = "收到退回设备后退还预付款"
_CONTRACT = rf"合同\s*(?:编号\s*[:：]?\s*)?{_KEY}"
_RETURN_AGREEMENT = re.compile(
    rf"\s*(?:({_NAME})(?:与|和)({_NAME})在)?{_CONTRACT}\s*中?约定了?退货(?:办法|条款|规则)\s*")
_CONDITION = r"在?收到退回的?设备之?后\s*[，,]?\s*"
_OBLIGATION = r"(?:应当?|将)?"
_RETURN_TERM = re.compile(
    rf"\s*(?:(?P<contract>{_CONTRACT})\s*(?:中?约定)?\s*[:：，,]?\s*)?"
    rf"(?P<first>{_SIDE})?{_CONDITION}(?P<later>{_SIDE})?"
    rf"{_OBLIGATION}向(?P<recipient>{_SIDE})(?:退还|返还)\s*"
    r"(?:预付款(?:金额)?[为是:：]?\s*(?P<amount>.+)|(?P<before>.+)预付款\s*)")


def _return_term(row, agreement):
    match = _RETURN_TERM.fullmatch(row)
    if not match or bool(match["first"]) == bool(match["later"]):
        return None
    parties = frozenset({("付", match["first"] or match["later"]), ("收", match["recipient"])})
    owners = subjects(match["contract"] or "")
    agreed = subjects(agreement[0]) if agreement else frozenset()
    if agreed and (not owners or same_subject(owners, agreed)):
        owners = agreed
        # Retain any named signatories without inferring who a short name denotes.
        parties |= frozenset(("签约方", name) for name in agreement.groups() if name)
    # Require a complete scalar, including any trailing qualifications. Never
    # take just the first amount or discard extra text on a compound claim.
    amount = match["amount"] or match["before"]
    return _money_cell("金额", amount, owners, (), parties)._replace(role=_RETURN_ROLE)


def sentences(line):
    """Keep the same return agreement for the amount and any result attributed to it."""
    agreement = None
    # An explicit reference to the preceding scalar can also follow a full
    # stop. Do not carry the record over a line or a different assertion.
    def continuation(match):
        field = unicodedata.normalize("NFKC", match[1].strip())
        return "，" if _bound_clause(field) or _ACTION_REFERENCE.fullmatch(field) else "。"

    line = re.sub(r"。(?=(\s*(?:该|此|这|上述)[^，,。；;！？!?]*))", continuation, line)
    for sentence in re.finditer(r"([^。；;！？!?]+)([。！？!?]?)", line):
        row, stop = sentence.groups()
        term = _return_term(row, agreement) if "预付款" in row and stop not in ("?", "？") else None
        yield sentence[0], term
        # Only a direct continuation in the same physical row can inherit it.
        agreement = None
        if ("退货" in row and stop == "。" and not _DOUBT.search(row.replace("约定", ""))
                and not _RELATION.search(row)):
            agreement = _RETURN_AGREEMENT.fullmatch(row)


# "本次退款申请登记的金额为人民币 8600.00 元" and nothing else: any other word can
# move the amount to another record, person, file or total.
APPLIED = rf"(?:退款)?申请(?:登记)?的?金额[为是]\s*(?:人民币)?\s*{_NUMBER.pattern}\s*(?:元|美元|港元|欧元)"
RESTATED = re.compile(r"[\s*#-]*(?:(?:依据|原文)\s*[:：]\s*)?"
                      r"(?:(?:文件)?\s*中?\s*(?:明确)?(?:记载|载明|写明)\s*[:：]\s*)?"
                      rf"[“\"「]?\s*(?:本次)?{APPLIED}[”\"」]?\s*")


def _prose_facts(text, *, carrier):
    """Carry a record through a comma, never through an unrelated assertion or line."""
    registration = frozenset()
    prior_subject, stated = False, {}
    text = _attach_parties(visible_text(text), carrier=carrier)
    for line in assertion_lines(text):
        previous, registration = registration, frozenset()
        if re.fullmatch(r"\s*登记编号[^。；;！？!?]+。?\s*", line):
            registration = frozenset(s for s in subjects(line) if s.kind == "登记")
        # Split physical cells before punctuation. Only a detached value
        # may use a unique identifier elsewhere on the same physical row.
        cells = _CELL.split(line)[1:] if carrier and _CELL.match(line) else [line]
        row_owners = subjects(line) if len(cells) > 1 else frozenset()
        for cell in cells:
            owners = row_owners if row_owners and not next(_mentions(cell), None) else frozenset()
            preceding, local = [], []
            for sentence, term in sentences(cell):
                row = sentence.rstrip("。！!")
                if previous and re.match(r"\s*本次[^，,]{0,12}登记", row):
                    owners = previous
                current = [term] if term else list(_clause_facts(row, owners, carrier))
                fields = {(f.owners, f.role): f.currency for f in current
                          if f.value is None and f.currency and not f.uncertain}
                if fields:
                    current = [f._replace(currency=fields.get((f.owners, f.role)))
                               if f.value is not None and not f.currency and not f.uncertain else f for f in current]
                # A bare correction in the next sentence must repeat the
                # same owner and have exactly one local antecedent.
                if (len(current) == len(preceding) == 1 and current[0].revision == "更正后"
                        and not current[0].role and not _NOMINAL.search(row)
                        and current[0].owners and current[0].owners == preceding[0].owners):
                    current[0] = current[0]._replace(role=preceding[0].role)
                preceding = current
                restated = stated if not carrier and RESTATED.fullmatch(row) else {}
                for fact in current:
                    # A detached amount after a named record cannot silently
                    # become an anonymous answer to a different question.
                    # An answer quoting, in the original's own subjectless
                    # wording, exactly what it just said adds no claim.
                    if prior_subject and not fact.owners:
                        fact = restated.get(fact) or fact._replace(uncertain=True)
                    local.append(fact)
                previous = owners = frozenset()
                named = {s for _, _, s in _mentions(row)}
                if restated and not named:
                    # Still about that record: the next sentence is held to the same wording.
                    continue
                prior_subject = bool(named)
                stated = {f._replace(owners=frozenset()): f for f in current
                          if len(named) == len(f.owners) == 1 and f.value is not None and not f.uncertain}
            yield from _corrected(local)


def _party_fact(owners, role, parties, qualified, completed=False):
    # A role assertion can stand on its own. It supplies no amount.
    conflict = len({side for side, _ in parties}) != len(parties)
    return Fact(owners, role, None, None, qualified or conflict, parties, completed=completed)


_NOMINAL = re.compile(r"价款|合同款|合同金额")
_COMPLETED = re.compile(rf"(?:已经?|实际){PAYMENT_MODIFIER}{{0,3}}(?:向{_NAME})?(?:付|支付|收款|[到入]账|退款|退还|还款|偿还)"
                        r"|实付|(?:支付|付款|[到入]账|退款)(?:已)?(?:完成|成功|了)")


def _clause_facts(row, owners, carrier, *, action=False):
    role = last_role = ""
    last_allocation = ""
    parties = frozenset()
    completed = False
    pending = set()
    listed = set()
    described = False
    tentative = row.endswith(("?", "？"))
    qualified = tentative
    for clause in payment_clauses(row):
        if not parties:
            qualified = tentative
        for owner, segment in _segments(clause):
            if owner:
                # An enumeration may cross commas. A later total does not
                # belong solely to the last record in the list.
                if parties:
                    yield _party_fact(frozenset(pending) or owners, role, parties, qualified, completed)
                # An intervening assertion closes the list. In "A 已签署，
                # B号合同金额…" only B owns the amount, unlike "A、B 合计".
                if parties or described:
                    pending.clear()
                    qualified = tentative
                pending.add(owner)
                listed.add(owner)
                described = False
                role = last_role = ""
                last_allocation = ""
                parties = frozenset()
                completed = False
            if pending and not _listing_gap(segment):
                described = True
            if owner and (note := _RECORD_STATUS.match(segment)):
                segment = segment[note.end():]
            # A note inside a continuing list can describe either one
            # member or the group so far. Neither closes the outer list.
            if (owner and (len(pending) > 1 or not described)
                    and (note := _NOTE.match(segment.lstrip())) and not subjects(note[1])
                    and (not described or not (_EACH.search(note[1]) or _GROUP_AMOUNT.search(note[1])))):
                inner = list(_amounts(note[1], False))
                if inner:
                    grouped = _EACH.search(note[1]) or _GROUP_AMOUNT.search(note[1])
                    scope = frozenset(pending) if grouped else frozenset({owner})
                    allocation = _allocation(scope, note[1])
                    for fact in inner:
                        yield fact._replace(owners=scope, allocation=allocation,
                                            uncertain=qualified or fact.uncertain or allocation == "unknown")
                    segment = segment.lstrip()[note.end():]
            segment, unresolved = _named_sides(segment)
            if unresolved:
                yield Fact(frozenset(pending) or owners, _role(segment) or role or "当事人", None, None, True)
                qualified = True
            amounts = list(_amounts(segment, bool(owner)))
            if not amounts:
                qualified = qualified or bool(_DOUBT.search(segment))
                # Keep both sides even when the first name precedes its
                # role and the next field has already been normalized.
                fields = []
                for part in re.split("[，、]", segment):
                    field = _party_field(part.lstrip("的"))
                    if field and re.search(_PARTY_LABEL, field):
                        named = _parties(field, standalone=True)
                        if not named or field.startswith("实际"):
                            # Check performance independently. It does not
                            # convert a following amount due into a payment.
                            yield _party_fact(frozenset(pending) or owners, "", named,
                                              qualified or not named, completed=True)
                            field = field.removeprefix("实际")
                    fields.append(field or part)
                segment = "，".join(fields)
                role = _role(segment) or role
                # Keep the actor for the outcome check. A failed/denied
                # transfer is not a standalone assertion of who paid.
                if (action or not _NONPERFORMANCE.search(segment)) and re.search(rf"{_PARTY_FIELD}|{_PAYMENT}", segment):
                    parties |= _parties(segment, standalone=True)
                    completed = completed or bool(_COMPLETED.search(segment))
                plain = unicodedata.normalize("NFKC", segment)
                if re.search(_CURRENCY_FIELD, plain):
                    owners = frozenset(pending) or owners
                    units = _declared_currencies(plain)
                    yield Fact(owners, role or last_role, next(iter(units)) if len(units) == 1 else None, None,
                               qualified or len(units) != 1)
                    pending.clear()
                elif (carrier and _NO_VALUE.search(segment)) or _revision(segment) == "更正后":
                    owners = frozenset(pending) or owners
                    yield Fact(owners, role or last_role, None, None, True, revision=_revision(segment))
                    pending.clear()
                continue
            owners = frozenset(pending) or owners
            for amount in amounts:
                if amount.value is None and amount.parties:
                    yield amount._replace(owners=owners, uncertain=qualified or amount.uncertain)
                    continue
                # An itemized list can end with a separate total after the
                # last item. It describes the preceding list, never just that
                # item. An inline amount after a new owner stays local.
                total = _GROUP_AMOUNT.search(segment)
                detached = total and not owner and len(owners) == 1 and len(listed) > 1
                scope = frozenset(listed) if detached else owners
                allocation = _allocation(scope, segment)
                if (amount.revision == "更正后" and not owner and allocation == "unknown"
                        and not total and not _EACH.search(segment)):
                    allocation = last_allocation or allocation
                last_allocation = allocation
                # A predicate carried past a comma is consumed by the next
                # amount. It cannot turn another nominal value into a payment.
                inherited = last_role if amount.revision and not _NOMINAL.search(segment) else ""
                last_role, role = amount.role or role or inherited, ""
                direction = parties | amount.parties
                conflict = len({side for side, _ in direction}) != len(direction)
                yield amount._replace(owners=scope, role=last_role, parties=direction,
                                      completed=amount.completed or completed,
                                      allocation=allocation, uncertain=amount.uncertain or qualified or conflict
                                      or allocation == "unknown")
                parties = frozenset()
                completed = False
            pending.clear()
            qualified = tentative
    if parties:
        yield _party_fact(frozenset(pending) or owners, role, parties, qualified, completed)


_RECORD_COLUMN = re.compile(rf"(?:{_LABEL})$")
_MONEY_COLUMN = re.compile(rf"(?:金额|总额|价款|合同款|限额|[上下]限|{_RELATION.pattern})(?:{_TOTAL.pattern})?\s*(?:[（(/／]|$)")
_CURRENCY_COLUMNS = {"币种", "货币", "货币代码"}
_SOURCE_COLUMN = re.compile(r"(?:资料|文件|原文|数据|信息)?(?:来源|出处|依据|原件)")
_BULLET = re.compile(r"^\s*(?:[-+*]|\d+[.)、])\s+")
_HEADING = re.compile(rf"(?P<hash>#{{1,6}}\s+)?(?P<owner>(?:{_LABEL})[ \t　:：]*{_KEY})"
                      r"\s*(?P<field>金额|价款|实付|支付|退款|到账)?\s*(?:如下)?\s*(?P<colon>[:：])?\s*")


class TableRow(NamedTuple):
    """Keep the original row and its own header together, including for citation checks."""
    header: str
    divider: str
    line: str

    @property
    def markdown(self):
        return "\n".join(self)

    def source_fields(self):
        for heading, value in zip(_cells(self.header), _cells(self.line)):
            if value and _SOURCE_COLUMN.fullmatch(heading):
                yield value


def blocks(text):
    """Yield intact paragraphs or individual table rows, never a table without its headings."""
    lines = text.splitlines()
    start = i = 0
    while i + 1 < len(lines):
        divider = lines[i+1]
        if "|" not in lines[i] or "|" not in divider or "-" not in divider or not re.fullmatch(r"[ \t|:-]+", divider):
            i += 1
            continue
        if start < i:
            yield "\n".join(lines[start:i])
        header = lines[i]
        i += 2
        while i < len(lines) and "|" in lines[i]:
            yield TableRow(header, divider, lines[i])
            i += 1
        start = i
    if start < len(lines):
        yield "\n".join(lines[start:])


def _cells(line):
    cells = re.split(r"(?<!\\)\|", line.strip())
    if not cells[0]:
        cells = cells[1:]
    if cells and not cells[-1]:
        cells.pop()
    return [item.strip().replace(r"\|", "|") for item in cells]


def _money_cell(label, cell, owners, currencies, parties):
    """A header supplies a role and unit only to values in that column."""
    label = unicodedata.normalize("NFKC", label).upper()
    title = re.split(r"[(/]", label, 1)[0].strip()
    annotation = label[len(title):].strip(" ()/")
    units = set(currencies)
    scales = set()
    for word in re.split(r"[,、;/\s]+", annotation.replace("人民币元", "人民币")):
        word = re.sub(r"^(?:单位|币种):?", "", word)
        if not word or word in ("含税", "不含税", "税前", "税后"):
            continue
        match = re.fullmatch(rf"([万亿]?)({_UNIT})", word)
        if not match:
            return Fact(owners, _role(title), None, None, True)
        units.add(_currency(match[2]))
        if match[1] or match[2] == "元":
            scales.add(match[1])
    # Parse the complete scalar. A stray token, missing unit, incompatible
    # explicit scale or conflicting row currency must not erase the claim.
    value = unicodedata.normalize("NFKC", cell).upper().translate(_SIGNS)
    scalar = re.fullmatch(rf"[-+负]?\s*(?:{_CURRENCY})?\s*(?:{_VALUE.pattern})\s*"
                          rf"[万亿]?\s*{_UNIT}?[{_HAN}角分整正]*", value)
    if not scalar or len(units) > 1 or len(scales) > 1:
        return Fact(owners, _role(title), None, None, True)
    amounts = list(_amounts(f"金额:{value}", False, column_currency=next(iter(units), None),
                            column_scale=next(iter(scales), None)))
    if len(amounts) != 1:
        return Fact(owners, _role(title), None, None, True)
    amount = amounts[0]
    roles = set(_roles(title))
    comparison, context, _, ambiguous = _comparison(title, "")
    doubtful = amount.uncertain or ambiguous or len(roles) > 1 or bool(_DOUBT.search(context.replace("未付", "").replace("未支付", "")))
    allocation = _allocation(owners, title)
    return Fact(owners, _role(title), amount.currency, amount.value, doubtful or allocation == "unknown",
                parties, _revision(title), comparison, bool(_COMPLETED.search(title)), allocation=allocation)


def _table_claims(row, carrier):
    headings, divider, cells = map(_cells, row)
    # A stripped citation at the edge of a borderless table leaves an
    # empty cell. Do not shift the following fields into that column.
    if len(cells) + 1 == len(headings):
        if _SOURCE_COLUMN.fullmatch(headings[0]) and row.line.lstrip().startswith("|"):
            cells.insert(0, "")
        elif _SOURCE_COLUMN.fullmatch(headings[-1]) and row.line.rstrip().endswith("|"):
            cells.append("")
    pairs = list(zip(headings, cells))
    labels = [v if any(s.kind for s in subjects(v)) else f"{h}：{v}"
              for h, v in pairs if _RECORD_COLUMN.fullmatch(h)]
    owner = "、".join(labels)
    owners = subjects(owner)
    if len(headings) != len(cells) or len(divider) != len(headings):
        return owner, [Fact(owners, "", None, None, True)]
    fields = [owner]
    units, amounts = set(), []
    other = list(_prose_facts(owner, carrier=carrier))
    reserved = False
    parties = frozenset()
    performed = frozenset()
    for label, value in pairs:
        if _RECORD_COLUMN.fullmatch(label) or not value:
            continue
        field = f"{label}：{value}"
        fields.append(owner + "，" + field)
        if re.fullmatch(_QUALIFIER, value):
            reserved = True
        elif label in _CURRENCY_COLUMNS:
            unit = unicodedata.normalize("NFKC", value).upper()
            units.add(_currency(unit) if re.fullmatch(_UNIT, unit) else None)
        elif _MONEY_COLUMN.search(label):
            amounts.append((label, value))
        elif re.fullmatch(_PARTY_FIELD, label):
            named = _parties(_party_field(field) or field)
            reserved |= not named
            parties |= named
            if label.startswith("实际"):
                performed |= named
        else:
            other.extend(_clause_facts(field, owners, carrier))
    # The role column can assert performance even beside an obligation.
    # It proves no amount paid, nor can the amount due prove performance.
    if performed:
        other.append(_party_fact(owners, "", performed, False, completed=True))
    if len(units) > 1 or None in units or len({side for side, _ in parties}) != len(parties):
        other.append(Fact(owners, "", None, None, True))
    elif amounts:
        for label, value in amounts:
            other.append(_money_cell(label, value, owners, units, parties))
    else:
        if units:
            other.append(Fact(owners, "", next(iter(units)), None, False))
        if parties:
            other.append(_party_fact(owners, "", parties, False))
    if reserved:
        other = [fact._replace(uncertain=True) for fact in other]
    return "\n".join(fields), _corrected(other)


def _claim_rows(lines):
    """An explicit record heading scopes its list, never another heading or another record."""
    heading = None
    for line in lines:
        # Outside a list under a title, a leading minus on a bare
        # answer can be the sign of the amount.
        body = line.strip()
        if heading or not re.match(rf"[-+]\s*(?:{_UNIT}|[\d{_HAN}])", body, re.I):
            body = _BULLET.sub("", body)
        match = _HEADING.fullmatch(body)
        if match and (match["hash"] or match["colon"]):
            heading = match
            yield match["owner"]
        elif heading and body and not body.startswith("#") and not subjects(body):
            if heading["field"] and (_VALUE.match(body) or (body.startswith("金额") and heading["field"] != "金额")):
                body = heading["field"] + "：" + body
            yield heading["owner"] + "，" + body
            if not _BULLET.match(line):
                heading = None
        else:
            if body:
                heading = None
            yield body


def assertion_text(text, *, carrier=False):
    """Expand headings for verification, leaving physical rows and tables intact."""
    text = visible_text(text)
    return text if carrier else "\n".join(_claim_rows(text.splitlines()))


def currency_answer(text, question):
    unit = text.strip(" \n。")
    if re.search(_CURRENCY_FIELD, question) and re.fullmatch(_UNIT, unit, re.I):
        return Fact(frozenset(), "", _currency(unit), None, False)


def _answer_facts(text, question):
    if unit := currency_answer(text, question):
        return [unit]
    # A missing-value statement can contradict a claim but does not assert a
    # monetary value itself. A bare number answering an amount question has no unit.
    answer = text.strip(" \n。*")
    if (_role(question) or "金额" in question) and _VALUE.fullmatch(answer):
        return [Fact(frozenset(), "", None, None, True)]
    if re.fullmatch(rf"(?:{_VALUE.pattern})\s*(?:[（(][^（）()\n]*[）)]|整|左右)", answer):
        # A standalone annotated number is still a value. Parse an explicit
        # bracketed denomination, never infer one from the question or source.
        return list(_amounts(answer, True))
    if ("," in text or "，" in text) and any(_UNITLESS.match(text, end) for _, end, _ in _mentions(text)):
        return [Fact(frozenset(), "", None, None, True)]
    # A short answer to a role question still asserts that role.
    if re.fullmatch(_NAME, answer) and not re.search(_PARTY_FIELD, answer) and not _role(answer):
        sides = set(re.findall(r"([收付])款(?:人|方|单位)", question.replace("支付人", "付款人")))
        if sides:
            return [_party_fact(frozenset(), "", frozenset((side, answer) for side in sides), len(sides) != 1,
                                "实际" in question)]
    # The model's answer is never a physical spreadsheet row.
    return list(_prose_facts(text, carrier=False))


def _corrected(items):
    """A correction changes time, not payment type. Preserve the displaced observation."""
    previous = {}
    for i, item in enumerate(items):
        key = item.owners, item.role, item.allocation
        if item.revision == "更正后":
            if item.uncertain or item.value is None or not item.currency:
                continue
            prior = previous.get(key, [])
            if len(prior) == 1 and (len(item.owners) == 1 or item.allocation in ("each", "total")):
                old = items[prior[0]]
                if ((not item.parties or item.parties == old.parties)
                        and (not item.when or period(item.when) == period(old.when))):
                    items[prior[0]] = old._replace(revision="更正前")
                    items[i] = item._replace(parties=old.parties, completed=item.completed or old.completed,
                                             when=item.when or old.when)
        elif item.value is not None and not item.revision:
            previous.setdefault(key, []).append(i)
    return items


def assertions(text, question="", *, carrier=False):
    """Read identifiers, outcome language and money from the same local assertions."""
    views, items = [], []
    for block in blocks(visible_text(text)):
        if isinstance(block, TableRow):
            view, observations = _table_claims(block, carrier)
        else:
            view = assertion_text(block, carrier=carrier)
            observations = _prose_facts(view, carrier=True) if carrier else _answer_facts(view, question)
        views.append(view)
        items.extend(observations)
    return "\n".join(views), items


def facts(text, *, carrier=True):
    return assertions(text, carrier=carrier)[1]


def claims(text, question):
    return assertions(text, question)[1]


_BOUNDS = {"": operator.eq, "lt": operator.lt, "le": operator.le, "gt": operator.gt,
           "ge": operator.ge, "ne": operator.ne}


def _overlap(left_op, left, right_op, right):
    """Both constraints are expressed in the same unit and on the same total."""
    if not left_op:
        return _BOUNDS[right_op](left, right)
    if not right_op:
        return _BOUNDS[left_op](right, left)
    if left_op in ("lt", "le"):
        left_op, right_op = right_op, left_op
        left, right = right, left
    if left_op in ("gt", "ge") and right_op in ("lt", "le"):
        return left < right or (left == right and left_op == "ge" and right_op == "le")
    # Same-direction limits or a single excluded point leave a common range.
    return True


def _incompatible_groups(facts):
    """Compare explicit allocations only to veto contradictions, never as proof of a new amount."""
    groups = {}
    for fact in facts:
        if (fact.allocation not in ("each", "total") or fact.uncertain or fact.value is None
                or not fact.currency or fact.comparison not in _BOUNDS or fact.revision == "更正前"):
            continue
        key = fact.owners, fact.role, fact.parties
        groups.setdefault(key, {}).setdefault(fact.allocation, []).append(fact)
    for group in groups.values():
        for each in group.get("each", ()):
            count = len(each.owners)
            with localcontext(prec=len(each.value.as_tuple().digits) + len(str(count))):
                combined = each.value * count
            for total in group.get("total", ()):
                if total.when and each.when and period(total.when) != period(each.when):
                    continue
                if (each.currency != total.currency
                        or not _overlap(each.comparison, combined, total.comparison, total.value)):
                    yield each
                    yield total


def _with_members(facts):
    """'Each' asserts the group and a value for every member. A total never does."""
    for fact in facts:
        yield fact
        if fact.allocation == "each":
            for owner in fact.owners:
                yield fact._replace(owners=frozenset({owner}), allocation="")


class RefundScope(NamedTuple):
    owners: frozenset[Subject]
    day: str
    parties: frozenset[tuple[str, str]]
    currency: str

    @classmethod
    def of(cls, fact):
        if (fact.role == "退款" and fact.completed and fact.when and fact.currency
                and not (fact.uncertain or fact.comparison or fact.revision or fact.allocation)):
            return cls(fact.owners, period(fact.when), fact.parties, fact.currency)


def supported(claims, evidence, question, refund_sets=()):
    question = visible_text(question)
    asked = frozenset(s for _, _, s in _mentions(question))
    roles = set(_roles(question))
    requested = frozenset(name for _, segment in _segments(question)
                          for name in _parties(re.sub(_CONDITION + _OBLIGATION, "", segment)))
    asked_revision = _revision(question)
    # Expand before comparing. A disputed per-member figure still
    # contradicts a different value, but cannot establish one by itself.
    conflicts = set(_incompatible_groups(evidence))
    eligible = set(_with_members(evidence - conflicts))
    evidence = eligible | set(_with_members(conflicts))
    for claim in _with_members(claims):
        owners, role, currency, value, uncertain, parties, revision, comparison, completed, when, allocation = claim
        party_only = value is None and bool(parties)
        currency_only = value is None and not party_only
        wanted_revision = revision or asked_revision
        if revision and asked_revision and revision != asked_revision:
            return False
        group = len(owners) > 1
        if (uncertain or (not currency and not party_only)
                or (group and (value is None or (asked and asked != owners)))
                or any(not s.number for s in owners | asked)):
            return False
        if role == _RETURN_ROLE:
            if roles - {"退款", "预付款", "退还预付款"} or re.search(r"已|实际|收取|收到(?!退回)|完成|成功", question):
                return False
        elif role == "支付预付款":
            if roles - {"支付预付款", "支付", "预付款"}:
                return False
        elif (role and roles and role not in roles) or (not role and len(roles) > 1):
            return False
        target = None if group else next(iter(owners), None)
        if asked and not group:
            matches = [s for s in asked if not target or target.matches(s)]
            if len(matches) != 1:
                return False
            if not target or not target.kind:
                target = matches[0]
        relation = role or next(iter(roles), "")
        direction = parties | requested
        candidates = set()
        # Only independently completed actions from the same original row
        # can distinguish two refund amounts. Never select a bare scalar by value.
        separate = set()
        refund = RefundScope.of(claim)
        if refund and not wanted_revision:
            for scope, values in refund_sets:
                if scope == refund and value in values:
                    separate.update(values - {value})
        if target:
            bare = Subject("", target.number)
            kinds = {ref.kind for fact in evidence for ref in fact.owners if ref.kind and bare.matches(ref)}
            if not target.kind and len(kinds) > 1:
                return False
        for fact in evidence:
            if fact.role == _RETURN_ROLE and role != _RETURN_ROLE:
                continue
            if group or len(fact.owners) > 1:
                if owners != fact.owners or allocation != fact.allocation:
                    continue
            elif target:
                if not any(target.matches(ref) for ref in fact.owners):
                    continue
            elif fact.owners and not (relation == "申请" and all(ref.kind == "登记" for ref in fact.owners)):
                # An anonymous assertion cannot select another record by value.
                # A registration summary may refer to its unique application.
                continue
            if wanted_revision:
                if fact.revision != wanted_revision:
                    continue
            elif fact.revision == "更正前":
                continue
            # Explicitly different actors distinguish independent actions,
            # even if the other action's performance is unconfirmed. Never
            # use this to choose a name for a bare role question.
            if role in ("支付", "支付预付款", "退款") and _covers_role(fact.role, role) and fact.parties and any(
                    (side, name) not in fact.parties and sum(s == side for s, _ in fact.parties) == 1
                    for side, name in direction):
                continue
            if party_only:
                if relation and fact.role != relation:
                    continue
                if (completed and not fact.completed) or (not relation and fact.role in ("未付", "应付", "应收", "申请")):
                    continue
                observed = {(side, name) for side, name in fact.parties if any(s == side for s, _ in direction)}
                if observed:
                    if observed != direction or fact.uncertain or len(fact.owners) > 1:
                        return False
                    if fact in eligible:
                        candidates.add(frozenset(observed))
                continue
            # A disputed name can veto a direction, not an independently
            # stated price on the same contract.
            if fact.value is None and fact.parties and (not direction or not fact.uncertain):
                continue
            if not _covers_role(fact.role, relation) and not (currency_only and not relation):
                continue
            # An independent currency field can contradict an amount but
            # cannot prove a number. A currency question requires no number.
            if currency_only or (fact.value is None and fact.currency):
                if fact.uncertain or len(fact.owners) > 1 or fact.currency != currency:
                    return False
                if currency_only and fact in eligible:
                    candidates.add(fact.currency)
                continue
            if direction and fact.parties and not direction.issubset(fact.parties) and not fact.uncertain:
                continue
            if when and period(when) != period(fact.when):
                continue
            if fact.value in separate and RefundScope.of(fact) == refund:
                continue
            if (any(not ref.number for ref in fact.owners)
                    or fact.uncertain or (fact.currency, fact.value, fact.comparison) != (currency, value, comparison)
                    or (completed and not fact.completed)):
                return False
            if direction and not fact.parties:
                return False
            if fact not in eligible:
                continue
            # Once the target is matched, one explicit type and its
            # unlabelled spelling can agree. Two distinct types cannot.
            if target:
                ref, = fact.owners
                if not ref.kind and target.kind and kinds - {target.kind}:
                    return False
                fact = fact._replace(owners=frozenset({Subject("", ref.number)}))
            # A corrected current value and an identical current observation
            # agree. Historical claims still require their own revision above.
            candidates.add(fact._replace(when=period(fact.when), revision=fact.revision if wanted_revision else ""))
        if len(candidates) != 1:
            return False
    return True
