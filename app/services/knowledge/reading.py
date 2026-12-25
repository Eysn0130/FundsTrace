"""Read a document of the case folder for the Agent, part by part, with the knowledge base's own reader.

Runs in the isolated intake process, which owns PDFium. What cannot be read is named, never left out in silence."""
from contextlib import closing
from pathlib import Path

from . import materials
from .office import APART, HIDDEN, REMARK

SIZE = 3600  # Characters of one part: the local model holds 16,384 tokens in all.
SCANS = 3    # Pages recognized for one part. Each may take many seconds.
ASIDE = {APART: "已删除或带删除线", HIDDEN: "隐藏", REMARK: "批注"}


def read(name, data, start):
    """{"items": [[place, text]], "next": where to go on or None, "total", "unit", "unread": [...]}, or {"refused": why}.

    `start` is [page or passage, counted from 1, characters of it already given]."""
    suffix = Path(name).suffix.lower()
    try:
        # The reader wants a plain name of limited length; the real one plays no part.
        return (_pdf if suffix == ".pdf" else _office)("file" + suffix, data, *start)
    except Exception as error:
        return {"refused": _reason(error)}


def _reason(error):
    cause = str(error)
    if len(cause) and "assword" in cause:
        return "文件有密码，读不了。请用户去掉密码后再放进来。"
    if "Oversized" in cause or "Invalid source" in cause or "Too many" in cause:
        return "文件太大，超出可读的范围。请用户拆成几份。"
    if "Encrypted" in cause:
        return "文件加密或带宏，读不了。请用户另存成普通文件。"
    return "文件读不出来，可能已损坏，或内容不是扩展名所示的格式。"


def _placed(where, aside):
    return where + (f"（{ASIDE[aside[0]]}）" if aside and aside[0] in ASIDE and "删除线" not in where else "")


def _cut(items, number, skip, total):
    """Whole passages while they fit. One that is longer than a part goes on in the next."""
    chosen, size = [], 0
    for where, text in items:
        rest = text[skip:]
        if chosen and size + len(rest) > SIZE:
            return chosen, [number, 0]
        if len(rest) > SIZE:
            chosen.append([where, rest[:SIZE]])
            return chosen, [number, skip + SIZE]
        chosen.append([where, rest])
        size, number, skip = size + len(rest) + len(where), number + 1, 0
    return chosen, [number, 0] if number <= total else None


def _office(name, data, number, skip):
    unread = []
    items = [(_placed(where, aside), text) for where, text, *aside in materials.sections(name, data, scans={}, unread=unread)
             if text.strip()]
    chosen, following = _cut(items[number - 1:], number, skip, len(items))
    return {"items": chosen, "next": following, "total": len(items), "unit": "段", "unread": unread}


def _pdf(name, data, number, skip):
    import pypdfium2 as pdfium
    with closing(pdfium.PdfDocument(data)) as pdf:
        total = len(pdf)
    chosen, size, unread, scanned = [], 0, [], 0
    first = number
    while number <= total and number < first + 12 and scanned < SCANS:
        blank, scans, left = [], {}, []
        try:
            items = [(_placed(where, aside), text) for where, text, *aside in materials.sections(
                name, data, scans=scans, unread=left, pages=range(number, number + 1), blank=blank) if text.strip()]
        except Exception:  # The document opened. One damaged page does not take the others with it.
            items, blank, left = [], [], [f"第 {number} 页打不开，可能已损坏"]
        length = sum(len(text) for _, text in items)
        if chosen and size + length > SIZE:
            break
        if blank:
            unread.append(f"第 {number} 页没有读出文字（空白页，或图片、扫描件识别不了）")
        unread += [line for line in left if line not in unread]
        scanned += len(scans)
        if length > SIZE:
            # One page over several parts: its passages as one text.
            whole = "\n".join(text if where == f"第 {number} 页" else f"【{where}】{text}" for where, text in items)
            chosen.append([f"第 {number} 页", whole[skip:skip + SIZE]])
            if skip + SIZE < len(whole):
                return {"items": chosen, "next": [number, skip + SIZE], "total": total, "unit": "页", "unread": unread}
        else:
            chosen += map(list, items)
            size += length
        number, skip = number + 1, 0
    return {"items": chosen, "next": [number, 0] if number <= total else None, "total": total, "unit": "页", "unread": unread}
