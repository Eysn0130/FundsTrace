"""Bind a monetary assertion to a record before comparing any values."""
from decimal import Decimal
import re
from typing import NamedTuple
import unicodedata


CODE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z]{2,}(?:-[A-Za-z0-9]+)*-\d{2,}(?![A-Za-z0-9_-])")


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


# Labelled fields can contain purely numeric IDs. Keep their original spelling
# and offsets. A date, amount or the numeric suffix of a longer ID is not an ID.
_LABEL = (r"(?P<kind>合同|协议|订单|登记(?=[ \t]*(?:编[号码]|号))|流水(?=号)|单据)"
          r"(?:[ \t　]*(?:编号|编码|号码?|ID))?|编号|单号|文号")
_CHINESE = r"(?:(?!合同|协议|订单|编号)[\u4e00-\u9fff]){0,10}第[〇零一二三四五六七八九十百千万两0-9]+号"
_ID = r"[A-Za-z0-9]+(?:[-_./#\u2010-\u2015][A-Za-z0-9]+)*"
_KEY = rf"(?:{_CHINESE}|{_ID}|[甲乙丙丁戊己庚辛壬癸])(?=$|[\s，,。；;！!？?：:、（）()|\u4e00-\u9fff])"
_RECORD = re.compile(
    rf"(?P<label>{_LABEL})[ \t　:：为是]*(?P<key>{_KEY})?"
    rf"|[、与及和或][ \t]*(?P<additional>{_KEY})"
    rf"|(?<![A-Za-z0-9_-])(?P<bare>[A-Za-z](?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]*|{_CHINESE})(?![A-Za-z0-9_-])"
    r"|(?:^|(?<=[，,；;。\n]))[ \t]*(?P<short>\d+|[A-Za-z])"
    r"(?=[ \t　]*(?:$|[，,]?[ \t　]*的?(?:金额|余额|支付|退款|到账)))"
)


def mentions(text):
    """Yield (start, end, subject). An unresolved label must still end the previous record."""
    previous_end, previous_kind = -1, ""
    for m in _RECORD.finditer(text):
        kind = m["kind"] or ""
        if m["label"]:
            if not m["key"]:
                generic = re.match(r"的?(?:金额|余额|款|支付|退款|到账)", text[m.end():m.end()+4])
                if not generic or re.search(r"(?:其他|另|另一|别的)份?$", text[max(0, m.start()-5):m.start()]):
                    yield m.start(), m.end(), Subject(kind, "")
                continue
            field = "key"
        elif m["additional"]:
            if previous_end < 0 or text[previous_end:m.start()].strip():
                continue
            field, kind = "additional", previous_kind
        elif m["bare"]:
            field = "bare"
            # Spreadsheet coordinates are inserted by the carrier, not record IDs.
            if text.startswith("　", m.end()) and " | " in text and re.fullmatch(r"[A-Z]{1,3}\d+", m[field]):
                continue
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
        yield *m.span(field), Subject(kind, m[field])


def subjects(text):
    return frozenset(owner for _, _, owner in mentions(text.replace("**", "")))


def _segments(clause):
    """Split before a new record, not at arbitrary numbers within the record."""
    last, owner = 0, None
    for start, end, current in mentions(clause):
        yield owner, clause[last:start]
        last, owner = end, current
    yield owner, clause[last:]


_UNITS = {"人民币": "CNY", "元": "CNY", "¥": "CNY", "RMB": "CNY", "美元": "USD", "美金": "USD",
          "港币": "HKD", "港元": "HKD", "欧元": "EUR", "€": "EUR", "英镑": "GBP", "日元": "JPY"}
_CURRENCY = r"人民币|美元|美金|港币|港元|欧元|英镑|日元|[A-Z]{3}|[¥$€£]"
_SUFFIX = re.compile(r"\s*([万亿]?)\s*(" + _CURRENCY + r"|元)", re.I)
_NUMBER = re.compile(r"(?<![\d.+-])[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\d|[.,]\d)")
_RELATION = re.compile(r"申请退款|退款申请|申请|登记|到账|入账|支付|付款|已付|实付|退款|退回|余额|手续费|本金|利息|保证金|定金")
_METADATA = re.compile(r"\s*(?:编号|编码|号码?|日期|时间|日)")
_PREFIX = re.compile(rf"(?:({_CURRENCY})|金额|{_RELATION.pattern})[\s:为是约合计共了]*$", re.I)
_ROLES = {"申请退款": "申请", "退款申请": "申请", "登记": "申请", "入账": "到账",
          "付款": "支付", "已付": "支付", "实付": "支付", "退回": "退款"}


def _roles(text):
    # A refund date or application ID says nothing about what the next sum measures.
    for match in _RELATION.finditer(text):
        if not _METADATA.match(text, match.end()):
            yield _ROLES.get(match[0], match[0])


def _role(text):
    roles = list(_roles(text))
    return roles[-1] if roles else ""


_DOUBT = re.compile(r"未|不能|是否|无法|并非|不是|不为|不属|没有|否认|无证据|待核|不确定|不代表|拟|计划|(?<![签履违合])约|存疑")
_NO_VALUE = re.compile(r"(?:未|没有|无法)(?:记载|注明|列明|确认|核实)(?:该)?金额|金额(?:未|不详|无记录|待核)"
                       r"|^\s*(?:尚|仍)?(?:未确认|未核实|待核|存疑|有误)\s*$")


def _amounts(segment):
    plain = unicodedata.normalize("NFKC", segment).upper()
    start = 0
    for number in _NUMBER.finditer(plain):
        before = plain[max(start, number.start()-48):number.start()]
        after = plain[number.end():number.end()+32]
        left, right = _PREFIX.search(before), _SUFFIX.match(after)
        if not left and not right:
            continue
        units = [x for x in (left and left[1], right and right[2]) if x]
        currencies = {_UNITS.get(x, x) for x in units}
        currency = next(iter(currencies)) if len(currencies) == 1 else None
        scale = {"万": 4, "亿": 8}.get(right and right[1], 0)
        value = Decimal(number[0].replace(",", "") + "e" + str(scale))
        tail = after[right.end():] if right else after
        predicate = re.match(r"\s*(?:款项)?(?:已|尚未|未|已经|实际)?(?:到账|入账|退款|支付)", tail)
        role = _role(predicate[0] if predicate else before)
        uncertain = _DOUBT.search(before) or _DOUBT.match(tail.lstrip(" (尚仍"))
        yield role, currency, value, bool(uncertain)
        start = number.end() + (right.end() if right else 0)


def facts(text):
    """Carry a record through a comma, never through an unrelated assertion or line."""
    registration = frozenset()
    prior_subject = False
    for line in text.replace("**", "").splitlines():
        previous, registration = registration, frozenset()
        if re.fullmatch(r"\s*登记编号[^。；;！？!?]+。?\s*", line):
            registration = frozenset(s for s in subjects(line) if s.kind == "登记")
        for row in re.findall(r"[^。；;！？!?]+[?？]?", line):
            owners = previous if re.match(r"\s*本次[^，,]{0,12}登记", row) else frozenset()
            previous = frozenset()
            for fact in _row_facts(row, owners):
                # A detached amount after a named record cannot silently
                # become an anonymous answer to a different question.
                yield fact._replace(uncertain=True) if prior_subject and not fact.owners else fact
            prior_subject = next(mentions(row), None) is not None


# The original reader prefixes worksheet and Word table cells with their
# physical coordinates. Keep these boundaries when several identifiers
# occur on one line. The coordinate itself is never a record identifier.
_CELL = re.compile(r"(?:^| \| )(?:[A-Z]{1,3}[1-9]\d*|第 [1-9]\d* 列)　")


def _row_facts(row, owners):
    cells = _CELL.split(row)
    if len(cells) > 2 and not cells[0].strip():
        # A self-contained assertion in D4 belongs to its own subject. A
        # detached amount needs one unambiguous owner on the entire row.
        fields = [(text, subjects(text)) for text in cells[1:]]
        row_owners = frozenset().union(*(names for _, names in fields))
        for text, names in fields:
            yield from _clause_facts(text, names or row_owners or owners)
        return
    yield from _clause_facts(row, owners)


def _clause_facts(row, owners):
    role = last_role = ""
    for clause in re.split(r"，|,(?!\d{3}(?!\d))|但是|然而|实际上", row):
        pending = set()
        qualified = row.endswith(("?", "？"))
        for owner, segment in _segments(clause):
            if owner:
                # Multiple subjects before a value cannot each claim it.
                pending.add(owner)
                role = last_role = ""
            amounts = list(_amounts(segment))
            if not amounts:
                role = _role(segment) or role
                qualified = qualified or bool(_DOUBT.search(segment))
                if _NO_VALUE.search(segment):
                    yield Fact(frozenset(pending) or owners, role or last_role, None, None, True)
                continue
            owners = frozenset(pending) or owners
            for predicate, currency, value, doubtful in amounts:
                # A predicate carried past a comma is consumed by the next
                # amount. It cannot turn another nominal value into a payment.
                last_role, role = predicate or role, ""
                yield Fact(owners, last_role, currency, value, doubtful or qualified)
            pending.clear()
            qualified = row.endswith(("?", "？"))
        owners = frozenset(pending) or owners


def claims(text, question):
    # A missing-value statement can contradict a claim but does not assert a
    # monetary value itself. A bare number answering an amount question has no unit.
    if (_role(question) or "金额" in question) and _NUMBER.fullmatch(text.strip(" \n。*")):
        return [Fact(frozenset(), "", None, None, True)]
    return [fact for fact in facts(text) if fact.value is not None]


def supported(claims, evidence, question):
    asked = subjects(question)
    roles = set(_roles(question))
    for owners, role, currency, value, uncertain in claims:
        if not currency or uncertain or len(owners) > 1 or any(not s.number for s in owners | asked):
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
        candidates = []
        for fact in evidence:
            if fact.role != relation:
                continue
            if target:
                if not any(target.matches(ref) for ref in fact.owners):
                    continue
            elif fact.owners and not (relation == "申请" and all(ref.kind == "登记" for ref in fact.owners)):
                # An anonymous assertion cannot select another record by value.
                # A registration summary may refer to its unique application.
                continue
            candidates.append(fact)
        if len(candidates) != 1:
            return False
        refs, _, unit, amount, tentative = candidates[0]
        if len(refs) > 1 or any(not ref.number for ref in refs) or tentative or (unit, amount) != (currency, value):
            return False
    return True
