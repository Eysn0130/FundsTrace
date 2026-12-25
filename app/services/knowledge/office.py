"""Read the parts of an Office Open XML file as labelled passages.

Nothing disappears silently: text is yielded as (where, text), and whatever cannot be read is counted in an
`Unread` with its place. A place is a physical position in the file, never a guess about the printed page.
"""
from io import BytesIO
from itertools import groupby
import posixpath
import re
from zipfile import BadZipFile, ZipFile

from lxml import etree

GAP = {"公式": "〔公式〕", "特殊符号": "〔符号〕", "域": "〔域〕"}
# Why a passage stands apart. APART is no current text: it is neither indexed nor used for or against a statement.
# HIDDEN and REMARK are indexed, and an answer that rests on them alone shows the original with its place instead.
APART, HIDDEN, REMARK = "apart", "hidden", "remark"
_MEASURE = {"图片": "张", "音视频": "段"}
# The check boxes and ticks that forms write in a symbol font. Any other symbol is reported.
_SYMBOLS = {"wingdings": {0x6F: "☐", 0x71: "☐", 0xA8: "☐", 0xFB: "✗", 0xFC: "✓", 0xFD: "☒", 0xFE: "☑"},
            "wingdings 2": {0x50: "✓", 0x51: "☒", 0x52: "☑", 0x53: "☒", 0xA3: "☐"}}


class Unread:
    """What the reader leaves out, by kind and place."""

    def __init__(self):
        self.found = {}

    def add(self, kind, where="", count=1):
        if count:
            places = self.found.setdefault(kind, {})
            places[where] = places.get(where, 0) + count

    def lines(self):
        result = []
        for kind, places in self.found.items():
            named = [place for place in places if place]
            text = f"{kind} {sum(places.values())} {_MEASURE.get(kind, '处')}"
            result.append(text + (f"（{'、'.join(named[:3])}{' 等' if named[3:] else ''}）" if named else ""))
        return result


def local(node):
    """The element's name without its namespace, so that transitional and strict files read alike."""
    return node.tag.rpartition("}")[2] if isinstance(node.tag, str) else ""


def attr(node, name, default=None):
    """An attribute whichever namespace it is written in."""
    for key, value in node.attrib.items():
        if key.rpartition("}")[2] == name:
            return value
    return default


def children(node, *names):
    return [child for child in node if local(child) in names] if node is not None else []


def child(node, *path):
    for name in path:
        node = next(iter(children(node, name)), None)
    return node


def on(node):
    """A switch element: present means on unless it says otherwise."""
    return node is not None and (attr(node, "val") or "true").lower() not in ("0", "false", "off", "none")


def compact(where):
    return where.replace(" · ", " ")


def alternative(node):
    """The one branch of an AlternateContent that is shown. Reading both would state everything twice."""
    branches = [*children(node, "Choice"), *children(node, "Fallback")]
    return next((b for b in branches if len(b)), None)


class Package:
    def __init__(self, data):
        try:
            self.zip = ZipFile(BytesIO(data))
        except BadZipFile:
            raise ValueError("Damaged office package") from None
        names = self.zip.namelist()
        self.names = {name.lower(): name for name in names}
        if len(self.names) != len(names):
            raise ValueError("Ambiguous office package")
        self.opened = {}

    def xml(self, path):
        """The root of a part, or None when the package has no such part."""
        if path not in self.opened:
            name = self.names.get(path.lower())
            root = None
            if name is not None:
                parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, remove_comments=True,
                                         remove_pis=True)
                root = etree.fromstring(self.zip.read(name), parser)
                if root.getroottree().docinfo.internalDTD is not None:
                    raise ValueError("Unexpected document markup")
            self.opened[path] = root
        return self.opened[path]

    def links(self, path):
        """{relationship id: (kind, target part)}. A target outside the file has no part."""
        folder, _, name = path.rpartition("/")
        root = self.xml(f"{folder}/_rels/{name}.rels".lstrip("/"))
        result = {}
        for row in children(root, "Relationship"):
            target = row.get("Target", "")
            if row.get("TargetMode") == "External":
                part = None
            else:
                part = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
            result[row.get("Id")] = row.get("Type", "").rpartition("/")[2], part
        return result

    def linked(self, path, *kinds):
        return [part for kind, part in self.links(path).values() if kind in kinds and part]

    def main(self):
        part = next(iter(self.linked("", "officeDocument")), None)
        root = self.xml(part) if part else None
        if root is None:
            raise ValueError("Missing main document")
        return part, root

    def leftovers(self, unread):
        """Name text in a part that no reader opened, so that an unknown part cannot disappear."""
        for lower, name in self.names.items():
            if (lower.endswith(".xml") and name not in self.opened and not re.search(
                    r"^(?:docprops|customxml)/|/(?:charts|chartex|glossary|diagrams|handoutmasters|notesmasters|notesslides|"
                    r"slidelayouts|slidemasters)/", lower)):
                if any((row.text or "").strip() for row in self.xml(name).iter("{*}t")):
                    unread.add("其他部件")


def diagram(package, part, node, gone=None):
    """The words of a SmartArt graphic, one item per line, or None when its data part is missing."""
    _, target = package.links(part).get(attr(node, "dm"), ("", None))
    root = package.xml(target) if target else None
    if root is None:
        return None
    lines = [drawn(body, gone=gone) for point in children(child(root, "ptLst"), "pt") for body in children(point, "t")]
    return "\n".join(line for line in lines if line.strip())


def drawn(body, missing=None, gone=None):
    """The paragraphs of a DrawingML text body. `missing(kind)` hears of what they hold besides text.

    Struck-out words are moved to the list `gone`. Without one they stay in their place with a label."""
    def walk(node):
        for item in node:
            name = local(item)
            if name == "r":
                properties = child(item, "rPr")
                struck = properties is not None and properties.get("strike", "noStrike") != "noStrike"
                yield from ((struck, text) for _, text in walk(item))
            elif name == "t":
                yield False, item.text or ""
            elif name == "br":
                yield False, "\n"
            elif name == "tab":
                yield False, "\t"
            elif name in ("oMath", "oMathPara"):
                if missing:
                    missing("公式")
                yield False, GAP["公式"]
            elif name == "AlternateContent":
                if (branch := alternative(item)) is not None:
                    yield from walk(branch)
            elif not name.endswith("Pr"):
                yield from walk(item)
    return "\n".join(parted(walk(p), gone) for p in children(body, "p")).replace("\x0b", "\n")


def parted(pieces, gone=None):
    """The current words of (struck, text) pieces. Struck neighbours are one piece of `gone`."""
    text = []
    for struck, group in groupby(pieces, key=lambda row: row[0]):
        words = "".join(words for _, words in group)
        if not struck:
            text.append(words)
        elif words.strip() and gone is None:
            text.append(f"（带删除线：{words}）")
        elif words.strip():
            gone.append(words)
    return "".join(text)


# -- Word

# What a run's state means for the current text. The strongest of nested states counts.
_STATES = {"": "", "插入": "修订中插入、尚未接受的文字", "划去": "带删除线的文字", "隐藏": "隐藏文字",
           "移走": "修订中移到别处的文字", "删除": "修订中已删除的文字"}
_RANK = {state: n for n, state in enumerate(_STATES)}
_MARKS = {"del": "删除", "moveFrom": "移走", "ins": "插入", "moveTo": "插入"}
# Fields that show nothing, or only the page they stand on.
_SILENT = re.compile(r"\s*(?:PAGE|NUMPAGES|SECTION|SECTIONPAGES|XE|TC|TA|RD|SET|ASK|ADVANCE|PRINT|SEQ\b.*\\h|FORMTEXT)\b", re.I)


def stronger(state, name):
    """The state inside an element of this name."""
    return max(state, _MARKS.get(name, ""), key=_RANK.get)


class Word:
    def __init__(self, data, unread):
        self.package, self.unread = Package(data), unread
        self.main, self.root = self.package.main()
        self.part = self.main
        self.boxes, self.box, self.art = [], 0, 0
        self.fields, self.under = [], None
        self.anchors = {"footnote": {}, "endnote": {}, "comment": {}}
        self.asides = []  # (where, kind, text) of hidden text and tracked changes
        self._levels = self._numbering()

    def _numbering(self):
        """Whether a paragraph carries a number that Word generates and the file does not store as text."""
        root = next(iter(self._parts("numbering")), None)
        kinds = {}
        for row in children(root, "abstractNum"):
            for level in children(row, "lvl"):
                kinds[attr(row, "abstractNumId"), attr(level, "ilvl")] = attr(child(level, "numFmt"), "val") if (
                    child(level, "numFmt") is not None) else "decimal"
        lists = {attr(row, "numId"): attr(child(row, "abstractNumId"), "val") for row in children(root, "num")}
        self.styles = {attr(row, "styleId"): row for part in self._parts("styles") for row in children(part, "style")}
        return lambda number, level: kinds.get((lists.get(number), level), "none") not in ("bullet", "none")

    def _parts(self, kind):
        return [root for part in self.package.linked(self.main, kind) if (root := self.package.xml(part)) is not None]

    def _numbered(self, properties):
        """The paragraph's own list, or the one its style or a style below it gives."""
        level, seen = None, set()
        style = child(properties, "pStyle")
        while True:
            own = child(properties, "numPr")
            if level is None and child(own, "ilvl") is not None:
                level = attr(child(own, "ilvl"), "val")
            if child(own, "numId") is not None:
                return self._levels(attr(child(own, "numId"), "val"), level or "0")
            name = attr(style, "val") if style is not None else None
            if name in seen or name not in self.styles:
                return False
            seen.add(name)
            properties, style = child(self.styles[name], "pPr"), child(self.styles[name], "basedOn")

    def read(self):
        body = child(self.root, "body")
        if body is None:
            raise ValueError("Missing main document")
        yield from self.story("正文", body, main=True)
        yield from self.margins(body)
        for kind, name in (("footnote", "脚注"), ("endnote", "尾注"), ("comment", "批注")):
            yield from self.notes(kind, name)
        # Last, so that no line which is not part of the current text stands above one that is.
        for number, (where, kind, text) in enumerate(self.asides, 1):
            yield (f"{kind} {number}（{compact(where)}）", f"{_STATES[kind]}：{text}", HIDDEN if kind == "隐藏" else APART)
        self.package.leftovers(self.unread)

    def story(self, place, node, *, main=False, part=None, state=""):
        """One text flow and then the text boxes anchored in it."""
        self.part, self.fields = part or self.main, []
        yield from self.blocks(place, node, main=main, state=state)
        self.unclosed()
        while self.boxes:
            where, content, state = self.boxes.pop(0)
            self.box += 1
            label = f"文本框 {self.box}（{compact(where)}）"
            if isinstance(content, str) and state not in ("", "插入"):
                self.asides.append((label, state, content))
            elif isinstance(content, str):
                yield label, content
            else:
                yield from self.blocks(label, content, state=state)
                self.unclosed()

    def unclosed(self):
        """Words inside a field that never ends are no result of it, but they do not disappear."""
        if lost := next((field["lost"] for field in self.fields if field["code"] is not None and field.get("lost")), None):
            self.unread.add("域", compact(lost))
        self.fields = []

    def margins(self, body):
        """Headers and footers that Word shows. The others are only named."""
        settings = next(iter(self._parts("settings")), None)
        even = on(child(settings, "evenAndOddHeaders"))
        links, active, current = self.package.links(self.main), {}, {}
        for section in body.iter("{*}sectPr"):
            for row in children(section, "headerReference", "footerReference"):
                current[local(row)[:6], attr(row, "type", "default")] = links.get(attr(row, "id"), ("", None))[1]
            shown = {"default": True, "first": on(child(section, "titlePg")), "even": even}
            for (kind, use), part in current.items():
                if part and shown.get(use):
                    active.setdefault(part, (kind, use))
        numbers = {}
        # Headers first.
        for part, (kind, use) in sorted(active.items(), key=lambda row: row[1][0], reverse=True):
            root = self.package.xml(part)
            if root is not None:
                name = {"header": "页眉", "footer": "页脚"}[kind]
                numbers[name] = numbers.get(name, 0) + 1
                label = f"{name} {numbers[name]}" + {"first": "（首页）", "even": "（偶数页）"}.get(use, "")
                yield from self.story(label, root, part=part)
        for part in self.package.linked(self.main, "header", "footer"):
            root = self.package.xml(part)
            if part not in active and root is not None and "".join(t.text or "" for t in root.iter("{*}t")).strip():
                self.unread.add("未启用的页眉页脚")

    def notes(self, kind, name):
        for part in self.package.linked(self.main, kind + "s"):
            root = self.package.xml(part)
            rows = {attr(row, "id"): row for row in children(root, kind)
                    if attr(row, "type", "normal") == "normal"} if root is not None else {}
            order = [key for key in self.anchors[kind] if key in rows]
            for number, key in enumerate([*order, *(key for key in rows if key not in order)], 1):
                where, state = self.anchors[kind].get(key, ("无引用位置", ""))
                detail = [compact(where)]
                if author := re.sub(r"\s+", " ", attr(rows[key], "author") or "").strip():
                    detail.append(author[:40])
                label = f"{name} {number}（{'，'.join(detail)}）"
                if kind == "comment":
                    for passage in self.story(label, rows[key], part=part):
                        yield (*passage, REMARK)
                else:
                    yield from self.story(label, rows[key], part=part, state=state)

    def blocks(self, place, node, *, main=False, state=""):
        counts = {"p": 0, "tbl": 0}

        def walk(node, state):
            for item in node:
                name = local(item)
                if name == "p":
                    counts["p"] += 1
                    where = f"{place} · 第 {counts['p']} 段"
                    if text := self.paragraph(item, where, state):
                        yield where, text
                elif name == "tbl":
                    counts["tbl"] += 1
                    yield from self.table(f"表 {counts['tbl']}" if main else f"{place} · 表 {counts['tbl']}", item, state)
                elif name == "AlternateContent":
                    if (branch := alternative(item)) is not None:
                        yield from walk(branch, state)
                elif name == "altChunk":
                    self.unread.add("嵌入的文档", place)
                elif name in ("oMathPara", "oMath"):
                    self.unread.add("公式", place)
                elif name in ("sdt", "sdtContent", "customXml", "smartTag", *_MARKS):
                    yield from walk(item, stronger(state, name))
        yield from walk(node, state)

    def table(self, label, node, state):
        def inside(node, wanted, state):
            for item in node:
                name = local(item)
                if name == wanted:
                    yield item, state
                elif name in ("sdt", "sdtContent", "customXml", *_MARKS):
                    yield from inside(item, wanted, stronger(state, name))

        above, nested = {}, []
        for number, (row, changed) in enumerate(inside(node, "tr", state), 1):
            properties = child(row, "trPr")
            for mark in children(properties, "del", "ins"):
                changed = stronger(changed, local(mark))
            if on(child(properties, "hidden")):
                changed = max(changed, "隐藏", key=_RANK.get)
            before = child(properties, "gridBefore")
            column = 1 + int(attr(before, "val") or 0 if before is not None else 0)
            cells = {}
            for cell, state_ in inside(row, "tc", changed):
                properties = child(cell, "tcPr")
                if child(properties, "cellDel") is not None:
                    state_ = "删除"
                span, merge = child(properties, "gridSpan"), child(properties, "vMerge")
                width = max(1, int(attr(span, "val") or 1)) if span is not None else 1
                where = f"{label} · 第 {number} 行第 {column} 列"
                text = self.cell(cell, where, state_, nested)
                if merge is not None and attr(merge, "val") != "restart":
                    # A cell merged with the one above belongs to this row as well.
                    text = text or above.get(column, "")
                for n in range(column, column + min(width, 100)):
                    cells[n] = above[n] = text
                column += width
            content = " | ".join(f"第 {n} 列　{text}" for n, text in cells.items() if text.strip())
            if content:
                yield f"{label} · 第 {number} 行", content
        for number, (where, inner, state) in enumerate(nested, 1):
            yield from self.table(f"{compact(where)}的内表 {number}", inner, state)

    def cell(self, node, where, state, nested):
        lines = []

        def walk(node, state):
            for item in node:
                name = local(item)
                if name == "p":
                    lines.append(self.paragraph(item, where, state))
                elif name == "tbl":
                    nested.append((where, item, state))
                elif name == "AlternateContent":
                    if (branch := alternative(item)) is not None:
                        walk(branch, state)
                elif name == "altChunk":
                    self.unread.add("嵌入的文档", where)
                elif name in ("oMathPara", "oMath"):
                    self.unread.add("公式", where)
                elif name != "tcPr":
                    walk(item, stronger(state, name))
        walk(node, state)
        return "\n".join(lines).strip("\n")

    def styled(self, properties, name):
        """Whether a run or its character style turns this property on or off, or None when neither says."""
        if (own := child(properties, name)) is None and (style := child(properties, "rStyle")) is not None:
            own = child(self._inherited(attr(style, "val"), name), name)
        return on(own) if own is not None else None

    def _inherited(self, key, name):
        """The character properties of a style, or of the nearest style below it, that set this property."""
        seen = set()
        while key in self.styles and key not in seen:
            seen.add(key)
            if (found := child(self.styles[key], "rPr")) is not None and child(found, name) is not None:
                return found
            base = child(self.styles[key], "basedOn")
            key = attr(base, "val") if base is not None else None
        return None

    def paragraph(self, node, where, state=""):
        """The current text. Hidden, struck, inserted and deleted words are kept apart as asides."""
        if any(field["code"] is not None for field in self.fields):
            self.unclosed()  # a field code does not run on into another paragraph
        found = [("", "")]  # (state, text) in the order of the page
        style = child(node, "pPr", "pStyle")
        self.under = attr(style, "val") if style is not None else None
        self.inline(node, where, state, found, "")
        text = "".join(words for kind, words in found if kind in ("", "插入"))
        # A change is one piece only while nothing else stands between: two deleted amounts are not one number.
        for kind, group in groupby(found, key=lambda row: row[0]):
            if kind and (words := "".join(words for _, words in group).strip()):
                self.asides.append((where, kind, words))
        if self._numbered(child(node, "pPr")):
            self.unread.add("自动编号", compact(where))
        return text if text.strip() else ""

    def inline(self, node, where, state, found, font):
        def say(text):
            if text and self.fields and any(field["code"] is not None for field in self.fields):
                next(field for field in self.fields if field["code"] is not None)["lost"] = where
            elif text:
                found.append((state, text))
                for field in self.fields:
                    field["said"] = True

        def symbol(code, font):
            known = _SYMBOLS.get(font.lower(), {}).get(code & 0xFF)
            if not known:
                self.unread.add("特殊符号", compact(where))
            return known or GAP["特殊符号"]

        for item in node:
            name = local(item)
            if name in ("t", "delText"):
                say(re.sub("[\uf000-\uf0ff]", lambda m: symbol(ord(m[0]), font), item.text or ""))
            elif name in ("tab", "ptab"):
                say("\t")
            elif name in ("br", "cr"):
                say("\n")
            elif name == "noBreakHyphen":
                say("-")
            elif name == "sym":
                say(symbol(int(attr(item, "char") or "0", 16), attr(item, "font") or ""))
            elif name in ("pPr", "rPr", "sdtPr", "sdtEndPr", "rubyPr", "tblPr"):
                continue
            elif name in ("instrText", "delInstrText"):
                if self.fields and self.fields[-1]["code"] is not None:
                    self.fields[-1]["code"] += item.text or ""
            elif name == "r":
                properties = child(item, "rPr")
                fonts = child(properties, "rFonts")

                def shown(name):
                    given = self.styled(properties, name)
                    return on(child(self._inherited(self.under, name), name)) if given is None else given

                inner = state
                if shown("strike") or shown("dstrike"):
                    inner = max(inner, "划去", key=_RANK.get)
                if shown("vanish"):
                    inner = max(inner, "隐藏", key=_RANK.get)
                self.inline(item, where, inner, found,
                            (attr(fonts, "ascii") or attr(fonts, "hAnsi") or "") if fonts is not None else "")
            elif name in _MARKS:
                self.inline(item, where, stronger(state, name), found, font)
            elif name == "fldChar":
                # `code` is text while the field's instruction is read and None from its result on.
                kind = attr(item, "fldCharType")
                if kind == "begin":
                    data = child(item, "ffData")
                    self.fields.append({"code": "", "name": "", "said": False, "form": self.form(data) if data is not None else ""})
                elif kind == "separate" and self.fields:
                    self.fields[-1].update(name=self.fields[-1]["code"] or "", code=None)
                elif kind == "end" and self.fields:
                    field = self.fields.pop()
                    code = field["name"] if field["code"] is None else field["code"]
                    if field["said"]:
                        continue
                    if field["form"]:
                        say(field["form"])
                    elif not _SILENT.match(code) and all(outer["code"] is None for outer in self.fields):
                        # Word works this field out when it opens the file, and what it shows is not stored.
                        self.unread.add("域", compact(where))
                        say(GAP["域"])
            elif name == "fldSimple":
                before = len(found)
                self.inline(item, where, state, found, font)
                if len(found) == before and not _SILENT.match(attr(item, "instr") or ""):
                    self.unread.add("域", compact(where))
                    say(GAP["域"])
            elif name in ("footnoteReference", "endnoteReference", "commentReference", "commentRangeStart"):
                kind = name.replace("Reference", "").replace("RangeStart", "")
                known = self.anchors[kind].get(attr(item, "id"))
                if known is None or _RANK[state] < _RANK[known[1]]:
                    self.anchors[kind][attr(item, "id")] = where, state
            elif name == "AlternateContent":
                if (branch := alternative(item)) is not None:
                    self.inline(branch, where, state, found, font)
            elif name == "txbxContent":
                self.boxes.append((where, item, state))
            elif name == "textpath":
                if (words := attr(item, "string") or "").strip():
                    self.boxes.append((where, words, state))
            elif name in ("oMath", "oMathPara"):
                self.unread.add("公式", compact(where))
                say(GAP["公式"])
            elif name == "object":
                self.unread.add("嵌入对象", compact(where))
            elif name in ("blip", "imagedata"):
                self.unread.add("图片", compact(where))
                for field in self.fields:
                    field["said"] = True  # a picture is a result too, and it is named already
            elif name == "chart":
                self.unread.add("图表", compact(where))
            elif name in ("contentPart", "control"):
                self.unread.add("墨迹" if name == "contentPart" else "控件", compact(where))
            elif name == "relIds":
                words = diagram(self.package, self.part, item)
                if words:
                    self.boxes.append((where, words, state))
                elif words is None:
                    self.unread.add("SmartArt 图形", compact(where))
            elif name == "rt":
                say("（")
                self.inline(item, where, state, found, font)
                say("）")
            else:
                self.inline(item, where, state, found, font)

    @staticmethod
    def form(data):
        """What a legacy form field shows without storing it as text."""
        if (box := child(data, "checkBox")) is not None:
            state = child(box, "checked")
            return "☑" if on(state if state is not None else child(box, "default")) else "☐"
        if (choice := child(data, "ddList")) is not None:
            picked = child(choice, "result")
            picked = picked if picked is not None else child(choice, "default")
            entries = [attr(row, "val") or "" for row in children(choice, "listEntry")]
            number = int(attr(picked, "val") or 0) if picked is not None else 0
            return entries[number] if number < len(entries) else ""
        return ""


# -- PowerPoint

MAX_SLIDES = 200


class Slides:
    def __init__(self, data, unread):
        self.package, self.unread = Package(data), unread
        self.main, self.root = self.package.main()
        self.gone = []

    def read(self):
        links = self.package.links(self.main)
        listed = children(child(self.root, "sldIdLst"), "sldId")
        if len(listed) > MAX_SLIDES:
            raise ValueError("Too many slides")
        shared = {}
        for number, row in enumerate(listed, 1):
            # The slide id has an `id` of its own beside the relationship's.
            part = next((links[value][1] for value in row.attrib.values() if value in links), None)
            root = self.package.xml(part) if part else None
            if root is None:
                raise ValueError("Missing slide")
            hidden = root.get("show") in ("0", "false")
            for where, text, *aside in self.slide(f"第 {number} 页" + ("（隐藏）" if hidden else ""), part, root):
                yield (where, text, *(aside or [HIDDEN] * hidden))
            if root.get("showMasterSp") not in ("0", "false"):
                for layout in self.package.linked(part, "slideLayout"):
                    shared.setdefault(layout, ("版式", []))[1].append(number)
                    above = self.package.xml(layout)
                    if above is not None and above.get("showMasterSp") not in ("0", "false"):
                        for master in self.package.linked(layout, "slideMaster"):
                            shared.setdefault(master, ("母版", []))[1].append(number)
        # Words that stand on the layout or master show on every slide that uses it.
        for count, (part, (name, pages)) in enumerate(shared.items(), 1):
            root = self.package.xml(part)
            if root is not None:
                used = "、".join(map(str, pages[:5])) + (" 等" if pages[5:] else "")
                yield from self.shapes(f"{name} {count}（用于第 {used} 页）", part, root, fixed=True)
        for number, (where, text) in enumerate(self.gone, 1):
            yield f"删除线 {number}（{compact(where)}）", f"{_STATES['划去']}：{text}", APART
        self.package.leftovers(self.unread)

    def slide(self, page, part, root):
        yield from self.shapes(page, part, root)
        for notes in self.package.linked(part, "notesSlide"):
            body = self.package.xml(notes)
            if body is not None:
                yield from self.shapes(f"{page} · 备注", notes, body, notes=True)
        number = 0
        for comments in self.package.linked(part, "comments", "comment"):
            body = self.package.xml(comments)
            for row in body.iter("{*}cm", "{*}reply") if body is not None else ():
                text = drawn(child(row, "txBody")) if child(row, "txBody") is not None else (
                    child(row, "text").text or "" if child(row, "text") is not None else "")
                if text.strip():
                    number += 1
                    yield f"{page} · 批注 {number}", text, REMARK

    def shapes(self, place, part, root, *, fixed=False, notes=False):
        texts, hidden, tables, graphics, gone = [], [], [], [], []

        def missing(kind):
            self.unread.add(kind, place)

        def walk(node, veiled):
            for item in node:
                name = local(item)
                if name == "AlternateContent":
                    if (branch := alternative(item)) is not None:
                        walk(branch, veiled)
                    continue
                if name not in ("sp", "grpSp", "graphicFrame", "pic", "cxnSp", "contentPart"):
                    continue
                own = next((x for x in item if local(x).startswith("nv")), None)
                named = child(own, "cNvPr")
                veiled_here = veiled or named is not None and named.get("hidden") in ("1", "true")
                holder = child(own, "nvPr", "ph")
                kind = holder.get("type", "obj") if holder is not None else None
                if kind == "sldImg" or fixed and kind:
                    continue
                if name == "grpSp":
                    walk(item, veiled_here)
                elif name == "pic":
                    media = child(own, "nvPr")
                    missing("音视频" if children(media, "videoFile", "audioFile", "wavAudioFile") else "图片")
                elif name == "contentPart":
                    missing("墨迹")
                elif name == "graphicFrame":
                    data = child(item, "graphic", "graphicData")
                    for inner in data if data is not None else ():
                        if local(inner) == "tbl":
                            tables.append((inner, veiled_here))
                        elif local(inner) == "relIds":
                            words = diagram(self.package, part, inner, gone)
                            if words is None:
                                missing("SmartArt 图形")
                            elif words:
                                graphics.append(words)
                        else:
                            missing("图表" if local(inner) == "chart" else "嵌入对象")
                else:
                    if any(True for _ in item.iter("{*}blip")):
                        missing("图片")
                    if (body := child(item, "txBody")) is not None and (text := drawn(body, missing, gone)).strip() and not (
                            kind == "sldNum" and text.strip().isdigit()):
                        (hidden if veiled_here else texts).append(text)

        top = child(root, "cSld")
        if child(top, "spTree") is None:
            return
        if any(True for _ in top.iterfind("{*}bg//{*}blip")) and not notes:
            missing("图片")
        walk(child(top, "spTree"), False)
        if texts:
            yield place, "\n\n".join(texts)
        for number, (node, veiled) in enumerate(tables, 1):
            for row in self.table(f"{place} · {'隐藏的' if veiled else ''}表 {number}", node, missing, gone):
                yield (*row, *[HIDDEN] * veiled)
        for number, text in enumerate(graphics, 1):
            yield f"{place} · SmartArt {number}", text
        if hidden:
            yield f"{place} · 隐藏对象", "\n\n".join(hidden), HIDDEN
        self.gone.extend((place, text) for text in gone)

    @staticmethod
    def table(label, node, missing, gone):
        above = {}
        for number, row in enumerate(children(node, "tr"), 1):
            cells, left = {}, ""
            for column, cell in enumerate(children(row, "tc"), 1):
                body = child(cell, "txBody")
                text = drawn(body, missing, gone) if body is not None else ""
                if not text.strip():
                    if cell.get("vMerge") in ("1", "true"):
                        text = above.get(column, "")
                    elif cell.get("hMerge") in ("1", "true"):
                        text = left
                cells[column] = above[column] = left = text
            content = " | ".join(f"第 {n} 列　{text}" for n, text in cells.items() if text.strip())
            if content:
                yield f"{label} · 第 {number} 行", content
