"""Read worksheet cells as Excel shows them, keeping the stored value beside a display that hides part of it.

A number, date or formula result is never estimated. What cannot be shown exactly is given as stored and says so,
and a cell whose value is not in the file is named as unread.
"""
import datetime
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation
import re

from .materials import FORMULA
from .office import APART, HIDDEN, REMARK, Package, alternative, attr, child, children, diagram, drawn, local, parted

MAX_SHEETS, MAX_ROWS, MAX_COLUMNS = 12, 500, 100
# Excel keeps 15 significant digits. A longer number was already cut when the file was saved.
_PRECISE = Context(prec=15, rounding=ROUND_HALF_UP)
_WIDE = Context(prec=60)
# Built-in formats, which a file names by number alone. 14 and 22 follow the system's date order; the order year,
# month, day cannot be misread. 27 to 36 and 50 to 58 are those of a Chinese system.
_YM, _MD, _YMD = 'yyyy"年"m"月"', 'm"月"d"日"', 'yyyy"年"m"月"d"日"'
_HM, _HMS = 'h"时"mm"分"', 'h"时"mm"分"ss"秒"'
_BUILTIN = {0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%", 10: "0.00%", 11: "0.00E+00",
            12: "# ?/?", 13: "# ??/??", 14: "yyyy/m/d", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM",
            19: "h:mm:ss AM/PM", 20: "h:mm", 21: "h:mm:ss", 22: "yyyy/m/d h:mm",
            37: "#,##0;-#,##0", 38: "#,##0;-#,##0", 39: "#,##0.00;-#,##0.00", 40: "#,##0.00;-#,##0.00",
            41: "#,##0;-#,##0", 43: "#,##0.00;-#,##0.00", 45: "mm:ss", 46: "[h]:mm:ss", 47: "mm:ss.0",
            48: "##0.0E+0", 49: "@",
            27: _YM, 28: _MD, 29: _MD, 30: "m-d-yy", 31: _YMD, 32: _HM, 33: _HMS, 34: "上午/下午" + _HM,
            35: "上午/下午" + _HMS, 36: _YM, 50: _YM, 51: _MD, 52: _YM, 53: _MD, 54: _MD, 55: "上午/下午" + _HM,
            56: "上午/下午" + _HMS, 57: _YM, 58: _MD}
# These show the currency of the system that opens the file, which the file does not say.
_SYSTEM_CURRENCY = {5: "#,##0;-#,##0", 6: "#,##0;-#,##0", 7: "#,##0.00;-#,##0.00", 8: "#,##0.00;-#,##0.00",
                    42: "#,##0;-#,##0", 44: "#,##0.00;-#,##0.00"}
_TOKEN = re.compile(r'"(?P<quoted>[^"]*)"|\\(?P<escaped>.)|_.|\*.|\[(?P<bracket>[^\]]*)\]|(?P<general>General|G/通用格式)|'
                    r"(?P<half>AM/PM|A/P|上午/下午)|(?P<power>E[+-])|(?P<date>y+|m+|d+|h+|s+(?:\.0+)?|e+|aaaa?|g+|b+)|"
                    r"(?P<digit>[0#?])|(?P<mark>[.,%@/])|(?P<plain>.)", re.I | re.S)
_COLOUR = re.compile(r"(?:black|blue|cyan|green|magenta|red|white|yellow|colou?r ?\d+|黑色|蓝色|青色|绿色|洋红|红色|白色|黄色|颜色 ?\d+)", re.I)


def _sections(code):
    parts, start = [], 0
    for hit in re.finditer(r'"[^"]*"|\\.|\[[^\]]*\]|;', code, re.S):
        if hit[0] == ";":
            parts.append(code[start:hit.start()])
            start = hit.end()
    return [*parts, code[start:]]


def _tokens(section):
    """[(kind, text)], or None for a section with a part this reader does not reproduce."""
    if re.search(r"\[\$[^\]]*-(?!0?409\]|0?804\])\w+\]", section) and re.search(r"m{3}|d{3}", section, re.I):
        return None  # month and weekday names in another language
    if re.search(r"-0?804\]", section):
        if re.search(r"m{3}", section, re.I):
            return None
        section = re.sub(r"d{3,}", lambda m: "aaaa" if len(m[0]) > 3 else '"周"aaa', section, flags=re.I)
    result = []
    for hit in _TOKEN.finditer(section):
        kind, text = hit.lastgroup, hit[hit.lastgroup] if hit.lastgroup else ""
        if kind is None:
            continue  # padding and fill
        if kind == "bracket":
            if text.startswith("$"):
                kind, text = "literal", text[1:].partition("-")[0]
            elif re.fullmatch("h+|m+|s+", text, re.I):
                kind = "elapsed"
            elif _COLOUR.fullmatch(text):
                continue
            else:
                return None  # a condition or another numeral system
        elif kind in ("quoted", "escaped", "plain"):
            kind = "literal"
        result.append((kind, text))
    return result


def plain(value):
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _number(value, tokens, *, signed):
    """(text, whether the text states the whole value)."""
    kinds = [kind for kind, _ in tokens]
    if tokens == [("mark", "@")]:
        return plain(value), True
    if "power" in kinds or ("mark", "/") in tokens or ("mark", "@") in tokens:
        return None
    if "general" in kinds:
        if "digit" in kinds:
            return None
        body = plain(abs(value))
        text = "".join(body if kind == "general" else word for kind, word in tokens)
        return ("-" if signed and value < 0 else "") + text, value >= 0 or signed or "-" in text
    percent = tokens.count(("mark", "%"))
    core = [i for i, token in enumerate(tokens) if token[0] == "digit" or token in (("mark", "."), ("mark", ","))]
    if not any(tokens[i][0] == "digit" for i in core):
        return ("-" if signed and value < 0 else "") + "".join(word for _, word in tokens), False
    if core != list(range(core[0], core[-1] + 1)):
        return None  # literals between the digits
    pattern = "".join(tokens[i][1] for i in core)
    spec = re.fullmatch(r"([0#?,]*?)(?:\.([0#?]*))?(,*)", pattern)
    if not spec:
        return None
    whole, places, scale = spec[1], spec[2], len(spec[3])
    if places is None:
        scale += len(whole) - len(whole.rstrip(","))
        whole = whole.rstrip(",")
    grouped, whole = "," in whole, whole.replace(",", "")
    shown = abs(value).scaleb(2 * percent - 3 * scale, _WIDE)
    rounded = shown.quantize(Decimal(1).scaleb(-len(places or "")), rounding=ROUND_HALF_UP, context=_WIDE)
    integer, _, fraction = format(rounded, "f").partition(".")
    least = whole.count("0")
    integer = integer.lstrip("0").rjust(least, "0")
    if grouped:
        integer = re.sub(r"(?<=\d)(?=(?:\d{3})+$)", ",", integer)
    while fraction and places[len(fraction) - 1] != "0" and fraction.endswith("0"):
        fraction = fraction[:-1]
    text = integer + ("." + fraction if places is not None else "")
    before, after = "".join(word for _, word in tokens[:core[0]]), "".join(word for _, word in tokens[core[-1] + 1:])
    result = ("-" if signed and value < 0 else "") + before + text + after
    # "¥-" for nothing, a scaled "12" for 12,000, or a loss without its sign does not state the value.
    whole_value = (rounded == shown and not scale and bool(re.search(r"\d", text))
                   and not re.search(r"\d", before + after) and (value >= 0 or "-" in result))
    return result, whole_value


def _moment(serial, mac):
    """The date and time of a serial number, or None where Excel itself has no such date."""
    days = int(serial)
    if serial < 0 or not mac and days == 60 or days > 2_958_465:
        return None
    base = datetime.datetime(1904, 1, 1) if mac else datetime.datetime(1899, 12, 31 if days < 60 else 30)
    return base + datetime.timedelta(days=days, milliseconds=int(((serial - days) * 86_400_000).to_integral_value(ROUND_HALF_UP)))


def iso(moment, timed=True):
    text = moment.strftime("%Y-%m-%d").zfill(10)
    return text + (moment.strftime(" %H:%M:%S") + (f".{moment.microsecond // 1000:03d}" if moment.microsecond else "")
                   if timed else "")


def _date(serial, tokens, mac):
    """(text, whether it states the full date and time)."""
    moment = _moment(serial, mac)
    if moment is None or any(kind in ("digit", "general", "power") for kind, _ in tokens):
        return None
    half = any(kind == "half" for kind, _ in tokens)
    if serial < 1 and not mac and any(kind == "date" and word.lower()[0] in "yedag" for kind, word in tokens):
        return None  # Excel shows 1900/1/0 for an empty value, which is no date
    if any(kind == "date" and word.lower()[0] in "gb" for kind, word in tokens):
        return None  # another calendar
    units = [(i, word.lower()[0], word.lower()) for i, (kind, word) in enumerate(tokens) if kind in ("date", "elapsed")]
    minutes = {i for n, (i, unit, word) in enumerate(units) if unit == "m" and len(word) < 3 and (
        n and units[n - 1][1] in "hs" or n + 1 < len(units) and units[n + 1][1] == "s")}
    shown, out = set(), []
    fine = max((len(word.partition(".")[2]) for _, _, word in units), default=0)
    if not fine:
        moment_shown = moment + datetime.timedelta(milliseconds=500)
        moment_shown = moment_shown.replace(microsecond=0)
    else:
        moment_shown = moment
    for i, (kind, word) in enumerate(tokens):
        unit, size = word.lower()[:1], len(word)
        if kind == "elapsed":
            if unit != "h":
                return None
            total = int((serial * 86400).to_integral_value(ROUND_HALF_UP))
            out.append(str(total // 3600).zfill(size))
            shown.add("elapsed")
        elif kind == "half":
            late = moment_shown.hour >= 12
            out.append({"am/pm": "AMPM"[2 * late:][:2], "a/p": "AP"[late]}.get(word.lower(), "下午" if late else "上午"))
        elif kind != "date":
            out.append(word)
        elif i in minutes:
            out.append(str(moment_shown.minute).zfill(min(size, 2)))
            shown.add("minute")
        elif unit in "ye":
            out.append(f"{moment_shown.year % 100:02d}" if unit == "y" and size < 3 else str(moment_shown.year))
            shown.update(() if unit == "y" and size < 3 else ("year",))
        elif unit == "m":
            name = ("January February March April May June July August September October November December").split()[moment_shown.month - 1]
            out.append(name[0] if size == 5 else name if size > 3 else name[:3] if size == 3 else str(moment_shown.month).zfill(size))
            shown.update(() if size == 5 else ("month",))
        elif unit == "d":
            name = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()[moment_shown.weekday()]
            out.append(name if size > 3 else name[:3] if size == 3 else str(moment_shown.day).zfill(size))
            shown.update(() if size > 2 else ("day",))
        elif unit == "a":
            out.append(("星期" if size > 3 else "") + "一二三四五六日"[moment_shown.weekday()])
        elif unit == "h":
            hour = moment_shown.hour
            out.append(str((hour % 12 or 12) if half else hour).zfill(min(size, 2)))
            shown.add("hour")
        elif unit == "s":
            digits = len(word.partition(".")[2])
            if digits > 3:
                return None
            seconds, extra = word.partition(".")[0], f"{moment_shown.microsecond // 1000:03d}"[:digits]
            out.append(str(moment_shown.second).zfill(min(len(seconds), 2)) + ("." + extra if digits else ""))
            shown.add("second")
    order = [unit for i, unit, word in units if unit in "yemd" and i not in minutes and len(word) < 3 + 2 * (unit in "ye")]
    if "year" in shown and order[:1] not in (["y"], ["e"]) and "m" in order and "d" in order:
        shown.discard("year")  # 3/5/2026 is two dates, depending on who reads it
    needed = set()
    if serial >= 1 and "elapsed" not in shown:
        needed |= {"year", "month", "day"}
    if moment.hour or moment.minute or moment.second or moment.microsecond:
        needed |= {"minute"} | ({"hour"} if moment.hour or "elapsed" not in shown else set())
        if "elapsed" in shown:
            needed.discard("hour")
        if moment.second:
            needed.add("second")
    return "".join(out), needed <= shown and not moment.microsecond % 10 ** (6 - fine)


def display(lexical, code, *, mac=False, currency=True):
    """How Excel shows a stored number, with the stored value added wherever that display does not state it."""
    try:
        exact = Decimal(lexical)
    except InvalidOperation:
        raise ValueError("无法识别的数值") from None
    if not exact.is_finite():
        raise ValueError("无法识别的数值")
    value = _PRECISE.plus(exact)
    if abs(value) >= 10**15:
        raise ValueError("数字超过 15 位，文件没有保存末位")
    # The long date and the time of the system that opens the file.
    code = _YMD if "[$-F800]" in code.upper() else "h:mm:ss" if "[$-F400]" in code.upper() else code
    parts = _sections(code)
    if len(parts) > 4:
        parts = [""]
    # One section serves every number, two split off the negative ones, three also zero.
    pick = 1 if value < 0 and len(parts) > 1 else 2 if value == 0 and len(parts) > 2 else 0
    tokens = _tokens(parts[pick])
    dated = tokens is not None and any(kind in ("date", "elapsed", "half") for kind, _ in tokens)
    if dated:
        result = _date(value, tokens, mac)
        moment = _moment(value, mac)
        stored = plain(value) if moment is None or result is None and value < 1 else (
            iso(moment) if value >= 1 else iso(moment)[11:]) if "elapsed" not in {k for k, _ in tokens} else plain(value)
        if moment is not None and moment.time() == datetime.time() and value >= 1:
            stored = stored[:10]
    else:
        result = _number(value, tokens, signed=not pick) if tokens is not None else None
        stored = plain(value)
    if result is None:
        bare = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|General|E[+-]', "", parts[pick], flags=re.I)
        moment = _moment(value, mac) if value >= 1 and re.search("[ymdhs]", bare, re.I) else None
        if moment is not None:
            stored = iso(moment, timed=moment.time() != datetime.time())
        return stored + "（存储值，未还原显示格式）"
    text, complete = result[0].strip(), result[1]
    if not text or not complete:
        text += f"（存储值 {stored}）"
    return text + ("" if currency else "（币种未写明）")


def labelled(text, code):
    """A text cell with the fixed words its format puts around it."""
    section = (_sections(code)[3:] or _sections(code)[-1:])[0]
    tokens = _tokens(section) if "@" in section else None
    if not tokens or any(kind != "literal" and token != "@" for kind, token in tokens):
        return text
    return "".join(text if token == "@" and kind == "mark" else token for kind, token in tokens)


def _text(node, gone=None, struck=False):
    """A string item without its phonetic guide, with escaped control characters restored. For `gone` see `parted`.

    `struck` is the cell's own font. It holds for every run that has no font of its own."""
    def walk(node, struck):
        for item in node:
            if local(item) == "t":
                yield struck, item.text or ""
            elif local(item) == "r":
                mark = child(item, "rPr", "strike")
                yield from walk(item, struck if child(item, "rPr") is None else
                                mark is not None and mark.get("val", "1") not in ("0", "false"))

    def plainly(text):
        return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m[1], 16)), text).encode(
            "utf-16", "surrogatepass").decode("utf-16", "replace").replace("\r\n", "\n").replace("\r", "\n")
    pieces = []
    text = plainly(parted(walk(node, struck), gone if gone is None else pieces))
    if gone is not None:
        gone.extend(map(plainly, pieces))
    return text


def _letters(column):
    text = ""
    while column:
        column, rest = divmod(column - 1, 26)
        text = chr(65 + rest) + text
    return text


def _place(ref):
    hit = re.fullmatch(r"\$?([A-Z]{1,3})\$?(\d{1,7})", ref or "")
    if not hit:
        raise ValueError("Invalid cell position")
    column = 0
    for letter in hit[1]:
        column = column * 26 + ord(letter) - 64
    return column, int(hit[2])


# What stands in the row for a cell whose words are struck out and kept apart.
_STRUCK = "（带删除线）"


class Workbook:
    def __init__(self, data, unread):
        self.package, self.unread = Package(data), unread
        self.main, self.root = self.package.main()
        properties = child(self.root, "workbookPr")
        self.mac = properties is not None and properties.get("date1904") in ("1", "true")
        calculation = child(self.root, "calcPr")
        # The writer asks Excel to calculate on opening, so its saved results are placeholders.
        self.stale = calculation is not None and calculation.get("fullCalcOnLoad") in ("1", "true")
        strings = self._first("sharedStrings")
        self.strings, self.known = children(strings, "si"), {}
        styles = self._first("styles")
        named = {int(row.get("numFmtId")): row.get("formatCode", "") for row in children(child(styles, "numFmts"), "numFmt")}
        self.formats = [self._format(int(row.get("numFmtId") or 0), named) for row in children(child(styles, "cellXfs"), "xf")]
        struck = [child(font, "strike") is not None and child(font, "strike").get("val", "1") not in ("0", "false")
                  for font in children(child(styles, "fonts"), "font")]
        self.struck = {i for i, row in enumerate(children(child(styles, "cellXfs"), "xf"))
                       if int(row.get("fontId") or 0) < len(struck) and struck[int(row.get("fontId") or 0)]}

    def _first(self, kind):
        part = next(iter(self.package.linked(self.main, kind)), None)
        return self.package.xml(part) if part else None

    @staticmethod
    def _format(number, named):
        """(code, whether the currency it shows is written in the file)."""
        if number in named:
            return named[number], True
        if number in _SYSTEM_CURRENCY:
            return _SYSTEM_CURRENCY[number], False
        return _BUILTIN.get(number, "[unknown]"), True

    def read(self, cell_rows=None):
        links = self.package.links(self.main)
        listed = children(child(self.root, "sheets"), "sheet")
        if len(listed) > MAX_SHEETS:
            raise ValueError("Too many sheets")
        used = set()
        for sheet in listed:
            title = sheet.get("name", "")
            kind, part = links.get(attr(sheet, "id"), ("", None))
            root = self.package.xml(part) if part else None
            if kind != "worksheet" or root is None:
                self.unread.add("图表工作表" if kind == "chartsheet" else "特殊工作表", title)
                continue
            if hidden := sheet.get("state") in ("hidden", "veryHidden"):
                title += "（隐藏工作表）"
            while title in used:
                title += "′"
            used.add(title)
            self.gone = []
            for passages in (self.rows(title, root, cell_rows), self.around(title, part, root)):
                for where, text, *aside in passages:
                    yield (where, text, HIDDEN) if hidden and aside[:1] in ([], [None]) else (where, text, *aside)
            for n, (where, text) in enumerate(self.gone, 1):
                yield f"{title} · 文本框内的删除线 {n}（{where}）", f"带删除线的文字：{text}", APART
        self.package.leftovers(self.unread)

    def rows(self, title, root, cell_rows):
        veiled = [(int(row.get("min")), int(row.get("max"))) for row in children(child(root, "cols"), "col")
                  if row.get("hidden") in ("1", "true")]
        number, apart = 0, []
        for row in children(child(root, "sheetData"), "row"):
            position = int(row.get("r") or number + 1)
            if position <= number:
                raise ValueError("Invalid row order")
            number, column, cells, covered, struck = position, 0, [], {}, []
            hidden = row.get("hidden") in ("1", "true")
            for cell in children(row, "c"):
                if cell.get("r"):
                    column, line = _place(cell.get("r"))
                    if line != number:
                        raise ValueError("Invalid cell position")
                else:
                    column += 1
                coordinate = f"{_letters(column)}{number}"
                gone = []
                value, stored = self.value(cell, f"{title} {coordinate}", gone)
                if value is None and not gone:
                    continue
                if number > MAX_ROWS or column > MAX_COLUMNS:
                    raise ValueError("Oversized table")
                if gone:
                    struck.append({"coordinate": coordinate, "value": f"（带删除线）{'；'.join(gone)}", **({"stored": stored} if stored else {})})
                if value is None or value == _STRUCK:
                    value, stored = _STRUCK, None
                if any(first <= column <= last for first, last in veiled):
                    covered[len(cells)] = _letters(column)
                cells.append({"coordinate": coordinate, "value": value, **({"stored": stored} if stored else {})})
            if cells:
                notes = ["隐藏"] * hidden + ["隐藏列 " + "、".join(covered.values())] * bool(covered)
                where, text, spans = self._row(f"{title} · 第 {number} 行" + (f"（{'，'.join(notes)}）" if notes else ""), cells, cell_rows)
                # Beside visible cells the hidden ones may contradict a statement, but not prove it.
                yield (where, text, HIDDEN) if hidden or len(covered) == len(cells) else (
                    where, text, None, [spans[n] for n in covered]) if covered else (where, text)
            if struck:
                apart.append((number, struck))
        # Below the sheet's own rows, so that these stay one table.
        for number, cells in apart:
            yield (*self._row(f"{title} · 带删除线 · 第 {number} 行", cells, cell_rows)[:2], APART)

    @staticmethod
    def _row(where, cells, cell_rows):
        """(place, text, [start, end] of each cell in the text)."""
        if cell_rows is not None:
            cell_rows[where] = cells
        text, spans = "", []
        for cell in cells:
            text += " | " * bool(text)
            spans.append([len(text), len(text) + len(cell["coordinate"]) + 1 + len(cell["value"])])
            text += f"{cell['coordinate']}　{cell['value']}"
        return where, text, spans

    def value(self, cell, where, gone):
        """One cell that breaks the rules of the format is named, and the others are read."""
        try:
            return self._value(cell, where, gone)
        except (ValueError, LookupError, TypeError):
            self.unread.add("无法识别的单元格", where)
            return "（未读出：单元格内容无法识别）", None

    def _value(self, cell, where, gone):
        """(text, exact stored number), or (None, None) for an empty cell. Struck-out words go to `gone`."""
        kind, node, formula = cell.get("t", "n"), child(cell, "v"), child(cell, "f")
        raw = node.text if node is not None else None

        def lost(what, reason):
            self.unread.add(what, where)
            return f"（未读出：{reason}）", None

        # WPS and Excel keep a picture placed in a cell as a formula or a rich value.
        if formula is not None and re.match(r"\s*=?(?:_xlfn\.)?(?:DISPIMG|IMAGE)\(", formula.text or "", re.I) or (
                kind == "e" and cell.get("vm")):
            return lost("单元格图片", "单元格图片")
        if formula is not None and self.stale:
            return lost("公式单元格", "公式需要重新计算，没有可用的保存结果")
        if formula is not None and (node is None or raw is None and kind != "str"):
            return lost("公式单元格", "公式没有保存结果")
        mark = FORMULA if formula is not None else ""
        struck = int(cell.get("s") or 0) in self.struck
        code, currency = self.formats[int(cell.get("s") or 0)] if self.formats else ("General", True)
        if kind == "inlineStr":
            text, stored = _text(child(cell, "is"), gone, struck) if child(cell, "is") is not None else "", None
        elif raw is None or not raw and kind != "str":
            return None, None
        elif kind == "s":
            # The cells of a sheet share their strings, but not the font that strikes them out.
            if (int(raw), struck) not in self.known:
                pieces = []
                self.known[int(raw), struck] = _text(self.strings[int(raw)], pieces, struck), pieces
            text, pieces = self.known[int(raw), struck]
            gone.extend(pieces)
            stored = None
        elif kind in ("str", "e"):
            text, stored = raw, None
        elif kind == "b":
            text, stored = {"1": "TRUE", "0": "FALSE", "true": "TRUE", "false": "FALSE"}[raw.strip()], None
        elif kind == "d":
            text, stored = raw, raw
        else:
            raw = raw.strip()
            try:
                text, stored = display(raw, code, mac=self.mac, currency=currency), raw
            except ValueError as error:
                return lost("数值单元格", str(error))
        if not text.strip():
            return None, None
        text = (labelled(text, code) if kind in ("s", "str", "inlineStr") else text) + mark
        if struck and kind not in ("s", "inlineStr"):
            gone[:] = [text]
            return _STRUCK, stored
        return text, stored

    def around(self, title, part, root):
        """What a sheet shows outside its cells: comments, text boxes and the printed header and footer."""
        threaded = set()
        for path in self.package.linked(part, "threadedComment"):
            people = {row.get("id"): row.get("displayName", "") for person in self.package.linked(self.main, "person")
                      for row in children(self.package.xml(person), "person")}
            for n, row in enumerate(children(self.package.xml(path), "threadedComment"), 1):
                threaded.add(row.get("ref"))
                text = child(row, "text")
                if text is not None and (text.text or "").strip():
                    yield self._remark(title, row.get("ref"), people.get(row.get("personId")), n), text.text, REMARK
        for path in self.package.linked(part, "comments"):
            notes = self.package.xml(path)
            authors = [row.text or "" for row in children(child(notes, "authors"), "author")]
            for row in children(child(notes, "commentList"), "comment"):
                # The plain copy of a threaded comment repeats it for older programs.
                if row.get("ref") in threaded or child(row, "text") is None or not (text := _text(child(row, "text"))).strip():
                    continue
                author = int(row.get("authorId") or 0)
                yield self._remark(title, row.get("ref"), authors[author] if author < len(authors) else ""), text, REMARK
        number = 0
        for path in self.package.linked(part, "drawing"):
            drawing = self.package.xml(path)
            for anchor in drawing if drawing is not None else ():
                corner = child(anchor, "from")
                cell = f"{_letters(int(child(corner, 'col').text) + 1)}{int(child(corner, 'row').text) + 1}" if corner is not None else ""
                for text, *aside in self.shapes(anchor, path, f"{title} {cell}".strip()):
                    number += 1
                    note = "，".join([f"{cell} 处"] * bool(cell) + ["隐藏"] * bool(aside))
                    yield (f"{title} · 文本框 {number}" + (f"（{note}）" if note else ""), text, *aside)
        for kind, name in (("oleObject", "嵌入对象"), ("package", "嵌入对象"), ("ctrlProp", "控件"), ("image", "图片")):
            self.unread.add(name, title, len(self.package.linked(part, kind)))
        for block in children(root, "headerFooter"):
            shown = [row.text or "" for row in block if local(row) in self._margins(block)]
            self.unread.add("图片", title + " 页眉页脚", sum(text.count("&G") for text in shown))
            lines = dict.fromkeys(line for text in shown if (line := self._margin(text)))
            if lines:
                yield f"{title} · 页眉页脚", "\n".join(lines)

    @staticmethod
    def _remark(title, ref, author, number=None):
        author = re.sub(r"\s+", " ", author or "").strip()[:40]
        return f"{title} · 批注" + (f" {number}" if number else "") + f"（{ref}{'，' + author if author else ''}）"

    @staticmethod
    def _margins(block):
        names = {"oddHeader", "oddFooter"}
        if block.get("differentFirst") in ("1", "true"):
            names |= {"firstHeader", "firstFooter"}
        if block.get("differentOddEven") in ("1", "true"):
            names |= {"evenHeader", "evenFooter"}
        return names

    @staticmethod
    def _margin(text):
        """The words of a printed header. Page numbers, dates and file names are filled in when printing."""
        text = re.sub(r'&(?:"[^"]*"|K[0-9A-Fa-f]{6}|K\d\d[+-]\d{3}|\d+|[BIUESXY])', "", text)
        text = re.sub(r"&([LCR])", " ", text)
        filled = {"P": "〔页码〕", "N": "〔页数〕", "D": "〔日期〕", "T": "〔时间〕", "A": "〔工作表名〕", "F": "〔文件名〕",
                  "Z": "〔路径〕", "G": "〔图片〕"}
        words = re.sub(r"&(.)", "", re.sub("&&", "", text))
        return re.sub(r"&(.)", lambda m: filled.get(m[1], "&" if m[1] == "&" else ""), text).strip() if words.strip() else ""

    def shapes(self, node, part, where, aside=()):
        """(text,) of each shape, with HIDDEN after it for one that is switched off."""
        gone = []
        for item in node:
            name = local(item)
            own = next((x for x in item if local(x).startswith("nv")), None)
            if (named := child(own, "cNvPr")) is not None and named.get("hidden") in ("1", "true"):
                aside_ = (HIDDEN,)
            else:
                aside_ = aside
            if name == "AlternateContent":
                if (branch := alternative(item)) is not None:
                    yield from self.shapes(branch, part, where, aside)
            elif name == "grpSp":
                yield from self.shapes(item, part, where, aside_)
            elif name == "pic":
                self.unread.add("图片", where)
            elif name == "contentPart":
                self.unread.add("墨迹", where)
            elif name == "graphicFrame":
                data = child(item, "graphic", "graphicData")
                for inner in data if data is not None else ():
                    words = diagram(self.package, part, inner, gone) if local(inner) == "relIds" else None
                    if words:
                        yield (words, *aside_)
                    elif words is None:
                        self.unread.add("图表" if local(inner) == "chart" else "图形", where)
            elif name == "sp":
                if any(True for _ in item.iter("{*}blip")):
                    self.unread.add("图片", where)
                body = child(item, "txBody")
                if body is not None and (text := drawn(body, lambda kind: self.unread.add(kind, where), gone)).strip():
                    yield (text, *aside_)
        self.gone.extend((where, text) for text in gone)
