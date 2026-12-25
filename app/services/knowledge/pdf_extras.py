"""What a PDF page shows beside its text layer: typed form fields and notes are read, pictures are named."""
import ctypes
import re

from pypdfium2 import raw

from .office import Unread

_NOTES = {raw.FPDF_ANNOT_TEXT, raw.FPDF_ANNOT_FREETEXT, raw.FPDF_ANNOT_LINE, raw.FPDF_ANNOT_SQUARE, raw.FPDF_ANNOT_CIRCLE,
          raw.FPDF_ANNOT_POLYGON, raw.FPDF_ANNOT_POLYLINE, raw.FPDF_ANNOT_HIGHLIGHT, raw.FPDF_ANNOT_UNDERLINE,
          raw.FPDF_ANNOT_SQUIGGLY, raw.FPDF_ANNOT_STRIKEOUT, raw.FPDF_ANNOT_STAMP, raw.FPDF_ANNOT_CARET}


def _string(call, *args):
    size = call(*args, None, 0)
    if size <= 2:
        return ""
    buffer = ctypes.create_string_buffer(size)
    call(*args, ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ushort)), size)
    return buffer.raw[:size - 2].decode("utf-16-le", "replace").replace("\r\n", "\n").replace("\r", "\n").strip()


def extras(pdf, scans, unread):
    found = Unread()
    if pdf.get_formtype():
        pdf.init_forms()
    form = pdf.formenv
    for number in range(1, len(pdf) + 1):
        page = pdf[number - 1]
        try:
            # A recognized page was read as one picture already.
            if str(number) not in (scans or {}):
                images = sum(1 for _ in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=8))
                found.add("图片", f"第 {number} 页", images)
                textpage = page.get_textpage()
                found.add("无法辨认的字符", f"第 {number} 页", sum(
                    raw.FPDFText_HasUnicodeMapError(textpage, i) == 1 for i in range(textpage.count_chars())))
                textpage.close()
            notes, fields = [], []
            for index in range(raw.FPDFPage_GetAnnotCount(page)):
                annotation = raw.FPDFPage_GetAnnot(page, index)
                try:
                    kind = raw.FPDFAnnot_GetSubtype(annotation)
                    if raw.FPDFAnnot_GetFlags(annotation) & raw.FPDF_ANNOT_FLAG_HIDDEN:
                        continue
                    if kind in _NOTES:
                        text = _string(raw.FPDFAnnot_GetStringValue, annotation, b"Contents")
                        if text:
                            notes.append(text)
                        elif kind in (raw.FPDF_ANNOT_FREETEXT, raw.FPDF_ANNOT_STAMP):
                            found.add("批注图章", f"第 {number} 页")
                    elif kind == raw.FPDF_ANNOT_WIDGET and (row := _field(form, annotation)):
                        fields.append(row)
                finally:
                    raw.FPDFPage_CloseAnnot(annotation)
            if fields:
                yield f"第 {number} 页 · 表单", "\n".join(fields)
            for count, text in enumerate(notes, 1):
                yield f"第 {number} 页 · 批注 {count}", text
        finally:
            page.close()
    found.add("附件", "", pdf.count_attachments())
    if unread is not None:
        unread.extend(found.lines())


def _field(form, annotation):
    if form is None:
        return ""
    kind = raw.FPDFAnnot_GetFormFieldType(form, annotation)
    name = _string(raw.FPDFAnnot_GetFormFieldAlternateName, form, annotation) or _string(
        raw.FPDFAnnot_GetFormFieldName, form, annotation)
    if kind in (raw.FPDF_FORMFIELD_CHECKBOX, raw.FPDF_FORMFIELD_RADIOBUTTON):
        value = "☑" if raw.FPDFAnnot_IsChecked(form, annotation) else "☐"
    elif kind == raw.FPDF_FORMFIELD_PUSHBUTTON:
        return ""
    else:
        value = _string(raw.FPDFAnnot_GetFormFieldValue, form, annotation)
    return f"{re.sub(r'[：:]?$', '：', name)}{value}" if name and value else value


__all__ = ["extras"]
