"""An amount of a generated page that one line of the original states for the same matter.

`amount_binding.supported` proves an amount only where the cited originals hold no second
amount that could be meant. Most documents hold several. Here one line of the draft is
compared with one record of the original: the line that holds the amount, with the question
it answers and the record number it stands under.

The draft line is settled only when
- the record states the same value and currency, without any reservation;
- the line is the record's own wording, or every word, name, number and date in it stands in the record,
  with the same direction and the same qualifications (each, total, first, about, not, ...);
- its names, dates and numbers come in the order of the record, or the same side pays and receives; the value of a
  table stands under its own heading;
- no heading above it, nor the page title, names another party, project, section or matter of the originals;
- what the line, its headings and the page title speak of points to this record and to no other amount
  of the cited originals.

Anything else is left to the strict comparison. Nothing is ever settled by its value alone.
"""
import csv
import re
import unicodedata
from decimal import Decimal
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
_FILLER = re.compile(r"交易(?=金额|数额)|整体|设定|具体|编号|关于|根据|依据|按照?|记载|载明|写明|注明|显示|中|该|此|本|其|的|了|为|是|在|于|向|给|由|与|和|及|金额|数额|人民币|元整?|整|大写"
                     r"|一笔|笔(?!录)|款项|(?<![付退借还收汇货罚存贷])款|记录|明确|提到|说|称|[甲乙]方(?=[向给由])")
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
    section: str = ""      # the headings it stands under, and the name of the file
    headings: tuple = ()   # every heading of the document
    table: bool = False    # one amount of a table row, each cell as "heading:value"
    part: bool = False     # one item of a line that lists several: 设计费 200 元，监理费 300 元


def _plain(text):
    text = unicodedata.normalize("NFKC", _MARKS.sub("", text))
    return _DATE.sub(lambda m: f"{m[1]}-{int(m[2]):02}-{int(m[3]):02}", text)


def _bare(text):
    return re.sub(r"[\s。.;；,，:：]+$", "", re.sub(r"\s+", "", _plain(text)))


def _amounts(facts):
    return frozenset((f.currency, f.value, f.comparison) for f in facts if f.value is not None)


def _is_heading(line):
    """A short line without a value, an amount or the end of a sentence."""
    bare = _plain(line).strip().rstrip(":")
    return (0 < len(bare) <= 40 and not re.search(r"[:。；;！!？?，,|]", bare) and not _MONEY.search(bare)
            and not re.fullmatch(r"[\d\W]+", bare) and not _DATE.search(bare))


def _sections(name, lines):
    """For each line the headings above it: the title of the document and the heading of its own section."""
    first = next((i for i, (_, line, _) in enumerate(lines) if line.strip()), None)
    heads = [bool(line.strip()) and _cells(line.rstrip("\r\n"), name) is None and _is_heading(line) for _, line, _ in lines]
    title = ""
    if first is not None and heads[first]:
        following = lines[first+1][1] if first + 1 < len(lines) else ""
        # The first line speaks for the whole document only when no other section stands beside its own.
        if not any(heads[first+1:]) or not following.strip() or heads[first+1]:
            title = _plain(lines[first][1]).strip()
    found, heading = [], ""
    for (place, line, _), head in zip(lines, heads):
        if head:
            heading = _plain(line).strip().rstrip(":")
        sheet = place if name.lower().endswith(".xlsx") else ""
        found.append("\n".join(dict.fromkeys(part for part in (name, title, sheet, heading) if part)))
    return found, tuple(dict.fromkeys(_plain(line).strip().rstrip(":") for (_, line, _), head in zip(lines, heads) if head))


def sources(name, lines, everything):
    """The records of one original from its (place, line, whether it may prove anything) in order.
    `everything` is all it says, hidden parts and remarks included, or None when a part could not be read."""
    lines = list(lines)
    sections, headings = _sections(name, lines)
    number, question, found = "", "", []
    whole = _plain("\n".join(line for _, line, usable in lines if usable and line.strip()))
    rivals = tuple(amount_binding.assertions("\n".join(line.rstrip("\r\n") for _, line, _ in lines if line.strip()), carrier=True)[1])
    title = next((_plain(line) for _, line, _ in lines if line.strip()), "")
    title = "" if amount_binding.assertions(title, carrier=True)[1] else title
    for (_, line, usable), section in zip(lines, sections):
        if not line.strip():
            continue
        if codes := _IDENTIFIER.findall(line):
            number = " ".join(codes)
        if _cells(line.rstrip("\r\n"), name) is not None:
            # What a table states is read under its headings, below.
            found.append(Source(line, _plain(line), frozenset(), title, whole, (), rivals, False, section, headings))
            question = ""
            continue
        facts = amount_binding.assertions(line, carrier=True)[1]
        asked = question if re.match(r"\s*答\s*[:：]", line) else ""
        sure = usable and not any(f.uncertain or f.revision or f.allocation for f in facts if f.value is not None)
        found.append(Source(line, _plain("\n".join(part for part in (number, asked, line) if part)),
                            _amounts(facts), title, whole, tuple(facts), rivals, sure, section, headings))
        question = line if re.match(r"\s*问\s*[:：]", line) else ""
        items = re.split(r"[，;；]|,(?!\d)", line.strip().rstrip("。"))
        if len(items) > 1 and sure and all(_ITEM.fullmatch(_plain(item).strip()) for item in items):
            for item in items:
                facts = amount_binding.assertions(item, carrier=True)[1]
                found.append(Source(item.strip(), _plain("\n".join(part for part in (number, item.strip()) if part)),
                                    _amounts(facts), title, whole, tuple(facts), rivals, sure, section, headings, part=True))
    return found + _rows(name, lines, sections, headings, whole, rivals, everything)


_ITEM = re.compile(rf"[{_HAN}]{{2,10}}(?:[为是:]\s*)?\s*{_MONEY.pattern}")
# A column whose title says that it holds amounts, with no unit or with yuan as its unit.
_AMOUNT_TITLE = re.compile(rf"(?![^(]*(?:原|本|本位|外)币)(?:[{_HAN}]{{0,8}}(?:金额|发生额|余额)|借方|贷方|收入|支出)(?:\((?:人民币)?元?\)|\((?:CNY|RMB)\))?")
_YUAN = re.compile(r"人民币元?|CNY|RMB|元", re.I)
_CURRENCY_TITLE = re.compile(r"(?:交易|账户)?(?:币种|币别|货币(?:代码|名称)?)")
# What makes the unit of a table something else than yuan, or unclear, wherever the document says it.
_OTHER_UNIT = re.compile(
    r"[万亿]|[千百十仟佰]元|(?:^|[(:\s/])[角分](?=$|[)\s/|,])|[美港欧日澳加韩台英法泰新]\s*(?:元|币|圆|镑|郎|铢)|英镑|卢布|越南盾|外币|外汇|汇率|折合|换算"
    r"|[$€£₩₽฿]|\b(?:USD|HKD|EUR|GBP|JPY|AUD|CAD|CHF|SGD|KRW|TWD|MOP|THB|RUB|NZD|INR|MYR|VND|IDR|PHP|USDT|USDX|BTC|ETH)\b"
    r"|(?:^|(?<=[\s(|,;。金计量币]))(?:额|货)?单位\s*[:)]|(?:币种|币别|货币)\s*[:为是]", re.M)


def _cells(line, name):
    """One row of a worksheet, of a table in a document, of a CSV or of a Markdown table as (column, value). None for a line of text."""
    if amount_binding._CELL.match(line):
        marks = [match[0].strip(" |\u3000") for match in amount_binding._CELL.finditer(line)]
        return [(re.sub(r"(?<=[A-Z])\d+$", "", mark), value.strip()) for mark, value in zip(marks, amount_binding._CELL.split(line)[1:])]
    if name.lower().endswith((".csv", ".tsv")):
        try:
            return list(enumerate(map(str.strip, next(csv.reader([line], delimiter="\t" if "\t" in line else ",")))))
        except (csv.Error, StopIteration):
            return None
    return list(enumerate(amount_binding._cells(line))) if line.lstrip().startswith("|") else None


def _only_yuan(name, everything):
    """Whether an amount without a unit means yuan here, as everywhere in this product.
    Any other unit, or a currency that is not clear, anywhere in the document says no."""
    if everything is None:
        return False
    stated = re.sub(r"(单位|币种|币别|货币)\s*[:为是]\s*(?:人民币元?|元|CNY|RMB)(?![A-Z])", " ",
                    _plain("\n".join((name, everything))).replace("_", " "), flags=re.I)
    return not _OTHER_UNIT.search(stated.upper())


def _rows(name, lines, sections, headings, whole, rivals, everything):
    """Each amount of a table under the headings of its own columns, with the other cells of its row."""
    found, sheet, titles, known, yuan = [], None, {}, False, _only_yuan(name, everything)
    for (place, line, usable), section in zip(lines, sections):
        cells = _cells(line.rstrip("\r\n"), name)
        if place != sheet or cells is None:
            sheet, titles, known = place, {}, False
        if not cells:
            continue
        row = {key: _plain(value).strip() for key, value in cells}
        if any(_AMOUNT_TITLE.fullmatch(value) for value in row.values()) or not titles and len(row) > 2 and not any(
                amount_binding.assertions(value)[1] for value in row.values()):
            titles, known = row, True
            continue
        money = {}
        unclear = any(_CURRENCY_TITLE.fullmatch(title) and not _YUAN.fullmatch(row.get(key, "")) for key, title in titles.items())
        for key, value in row.items():
            facts = amount_binding.assertions(value, carrier=True)[1]
            if any(f.value is not None and f.currency for f in facts):
                money[key] = frozenset() if any(f.uncertain or f.revision or f.allocation for f in facts) else _amounts(facts)
            elif _AMOUNT_TITLE.fullmatch(titles.get(key, "")):
                clear = yuan and not unclear and re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", value)
                money[key] = frozenset({("CNY", Decimal(value.replace(",", "")), "")}) if clear else frozenset()
        others = [key for key, value in row.items() if key not in money and value]
        if known:
            words = "\n".join(f"{titles.get(key, '')}:{row[key]}" for key in others)
        elif len(others) == 1:  # 项目预算 | 560,000.00 元
            words = row[others[0]]
        else:
            continue
        for key, amounts in money.items():
            title = re.sub(r"^交易|\(.*", "", titles.get(key, ""))
            found.append(Source(f"{words}:{row[key]}" if not known else title, f"{words}\n{title}:{row[key]}", amounts,
                                "", whole, (), rivals, usable and bool(amounts), section, headings, known))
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


def _ordered(sentence, record, parties=()):
    """Whether what the sentence says comes in the order of the record, so that no name, date or number changes its place.
    The names of `parties` are left out: who pays and who receives is compared by itself."""
    rest = _without_amounts(_plain(sentence))
    for name in sorted(parties, key=len, reverse=True):
        rest, record = rest.replace(name, " "), record.replace(name, " ")
    for word, stem in _SAME.items():
        if word not in record:
            rest = rest.replace(word, " ")
    at = 0
    for token in re.findall(rf"{_NUMBER.pattern}|[{_HAN}]+", rest):
        if _NUMBER.match(token) and (token := token.strip(".,%")):
            place = re.search(rf"(?<![A-Za-z0-9]){re.escape(token)}(?![A-Za-z0-9])", record[at:])
            if not place:
                return False
            at += place.end()
            continue
        whole = record.find(token, at)
        for word in [token] if whole >= 0 else re.findall(rf"[{_HAN}]+", _FILLER.sub(" ", token)):
            done = 0
            while done < len(word):
                size = next((n for n in range(len(word) - done, 0, -1) if record.find(word[done:done+n], at) >= 0), 0)
                if not size:
                    return False
                at = record.find(word[done:done+size], at) + size
                done += size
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
    record = source.record
    if source.table:
        # Cells of the row that the draft leaves out do not matter, unless they say that the payment failed or was returned.
        said, kept = _plain(sentence + "\n" + context), []
        for cell in record.split("\n"):
            title, _, value = cell.partition(":")
            if not value or value in said or title == source.line:
                kept.append(cell)
            elif _QUALIFY.search(value):
                return False
        record = "\n".join(kept)
    for claim in claims:
        for fact in source.facts:
            if fact.value is not None and (claim.owners and fact.owners and claim.owners != fact.owners
                                           or claim.role and fact.role and claim.role != fact.role):
                return False
    # A word of the line that the draft leaves out can narrow it: 其他合同总额 is not 合同总额.
    if not _covered(re.sub(r"^\s*[问答]\s*[:：]", "", source.line), _plain(context + "\n" + sentence), within=True):
        return False
    # The total budget is the budget where the originals state no second amount at all.
    extra = _qualifications(sentence) ^ _qualifications(record)
    if any(f.completed for f in claims) or extra - ({"总"} if only else set()):
        return False
    parties = {side for f in claims for side in f.parties}
    if parties or _DIRECTION.search(_without_amounts(_plain(sentence))):
        named = set()
        for part in re.split(r"[\n。；;？?]", record):
            named |= _names(amount_binding._parties(re.sub(r"^\s*[问答]\s*[:：]|多少钱?", "", part)))
        if not parties or not _names(parties) <= named:
            return False
    # A date or number of the line that is left out could have been the one that belongs to a word which is kept.
    said, held = ({n.strip(".,%") for n in _NUMBER.findall(_without_amounts(_plain(part)))} - {""} for part in (sentence, source.line))
    if said and held - said:
        return False
    if not parties and set(re.findall("[向给由从被替]", _plain(sentence))) - set(record):
        return False
    wording = re.sub("总(?![额计共])", "", sentence) if only else sentence
    record = source.title + "\n" + record
    return _covered(wording, record) and _ordered(wording, record, {name for _, name in _names(parties)})


def _named(text):
    """The persons, sides and records a heading or a question speaks of."""
    about = {name for part in re.findall(r"关于([^\n]*)", text) for name in re.split(r"[\s、向给与和对的]+", part) if 1 < len(name) < 5}
    words = re.split(r"[\s,、;:?()]|关于|向|给|与|和|对|的|是否|退|支?付|转|还", _plain(text))
    return {name for name in about if not _FILLER.fullmatch(name) and not _QUALIFY.search(name)} | {name for word in words for name in people(word) if len(name) <= _longest(name)} | set(re.findall(r"[甲乙丙丁戊己庚辛壬癸]方", text)) | set(_IDENTIFIER.findall(_plain(text)))


# Words of a heading that order the page and name no matter.
_LAYOUT = re.compile(r"第\s*\d+\s*页|\.(?:docx|xlsx|pptx|pdf|txt|csv|md)\b|摘要|概况|概述|概要|关键|重要|主要|基本|相关|具体|信息|数据|内容|事实|要点|要素|情况|说明|详情|明细|示例|原文|记录|资料|来源"
                     r"|关于|的|与|和|及|向|给|由|是否|款项|金额|数额|方式")
_ENTITY = re.compile(rf"[{_HAN}A-Za-z0-9]{{2,}}?(?:公司|集团|银行|项目|工程|中心|学校|医院|商行|商店|工厂|合作社|事务所|合伙企业|经营部)")


def _elsewhere(heading, source, records):
    """What a heading names that another amount or another section of the originals is about, and not this record."""
    own = source.record + "\n" + source.section + "\n" + source.line
    others = "\n".join("\n".join((r.record if r.amounts and r.amounts != source.amounts else "", r.section)) for r in records)
    left = []
    for word in re.findall(rf"[{_HAN}]{{2,}}", _LAYOUT.sub(" ", _plain(heading))):
        at = 0
        while at < len(word) - 1:
            size = next((n for n in range(len(word) - at, 1, -1) if word[at:at+n] in own), 0)
            if not size and word[at:at+2] in others and _SAME.get(word[at:at+2], "\0") not in own:
                left.append(word[at:])
            at += size or 1
    return left


def _other_matter(heading, source, records):
    """Whether a heading names a party, a project, a file or a section that is not this record's."""
    own, heading = source.record + "\n" + source.section, _plain(heading)
    # 借款人(乙方):周测试 says who 乙方 is in every line of the same document.
    own += "".join("\n" + name for side, name in re.findall(r"\(([甲乙丙丁]方)\)\s*[:：]\s*(\S+)", source.whole) if side in source.record)
    bare = _bare(heading)
    entities = {name for name in _ENTITY.findall(re.sub(r"[，,、/（）()\s]|关于|[与和及的]", " ", heading)) if len(name) > 4 or "公司" in name}
    return (any(name not in own and _plain(name) not in own for name in entities)
            or any(_bare(head) in bare and head not in own for record in records for head in record.headings if len(head) > 1)
            or any(name not in own for name in set(_IDENTIFIER.findall(heading)) | {
                word for word in re.split(r"[\s,、;:()]|关于|向|给|与|和|对|的", heading) if len(word) > 1 and people(word) and len(word) <= _longest(word)}))


def _misplaced(text, title, records):
    """Whether the draft puts a date, an account, a name or a matter beside an amount that the originals put elsewhere.
    The strict comparison reads amounts only, so this holds for the lines it would accept as well."""
    whole = "\n".join({r.whole: None for r in records})
    days = set(re.findall(r"\d{4}-\d\d-\d\d", whole)) | {f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in re.findall(r"(?<!\d)(?:19|20)\d{6}(?!\d)", whole)}
    if set(re.findall(r"(?<!\d)\d{4}-\d\d-\d\d", _plain(text))) - days:
        return True
    heading, header = "", ""
    cells = {cell for r in records if r.table for cell in r.record.split("\n")}
    titles = {cell.partition(":")[0] for cell in cells} - {""}
    for line in text.splitlines():
        if match := _HEADING.fullmatch(line):
            heading = match[1]
        header = (header or line) if "|" in line else ""
        if titles and header not in ("", line):
            pairs = [(_plain(a).strip(), _plain(b).strip()) for a, b in zip(amount_binding._cells(header), amount_binding._cells(line))]
            stated = {f"{a}:{b}" for a, b in pairs if a in titles and b and not amount_binding.assertions(b)[1]}
            wanted = _amounts(amount_binding.assertions(line)[1])
            if stated and wanted and not any(r.table and r.amounts & wanted and stated <= set(r.record.split("\n")) for r in records):
                return True
        for sentence in re.split(r"(?<=[。；;！!？?])", line):
            claims = amount_binding.assertions(sentence)[1]
            wanted = _amounts(claims)
            same = [r for r in records if wanted and wanted <= r.amounts]
            if not same:
                continue
            said, sides = _plain(sentence), _names({side for f in claims for side in f.parties})
            if sides and any(f.parties and sides <= _names(f.parties) for r in same for f in r.facts):
                sides = {name for _, name in sides}
            else:
                sides = set()
            orders = []
            for record in same:
                known = re.findall(r"\d{4}-\d\d-\d\d|(?<!\d)\d{8,}(?!\d)", record.record)
                known += [w for w in re.split(rf"[^{_HAN}]+|[向给由从被替对与和说称在退付借还收转欠]|[买卖出承]租?[方人]|见证|通过", record.record)
                          if len(w) > 1 and people(w) and len(w) <= _longest(w) and not _QUALIFY.search(w)]
                spots = [(said.find(a), record.record.find(a)) for a in dict.fromkeys(known) if a in said and a not in sides]
                if len(spots) > 1:
                    orders.append([b for _, b in sorted(spots)] == sorted(b for _, b in spots))
            if orders and not any(orders):
                return True
            # "手续费" over an amount that the original calls 转账金额, while it gives the fee another one.
            about = _bare(_LAYOUT.sub(" ", _plain(heading or title)))
            if len(about) > 1 and not any(about in r.record + r.section + r.title for r in same) and about not in said and any(
                    about in _bare(r.line) + _bare(r.record) for r in records if r.amounts and not r.amounts & wanted):
                return True
    return False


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


def _settled(sentence, context, above, asked, records, row=False):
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
        if _disputed(claims, source, records) or any(_other_matter(heading, source, records) for heading in above):
            continue
        # The nearest heading says what the amount is. One above it only may name another matter of the page.
        near = [heading for heading in above if _LAYOUT.sub(" ", heading).strip()][-1:]
        if near and not (source.table and row) and _elsewhere(near[0], source, records):
            continue
        # "退过一次，金额是 …" says nothing about who: the heading and the question above it do.
        if not any(f.parties for f in claims) and not all(name in source.record for name in _named(context)):
            continue
        if asked and _bare(_QUOTED.sub("", _plain(asked))) not in _bare(source.record):
            continue
        # Other amounts of the originals, without the line that this record is a part of.
        others = [other for other in money if not other.amounts <= wanted and not (source.part and source.line in other.line)]
        # 合同 A、B 每份 900 元 beside 合同 A 100 元: the strict reader knows that both speak of A.
        owners = {owner for f in (*claims, *source.facts) for owner in f.owners}
        rival = any(f.value is not None and (f.currency, f.value) not in {(c, v) for c, v, _ in wanted} and owners & set(f.owners)
                    and (not f.role or f.role in {"", *(g.role for g in source.facts)}) for record in records for f in (*record.facts, *record.rivals))
        # A whole line of the original, unless another amount stands beside the same words.
        if not rival and not source.table and _bare(sentence) == _bare(source.line) and not any(
                _bare(_without_amounts(_plain(other.line))) == _bare(_without_amounts(_plain(source.line))) for other in others):
            return True
        # All it says together is said of this amount alone.
        said = _terms(_plain(_without_amounts(sentence))) & _terms(source.record)
        if said and not rival and not any(said <= _terms(other.record) for other in others):
            return True
        mine = about & _terms(source.record)
        if mine and all(mine - (theirs := about & _terms(other.record)) and not theirs - mine for other in others):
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


def _under_headings(header, line):
    """Each amount of a drafted table row with the heading of its column and the other cells of the row."""
    titles, row = amount_binding._cells(header), amount_binding._cells(line)
    if header == line or len(titles) != len(row):
        return [line.replace("|", " ")]
    named = [value if _LAYOUT.sub("", title).strip() in ("", "项目", "名称", "事项", "项", "值") else f"{title}:{value}" for title, value in zip(titles, row)]
    money = [i for i, value in enumerate(row) if any(f.value is not None for f in amount_binding.assertions(value)[1])]
    return [" ".join(part for i, part in enumerate(named) if i == at or i not in money) for at in money] or [line.replace("|", " ")]


def _other_section(line, sentence, records):
    """Whether a line just above speaks of another section of the originals than the one that gives the amount."""
    wanted, line = _amounts(amount_binding.assertions(sentence)[1]), _plain(line)
    named = {head for r in records for head in r.headings if len(head) > 1 and head in line}
    return bool(named) and not any(wanted <= r.amounts and all(head in r.section + "\n" + r.record for head in named) for r in records)


def unsettled(text, title, records):
    """None when the draft puts something beside an amount that the originals put elsewhere. Otherwise The draft without the lines whose every amount is settled. All other words stay with the strict comparison."""
    if _misplaced(text, title, records):
        return None
    # An original that corrects an amount, or says that one is missing, is left to the strict comparison as a whole.
    # 币种 as the title of a column corrects nothing.
    if any(_CHANGED.search(re.sub(r"币种(?=\s*(?:[|,]|$))", "", _without_amounts(_plain(source.line)).strip())) or amount_binding._NO_VALUE.search(_plain(source.line))
           or any(f.revision for f in source.facts) for source in records):
        return text
    if not records or _contradicts(text, records) or _CHANGED.search(_without_amounts(_plain(text))):
        return text
    kept, above, before, header, asked = [], [], [], None, ""
    for line in text.splitlines():
        match = _HEADING.fullmatch(line)
        if match or "|" not in line and _is_heading(line) or re.search(r"[:：]\s*$", line):
            depth = len(re.match(r"\s*(#*)", line)[1]) or 9
            above = [(at, words) for at, words in above if at < depth] + [(depth, match[1] if match else line)]
            before = []
        heading = above[-1][1] if above else ""
        # A heading that names a person or a record speaks for the lines under it, otherwise the title does.
        names = _IDENTIFIER.search(heading) or any(map(people, _DIRECTION.sub(" ", heading.replace("关于", " ")).split()))
        context = heading if names else f"{title}\n{heading}"
        over = [title, *(words for _, words in above)]
        # A table heading can carry the unit, so a row under one that does is not read alone.
        header = (header or line) if "|" in line else None
        unit = header and header != line and re.search(r"元|币|万|亿|[A-Z]{3}|[$¥€]", header)
        money, settled = False, not unit
        question, asked = asked, line if re.search(r"[?？]\s*$", line) else asked if not line.strip() else ""
        claims = amount_binding.assertions(line)[1]
        if claims and all(f.value is None for f in claims):
            kept.append("" if _without_value(re.sub(r"^\s*#{1,6}\s+", "", line), claims, title, records) else line)
            before.append(line)
            continue
        for sentence in _under_headings(header, line) if header else re.split(r"(?<=[。；;！!？?])", line):
            if amount_binding.assertions(sentence)[1]:
                money = True
                settled = settled and not any(_other_section(part, sentence, records) for part in before) \
                    and _settled(sentence, context, over, question, records, bool(header))
            elif money and (_BACK.search(sentence) or re.match(r"\s*(?:该|此|本|这|上述)", sentence) and _QUALIFY.search(sentence)):
                settled = False
        if not money:
            before.append(line)
        kept.append("" if money and settled else line)
    return "\n".join(kept)
