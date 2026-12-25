"""What a PDF page shows beside its text layer: typed form fields and notes are read, pictures are named."""
import ctypes
import re

from pypdfium2 import raw

from .office import APART, REMARK, Unread

_SKIPPED = {raw.FPDF_ANNOT_LINK, raw.FPDF_ANNOT_POPUP}
_UNSEEN = raw.FPDF_ANNOT_FLAG_HIDDEN | raw.FPDF_ANNOT_FLAG_NOVIEW
# What an annotation without words of its own is called when it can only be named.
_NAMES = {raw.FPDF_ANNOT_INK: "手写标记", raw.FPDF_ANNOT_FILEATTACHMENT: "附件", raw.FPDF_ANNOT_STAMP: "图章",
          raw.FPDF_ANNOT_FREETEXT: "文本框"}
# Marks that say nothing by themselves when nobody wrote a note on them.
_PLAIN = {raw.FPDF_ANNOT_TEXT, raw.FPDF_ANNOT_LINE, raw.FPDF_ANNOT_SQUARE, raw.FPDF_ANNOT_CIRCLE, raw.FPDF_ANNOT_POLYGON,
          raw.FPDF_ANNOT_POLYLINE, raw.FPDF_ANNOT_HIGHLIGHT, raw.FPDF_ANNOT_UNDERLINE, raw.FPDF_ANNOT_SQUIGGLY,
          raw.FPDF_ANNOT_CARET}


def _string(call, *args):
    size = call(*args, None, 0)
    if size <= 2:
        return ""
    buffer = ctypes.create_string_buffer(size)
    call(*args, ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ushort)), size)
    return buffer.raw[:size - 2].decode("utf-16-le", "replace").replace("\r\n", "\n").replace("\r", "\n").strip()


def struck_out(page, textpage, text, place, gone):
    """(the page without the words under its strikeout marks, whether a mark covers words that cannot be told).

    The words themselves are added to `gone` as passages apart. `textpage` is None for a recognized picture."""
    areas = []
    for index in range(raw.FPDFPage_GetAnnotCount(page)):
        annotation = raw.FPDFPage_GetAnnot(page, index)
        try:
            if raw.FPDFAnnot_GetSubtype(annotation) != raw.FPDF_ANNOT_STRIKEOUT or raw.FPDFAnnot_GetFlags(annotation) & _UNSEEN:
                continue
            corners = raw.FS_QUADPOINTSF()
            boxes = []
            for n in range(raw.FPDFAnnot_CountAttachmentPoints(annotation)):
                if raw.FPDFAnnot_GetAttachmentPoints(annotation, n, corners):
                    across = corners.x1, corners.x2, corners.x3, corners.x4
                    upward = corners.y1, corners.y2, corners.y3, corners.y4
                    boxes.append((min(across), min(upward), max(across), max(upward)))
            areas.append(boxes)
        finally:
            raw.FPDFPage_CloseAnnot(annotation)
    if not areas or textpage is None:
        return text, bool(areas)
    count = textpage.count_chars()
    letters = [textpage.get_text_range(n, 1) for n in range(count)]
    if "".join(letters) != text:
        return text, True
    middles = {}
    for n, letter in enumerate(letters):
        if letter.strip():
            left, bottom, right, top = textpage.get_charbox(n)
            middles[n] = (left + right) / 2, (bottom + top) / 2
    struck, doubtful = set(), False
    for boxes in areas:
        under = {n for n, (x, y) in middles.items() if any(l <= x <= r and b <= y <= t for l, b, r, t in boxes)}
        doubtful |= not under
        struck |= under
    # The spaces and line ends between two struck letters go with them.
    kept, run = [], []
    for n in range(count + 1):
        if n in struck or run and n < count and n not in middles:
            run.append(n)
            continue
        if run:
            end = max(i for i in run if i in struck)
            words = "".join(letters[run[0]:end + 1]).replace("\r\n", "\n").strip()
            gone.append((f"{place} · 删除线 {1 + sum(where.startswith(place + ' ') for where, *_ in gone)}",
                         f"带删除线的文字：{words}", APART))
            kept.extend(letters[end + 1:n])
            run = []
        if n < count:
            kept.append(letters[n])
    return "".join(kept), doubtful


def extras(pdf, scans, unread, doubtful=(), pages=None):
    found = Unread()
    for number in doubtful:
        found.add("删除线", f"第 {number} 页")
    kind = pdf.get_formtype()
    if kind:
        pdf.init_forms()
    if kind in (raw.FORMTYPE_XFA_FULL, raw.FORMTYPE_XFA_FOREGROUND):
        found.add("动态表单")
    for number in pages or range(1, len(pdf) + 1):
        place = f"第 {number} 页"
        page = pdf[number - 1]
        try:
            # A recognized page was read as one picture already.
            if str(number) not in (scans or {}):
                found.add("图片", place, sum(1 for _ in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=8)))
                textpage = page.get_textpage()
                found.add("无法辨认的字符", place, sum(
                    raw.FPDFText_HasUnicodeMapError(textpage, i) == 1 for i in range(textpage.count_chars())))
                textpage.close()
            boxes, notes, fields = [], [], []
            for index in range(raw.FPDFPage_GetAnnotCount(page)):
                annotation = raw.FPDFPage_GetAnnot(page, index)
                try:
                    _annotation(pdf.formenv, annotation, place, found, boxes, notes, fields)
                finally:
                    raw.FPDFPage_CloseAnnot(annotation)
            if fields:
                yield f"{place} · 表单", "\n".join(fields)
            for count, text in enumerate(boxes, 1):
                yield f"{place} · 文本框 {count}", text
            for count, text in enumerate(notes, 1):
                yield f"{place} · 批注 {count}", text, REMARK
        finally:
            page.close()
    found.add("附件", "", pdf.count_attachments())
    if unread is not None:
        unread.extend(found.lines())


def _annotation(form, annotation, place, found, boxes, notes, fields):
    """Every annotation is read, named as unread, or carries nothing beyond the page itself."""
    kind = raw.FPDFAnnot_GetSubtype(annotation)
    if kind in _SKIPPED:
        return
    text = _string(raw.FPDFAnnot_GetStringValue, annotation, b"Contents")
    if kind == raw.FPDF_ANNOT_WIDGET:
        value, missing = _field(form, annotation)
        if raw.FPDFAnnot_GetFlags(annotation) & _UNSEEN:
            found.add("隐藏的表单项", place, int(bool(value or missing)))
        elif missing:
            found.add(missing, place)
        elif value:
            fields.append(value)
        return
    if raw.FPDFAnnot_GetFlags(annotation) & _UNSEEN:
        found.add("隐藏的批注", place, int(bool(text)))
        return
    if text:
        (boxes if kind == raw.FPDF_ANNOT_FREETEXT else notes).append(text)
    if kind == raw.FPDF_ANNOT_FILEATTACHMENT or not text and kind not in _PLAIN and kind != raw.FPDF_ANNOT_STRIKEOUT:
        found.add(_NAMES.get(kind, "其他标注"), place)


def _drawn(annotation):
    """Whether the field's appearance writes text."""
    return bool(re.search(r"\bT[jJ]\b|['\"]\s", _string(raw.FPDFAnnot_GetAP, annotation, raw.FPDF_ANNOT_APPEARANCEMODE_NORMAL)))


def _field(form, annotation):
    """(the field with its value, what it is called when its value cannot be read)."""
    if form is None:
        value = _string(raw.FPDFAnnot_GetStringValue, annotation, b"V")
        return "", "表单项" if value or _drawn(annotation) else ""
    kind = raw.FPDFAnnot_GetFormFieldType(form, annotation)
    if kind == raw.FPDF_FORMFIELD_PUSHBUTTON:
        return "", ""
    if kind == raw.FPDF_FORMFIELD_SIGNATURE:
        return "", "签名"
    name = _string(raw.FPDFAnnot_GetFormFieldAlternateName, form, annotation) or _string(
        raw.FPDFAnnot_GetFormFieldName, form, annotation)
    value = _string(raw.FPDFAnnot_GetFormFieldValue, form, annotation)
    if kind in (raw.FPDF_FORMFIELD_CHECKBOX, raw.FPDF_FORMFIELD_RADIOBUTTON):
        value = "☑" if raw.FPDFAnnot_IsChecked(form, annotation) else "☐"
        if kind == raw.FPDF_FORMFIELD_RADIOBUTTON:
            option = _string(raw.FPDFAnnot_GetFormFieldExportValue, form, annotation)
            if not option:
                return "", "单选项"
            value += " " + option
    elif kind in (raw.FPDF_FORMFIELD_COMBOBOX, raw.FPDF_FORMFIELD_LISTBOX):
        picked = [_string(raw.FPDFAnnot_GetOptionLabel, form, annotation, i)
                  for i in range(max(0, raw.FPDFAnnot_GetOptionCount(form, annotation)))
                  if raw.FPDFAnnot_IsOptionSelected(form, annotation, i)]
        # The stored value of a choice can be a code that the page does not show.
        value = "、".join(picked) if picked else value if kind == raw.FPDF_FORMFIELD_COMBOBOX else ""
        if not picked and kind == raw.FPDF_FORMFIELD_LISTBOX and _string(raw.FPDFAnnot_GetFormFieldValue, form, annotation):
            return "", "列表项"
    if not value:
        return "", "表单项" if _drawn(annotation) else ""
    return (f"{re.sub(r'[：:]?$', '：', name, count=1)}{value}" if name else value), ""
