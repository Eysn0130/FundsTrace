"""What a PDF page shows beside its text layer: typed form fields and notes are read, pictures are named."""
import ctypes
import re

from pypdfium2 import raw

from .office import REMARK, Unread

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


def extras(pdf, scans, unread):
    found = Unread()
    kind = pdf.get_formtype()
    if kind:
        pdf.init_forms()
    if kind in (raw.FORMTYPE_XFA_FULL, raw.FORMTYPE_XFA_FOREGROUND):
        found.add("动态表单")
    for number in range(1, len(pdf) + 1):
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
    if kind == raw.FPDF_ANNOT_STRIKEOUT:
        found.add("删除线", place)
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
