"""Bind a monetary assertion to a record before comparing any values."""
from decimal import Decimal
from html import unescape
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


# Labelled fields can contain purely numeric IDs. Keep their original spelling
# and offsets. A date, amount or the numeric suffix of a longer ID is not an ID.
_LABEL = (r"(?P<kind>合同|协议|订单|登记(?=[ \t]*(?:编[号码]|号))|流水(?=号)|单据)"
          r"(?:[ \t　]*(?:编号|编码|号码?|ID))?|编号|单号|文号")
_CHINESE = r"(?:(?!合同|协议|订单|编号)[\u4e00-\u9fff]){0,10}第[〇零一二三四五六七八九十百千万两0-9]+号"
_ID = r"[A-Za-z0-9]+(?:[-_./#\u2010-\u2015][A-Za-z0-9]+)*"
_KEY = rf"(?:{_CHINESE}|{_ID}|[甲乙丙丁戊己庚辛壬癸])(?=$|[\s，,。；;！!？?：:=、（）()|\u4e00-\u9fff])"
_RECORD = re.compile(
    rf"(?P<label>{_LABEL})[ \t　:：为是]*(?P<key>{_KEY})?"
    rf"|[、与及和或][ \t]*(?P<additional>{_KEY})"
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


def _mentions(text, offset=0):
    """Yield (start, end, subject). An unresolved label must still end the previous record."""
    previous_end, previous_kind = -1, ""
    for m in _RECORD.finditer(text):
        kind = m["kind"] or ""
        if m["label"]:
            if not m["key"]:
                field = text[m.end():m.end()+4]
                generic = (re.match(r"的?(?:金额|价款|余额|款|支付|退款|到账)", field)
                           or (m["label"] == kind and re.match(r"的?总额", field)))
                if not generic or re.search(r"(?:其他|另|另一|别的)份?$", text[max(0, m.start()-5):m.start()]):
                    yield offset + m.start(), offset + m.end(), Subject(kind, "")
                continue
            field = "key"
        elif m["additional"]:
            if previous_end < 0 or text[previous_end:m.start()].strip():
                continue
            field, kind = "additional", previous_kind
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
        yield offset + m.start(field), offset + m.end(field), Subject(kind, m[field])


def subjects(text):
    return frozenset(owner for _, _, owner in mentions(visible_text(text)))


def _segments(clause):
    """Split before a new record, not at arbitrary numbers within the record."""
    last, owner = 0, None
    for start, end, current in _mentions(clause):
        yield owner, clause[last:start]
        last, owner = end, current
    yield owner, clause[last:]


_UNITS = {"人民币": "CNY", "元": "CNY", "¥": "CNY", "RMB": "CNY", "美元": "USD", "美金": "USD",
          "港币": "HKD", "港元": "HKD", "欧元": "EUR", "€": "EUR", "英镑": "GBP", "日元": "JPY"}
_CURRENCY = r"人民币|美元|美金|港币|港元|欧元|英镑|日元|[A-Z]{3}|[¥$€£]"
_UNIT = rf"(?:{_CURRENCY}|元)"
# A prefix can give the currency while the suffix gives only the scale.
_SUFFIX = re.compile(rf"\s*(?=[万亿]|{_UNIT})([万亿]?)\s*({_UNIT})?", re.I)
_NUMBER = re.compile(r"(?<![\d.+-])[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\d|[.,]\d)")
_UNITLESS = re.compile(r"\s*[，,]\s*[+-]?\d+(?:\.\d+)?\s*(?:[。；;]|$)")
_TOTAL = re.compile(r"合计|共计|总计")
EXTENT = r"全额|全部|足额|悉数|全数|部分|一部分|一半"
WHEN = (r"(?:今天|今日|昨日|昨天|前天|前日|去年|[本上这](?:个?月|周|季度|年度?)"
        r"|(?:\d{2,4}年)?\d{1,2}月\d{1,2}[日号]|\d{4}[-/.]\d{1,2}[-/.]\d{1,2})")
PAYMENT_MODIFIER = rf"(?:成功|实际|确认|完成|{EXTENT}|[在于]?{WHEN})"
_RELATION = re.compile(
    r"申请退款|退款申请|申请|登记|到账|入账|未支付|未付款|未付|支付|付款(?!人|方|单位)|已付|实付|尚欠|扣款"
    rf"|退款(?!(?:是否|已经?)?{PAYMENT_MODIFIER}{{0,3}}[到入]账)|退回"
    r"|余额|手续费|本金|利息|保证金|约定金额|定金|总额|原金额|更正前|更正后|更正为"
    r"|转入|转出|开票|实际收款(?!人|方|单位|账户)|实收|收款(?!人|方|单位|账户)")
_METADATA = re.compile(r"\s*(?:编号|编码|号码?|日期|时间|日)")
_PREFIX = re.compile(rf"(?:({_CURRENCY})|金额|价款|合同款|{_RELATION.pattern})[\s:=为是约合计共了]*"
                     rf"(?:\(\s*(?:单位\s*[:=]?\s*)?([万亿]?)\s*({_UNIT})\s*\)[\s:=为是]*)?$", re.I)
_ROLES = {"申请退款": "申请", "退款申请": "申请", "登记": "申请", "入账": "到账",
          "付款": "支付", "已付": "支付", "实付": "支付", "退回": "退款",
          "未支付": "未付", "未付款": "未付", "实际收款": "实收", "原金额": "更正前", "更正为": "更正后"}


def _roles(text):
    # A refund date or application ID says nothing about what the next sum measures.
    text = text.replace("帐", "账")
    for match in _RELATION.finditer(text):
        if not _METADATA.match(text, match.end()):
            yield _ROLES.get(match[0], match[0])


def _role(text):
    roles = list(_roles(text))
    return roles[-1] if roles else ""


_DOUBT = re.compile(r"未|不能|是否|无法|并非|不是|不为|不属|没有|否认|无证据|待核|待确认|不确定|不代表|拟|计划|(?<![签履违合])约(?!定金额)|存疑")
_QUALIFIER = r"(?:尚|仍)?(?:未经?(?:确认|核实|证实)|待核(?:实)?|待确认|存疑|有误)"
_NO_VALUE = re.compile(r"(?:未|没有|无法)(?:记载|注明|列明|确认|核实)(?:该)?金额|没有金额|金额(?:未|不详|无记录|待核)"
                       rf"|^\s*{_QUALIFIER}\s*$")

# A payer and a recipient are different fields, regardless of word order.
_NAME = r"[\u4e00-\u9fff]{1,24}?"
_ENTITY = rf"(?:[甲乙丙丁戊己庚辛壬癸][方某]|{_NAME}(?:公司|银行|企业|单位))"
_PAYMENT = r"(?:已经?|实际)?(?:支付|付款|转入|转出|收到|收款)"
_END_NAME = rf"(?=款项|金额|已|{_PAYMENT}|[\s，,。（(）)]|$)"
_LABELLED = rf"(?:实际)?(?P<side>[收付])款(?:人|方|单位)\s*[:：为是]?\s*(?P<name>{_NAME}){_END_NAME}"
_DESTINATION = rf"(?:付给|给|至|向)\s*(?P<to>{_NAME}){_END_NAME}"
_PARTY = re.compile(
    rf"{_LABELLED}|{_DESTINATION}"
    rf"|(?P<first>{_NAME})(?P<via>[向从给])(?P<second>{_NAME})(?={_PAYMENT})"
    rf"|(?P<subject>{_ENTITY})")
_PARTY_FIELD = r"(?:实际|最终)?(?:[收付]款(?:人|方|单位)|付给|给|向|至)"
_REFERENCE = r"(?:(?:该笔|这笔|此笔|该|其|上述)(?:款项|付款|支付|钱)?的?|款项)?"
_RECIPIENT = re.compile(rf"(?:由)?(?P<name>{_NAME})(?:收取|收款)")
_PARTY_CLAUSE = re.compile(rf"[ \t]*{_REFERENCE}(?:{_PARTY_FIELD}|支付给|由{_NAME}收取|{_NAME}收款(?:[，,。；;\s]|$))")


def _party_field(part):
    """Keep party labels separate from the predicate of the payment they describe."""
    if not _PARTY_CLAUSE.match(part):
        return None
    field = re.sub(rf"^\s*{_REFERENCE}\s*(?:最终)?", "", part).strip()
    if match := _RECIPIENT.fullmatch(field):
        return "收款人：" + match["name"]
    return re.sub("^支付给", "给", field)


def _parties(text, *, standalone=False):
    text = re.sub(r"(?:已经?|实际)(?=[向给从])", "", text)
    named = set()
    for item in _PARTY.finditer(text):
        if "谁" in item[0]:
            continue
        if item["side"]:
            if item["name"].endswith(("回单", "凭证", "通知", "材料", "信息")):
                continue
            named.add((item["side"], item["name"]))
        elif item["to"]:
            named.add(("收", item["to"]))
        elif item["via"]:
            first, second = item["first"], item["second"]
            payer, recipient = (second, first) if item["via"] == "从" else (first, second)
            named.update({("付", payer), ("收", recipient)})
        else:
            # A bare institution in a description of missing paperwork
            # does not assert that the institution paid or received funds.
            if standalone and not re.match(_PAYMENT, text[item.end():].lstrip()):
                continue
            side = "收" if _role(text) in ("实收", "收款", "转入", "到账") else "付"
            named.add((side, item["subject"]))
    return frozenset(named)


def _clauses(row):
    """Keep adjacent trailing party fields with their payment, before emitting any amount."""
    clauses = []
    for part in re.split(r"，|,(?!\d{3}(?!\d))|但是|然而|实际上", row):
        field = _party_field(part)
        if clauses and field and not _role(field) and not subjects(field):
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


def _amounts(segment, has_owner):
    plain = unicodedata.normalize("NFKC", segment).upper().translate(_SIGNS)
    plain = re.sub(rf"([-+负])\s*({_CURRENCY})?\s*(?=[\d{_HAN}])", r"\2\1", plain)
    plain = re.sub(rf"负(?=[\d{_HAN}])", "-", plain)
    start = 0
    for number in _VALUE.finditer(plain):
        if number.start() < start:
            continue
        before = plain[max(start, number.start()-128):number.start()]
        after = plain[number.end():number.end()+128]
        left, right = _PREFIX.search(before), _SUFFIX.match(after)
        if not left and not right:
            # Neither an unrecognised parenthesized unit nor a bare
            # record-value pair can bypass verification as ordinary prose.
            if not (before.strip() in (":", "=") or (has_owner and not before.strip() and not after.strip())
                    or re.search(r"金额\s*\([^)]{0,12}\)[\s:=为是]*$", before)):
                continue
        units = [x for x in (left and left[1], left and left[3], right and right[2]) if x]
        currencies = {_UNITS.get(x, x) for x in units}
        currency = next(iter(currencies)) if len(currencies) == 1 else None
        bracket, suffix = left and left[2], right and right[1]
        scale = {"万": 4, "亿": 8}.get(suffix or bracket, 0)
        tail = after[right.end():] if right else after
        start = number.end() + (right.end() if right else 0)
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
        uncertain = (value is None or len(roles) > 1 or (bracket is not None and suffix is not None and bracket != suffix)
                     or re.match(rf"\s*(?:[百千万亿佰仟萬億]|[{_HAN}\d]+[角分])", tail)
                     or _DOUBT.search(context) or _DOUBT.match(tail.lstrip(" (尚仍")))
        named = _parties(before)
        for field in tail.split(","):
            if re.match(_PARTY_FIELD, field.lstrip(" (")):
                attached = _parties(field)
                uncertain = uncertain or not attached or "、" in field
                named |= attached
        yield role, currency, value, bool(uncertain), named
    # A malformed money expression is not ordinary prose. It must also veto
    # another, well-formed value on the same record when found in the original.
    rest = plain[start:]
    if re.search(rf"(?:金额|价款|合同款|人民币)[\s:=为是]*[^\n]{{0,20}}(?:\d|[{_ALTERNATES}]|元)|[+-]{{2,}}[\d{_HAN}]", rest):
        yield _role(rest), None, None, True, frozenset()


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


def facts(text, *, carrier=True):
    """Carry a record through a comma, never through an unrelated assertion or line."""
    registration = frozenset()
    prior_subject = False
    text = _attach_parties(visible_text(text), carrier=carrier)
    for line in text.splitlines():
        previous, registration = registration, frozenset()
        if re.fullmatch(r"\s*登记编号[^。；;！？!?]+。?\s*", line):
            registration = frozenset(s for s in subjects(line) if s.kind == "登记")
        # Split physical cells before punctuation. Only a detached value
        # may use a unique identifier elsewhere on the same physical row.
        cells = _CELL.split(line)[1:] if carrier and _CELL.match(line) else [line]
        row_owners = subjects(line) if len(cells) > 1 else frozenset()
        for cell in cells:
            owners = row_owners if row_owners and not next(_mentions(cell), None) else frozenset()
            for row in re.findall(r"[^。；;！？!?]+[?？]?", cell):
                if previous and re.match(r"\s*本次[^，,]{0,12}登记", row):
                    owners = previous
                for fact in _clause_facts(row, owners, carrier):
                    # A detached amount after a named record cannot silently
                    # become an anonymous answer to a different question.
                    yield fact._replace(uncertain=True) if prior_subject and not fact.owners else fact
                previous = owners = frozenset()
                prior_subject = next(_mentions(row), None) is not None


def _party_fact(owners, role, parties, qualified):
    # A role assertion can stand on its own. It supplies no amount.
    conflict = len({side for side, _ in parties}) != len(parties)
    return Fact(owners, role, None, None, qualified or conflict, parties)


def _clause_facts(row, owners, carrier):
    role = last_role = ""
    parties = frozenset()
    pending = set()
    tentative = row.endswith(("?", "？")) or bool(re.search(rf"[，,]\s*{_QUALIFIER}\s*$", row))
    records = frozenset(s for _, _, s in _mentions(row)) if _TOTAL.search(row) else frozenset()
    qualified = tentative
    for clause in _clauses(row):
        if not parties:
            qualified = tentative
        for owner, segment in _segments(clause):
            if owner:
                # An enumeration may cross commas. A later total does not
                # belong solely to the last record in the list.
                if parties:
                    yield _party_fact(frozenset(pending) or owners, role, parties, qualified)
                    pending.clear()
                pending.add(owner)
                role = last_role = ""
                parties = frozenset()
            amounts = list(_amounts(segment, bool(owner)))
            if not amounts:
                field = _party_field(segment.lstrip("的"))
                if field:
                    segment = field
                role = _role(segment) or role
                if re.search(rf"{_PARTY_FIELD}|{_PAYMENT}", segment):
                    parties |= _parties(segment, standalone=True)
                qualified = qualified or bool(_DOUBT.search(segment))
                if carrier and _NO_VALUE.search(segment):
                    owners = frozenset(pending) or owners
                    yield Fact(owners, role or last_role, None, None, True)
                    pending.clear()
                continue
            owners = frozenset(pending) or owners
            for predicate, currency, value, doubtful, named in amounts:
                if len(records) > 1 and _TOTAL.search(segment):
                    # An aggregate cannot prove or contradict an itemized sum.
                    yield Fact(records, "合计", currency, value, True)
                    continue
                if carrier and predicate == "更正后" and last_role and last_role != "更正前":
                    yield Fact(owners, last_role, None, None, True)
                # A predicate carried past a comma is consumed by the next
                # amount. It cannot turn another nominal value into a payment.
                last_role, role = predicate or role, ""
                direction = parties | named
                conflict = len({side for side, _ in direction}) != len(direction)
                yield Fact(owners, last_role, currency, value, doubtful or qualified or conflict, direction)
                parties = frozenset()
            pending.clear()
            qualified = tentative
    if parties:
        yield _party_fact(frozenset(pending) or owners, role, parties, qualified)


_RECORD_COLUMN = re.compile(rf"(?:{_LABEL})$")
_MONEY_COLUMN = re.compile(rf"(?:金额|价款|合同款|{_RELATION.pattern})\s*(?:[（(/／]|$)")
_CURRENCY_COLUMNS = {"币种", "货币", "货币代码"}
_BULLET = re.compile(r"^\s*(?:[-+*]|\d+[.)、])\s+")
_HEADING = re.compile(rf"(?P<hash>#{{1,6}}\s+)?(?P<owner>(?:{_LABEL})[ \t　:：]*{_KEY})"
                      r"\s*(?P<field>金额|价款|实付|支付|退款|到账)?\s*(?:如下)?\s*(?P<colon>[:：])?\s*")


def _table_row(headings, cells):
    """Put record fields first. A unit belongs only to its column or an explicit row currency."""
    if len(headings) != len(cells):
        raise ValueError("Cannot bind cells to their headers")
    pairs = list(zip(headings, cells, strict=True))
    currencies = {v.upper() for h, v in pairs if h in _CURRENCY_COLUMNS and v}
    currency = next(iter(currencies), "")
    owners, fields = [], []
    for label, value in pairs:
        if _RECORD_COLUMN.fullmatch(label):
            owners.append(value if any(s.kind for s in subjects(value)) else f"{label}：{value}")
            continue
        if label in _CURRENCY_COLUMNS:
            continue
        if _MONEY_COLUMN.search(label) and value and _VALUE.search(value):
            label = re.sub(rf"\s*[/／]\s*([万亿]?{_UNIT})$", r"（\1）", label, flags=re.I)
            label = label.replace("人民币元", "人民币")
            # A currency column supplies a missing currency, never a
            # replacement for a header scale or an explicit cell unit.
            if currencies:
                if len(currencies) != 1 or not re.fullmatch(_CURRENCY, currency):
                    raise ValueError("Ambiguous row currency")
                if not re.search(_UNIT, label + value, re.I):
                    value += currency
            amounts = list(_amounts(f"{label}：{value}", False))
            if not amounts:
                raise ValueError("Unresolved money column")
            if currency and any(unit != _UNITS.get(currency, currency) for _, unit, *_ in amounts):
                raise ValueError("Conflicting currencies")
        fields.append(f"{label}：{value}")
    return "，".join(owners + fields)


def _table_rows(text, *, carrier):
    lines = text.splitlines()
    headings = None
    for i, line in enumerate(lines):
        if "|" not in line:
            headings = None
            yield line
            continue
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        if (i + 1 < len(lines) and re.fullmatch(r"[ \t|:-]+", lines[i+1])
                and "|" in lines[i+1] and "-" in lines[i+1]):
            headings = cells
        elif headings and all(re.fullmatch(r":?-+:?", x) for x in cells):
            continue
        elif headings:
            try:
                yield _table_row(headings, cells)
            except ValueError:
                if not carrier:
                    raise
                # No inferred fields from an ambiguous original. Other
                # physical rows, including counterevidence, remain in scope.
                yield line
        else:
            yield line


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
            if heading["field"] and (_VALUE.match(body) or body.startswith("金额")):
                body = heading["field"] + "：" + body
            yield heading["owner"] + "，" + body
            if not _BULLET.match(line):
                heading = None
        else:
            if body:
                heading = None
            yield body


def assertion_text(text, *, carrier=False):
    """Expand structure for verification only. Never join physical source lines."""
    text = visible_text(text)
    lines = _table_rows(text, carrier=carrier) if "|" in text else text.splitlines()
    return "\n".join(lines if carrier else _claim_rows(lines))


def claims(text, question):
    # A missing-value statement can contradict a claim but does not assert a
    # monetary value itself. A bare number answering an amount question has no unit.
    if (_role(question) or "金额" in question) and _VALUE.fullmatch(text.strip(" \n。*")):
        return [Fact(frozenset(), "", None, None, True)]
    if ("," in text or "，" in text) and any(_UNITLESS.match(text, end) for _, end, _ in _mentions(text)):
        return [Fact(frozenset(), "", None, None, True)]
    # A short answer to a role question still asserts that role.
    answer = text.strip(" \n。")
    if re.fullmatch(_ENTITY, answer) and not re.search(_PARTY_FIELD, answer):
        sides = set(re.findall(r"([收付])款(?:人|方|单位)", question))
        if sides:
            return [_party_fact(frozenset(), "", frozenset((side, answer) for side in sides), len(sides) != 1)]
    # The model's answer is never a physical spreadsheet row.
    return list(facts(text, carrier=False))


def supported(claims, evidence, question):
    question = visible_text(question)
    asked = frozenset(s for _, _, s in _mentions(question))
    roles = set(_roles(question))
    requested = frozenset(name for _, segment in _segments(question) for name in _parties(segment))
    for owners, role, currency, value, uncertain, parties in claims:
        party_only = value is None and bool(parties)
        if (uncertain or (not currency and not party_only) or len(owners) > 1
                or any(not s.number for s in owners | asked)):
            return False
        if (role and roles and role not in roles) or (not role and len(roles) > 1):
            return False
        target = next(iter(owners), None)
        if asked:
            matches = [s for s in asked if not target or target.matches(s)]
            if len(matches) != 1:
                return False
            if not target or not target.kind:
                target = matches[0]
        relation = role or next(iter(roles), "")
        direction = parties | requested
        candidates = set()
        if target:
            bare = Subject("", target.number)
            kinds = {ref.kind for fact in evidence for ref in fact.owners if ref.kind and bare.matches(ref)}
            if not target.kind and len(kinds) > 1:
                return False
        for fact in evidence:
            if target:
                if not any(target.matches(ref) for ref in fact.owners):
                    continue
            elif fact.owners and not (relation == "申请" and all(ref.kind == "登记" for ref in fact.owners)):
                # An anonymous assertion cannot select another record by value.
                # A registration summary may refer to its unique application.
                continue
            # A correction prevents an unqualified earlier amount from
            # serving as the current amount.
            if not relation and fact.role == "更正后":
                return False
            if party_only:
                if relation and fact.role != relation:
                    continue
                observed = {(side, name) for side, name in fact.parties if any(s == side for s, _ in direction)}
                if observed:
                    if observed != direction or fact.uncertain or len(fact.owners) > 1:
                        return False
                    candidates.add(frozenset(observed))
                continue
            if fact.value is None and fact.parties and not fact.uncertain:
                continue
            if fact.role != relation:
                continue
            if direction and fact.parties and not direction.issubset(fact.parties) and not fact.uncertain:
                continue
            if (len(fact.owners) > 1 or any(not ref.number for ref in fact.owners)
                    or fact.uncertain or (fact.currency, fact.value) != (currency, value)):
                return False
            if direction and not fact.parties:
                return False
            # Once the target is matched, one explicit type and its
            # unlabelled spelling can agree. Two distinct types cannot.
            if target:
                ref, = fact.owners
                if not ref.kind and target.kind and kinds - {target.kind}:
                    return False
                fact = fact._replace(owners=frozenset({Subject("", ref.number)}))
            candidates.add(fact)
        if len(candidates) != 1:
            return False
    return True
