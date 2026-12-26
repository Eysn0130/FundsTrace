"""The original's own sentences for a numbered question whose answer could not be verified.

No model takes part. A sentence is listed because it writes the asked number, never because an amount
matches. Nothing here says what a sentence means or to whom an amount belongs."""
import csv
from decimal import Decimal
import re
from pathlib import Path
from typing import NamedTuple
import unicodedata

from . import amount_binding, evidence
from .materials import IMAGES, PLAIN, reread, tabular

LEAD = "以下摘自写有所问编号的文件，未必直接回答问题。这里只列出部分原文，是否有变更或作废请看原件。"
MANY = "相关记载较多，未逐句列出，请打开原件："
ELSEWHERE = "以下文件也写有所问编号，但原文不便逐句摘出，请打开原件："
UNNUMBERED = "以下文件另有没写编号的金额，无法确认属于哪一份，请打开原件："
PARTIAL = "没写编号的句子是否属于所问编号、其他条款有无变更，请打开原件核对："
SCANNED = "以下是图像识别稿，识别文字没有列入，请打开原件逐页核对："
MISSED = "本次检索漏掉了写有 {} 的文件，没有采用模型的回答。以下由程序从当前版本查出。"
RELATED = "以下文件也写有所问编号或相近编号，没有列入，请打开原件核对："

NEAREST = "以下是检索到的相关原文，未必直接回答问题。这里只列出部分句子，请打开原件核对。"
OPEN = "以下文件与问题有关，但没有能直接摘出的句子，请打开原件："

MAX_NEAR = 6
MAX_ROWS, MAX_TEXT, MAX_ROW, MAX_FILES = 20, 6000, 600, 20
# The verification failures after which the original may speak for itself. The sentences are chosen by the asked number
# alone, so an answer that mixed up two records does not matter. An unmatched file keeps its plain notice: the
# sentences could be another file's.
UNSEARCHED = "identifier_not_in_retrieved_chunks"
REASONS = {"amount_from_other_source", "amount_scope", "result", "payment_not_proven", "unverified_identifier",
           "scan_requires_original", "identifier_conflict", "statement",
           "unsupported_qualification", UNSEARCHED}
# Words that can withdraw or replace what another sentence of the same document says. No list is complete, so a
# listed amount without a number of its own always comes with PARTIAL.
CHANGES = evidence.CHANGES
# Another agreement that is mentioned without a number of its own.
_OTHER = re.compile(r"(?:附|另|补充|第[二三四五]份|前述|原|主|分包|框架|变更|续签)[^。；;\n本该此]{0,12}(?:合同|协议)|(?:合同|协议)[^。；;\n]{0,4}[（(]?[二三四五][)）]")
# A clause every contract carries: a later supplement is possible, none is said to exist.
_OPTIONAL = re.compile(r"(?:可以?|应当?)(?:由?双方)?(?:协商)?(?:另行)?(?:协商)?(?:签[订署]|订立)补充协议")
# What may stand before the bare word for the document's own agreement.
_OWN = re.compile(r"(?:[本该此按依据照因在除凡与和及或对至自经]|订立|签[订署]|履行|执行|变更|解除|终止|违反|遵守|双方|[一甲乙]方|条)\s*$")
_CONCLUDED = re.compile(r"(?:订立|签[订署]|履行|执行)\s*$")
_OUTSIDER = re.compile(r"[丙丁戊]|公司|个人|第三[人方]")
_NAMING = re.compile(r"[#\s]*(?:合同|协议)书?(?:名称|[一二三四五六七八九十\d（(：:])")
# A document with two different totals states them for two matters, whatever its headings call them.
_TOTAL = re.compile(r"(?<!剩余)(?<!其余)(?<!首付)(?:总价款?|总额|总金额|[总合共]计|合同价款?|价款|货款)[^。；;，,\d]{0,20}?(?P<value>"
                    + amount_binding._VALUE.pattern + r")\s*(?P<scale>[万亿]?)\s*(?![%％‰])(?=[元圆整]|" + amount_binding._UNIT + r"|\W|$)")
_MONEY = re.compile(rf"\d\s*[万亿]?\s*(?:{amount_binding._UNIT})|\d\.\d\d(?!\d)|{amount_binding._UNIT}\s*\d|[{amount_binding._HAN}]{{2,}}\s*[元圆]")
_ATTACHED = re.compile(r"[#\s（(]*(?:附件|附表|附录|报价|另行)")
_MATTER = re.compile(r"[到入]账|回单|支付|付款|退款|收款")
_RULE = re.compile(r"\s*\|?[\s:|-]+\|?\s*")
_CARRIED = re.compile(r"\s*本次[^，,]{0,12}登记")
_COLUMN = re.compile(r"(?:^| \| )([A-Z]{1,3}\d+|第 \d+ 列)　")
_DECIMAL = re.compile(r"\d\.\d|\d,\d{3}")
# Columns whose figures are not amounts. Any other column holding a figure has to name its unit.
_COUNTED = re.compile(r"编号|号$|日期|时间|期次|期数|数量|序号|年度|月份|备注|说明|原因|事由|用途|摘要|名称|姓名|[人方]$|电话|比例|税率")
_HEADING = re.compile(r"\s*#")
_ITEM = re.compile(r"\s*(?:#|[-*+>]\s|\d+[.、)）]|[（(]?[一二三四五六七八九十]+[)）、.]|第[一二三四五六七八九十百\d]+[条章节款])")
_NUMBERED = re.compile(r"\s*(?:(?:合同|协议|登记|流水|订单|借据|单据)(?:编?号)?\s*[：:]?\s*)?" + evidence.CODE.pattern)
_CLAUSE = re.compile(r"第[一二三四五六七八九十百\d]+[条章节款][^，,。；;：:]{0,20}")
_FIELD = re.compile(r"\s*[^\s：:，,。]{1,12}[：:]")
_ENDED = re.compile(r"[。；;！!？?：:…][”」』’\"）)]?\s*$")


class Row(NamedTuple):
    block: int
    start: int
    end: int
    text: str
    # A table row shown as "列名：值", or a sentence whose line breaks are shown.
    shown: str = ""
    # Whether the sentence or row stands whole, with every figure under a name that is certain.
    readable: bool = True
    # The number of its table in this document, and whether it is the table's title rather than a row.
    table: int = 0
    title: bool = False


def _cells(text):
    """Physical spreadsheet or document cells as {column: value}."""
    hits = list(_COLUMN.finditer(text))
    return {re.sub(r"(?<=[A-Z])\d+$", "", hit[1]): text[hit.end():hits[i + 1].start() if i + 1 < len(hits) else len(text)].strip()
            for i, hit in enumerate(hits)}


def _text_cells(line, suffix):
    """The cells of one written table line, or {} when they cannot be told apart."""
    if suffix == ".csv":
        try:
            values = next(csv.reader([line], strict=True))
        except (csv.Error, StopIteration):
            return {}
    else:
        line = line.strip().removeprefix("|")
        values = re.split(r"(?<!\\)\|", re.sub(r"(?<!\\)\|$", "", line))
    return {str(n): value.strip() for n, value in enumerate(values)}


def _certain(body, header, gaps):
    """Whether every row of the table reads under this one header line."""
    names = list(header.values())
    if gaps or not body or len(names) < 2 or not all(names) or len(set(names)) != len(names) or any(
            re.search(r"\d", name) for name in names):
        return False
    numbered = {column for _, _, _, _, cells in body for column, value in cells.items()
                if any(owner.number for owner in amount_binding.subjects(f"{header.get(column, '')}：{value}"))}
    for *_, text, cells in body:
        values = {column: value for column, value in cells.items() if value}
        # A second header, a note across the row, or a number left blank because it is merged with the row above.
        if (len(values) < 2 or not set(cells) <= set(header) or set(values.values()) & set(names)
                or not any(re.search(r"\d", value) for value in values.values())
                or any(not values.get(column) for column in numbered)
                or CHANGES.search(text) and not any(o.number for o in amount_binding.subjects(text))):
            return False
    return True


def _table(rows, number, *, equal, gaps, doubtful):
    """Show each row under its own column names. `rows` is [(block, start, end, text, {column: value})]."""
    titles = []
    while rows and not equal and len(rows[0][4]) == 1:
        titles.append(rows.pop(0))
    yield from (Row(b, s, e, text, table=number, title=True) for b, s, e, text, _ in titles)
    if not rows:
        return
    header, body = rows[0][4], rows[1:]
    known = (not doubtful and not any("单位" in row[3] for row in titles) and _certain(body, header, gaps)
             and not (equal and any(len(row[4]) != len(header) for row in body)))
    yield Row(*rows[0][:4], "", known, number)
    for block, start, end, text, cells in body:
        readable = known
        for column, value in cells.items() if known else ():
            name = header[column]
            if (_DECIMAL.search(value) or re.search(r"\d", value) and not _COUNTED.search(name)
                    and not evidence.CODE.search(value)):
                readable = readable and bool(re.search(amount_binding._UNIT + "|%|％", name + value))
        shown = "，".join(f"{header[c]}：{v}" for c, v in cells.items() if v) if known else ""
        yield Row(block, start, end, text, shown, readable, number)


def _join(text):
    """A page's line breaks are not words, but two figures on two lines are never joined into one."""
    return re.sub(r"\s*\n\s*", " ", re.sub(r"(?<=[^\x00-\x7f])\s*\n\s*(?=[^\x00-\x7f])", "", text))


def _whole(text):
    """A figure cut by a line break, or columns set out with spaces, cannot be read as a sentence."""
    if re.search(r"\d[.,，]?\s*\n\s*[.,，]?\d", text) or len(re.findall(r"\S(?:\t| {2,}|　| \| )(?=\S)", text)) > 1:
        return False
    loose = [hit for hit in re.finditer(r"\d[\d,]*\.\d+", text)
             if not re.match(rf"\s*(?:[万亿]?\s*(?:{amount_binding._UNIT})|%|％)", text[hit.end():])]
    return len(loose) < 2


def _sentences(block, offset, text):
    # A semicolon does not end a sentence: what follows it often limits the amount before it.
    for hit in re.finditer(r"[^。！!？?]+[。！!？?]*[”」』’\"）)]?", text):
        body = hit[0]
        lead = len(body) - len(body.lstrip())
        if body.strip():
            yield Row(block, offset + hit.start() + lead, offset + hit.start() + len(body.rstrip()),
                      _join(body.strip()), re.sub(r"\s*\n\s*", " / ", body.strip()), _whole(body.strip()))


def _runs_on(line, following):
    """Whether a written line continues on the next one."""
    if not line.strip() or not following.strip() or _HEADING.match(line) or _ITEM.match(following):
        return False
    if re.search(r"[，,、（(]\s*$", line):
        return True
    if _CLAUSE.fullmatch(line.strip()):
        return False
    if _NUMBERED.match(following) and not re.search(r"(?:合同|协议|号|的)\s*$", line):
        return False
    return not (_ENDED.search(line) or _FIELD.match(following) or _FIELD.match(line) and len(line.strip()) < 30)


def _paragraphs(text):
    """(start, text) of a page's or paragraph's parts between empty lines."""
    start = 0
    for gap in re.finditer(r"\n\s*\n", text):
        yield start, text[start:gap.start()]
        start = gap.end()
    yield start, text[start:]


def units(name, blocks):
    """The document's own sentences and table rows in physical order, each with its position."""
    suffix = Path(name).suffix.lower()
    result, table, group, tables = [], [], None, 0
    doubtful = any(re.search(r"单位\s*[:：为]\s*[^，,。]{0,4}[元圆]", block["text"]) for block in blocks)

    def close():
        nonlocal tables
        if table:
            tables += 1
            lines = [int(n) for row in table if (n := (re.findall(r"第 (\d+) 行(?:（隐藏[^（）]*）)?$", blocks[row[0]]["where"]) or [""])[0])]
            gaps = suffix == ".xlsx" and any(b - a != 1 for a, b in zip(lines, lines[1:]))
            result.extend(_table(table[:], tables, equal=suffix in PLAIN, gaps=gaps, doubtful=doubtful))
            table.clear()

    def broken():
        """Text continues over the last break, so neither side is a whole sentence."""
        result[-2:] = [row._replace(readable=False) for row in result[-2:]]

    last = ""
    for index, block in enumerate(blocks):
        text, where = block["text"], block["where"]
        if tabular(name, where) and block.get("aside") != "apart":
            key = where.rpartition(" · ")[0]
            if key != group:
                close()
                group = key
            table.append((index, 0, len(text), text, _cells(text)))
            continue
        if suffix not in PLAIN:
            close()
            group = None
            if block.get("aside") == "apart":
                # Its first words say that it is no current text, so it is never quoted in part.
                result.append(Row(index, 0, len(text), _join(text), text))
                continue
            for start, part in _paragraphs(text):
                for row in _sentences(index, start, part):
                    result.append(row)
                    if suffix == ".pdf" and index and row.start == len(text) - len(text.lstrip()) and len(result) > 1 and (
                            row.text[0].isdigit() or not _ENDED.search(result[-2].text)):
                        broken()
            continue
        # Written lines: table lines stay apart, and a sentence may run over several lines.
        start, held, lines = 0, None, text.splitlines(keepends=True)
        for n, line in enumerate(lines):
            piped = bool(line.strip()) and (suffix == ".csv" or line.strip().startswith("|"))
            if piped:
                if not _RULE.fullmatch(line):
                    table.append((index, start, start + len(line.rstrip("\r\n")), line.rstrip("\r\n"),
                                  _text_cells(line.rstrip("\r\n"), suffix)))
            else:
                close()
                held = start if held is None else held
                following = lines[n + 1] if n + 1 < len(lines) else ""
                if not _runs_on(line, following):
                    over = not n and held == 0 and _runs_on(last, line)
                    for row in _sentences(index, held, text[held:start + len(line)]):
                        result.append(row)
                        if over and len(result) > 1:
                            broken()
                        over = False
                    held = None
            start += len(line)
        last = lines[-1] if lines else ""
    close()
    return result


def _family(owner):
    code = re.match(r"[A-Za-z]+(?:-[A-Za-z]+)*(?=-?\d)", owner.number)
    return code[0].upper() if code else ""


class Asked(NamedTuple):
    owners: frozenset

    def named(self, owners):
        return any(want.matches(owner) for want in self.owners for owner in owners)

    def first(self, text):
        """Whether the first number the text writes is an asked one. None when it writes none."""
        found = [(start, owner.number) for start, _, owner in amount_binding.mentions(text) if owner.number]
        found += [(hit.start(), hit[0]) for hit in evidence.CODE.finditer(text)]
        return min(found)[1].casefold() in {want.number.casefold() for want in self.owners} if found else None

    def rival(self, owners):
        """Another record of the same sort as an asked one."""
        return any(owner.kind == want.kind and owner.kind or _family(owner) == _family(want)
                   for owner in owners if owner.number and not self.named([owner]) for want in self.owners)


def _unnamed(text):
    """Another agreement without a number: one described ("备件采购合同"), named, or a title of its own. "本合同" and
    the bare word ("合同签订后") are the document's own, unless someone else is said to conclude it."""
    text = _OPTIONAL.sub("", text)
    if _OTHER.search(text) or _NAMING.match(text) or len(text) <= 30 and re.search(r"(?<![本该此])(?:合同|协议)书?$", text):
        return True
    return any(not owner.number and re.search(r"[一-鿿]\s*$", text[:start]) and (
        not _OWN.search(text[:start]) or _CONCLUDED.search(text[:start]) and _OUTSIDER.search(text))
               for start, _, owner in amount_binding.mentions(text))


def _totals(text):
    """The totals a sentence states, as amounts that compare whatever their notation."""
    for hit in _TOTAL.finditer(text):
        han = hit["han"]
        value = amount_binding._han_value(han, "") if han else Decimal(hit["value"].replace(",", ""))
        yield hit[0] if value is None else value * {"": 1, "万": 10**4, "亿": 10**8}[hit["scale"]]


def _named_in(row):
    return amount_binding.subjects(row.shown if row.table and row.shown else row.text)


def _selection(rows, asked):
    """(row index, whether it writes no number itself) to list, and whether unnumbered amounts were left out."""
    owners = [_named_in(row) for row in rows]
    money = [bool(_MONEY.search(row.text)) for row in rows]
    named = [i for i, found in enumerate(owners) if asked.named(found)]
    chosen = dict.fromkeys(named, False)
    for i in named:
        # The rule the answer check itself uses: a registration's next line states that registration.
        if (i + 1 < len(rows) and re.match(r"\s*登记编号", rows[i].text) and not owners[i + 1]
                and _CARRIED.match(rows[i + 1].text)):
            chosen[i + 1] = True
    totals = {value for i, row in enumerate(rows)
              if not row.table and (i in chosen or not any(o.number for o in owners[i])) for value in _totals(row.text)}
    # Below its number a document may still give its own title, among fields and before any sentence.
    title = next((i for i in range(named[0] + 1, len(rows)) if not (_FIELD.match(rows[i].text) and len(rows[i].text) < 30
                                                                    and not _ENDED.search(rows[i].text))), None)
    own = title is not None and re.fullmatch(r"[#\s]*[^。；;，,：:附另补二三四五]{0,30}(?:合同|协议)书?", rows[title].text)
    alone = (len(asked.owners) == 1 and len(totals) < 2 and not any(asked.rival(found) for found in owners)
             and not any(_unnamed(row.text) for i, row in enumerate(rows)
                         if i > named[0] and not row.table and not (own and i == title)))
    # An unnumbered sentence is listed only while the nearest number above it is the asked one.
    left = follows = False
    for i, row in enumerate(rows):
        first = asked.first(row.text)
        follows = first if first is not None else follows and not _ATTACHED.match(row.text)
        if i in chosen or row.table and not row.title:
            continue
        # What can withdraw or change the listed text is listed whichever number it writes.
        if CHANGES.search(row.text):
            chosen[i] = not first
        elif first is None and (money[i] or _MATTER.search(row.text)):
            if alone and follows:
                chosen[i] = True
            else:
                left = left or money[i]
    for number in {rows[i].table for i in chosen if rows[i].table}:
        # A table's own title, or the line right above a written table, belongs to its rows.
        top = next(i for i, row in enumerate(rows) if row.table == number)
        above = [i for i, row in enumerate(rows) if row.table == number and row.title] or (
            [top - 1] if top and not rows[top - 1].table else [])
        for i in above:
            chosen.setdefault(i, True)
    return sorted(chosen.items()), left


def _where(block, row):
    where = block["where"].removeprefix("原文 · ")
    if span := re.fullmatch(r"第 (\d+) 至 \d+ 行", where):
        return f"第 {int(span[1]) + block['text'][:row.start].count(chr(10))} 行"
    return where


def _plain(text):
    return re.sub(r"[‐-―−－﹣]", "-", unicodedata.normalize("NFKC", text)).casefold()


def _score(text, words):
    return sum(word in text for word in words)


def _hits(text, words):
    """Where the shown sentence uses the question's words, as [start, end) with touching pairs joined."""
    spans = []
    for start in sorted({m.start() for word in words for m in re.finditer(re.escape(word), text)}):
        if spans and start <= spans[-1][1]:
            spans[-1][1] = start + 2
        else:
            spans.append([start, start + 2])
    return spans


def _listing(ident, blocks, listed, chosen, asked=None):
    """The chosen rows in their order, with the lines that put them in doubt."""
    under = evidence.doubted([row.text for row in listed])
    recants = [i for i, row in enumerate(listed) if evidence.RECANTS.search(row.text)]
    named = [any(owner.number for owner in _named_in(row)) for row in listed]
    chosen = {*chosen, *(under[i] for i in chosen if i in under), *recants}
    for i in sorted(chosen):
        # What follows may take the sentence back.
        while i + 1 < len(listed) and not listed[i + 1].table and evidence.turns(listed[i + 1].text) and (
                not named[i + 1] or evidence.TURNS.match(listed[i + 1].text.strip())):
            i += 1
            chosen.add(i)
    # The number written above a sentence tells whose it is.
    chosen = sorted(chosen | {above for i in chosen if (above := next((k for k in range(i, -1, -1) if named[k]), None)) is not None})
    for i in chosen:
        row = listed[i]
        numbered = [owner for owner in _named_in(row) if owner.number]
        other = bool(asked and numbered) and not asked.named(numbered)
        yield {"id": ident, "position": (row.block, row.start, row.end), "where": _where(blocks[row.block], row),
               "text": row.shown or row.text, "bare": not numbered, "other": other,
               "free": not (other or recants or i in under or i in under.values())}


def ranked(listed, documents, question):
    """The nearest sentence comes first, and the question's words are marked. The others keep their order."""
    words = evidence.question_words(evidence.SourceNames(documents).pattern.sub(" ", question))
    rows = listed["rows"]
    for row in rows:
        row["hits"] = _hits(row["text"], words)
    # A sentence of another record, or one that a line above it or beside it puts in doubt, stays where it stands.
    free = [i for i, row in enumerate(rows) if row["free"]]
    if free:
        first = max(free, key=lambda i: (_score(rows[i]["text"], words), -i))
        # A sentence without a number moves together with the number above it.
        above = next((k for k in range(first, -1, -1) if not rows[k]["bare"] and rows[k]["id"] == rows[first]["id"]), first)
        group = [rows[above]] if above != first else []
        rows[:] = [*group, rows[first], *(row for i, row in enumerate(rows) if i not in (above, first))]
    return listed


def nearest(folder, documents, question, retrieved):
    """For a question without a number: sentences of the retrieved originals that use its words, best first."""
    names = evidence.SourceNames(documents)
    plain = names.pattern.sub(" ", question)
    if any(owner.number for owner in amount_binding.subjects(plain)):
        return None
    words, found, opened, scans, texts = evidence.question_words(plain), [], [], [], []
    for doc in documents:
        if doc["id"] not in retrieved:
            continue
        if doc.get("scans") or Path(doc["name"]).suffix.lower() in IMAGES:
            scans.append(doc["id"])
            continue
        try:
            blocks = reread(folder, doc)
        except (OSError, ValueError):
            return None
        listed = units(doc["name"], blocks)
        near = [(score, i) for i, row in enumerate(listed) if row.readable and len(row.shown or row.text) <= MAX_ROW
                and (score := _score(row.shown or row.text, words))]
        if not near:
            opened.append(doc["id"])
        found += [(score, len(texts), i) for score, i in near]
        texts.append((doc["id"], blocks, listed))
    rows, best = [], sorted(found, key=lambda item: -item[0])[:MAX_NEAR]
    for number, (ident, blocks, listed) in enumerate(texts):
        if chosen := {i for _, n, i in best if n == number}:
            block = list(_listing(ident, blocks, listed, chosen))
            if len(rows) + len(block) > MAX_ROWS or any(len(row["text"]) > MAX_ROW for row in block):
                opened.append(ident)
                continue
            rows += block
    notes = [(text, ids[:MAX_FILES]) for text, ids in ((OPEN, opened if not rows else []), (SCANNED, scans)) if ids]
    return {"lead": NEAREST, "rows": rows, "notes": notes} if rows or notes else None


def collect(folder, documents, question, retrieved=(), *, statement=False):
    """{"rows": [{"id", "position", "where", "text", "bare"}], "notes": [(sentence, [ids])]}, or None to keep the
    plain notice. `bare` marks a sentence that does not write the asked number itself. A recognized scan among the
    `retrieved` documents is always named, since its words may misread the number. A held `statement` is not about an
    amount, so a document that names no other record also gives its other sentences on the question."""
    names = evidence.SourceNames(documents)
    scope = names.select(question, {part["id"] for doc in documents for part in doc.get("parts") or [doc]})
    owners = amount_binding.subjects(names.pattern.sub(" ", question))
    if scope is None or not owners or any(not owner.number for owner in owners):
        return None
    # Two spellings may be two records, and nothing here can tell which one was asked.
    codes = {value.casefold() for value in evidence.CODE.findall(names.pattern.sub(" ", question))}
    if any(len(spellings) > 1 for spellings in evidence.identifier_spellings(documents, codes).values()):
        return None
    asked = Asked(owners)
    found, related = {}, []
    for doc in documents:
        text = [row["text"] for row in doc.get("locations", ())]
        here = [owner for part in text for owner in amount_binding.subjects(part)]
        if asked.named(here) and any(part["id"] in scope for part in doc.get("parts") or [doc]):
            found[doc["id"]] = doc, here
        elif any(re.search(r"(?<![a-z0-9])" + re.escape(_plain(want.number)) + r"(?!\d)", _plain("\n".join([doc["name"], *text])))
                 for want in owners if re.search(r"[A-Za-z]|\d{6}", want.number)):
            related.append(doc["id"])
    for want in owners:
        kinds = {owner.kind for _, here in found.values() for owner in here if owner.kind and want.matches(owner)}
        if not want.kind and len(kinds) > 1:
            return None
    # Every asked number has to be in these originals. Otherwise one record would stand in for the missing other.
    if not all(any(want.matches(owner) for _, here in found.values() for owner in here) for want in owners):
        return None
    words = evidence.question_words(names.pattern.sub(" ", question))
    rows, many, elsewhere, unnumbered, partial, size = [], [], [], [], [], 0
    scans = [doc["id"] for doc in documents if (doc.get("scans") or Path(doc["name"]).suffix.lower() in IMAGES)
             and (doc["id"] in found or doc["id"] in related or doc["id"] in retrieved)]
    related = [ident for ident in related if ident not in scans]
    for ident, (doc, _) in found.items():
        if ident in scans:
            continue
        try:
            blocks = reread(folder, doc)
        except (OSError, ValueError):
            # The version cannot be read back whole, so no part of it is quoted.
            return None
        listed = units(doc["name"], blocks)
        picked, left = [], False
        if any(asked.named(_named_in(row)) for row in listed):
            picked, left = _selection(listed, asked)
        chosen = {i for i, _ in picked}
        if not chosen or any(not listed[i].readable or len(listed[i].shown or listed[i].text) > MAX_ROW for i in chosen):
            elsewhere.append(ident)
            continue
        if statement and all(any(want.matches(owner) for want in owners) for owner in found[ident][1] if owner.number):
            near = sorted(((_score(row.shown or row.text, words), i) for i, row in enumerate(listed)
                           if i not in chosen and row.readable and not row.table and len(row.shown or row.text) <= MAX_ROW
                           and not _MONEY.search(row.text)), key=lambda item: -item[0])
            chosen |= {i for score, i in near[:MAX_NEAR] if score}
        picked = list(_listing(ident, blocks, listed, chosen, asked))
        length = sum(len(row["text"]) for row in picked)
        if len(rows) + len(picked) > MAX_ROWS or size + length > MAX_TEXT:
            many.append(ident)
            continue
        if left:
            unnumbered.append(ident)
        if len(picked) < len(listed) or any(row["bare"] for row in picked):
            partial.append(ident)
        size += length
        rows += picked
    if not (rows or many or elsewhere or scans):
        return None
    notes = [(text, ids) for text, ids in ((MANY, many), (ELSEWHERE, elsewhere), (UNNUMBERED, unnumbered),
                                          (PARTIAL, partial), (SCANNED, scans), (RELATED, related)) if ids]
    return {"rows": rows, "notes": [(text if len(ids) <= MAX_FILES else
                                     f"{text.removesuffix('：')}（共 {len(ids)} 份，列出前 {MAX_FILES} 份）：", ids[:MAX_FILES])
                                    for text, ids in notes]}
