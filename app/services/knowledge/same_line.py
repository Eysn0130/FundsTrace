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
import functools
import re
import unicodedata
from decimal import Decimal
from typing import NamedTuple

from . import amount_binding
from .person_names import _longest, people

_HAN = r"\u4e00-\u9fff"
_MARKS = re.compile(r"^[\s>]*(?:[-*+•]\s+|\d{1,2}[.)、]\s+|#{1,6}\s+)*|\*\*|__|`|\[\[(?:[^\[\]|]*\|)?|\]\]")
_HEADING = re.compile(r"\s*#{1,6}\s+(.+)")
_DATE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})(?:\s*日)?")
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
    sure: bool = False     # cited and current, whatever it says about an amount
    grid: tuple = ()       # a table row as (heading, value) of each cell
    units: tuple = ()      # every unit or currency of the document that is not yuan, or "?" where a part could not be read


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
    whole = "\n".join(_plain(line).strip() for _, line, usable in lines if usable and line.strip())
    rivals = tuple(amount_binding.assertions("\n".join(line.rstrip("\r\n") for _, line, _ in lines if line.strip()), carrier=True)[1])
    title = next((_plain(line) for _, line, _ in lines if line.strip()), "")
    title = "" if amount_binding.assertions(title, carrier=True)[1] else title
    sheet, heads, units = None, {}, _units(name, everything)
    for (place, line, usable), section in zip(lines, sections):
        cells = _cells(line.rstrip("\r\n"), name) if line.strip() else None
        if cells is None or place != sheet:
            sheet, heads = place, {}
        if not line.strip():
            continue
        if codes := _IDENTIFIER.findall(line):
            number = " ".join(codes)
        if cells is not None:
            # What a table states is read under its headings, below.
            row = {key: _bare(value) for key, value in cells}
            grid = tuple((heads.get(key, ""), value) for key, value in row.items() if value) if heads else ()
            heads = heads or row
            found.append(Source(line, _plain(line), frozenset(), title, whole, (), rivals, False, section, headings, sure=usable, grid=grid))
            question = ""
            continue
        facts = amount_binding.assertions(line, carrier=True)[1]
        asked = question if re.match(r"\s*答\s*[:：]", line) else ""
        sure = usable and not any(f.uncertain or f.revision or f.allocation for f in facts if f.value is not None)
        found.append(Source(line, _plain("\n".join(part for part in (number, asked, line) if part)),
                            _amounts(facts), title, whole, tuple(facts), rivals, sure, section, headings, sure=usable))
        question = line if re.match(r"\s*问\s*[:：]", line) else ""
        items = re.split(r"[，;；]|,(?!\d)", line.strip().rstrip("。"))
        if len(items) > 1 and sure and all(_ITEM.fullmatch(_plain(item).strip()) for item in items):
            for item in items:
                facts = amount_binding.assertions(item, carrier=True)[1]
                found.append(Source(item.strip(), _plain("\n".join(part for part in (number, item.strip()) if part)),
                                    _amounts(facts), title, whole, tuple(facts), rivals, sure, section, headings, part=True))
    return [one._replace(units=units) for one in found + _rows(name, lines, sections, headings, whole, rivals, everything)]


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


def _units(name, everything):
    """Every unit or currency anywhere in the document that is not yuan or is not clear. With none of them
    an amount without a unit means yuan, as everywhere in this product."""
    if everything is None:
        return ("?",)
    stated = re.sub(r"(单位|币种|币别|货币)\s*[:为是]\s*(?:人民币元?|元|CNY|RMB)(?![A-Z])", " ",
                    _plain("\n".join((name, everything))).replace("_", " "), flags=re.I)
    return tuple(dict.fromkeys(re.sub(r"[\s(:/)]", "", match[0]) for match in _OTHER_UNIT.finditer(stated.upper())))


def _rows(name, lines, sections, headings, whole, rivals, everything):
    """Each amount of a table under the headings of its own columns, with the other cells of its row."""
    found, sheet, titles, known, yuan = [], None, {}, False, not _units(name, everything)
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


def _sum(money):
    """An amount as one word, the same for 3 万元 and 30,000.00 元. One in Chinese numerals stays as it is written."""
    digits = re.search(r"\d[\d,]*(?:\.\d+)?", money)
    if not digits:
        return "M" + "".join(f"{ord(c):x}" for c in re.sub(r"\s|人民币|整", "", money))
    value = Decimal(digits[0].replace(",", "")) * (10000 if "万" in money else 100000000 if "亿" in money else 1)
    return f"M{'N' if '-' in money else ''}{value.normalize():f}".replace(".", "P") + "".join(re.findall(r"[A-Z]{3}|[美港欧日]元|英镑|[$€]", money)).encode().hex()


def _ordered(sentence, record, parties=()):
    """Whether what the sentence says comes in the order of the record, so that no name, date or number changes its place.
    The names of `parties` are left out: who pays and who receives is compared by itself."""
    rest, several = _plain(sentence), len(_MONEY.findall(_plain(sentence))) > 1
    if several:
        # 首付 30,000 元，尾款 70,000 元: each amount is a word of the run and keeps its place as well.
        rest, record = (_MONEY.sub(lambda m: f" {_sum(m[0])} ", part) for part in (rest, _plain(record)))
    else:
        rest = _without_amounts(rest)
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
    # Several amounts are one run: the same ones, in the order of the original.
    run = [_sum(m[0]) for m in _MONEY.finditer(_plain(sentence))]
    if len(run) > 1 and run != [_sum(m[0]) for m in _MONEY.finditer(_plain(source.line))]:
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


_ROLE = rf"[{_HAN}]{{0,6}}(?:人|方)|原告|被告|第三人|业主|房东|租客|开户名|户名"
_FIELD = rf"(?:^|(?<=[\s,;。|]))([^\s:,。;()|]{{2,14}})(?:\(([^()\n]*)\))?:"
# Fields of the page itself: 涉及人员 gives nobody a role.
_NEUTRAL = re.compile(r"涉及|相关|有关|参与|当事|人员|名单|双方|各方|来源|依据|引用|资料|文件|主题|标题|摘要|说明|备注|待核|要点")


def _roles(text, names):
    """Who stands for what: 甲方(出借人):陈立, 被告周敏, 付款人为陈立."""
    found = set()
    for match in re.finditer(rf"{_FIELD}[ \t]*([^\s,;。|]+)", text, re.M):
        found |= {(label, match[3]) for label in (match[1], match[2]) if label}
    for name in names:
        for match in re.finditer(rf"({_ROLE})[)\s]*(?:是|为|系)?\s*{re.escape(name)}|{re.escape(name)}\s*(?:\(|是|为|系|作为)\s*({_ROLE})(?![{_HAN}])", text):
            found.add((match[1] or match[2], name))
    return found


# What a person did, straight after the name.
_ACT = "承担|负责|担保|担任|交付|交给|居住|入住|出生|完成|确认|提交|提供|领取|验收|办理|审批|批准|经手|保管|保证|支付|代[签付收办]|持有|享有|分得|出资|认购|占|任|住|购买|出售|出席|离职|入职|到[场账期]"


def _persons(text, records):
    return {word for whole in {r.whole for r in records} for word in re.split(rf"[^{_HAN}]+|[向给由从被替对与和说称在退付借还收转欠签为未没参以于将因有]|[承否]认|{_ACT}|{_ROLE}", whole)
            if len(word) > 1 and word in text and people(word) and len(word) <= _longest(word) and not _QUALIFY.search(word)}


def _marks(text, names):
    """The persons, dates and numbers of records or accounts, in the order of the text."""
    found = [(match.start(), match[0]) for match in re.finditer(rf"{_IDENTIFIER.pattern}|\d{{4}}-\d\d-\d\d|(?<![\d.,-])\d{{8,}}(?![\d.,-])", text)]
    found += [(match.start(), match[0]) for match in re.finditer(r"(?<![A-Za-z\d.,-])\d+(?![\d.,]*\d|-)", text)
              if len(match[0]) < 8 and (_RECORD.search(text[:match.start()].rstrip()) or _NUMBERED.match(text, match.end()))]
    found += [(match.start(), match[0]) for name in names for match in re.finditer(re.escape(name), text)]
    return [mark for _, mark in sorted(found)]


def _regrouped(text, records):
    """Whether a sentence puts a person beside a date or a record that no one line of an original puts together:
    001号合同由周敏签署, where 周敏 signed 002."""
    names = _persons(text, records)
    if not names:
        return False
    # 王强担保, where the original lets 李敏 stand surety.
    wholes = {r.whole for r in records}
    everyone = {name for whole in wholes for name in _persons(whole, records)}
    acts = {(name, match[1]) for whole in wholes for name in everyone for match in re.finditer(rf"{re.escape(name)}([{_HAN}]{{2}})", whole)}
    for name, act in {(name, match[1]) for name in names for match in re.finditer(rf"{re.escape(name)}([{_HAN}]{{2}})", _plain(text))}:
        if (name, act) not in acts and any(act == other for _, other in acts):
            return True
    for line in text.splitlines():
        for sentence in [line.replace("|", " ")] if "|" in line else re.split(r"(?<=[。；;！!？?])", line):
            said = _marks(_plain(sentence), names)
            if len(set(said)) < 2 or not names & set(said):
                continue
            if names >= set(said):
                # Persons alone: who did it to whom stands within one clause.
                clauses = [_marks(part, names) for part in re.split(r"[，,]", _plain(sentence)) if re.search(r"[向给由从替将把对]|被(?!告)", part)]
                if any(len(set(part)) > 1 and not any(r.sure and _together(part, r, names) for r in records) for part in clauses):
                    return True
                continue
            if not any(r.sure and _together(said, r, names) for r in records):
                return True
    return False


def _together(said, source, names):
    if source.grid:
        row = [mark for _, value in source.grid for mark in _marks(value, names) or [value]]
        return set(said) <= set(row)
    for place in (source.line, source.record, f"{source.section}\n{source.record}", f"{source.title}\n{source.section}\n{source.record}"):
        here = _marks(place, names)
        if not set(said) <= set(here):
            continue
        # One person and one record: nothing can be confused. Otherwise they stand in one clause, or are all of them.
        if len(set(here) & names) == 1 == len(set(here) - names) or said == here:
            return True
        for clause in re.split(r"[，,；;。！!？?\n]", place):
            part = _marks(clause, names)
            if any(part[i:i + len(said)] == said for i in range(len(part))):
                return True
        return False
    return False


def _misnamed(text, records):
    """Whether the draft gives a role or a field to somebody, or a value, that no such role or field of an original has."""
    wholes, names = {r.whole for r in records}, _persons(text, records)
    known = {pair for whole in wholes for pair in _roles(whole, names)}
    known |= {(title, value) for r in records for title, value in r.grid if re.fullmatch(_ROLE, title)}
    labels = {label for label, _ in known}
    # 出借人(甲方): who a side is stands beside its field.
    sides = [{match[1], match[2]} for whole in wholes for match in re.finditer(_FIELD, whole, re.M) if match[2]]
    # 张三向李四支付 makes 张三 the payer, without the word 付款人.
    paid = {side for r in records if r.sure for f in r.facts for side in _names(f.parties)}
    lines, header = [], ""
    for line in text.splitlines():
        header = (header or line) if "|" in line else ""
        if header and header != line:
            # A table names a role in its heading, or in the first of two cells.
            titles, row = ([_plain(cell).strip() for cell in amount_binding._cells(part)] for part in (header, line))
            lines += [f"{title}:{value}" for title, value in zip(titles, row) if re.fullmatch(_ROLE, title) and value]
            lines += [":".join(row)] * (len(row) == 2 and bool(re.fullmatch(_ROLE, row[0])))
        else:
            lines.append(line)
    for line in map(_plain, lines):
        for match in re.finditer(_FIELD, line):
            if match[2] and {match[1], match[2]} not in sides and any({match[1], match[2]} & pair for pair in sides):
                return True
        for label, value in _roles(line, names):
            values = {held for other, held in known if other == label}
            if values:
                # A longer value of the original may be quoted in part, but 陈立 is not 陈立新.
                if not any(held == value or held.startswith(value) and not re.match(rf"[{_HAN}\w]", held[len(value):])
                           or value.startswith(held) and not re.match(rf"[{_HAN}\w]", value[len(held):]) for held in values):
                    return True
            elif value in names and re.fullmatch(_ROLE, label) and not _NEUTRAL.search(label) and label not in labels and not (
                    (side := re.fullmatch(r"(?:实际)?([付收])款[人方]", label)) and (side[1], value) in paid):
                return True
    return False


# 未参与 and 没有参与 say the same, 不排除 and 排除 do not.
_NEGATION = re.compile(r"否认|排除|拒绝|(?:并|尚|从|均|都)?(?:没有|未曾?|没|不能?|非|无)")
_SPAN = re.compile(r"(自|从|起|至|到|止)\s*(?=(\d{4}-\d\d-\d\d))")


def _clauses(line, subjects):
    """[(its words, whom it speaks of, its negations)] of each clause. One that names nobody speaks of those its sentence names."""
    found = []
    for sentence in re.split(r"[。；;！!？?\n]", line):
        parts = re.split(r"[，,、|()]", sentence)  # 合同 A(已签署)尚未付款 denies the payment alone.
        whom = [{one for one in subjects if one in part} for part in parts]
        for part, named in zip(parts, whom):
            rest = re.sub("|".join(map(re.escape, sorted(subjects, key=len, reverse=True))) or "$^", " ", part)
            denied = tuple(word if word in ("否认", "排除", "拒绝") else "不" for word in _NEGATION.findall(rest))
            rest = re.sub(r"经查|确实|能够?|可以|曾经?|已经?|有(?=[^关])", " ", _NEGATION.sub(lambda match: " " if match[0] in ("否认", "排除", "拒绝") else "", rest))
            words = _terms(_without_amounts(rest)) | {re.sub(r"\s", "", one) for one in re.findall(rf"(?<![\d.,-])\d+\s*[{_HAN}]|^\s*[男女]\s*$", _DATE.sub(" ", rest))}
            of = {re.sub(r"\s", "", one) for one in re.findall(r"(?:合同|协议|凭证|发票|订单|单据|流水)\s*[A-Za-z0-9]+", rest)}
            # 合同 A before a bracket says nothing of it yet.
            words = words | of if words - {one[:2] for one in of} else set()
            found.append((frozenset(words), frozenset(named or set().union(*whom)), denied))
    return found


def _contrary(text, records):
    """Whether a clause says of one person what the originals say of another, or denies what they state, or the other way round:
    周敏参与作案 of 周敏未参与作案, and 水电费由甲方承担 where 乙方 bears it."""
    wholes = {r.whole for r in records}
    persons = {name for whole in wholes for name in _persons(whole, records)}
    # 出租方(甲方):陈立 gives one person three names.
    same = {}
    for whole in wholes:
        for match in re.finditer(rf"{_FIELD}[ \t]*([^\s,;。|]+)", whole, re.M):
            if match[3] in persons:
                group = {word for word in (match[1], match[2], match[3]) if word and (word == match[3] or re.fullmatch(rf"{_ROLE}|[甲乙丙丁]方", word))}
                for word in group:
                    same.setdefault(word, set()).update(group)
    subjects = persons | same.keys() | {side for whole in wholes for side in re.findall(r"[甲乙丙丁]方", whole)}
    told = [clause for line in {"|".join(value for _, value in r.grid) if r.grid else _plain(r.line) for r in records if r.sure}
            for clause in _clauses(line, subjects)]
    spans = {match.groups() for r in records if r.sure for match in _SPAN.finditer(_plain(r.line))}
    header = ""
    for line in text.splitlines():
        header = (header or line) if "|" in line else ""
        if _HEADING.fullmatch(line) or header == line != "" or re.search(r"是否|[?？]\s*$", line):
            continue
        plain = _plain(line)
        for word, day in (match.groups() for match in _SPAN.finditer(plain)):
            if (word, day) not in spans and any(day == other and (word in "自从起") != (at in "自从起") for at, other in spans):
                return True
        for words, whom, denied in _clauses(plain, subjects):
            # 投资收益 alone names a thing and states nothing of it.
            if not whom and not denied and plain.strip("。 ") == re.sub(r"[，,、|()已了是为有]", "", plain).strip("。 ") and len(plain) < 8:
                continue
            near = [(others, no) for theirs, others, no in told if words and words <= theirs]
            if near and not any(no == denied and (not others or all(any(same.get(one, {one}) & same.get(other, {other}) for other in others) for one in whom))
                                for others, no in near):
                return True
    return False


# A number that is neither an amount with its unit, nor a date, nor a number of a document or an account.
_LOOSE = re.compile(r"(?<![A-Za-z0-9.,/-])([+-]?\d[\d,]*(?:\.\d+)?)(?![\d.,]*\d)\s*(%|(?:个月|个|年|月|天|日|周|期|次|笔|份|人|户|套|台|件|张|倍|成|小时|分钟|平方|吨|公斤|千克|米|条|项|名|折)|)(?![A-Za-z-])")
# 合同001, 001号合同: the number of a record. Whose amount it is, the strict reader compares.
_RECORD = re.compile(r"(?:合同|协议|收据|凭证|发票|订单|单据|流水|案|编|单|票)号?$|字第$")
_NUMBERED = re.compile(r"\s*号?的?\s*(?:合同|协议|收据|凭证|发票|订单|单据|流水)")
_UNIT_TITLE = re.compile(r"元|[A-Z]{3}|[$€£¥￥]")
_PAGE = re.compile(r"第\s*\d+\s*(?:页|行|张幻灯片)|\[\d+\]|(?<=\()\d+(?=\))")


@functools.lru_cache(maxsize=4096)
def _loose(text):
    """[(number, its measure, the word beside it)]"""
    # What the strict reader takes for an amount, 金额(元)=12 included, is compared there.
    held = {f.value for f in amount_binding.assertions(text)[1] if f.value is not None and f.currency}
    text, found = _DATE.sub(" ", _PAGE.sub(" ", _without_amounts(_IDENTIFIER.sub(" ", re.sub(r"[*_]+", "", text))))), []
    for match in _LOOSE.finditer(text):
        if held and Decimal(match[1].replace(",", "")) in held:
            continue
        before = re.search(rf"([{_HAN}]*)[^{_HAN}\w]*$", re.sub(r"(?:[为是共达约计]|合计)*[\s:|]*$", "", text[:match.start()]))[1]
        if not match[2] and (_RECORD.search(before) or _NUMBERED.match(text, match.end())):
            continue
        found.append((match[1].replace(",", "").lstrip("+"), match[2], re.sub(r"^(?:合同|协议|约定|规定|其中|以及|另有|并且?|[本该其])+(?=.)", "", before)))
    return found


def _unnumbered(text, title, records):
    """Whether a number without a unit, or with a measure such as 个月 or %, is not in the original under the same words."""
    header = ""
    for line in text.splitlines():
        header = (header or line) if "|" in line else ""
        if header and header != line:
            if _loose_cells(header, line, title + "\n" + text, records):
                return True
        elif any(_loose_words(_plain(part).strip(), title + "\n" + text, records) for part in re.split(r"(?<=[。；;！!？?])", line)):
            return True
    return False


def _loose_words(sentence, text, records):
    if not (mine := _loose(sentence)) or any(r.sure and _bare(sentence) in _own(r) for r in records):
        return False
    # 001在甲地签署。 is what the original says of 合同001.
    if any(r.sure and own.endswith(_bare(sentence)) and _RECORD.fullmatch(own.removesuffix(_bare(sentence))) for r in records for own in _own(r)):
        return False
    wanted = frozenset(amount for amount in _amounts(amount_binding.assertions(sentence)[1]) if amount[0])
    for r in records:
        if not r.sure or not wanted <= r.amounts:
            continue
        if r.grid:
            # One value stands for the whole row only where the row has no second one.
            values = [value for _, value in r.grid if re.fullmatch(r"[+-]?\d[\d,]*(?:\.\d+)?%?", value)]
            told = (len(values) == 1 == len(mine) and values[0].replace(",", "").rstrip("%") == mine[0][0]
                    and _covered(sentence, r.record + "\n" + "\n".join(title for title, _ in r.grid)))
        else:
            here, record = set(_loose(r.record)), r.title + "\n" + r.record
            told = here.issuperset(mine) and (bool(wanted) or _covered(sentence, record) and _ordered(sentence, record))
        if told and _unit_told(mine, r, text):
            return False
    return True


def _unit_told(mine, source, text):
    """A bare number passes without a unit only where the original has none."""
    return all(measure for _, measure, _ in mine) or all(unit in _plain(text).upper().replace(" ", "") for unit in source.units)


def _loose_cells(header, line, text, records):
    # Without a border, a row whose first cell is empty begins with the bar that ends it.
    if line.lstrip().startswith("|") and not header.lstrip().startswith("|"):
        line = "|" + line
    cells = [(_bare(a), _bare(b)) for a, b in zip(amount_binding._cells(header), amount_binding._cells(line))]
    # Under 价款(元), or beside a currency column, it is an amount with its unit.
    held = {f.value for f in amount_binding.assertions(f"{header}\n{re.sub('[^|]+', '---', header.strip())}\n{line}")[1] if f.value is not None and f.currency}
    cells = [(a, b) for a, b in cells if not (re.fullmatch(r"[+-]?\d[\d,]*(?:\.\d+)?", b) and Decimal(b.replace(",", "")) in held)]
    numbers = [(a, b) for a, b in cells if not _UNIT_TITLE.search(a) and not _RECORD.search(a) and re.fullmatch(r"[+-]?\d[\d,]*(?:\.\d+)?%?", b)]
    if not numbers:
        return len(cells) == 2 and any(measure for _, measure, _ in _loose(cells[1][1])) and not any(r.grid and set(cells) <= set(r.grid) for r in records) and _loose_words(":".join(b for _, b in cells), text, records)
    for r in records:
        if not r.sure:
            continue
        if r.grid and all(not b or (a, b) in r.grid or not _LAYOUT.sub("", a) and b in {value for _, value in r.grid} for a, b in cells):
            plain = [(b, "", "") for _, b in numbers if not b.endswith("%")]
            if not plain or _unit_told(plain, r, text):
                return False
        elif not r.grid and len(cells) == 2 and re.sub(r"\s|:", "", r.line).strip("。") == "".join(b for _, b in cells):
            return not _unit_told([(numbers[0][1], "", "")], r, text)
    return True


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
    if _misplaced(text, title, records) or _misnamed(text, records) or _regrouped(text, records) or _contrary(text, records) or _unnumbered(text, title, records):
        return None
    # An original that corrects an amount, or says that one is missing, is left to the strict comparison as a whole.
    # 币种 as the title of a column corrects nothing.
    if any(_CHANGED.search(re.sub(r"币种(?=\s*(?:[|,]|$))", "", _without_amounts(_plain(source.line)).strip())) or amount_binding._NO_VALUE.search(_plain(source.line))
           or any(f.revision for f in source.facts) for source in records):
        return text
    if not records or _CHANGED.search(_without_amounts(_plain(text))):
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
