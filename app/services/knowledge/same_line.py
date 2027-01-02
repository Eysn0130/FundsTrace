"""An amount of a generated page that one line of the original states for the same matter.

`amount_binding.supported` proves an amount only where the cited originals hold no second
amount that could be meant. Most documents hold several. Here one line of the draft is
compared with one record of the original: the line that holds the amount, with the question
it answers and the record number it stands under.

The draft line is settled only when
- the record states the same value and currency, without any reservation;
- the line is the record's own wording, or every word, name, number and date in it stands in the record,
  with the same direction and the same qualifications (each, total, first, about, not, ...);
- what the line, its headings and the page title speak of points to this record and to no other amount
  of the cited originals.

Anything else is left to the strict comparison. Nothing is ever settled by its value alone.
"""
import re
import unicodedata
from typing import NamedTuple

from . import amount_binding
from .person_names import _longest, people

_HAN = r"\u4e00-\u9fff"
_MARKS = re.compile(r"^[\s>]*(?:[-*+•]\s+|\d{1,2}[.)、]\s+|#{1,6}\s+)*|\*\*|__|`|\[\[(?:[^\[\]|]*\|)?|\]\]")
_HEADING = re.compile(r"\s*#{1,6}\s+(.+)")
_DATE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?")
_NUMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9,._%/#-]*")
_MONEY = re.compile(r"(?:人民币|[¥￥$€])?\s*(?:(?<![\dA-Za-z.,-])[+-]?\d[\d,]*(?:\.\d+)?|[零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟]+)"
                    r"\s*(?:[万亿]\s*)?(?:元|美元|港元|欧元|日元|英镑|[A-Z]{3}(?![A-Za-z]))(?:[零一二三四五六七八九壹贰叁肆伍陆柒捌玖]角)?(?:零?[一二三四五六七八九壹贰叁肆伍陆柒捌玖]分)?整?")
_IDENTIFIER = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9-]*\d)[A-Za-z]+[A-Za-z0-9]*(?:-[A-Za-z0-9]+)+")
# A word that changes what the amount is. The draft must carry exactly those of the record.
_QUALIFY = re.compile(
    r"合计|总[额计共]?|共|累计|每|各|均|第[一二三四五六七八九十\d]+|首|尾|[一二三四]期|剩余|余额|结余|欠|逾期|违约|最[高低多少]|至[少多]|以上|以下|以内"
    r"|左右|大约|约(?!定)|近|超过|不足|不|未|没|无|非|否|拟|预计|计划|可能|或|如果|应|需|申请|更正|变更|调整|原(?!文|件)|新|实际|已|到账|完成|成功|失败"
    r"|税|利息|本金|押金|保证金|定金|订金|预付|罚|赔|折|减|增|退|还(?!是)|万|亿")
_DIRECTION = re.compile(r"[向给由从被替代]|[收付]款[人方]")
# Words of a sentence that say nothing about the matter. 整体预算 is the budget as long as the record
# itself names no part: a part is a qualification, which must be equal on both sides.
_FILLER = re.compile(r"整体|设定|具体|编号|关于|根据|依据|按照?|记载|载明|写明|注明|显示|中|该|此|本|其|的|了|为|是|在|于|向|给|由|与|和|及|金额|数额|人民币|元整?|整|大写"
                     r"|一笔|笔(?!录)|款项?|记录|明确|提到|说|称|[甲乙]方(?=[向给由])")
# The same act in another form. It stands for a word of the record, never for one the record lacks.
_SAME = {"退款": "退", "退还": "退", "退回": "退", "付款": "付", "支付": "付", "借款": "借", "出借": "借"}
# A sentence without an amount of its own that changes the one before it, or casts doubt on it.
_BACK = re.compile(r"币种|单位|美元|港元|欧元|日元|英镑|更正|应为|实为|有误|错|误|待核|存疑|未|并非|不")
# The same for the whole page, wherever it stands.
_CHANGED = re.compile(r"(?:金额|款项?|数额|以上|上述)[^。；;！!\n]{0,12}(?:币种|单位|美元|港元|欧元|日元|英镑|更正|应为|实为|有误)")


class Source(NamedTuple):
    line: str        # the line alone, as the original writes it
    record: str      # with the question it answers and the number it stands under
    amounts: frozenset
    title: str       # the first line of the document
    whole: str       # the document, whose words a sentence may name as its basis
    facts: tuple     # what the strict reader finds in the line
    rivals: tuple    # what it finds in the whole document, tables read under their headings
    usable: bool     # may prove: current, cited, without a reservation


def _plain(text):
    text = unicodedata.normalize("NFKC", _MARKS.sub("", text))
    return _DATE.sub(lambda m: f"{m[1]}-{int(m[2]):02}-{int(m[3]):02}", text)


def _bare(text):
    return re.sub(r"[\s。.;；,，:：]+$", "", re.sub(r"\s+", "", _plain(text)))


def _amounts(facts):
    return frozenset((f.currency, f.value, f.comparison) for f in facts if f.value is not None)


def sources(lines):
    """The records of one original from its (line, whether it may prove anything) in order."""
    lines = [(line, usable) for line, usable in lines if line.strip()]
    number, question, found = "", "", []
    whole = _plain("\n".join(line for line, usable in lines if usable))
    rivals = tuple(amount_binding.assertions("\n".join(line.rstrip("\r\n") for line, _ in lines), carrier=True)[1])
    title = _plain(lines[0][0]) if lines and not amount_binding.assertions(lines[0][0], carrier=True)[1] else ""
    for line, usable in lines:
        if codes := _IDENTIFIER.findall(line):
            number = " ".join(codes)
        facts = amount_binding.assertions(line, carrier=True)[1]
        asked = question if re.match(r"\s*答\s*[:：]", line) else ""
        sure = usable and not any(f.uncertain or f.revision or f.allocation for f in facts if f.value is not None)
        found.append(Source(line, _plain("\n".join(part for part in (number, asked, line) if part)),
                            _amounts(facts), title, whole, tuple(facts), rivals, sure))
        question = line if re.match(r"\s*问\s*[:：]", line) else ""
    return found


def _terms(text):
    """Neighbouring characters of the words that name the matter."""
    found = set(_IDENTIFIER.findall(text))
    for run in re.findall(rf"[{_HAN}]{{2,}}", _FILLER.sub(" ", _NUMBER.sub(" ", text))):
        found.update(run[i:i+2] for i in range(len(run) - 1))
    return found


def _without_amounts(text):
    return _MONEY.sub(" ", text)


def _covered(sentence, record, *, within=False):
    """Whether every word, name, number and date of the sentence stands in the record.
    `within` looks at the words only: a draft may leave out a date or a number."""
    rest = _plain(sentence)
    if within:
        rest, record = _NUMBER.sub(" ", _without_amounts(rest)), record + "\n" + "".join(
            stem for word, stem in _SAME.items() if word in record)
    numbers = {n.strip(".,%") for n in _NUMBER.findall(_without_amounts(rest))} - {""}
    known = {n.strip(".,%") for n in _NUMBER.findall(record)}
    if not numbers <= known or ("%" in _without_amounts(rest)) > ("%" in record):
        return False
    rest = _NUMBER.sub(" ", _without_amounts(rest))
    for word, stem in _SAME.items():
        if word in rest and word not in record and not within:
            if stem not in record:
                return False
            rest = rest.replace(word, " ")
    for run in re.findall(rf"[{_HAN}]+", rest):
        if run in record:
            continue
        for word in re.findall(rf"[{_HAN}]+", _FILLER.sub(" ", run)):
            if within and word in record:
                continue
            at = 0
            while at < len(word):
                size = next((n for n in range(len(word) - at, 1, -1) if word[at:at+n] in record), 0)
                if not size:
                    return False
                at += size
    return True


def _names(parties):
    """The reader can leave the verb on a name: 戊测试退 of 戊测试退给林合成."""
    return {(side, re.sub(r"^关于|的$|(?<=.)(?:退|支?付|转|汇|出?借).*$", "", name)) for side, name in parties}


def _qualifications(text):
    return {"退" if word == "还" else word for word in _QUALIFY.findall(_plain(_without_amounts(text)))}


# "根据合成资料记载，": the basis of a sentence, and the name of a quoted line.
_BASIS = re.compile(r"^(?:根据|依据|按照?)([^，,。]{1,40}?)(?:的?(?:记载|载明|写明|显示))?[，,]")
_QUOTED = re.compile(r"^(?:(?:询问|提问|回答|记录|原文|摘录)(?:内容)?|[问答])[:：]")


def _own(source):
    """A whole line, or a whole sentence of it. Part of a sentence can have lost its condition."""
    own = {_bare(source.line), *(_bare(part) for part in re.split(r"(?<=[。；;！!])", source.line))}
    return own | {re.sub(r"^[问答]:", "", part) for part in own}


def _states(sentence, context, claims, source, only):
    """Whether the record itself says what the sentence says."""
    wanted = _amounts(claims)
    if not source.usable or not wanted or not wanted <= source.amounts:
        return False
    if _bare(sentence) in _own(source):
        return True
    # Another wording is compared with a line that holds this one amount, under the same record and role.
    if source.amounts != wanted:
        return False
    for claim in claims:
        for fact in source.facts:
            if fact.value is not None and (claim.owners and fact.owners and claim.owners != fact.owners
                                           or claim.role and fact.role and claim.role != fact.role):
                return False
    # A word of the line that the draft leaves out can narrow it: 其他合同总额 is not 合同总额.
    if not _covered(re.sub(r"^\s*[问答]\s*[:：]", "", source.line), _plain(context + "\n" + sentence), within=True):
        return False
    # The total budget is the budget where the originals state no second amount at all.
    extra = _qualifications(sentence) ^ _qualifications(source.record)
    if any(f.completed for f in claims) or extra - ({"总"} if only else set()):
        return False
    parties = {side for f in claims for side in f.parties}
    if parties or _DIRECTION.search(_without_amounts(_plain(sentence))):
        named = set()
        for part in re.split(r"[\n。；;？?]", source.record):
            named |= _names(amount_binding._parties(re.sub(r"^\s*[问答]\s*[:：]|多少钱?", "", part)))
        if not parties or not _names(parties) <= named:
            return False
    return _covered(re.sub("总(?![额计共])", "", sentence) if only else sentence, source.record + "\n" + source.title)


def _named(text):
    """The persons, sides and records a heading or a question speaks of."""
    about = {name for part in re.findall(r"关于([^\n]*)", text) for name in re.split(r"[\s、向给与和对的]+", part) if 1 < len(name) < 5}
    words = re.split(r"[\s,、;:?()]|关于|向|给|与|和|对|的|是否|退|支?付|转|还", _plain(text))
    return {name for name in about if not _FILLER.fullmatch(name) and not _QUALIFY.search(name)} | {name for word in words for name in people(word) if len(name) <= _longest(name)} | set(re.findall(r"[甲乙丙丁戊己庚辛壬癸]方", text)) | set(_IDENTIFIER.findall(_plain(text)))


_FIELD = r"([^\s:,。;()]{2,14})(?:\(([^()\n]*)\))?:"


def _contradicts(text, records):
    """Whether a field of the draft ("日期：…") has a value that no such field of the original has."""
    fields = {}
    for whole in {source.whole for source in records}:
        for label, side, value in re.findall(rf"(?:^|(?<=\s))(?={_FIELD}[ \t]*(\S[^\n]*))", whole):
            fields.setdefault(label, []).append((side, _bare(value)))
    for line in text.splitlines():
        if match := re.fullmatch(rf"{_FIELD}\s*(\S.*)", _plain(line).strip()):
            values = fields.get(match[1])
            if values and not any((not match[2] or match[2] == side) and value.startswith(_bare(match[3])) for side, value in values):
                return True
    return False


def _general(line, title, records):
    """A definition of the page's own subject, or an open question: neither states an amount, a person or a result."""
    if re.search(r"[0-9A-Za-z]", line) or re.search(r"[甲乙丙丁戊己庚辛壬癸]|公司|已|该|本|此", line):
        return False
    head, _, rest = line.partition(":")
    known = {word for source in records for word in re.findall(rf":([{_HAN}]{{2,}})(?=$|\s)", source.whole)}
    return (head == title and bool(re.fullmatch(r"[^。；;！!？?]+的(?:行为|条款|过程|约定|方式|款项|费用|金额)。?", rest))
            and not any(word in rest for word in known)
            and not any(people(word) for word in re.split(r"[，,、（）()]|将|向|给|由|与|和|对|指", rest)))


def _disputed(claims, source, records):
    """Whether an original gives the same record the same amount, or none, in another currency."""
    owners = {owner.number for f in (*claims, *source.facts) for owner in f.owners if owner.number}
    units = {f.currency for f in claims}
    values = {f.value for f in claims} | {None}
    return any(f.currency and f.currency not in units and f.value in values and owners & {owner.number for owner in f.owners}
               for record in records for f in (*record.facts, *record.rivals))


def _settled(sentence, context, asked, records):
    sentence = _plain(sentence).strip()
    sentence = _QUOTED.sub("", sentence)
    claims = amount_binding.assertions(sentence)[1]
    if not claims:
        return False
    if (basis := _BASIS.match(sentence)) and not amount_binding.assertions(basis[0])[1]:
        words = re.findall(rf"[{_HAN}]{{2,}}|{_IDENTIFIER.pattern}", _FILLER.sub(" ", basis[1]))
        if words and all(word in records[0].whole for word in words) and len({source.whole for source in records}) == 1:
            sentence = sentence[basis.end():]
            claims = amount_binding.assertions(sentence)[1] or claims
    if any(f.value is None or not f.currency or f.uncertain or f.revision or f.allocation for f in claims):
        return False
    wanted = _amounts(claims)
    about = _terms(_plain(_without_amounts(context + "\n" + sentence)))
    money = [source for source in records if source.amounts]
    only = len({source.amounts for source in money}) == 1
    for source in money:
        if not _states(sentence, context, claims, source, only):
            continue
        if _disputed(claims, source, records):
            continue
        # "退过一次，金额是 …" says nothing about who: the heading and the question above it do.
        if not any(f.parties for f in claims) and not all(name in source.record for name in _named(context)):
            continue
        if asked and _bare(_QUOTED.sub("", _plain(asked))) not in _bare(source.record):
            continue
        mine = about & _terms(source.record)
        if mine and all(other.amounts <= wanted or
                        mine - (theirs := about & _terms(other.record)) and not theirs - mine for other in money):
            return True
    return False


def _without_value(line, claims, title, records):
    """A line that only names who pays or receives, or explains a word, is settled without an amount."""
    # A number without a unit, or a table row, may be an amount whose heading gives the unit.
    if _MONEY.search(line) or "|" in line or re.search(r"\d", _IDENTIFIER.sub("", line)) and not any(f.parties for f in claims):
        return False
    bare = _bare(line)
    if re.fullmatch(r"[^,;。:!]*是否[^,;。:!]*\??", bare):
        return True
    if any(f.completed or f.currency for f in claims):
        return False
    for source in records:
        if source.usable and bare in _own(source):
            return True
        parties = _names({side for f in claims for side in f.parties})
        if source.usable and parties and _qualifications(line) == _qualifications(source.record) and _covered(line, source.record):
            named = {side for part in re.split(r"[\n。；;？?]", source.record)
                     for side in _names(amount_binding._parties(re.sub(r"^\s*[问答]\s*[:：]|多少钱?", "", part)))}
            if parties <= named:
                return True
    return _general(_plain(line).strip(), _plain(title), records)


def unsettled(text, title, records):
    """The draft without the lines whose every amount is settled. All other words stay with the strict comparison."""
    # An original that corrects an amount, or says that one is missing, is left to the strict comparison as a whole.
    if any(_CHANGED.search(_without_amounts(_plain(source.line))) or amount_binding._NO_VALUE.search(_plain(source.line))
           or any(f.revision for f in source.facts) for source in records):
        return text
    if not records or _contradicts(text, records) or _CHANGED.search(_without_amounts(_plain(text))):
        return text
    kept, heading, header, asked = [], "", "", ""
    for line in text.splitlines():
        if match := _HEADING.fullmatch(line):
            heading = match[1]
        # A heading that names a person or a record speaks for the lines under it, otherwise the title does.
        names = _IDENTIFIER.search(heading) or any(map(people, _DIRECTION.sub(" ", heading.replace("关于", " ")).split()))
        context = heading if names else f"{title}\n{heading}"
        # A table heading can carry the unit, so a row under one that does is not read alone.
        header = (header or line) if "|" in line else ""
        unit = header != line and re.search(r"元|币|万|亿|[A-Z]{3}|[$¥€]", header)
        money, settled = False, not unit
        question, asked = asked, line if re.search(r"[?？]\s*$", line) else asked if not line.strip() else ""
        claims = amount_binding.assertions(line)[1]
        if claims and all(f.value is None for f in claims):
            kept.append("" if _without_value(re.sub(r"^\s*#{1,6}\s+", "", line), claims, title, records) else line)
            continue
        for sentence in re.split(r"(?<=[。；;！!？?])", line):
            if amount_binding.assertions(sentence)[1]:
                money = True
                settled = settled and _settled(sentence.replace("|", " ") if header else sentence, context, question, records)
            elif money and (_BACK.search(sentence) or re.match(r"\s*(?:该|此|本|这|上述)", sentence) and _QUALIFY.search(sentence)):
                settled = False
        kept.append("" if money and settled else line)
    return "\n".join(kept)
