"""Extract documents locally, retaining byte identity and the physical source map."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import base64
import datetime
import os
from decimal import Decimal, InvalidOperation
import re
import tempfile
import subprocess
from types import MappingProxyType
import unicodedata
from xml.etree import ElementTree
from zipfile import ZipFile

from app import originals

from .engine import digest, verify

PLAIN = {".md", ".txt", ".csv"}
OFFICE = {".docx", ".xlsx", ".pptx"}
IMAGES = {".jpg", ".jpeg", ".png"}
ALLOWED = PLAIN | OFFICE | IMAGES | {".pdf"}
LIMIT = 12 * 1024 * 1024
BATCH_LIMIT = 32 * 1024 * 1024
COUNT_LIMIT = 12
TEXT_LIMIT = 60000
MAX_PAGES = 60
# Keep one physical original and several short, independently verified WeKnora inputs.
PART_CHARS = 3000
PART_BYTES = 7500
# How an original is read. A stored document keeps the reading it was published with, so that its positions stay
# valid. Reading 1 took only the body of a Word file and refused a workbook for one unusual cell.
READER = 2
# Follows the saved result of a formula, which nothing here recalculates.
FORMULA = "（公式结果）"


def validate(name, data):
    if (not data or len(data) > LIMIT or Path(name).suffix.lower() not in ALLOWED or
            not re.fullmatch(r'[^/\\":<>|?*\x00-\x1f]{1,124}', name) or name.strip() != name):
        raise ValueError("Invalid source file")
    if Path(name).suffix.lower() in PLAIN:
        source = plain_text(data)
        if not source.strip() or len(source) > TEXT_LIMIT or "\0" in source:
            raise ValueError("Unsupported text size or content")


def plain_text(data):
    """UTF-8, or GB18030 when the bytes are certainly that. Text in another encoding must not turn into other words."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        try:
            text = data.decode("gb18030")
        except UnicodeDecodeError:
            raise error from None
        wide = [ch for ch in text if ord(ch) > 127]
        # Big5, Shift-JIS and Western files often decode too, but into private, unassigned or rare characters.
        rare = sum(not _common(ch) for ch in wide)
        if any(unicodedata.category(ch) in ("Co", "Cn", "Cs") or unicodedata.category(ch) == "Cc" and ch not in "\t\r\n\f"
               for ch in text) or rare * 5 > len(wide):
            raise error
        return text


def _common(ch):
    try:
        return bool(ch.encode("gb2312"))
    except UnicodeEncodeError:
        return ch in "€—·～"


def current(block):
    """Whether a passage is indexed. Deleted, moved and struck words are kept for the reader of the original alone."""
    return block.get("aside") != "apart"


def without(blocks, *kinds):
    """The same passages at the same positions, those of these kinds without their words.

    A worksheet row can be hidden in part. Its hidden cells, listed as `veiled`, turn into spaces."""
    def bare(block):
        if block.get("aside") in kinds:
            return {**block, "text": ""}
        text = block["text"]
        for start, end in block.get("veiled", ()) if "hidden" in kinds else ():
            text = text[:start] + " " * (end - start) + text[end:]
        return block if text == block["text"] else {**block, "text": text}
    return list(map(bare, blocks))


def tabular(name, where):
    """Whether a passage is one row of a worksheet or of a table in a document."""
    suffix = Path(name).suffix.lower()
    return bool(suffix == ".xlsx" and re.search(r" · 第 \d+ 行(?:（隐藏[^（）]*）)?$", where)
                or suffix in (".docx", ".pptx") and re.search(r"表 \d+ · 第 \d+ 行$", where))


def page_number(where):
    """The physical page of a PDF passage."""
    return int(re.match(r"第 (\d+) 页", where)[1])


def bitmap(data):
    from PIL import Image, ImageOps
    with Image.open(BytesIO(data)) as img:
        if img.width * img.height > 25_000_000 or img.format not in ("JPEG", "PNG") or getattr(img, "n_frames", 1) != 1:
            raise ValueError("Unsupported scan")
        img = ImageOps.exif_transpose(img)
        img.thumbnail((2350, 2350))
        if "A" in img.getbands() or "transparency" in img.info:
            rgba = img.convert("RGBA")
            img = Image.new("RGB", img.size, "white")
            img.paste(rgba, mask=rgba.getchannel("A"))
        dest = BytesIO()
        pixels = img.convert("RGB")
        # Previews may leave this workspace. Do not carry over EXIF, text or colour-profile metadata.
        pixels.info.clear()
        pixels.save(dest, "PNG")
        return dest.getvalue()


def pdf_bitmap(page, bound):
    scale = min(3, bound/max(page.get_size()))
    with closing(page.render(scale=scale)) as image:
        out = BytesIO()
        image.to_pil().convert("RGB").save(out, format="PNG")
        return out.getvalue()


def spreadsheet_number(cell, lexical):
    """Do not reconstruct amounts with the float returned by openpyxl."""
    fmt = cell.number_format or "General"
    if isinstance(cell.value, (datetime.date, datetime.datetime)):
        if fmt.lower() in ("yyyy-mm-dd", "yyyy/mm/dd", "yyyy-mm-dd hh:mm:ss", "yyyy/mm/dd hh:mm:ss"):
            date = cell.value
            if isinstance(date, datetime.datetime) and (date.microsecond or len(fmt) == 10 and date.time() != datetime.time()):
                raise ValueError("Unsupported date precision")
            return date.strftime("%Y" + fmt[4] + "%m" + fmt[4] + "%d" + (" %H:%M:%S" if len(fmt)>10 else ""))
        raise ValueError("Unsupported date format")
    if type(cell.value) is int and abs(cell.value) < 10**15:
        if fmt == "General":
            return str(cell.value)
        if re.fullmatch("0{1,30}", fmt):
            return ("-" if cell.value < 0 else "") + str(abs(cell.value)).zfill(len(fmt))
    if not lexical or not re.fullmatch(r"-?\d{1,15}(?:\.\d{1,15})?", lexical):
        raise ValueError("Unsupported numeric magnitude")
    spec = re.fullmatch(r"(#,##)?0(?:\.(0{1,10}))?", fmt)
    if not spec or len(lexical.replace(".", "").lstrip("-0")) > 15:
        raise ValueError("Unsupported numeric display")
    scale = len(spec[2] or "")
    raw = Decimal(lexical)
    try:
        if raw != raw.quantize(Decimal(1).scaleb(-scale)):
            raise ValueError("Display would round a value")
    except InvalidOperation:
        raise ValueError("Unsupported display precision") from None
    return format(raw, ("," if spec[1] else "") + "." + str(scale) + "f")


def spreadsheet_values(data, sheet):
    with ZipFile(BytesIO(data)) as z:
        payload = z.read(sheet._worksheet_path)
    if b"<!DOCTYPE" in payload.upper() or b"<!ENTITY" in payload.upper():
        raise ValueError("Unexpected worksheet markup")
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    return {cell.get("r"):cell.findtext(ns + "v") for cell in ElementTree.fromstring(payload).iter(ns+"c")
            if cell.get("t", "n") == "n"}


def sections(name, data, *, cell_rows=None, scans=None, reader=READER, unread=None, pages=None, blank=None):
    """`pages` limits a PDF to a range of page numbers. Pages without words are then listed in `blank`, not refused."""
    def scan(index, image):
        from .local_ocr import recognize
        if index not in scans:
            if isinstance(scans, MappingProxyType):
                raise ValueError("Missing stored OCR text")
            try:
                scans[index] = recognize(image())
            except (ValueError, OSError, subprocess.SubprocessError):
                if blank is None:
                    raise
                blank.append(int(index))
                scans[index] = ""
        return scans[index]

    validate(name, data)
    suffix = Path(name).suffix.lower()
    if suffix in PLAIN:
        source = plain_text(data)
        if len(source) <= 3500 and len(data) <= 9000:
            yield f"原文 · 第 1 至 {len(source.splitlines())} 行", source
        else:
            lines = source.splitlines(keepends=True)
            start, size = 0, 0
            for n, line in enumerate(lines):
                if size and (size + len(line) > 1150 or n - start >= 24):
                    yield f"原文 · 第 {start+1} 至 {n} 行", "".join(lines[start:n])
                    start, size = n, 0
                size += len(line)
            if size:
                yield f"原文 · 第 {start+1} 至 {len(lines)} 行", "".join(lines[start:])
        return
    if suffix in IMAGES:
        yield "图片 · 本机识别", scan("1", lambda: bitmap(data))
        return
    if suffix in OFFICE:
        with ZipFile(BytesIO(data)) as z:
            if len(z.infolist()) > 512 or sum(x.file_size for x in z.infolist()) > 12 * 1024 * 1024:
                raise ValueError("Oversized office package")
            if any(x.flag_bits & 1 or x.filename.lower().endswith("vbaproject.bin") for x in z.infolist()):
                raise ValueError("Encrypted or macro-enabled office file")
    if suffix in OFFICE and reader > 1:
        from .office import Slides, Unread, Word
        found = Unread()
        if suffix == ".xlsx":
            from .sheets import Workbook
            yield from Workbook(data, found).read(cell_rows)
        else:
            yield from (Word if suffix == ".docx" else Slides)(data, found).read()
        if unread is not None:
            unread.extend(found.lines())
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        with closing(load_workbook(BytesIO(data), read_only=True, keep_links=False, data_only=False)) as book:
            if len(book.worksheets) > 12:
                raise ValueError("Too many sheets")
            for sheet in book:
                lexical = spreadsheet_values(data, sheet)
                if (sheet.max_row or 0) > 500 or (sheet.max_column or 0) > 100:
                    raise ValueError("Oversized trial workbook")
                for i, row in enumerate(sheet.iter_rows(), start=1):
                    if i > 500 or len(row) > 100:
                        raise ValueError("Oversized table")
                    cells = []
                    coordinates = []
                    for cell in row:
                        # Physical coordinates stay attached even for duplicate values.
                        if cell.value is None:
                            continue
                        if cell.data_type == "f":
                            raise ValueError("Formula requires independent verification")
                        value = cell.value
                        if cell.data_type in ("n", "d"):
                            value = spreadsheet_number(cell, lexical.get(cell.coordinate))
                        elif cell.data_type not in ("s", "inlineStr"):
                            raise ValueError("Unsupported spreadsheet value. Preserve the source as text.")
                        cells.append(f"{cell.coordinate}　{value}")
                        coordinates.append({"coordinate": cell.coordinate, "value": str(value)})
                    if cells:
                        where = f"{sheet.title} · 第 {i} 行"
                        if cell_rows is not None:
                            cell_rows[where] = coordinates
                        yield where, " | ".join(cells)
    elif suffix == ".docx":
        from docx import Document
        from docx.text.paragraph import Paragraph
        paragraphs, tables = 0, 0
        for part in Document(BytesIO(data)).iter_inner_content():
            if isinstance(part, Paragraph):
                paragraphs += 1
                if part.text.strip():
                    yield f"正文 · 第 {paragraphs} 段", part.text
            else:
                tables += 1
                for i, row in enumerate(part.rows, 1):
                    content = " | ".join(f"第 {n} 列　{c.text}" for n,c in enumerate(row.cells, 1) if c.text.strip())
                    if content:
                        yield f"表 {tables} · 第 {i} 行", content
    elif suffix == ".pdf":
        import pypdfium2 as pdfium

        from .office import REMARK
        from .pdf_extras import extras, struck_out
        gone, doubtful = [], []
        with pdfium.PdfDocument(data) as pdf:
            if pages is None and not 1 <= len(pdf) <= MAX_PAGES:
                raise ValueError("Trial PDF page count")
            for i in range(len(pdf)) if pages is None else (number - 1 for number in pages):
                with closing(pdf[i]) as page, closing(page.get_textpage()) as textpage:
                    text = textpage.get_text_range()
                    scanned = not text.strip() or "\ufffd" in text
                    unclear = False
                    if reader > 1:
                        text, unclear = struck_out(page, None if scanned else textpage, text, f"第 {i+1} 页", gone)
                    # Words that cannot be told from struck-out ones may contradict a statement but do not prove it.
                    aside = [REMARK] * unclear
                    doubtful += [i+1] * unclear
                    text = text.replace("\r\n", "\n").strip()
                    if scanned:
                        text = scan(str(i+1), lambda: pdf_bitmap(page, 2300))
                        yield (f"第 {i+1} 页 · 本机识别", text, *aside)
                    elif text:
                        yield (f"第 {i+1} 页", text, *aside)
            if reader > 1:
                yield from extras(pdf, scans, unread, doubtful, pages)
                yield from gone


def prepare(name, data, *, with_cells=False, scans=None, reader=READER, unread=None):
    items = []
    rows = {}
    size = 0
    if scans is None:
        scans = {}
    for label, text, *aside in sections(name, data, cell_rows=rows if with_cells else None, scans=scans,
                                reader=reader, unread=unread):
        size += len(text) + len(label) + 5
        if size > TEXT_LIMIT + 30:
            raise ValueError("Source exceeds trial context")
        entry = {"where":label, "text":text}
        if aside and aside[0]:
            entry["aside"] = aside[0]
        if aside[1:]:
            entry["veiled"] = aside[1]
        if label in rows:
            entry["cells"] = rows[label]
        items.append(entry)
    if not any(item["text"].strip() for item in items if current(item)):
        raise ValueError("No readable source")
    suffix = Path(name).suffix.lower()
    if suffix in PLAIN:
        # Named .csv, the engine would also summarize the table with the chat model (its data-table task), even
        # when only indexing, and index that model text beside the original. The same bytes go in as text.
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            data = plain_text(data).encode()  # the engine reads UTF-8 alone
        return (name + ".txt" if suffix == ".csv" else name), data, items
    md = "\n\n".join(f"## {s['where']}\n\n{s['text']}" for s in items if current(s))
    return name + ".md", md.encode(), items


def carriers(name, data, *, scans=None, with_cells=False, spans=None, reader=READER, unread=None):
    """Partition the engine projection. Never splice or renumber physical pages, rows or cells."""
    engine, raw, blocks = prepare(name, data, scans=scans, with_cells=with_cells, reader=reader, unread=unread)
    if len(raw) <= 9000 and len(raw.decode("utf-8-sig")) <= 3500:
        if spans is not None:
            spans.append([(i,0,len(row["text"])) for i,row in enumerate(blocks) if current(row)])
        return [(engine, raw, [i for i,row in enumerate(blocks) if current(row)])], blocks
    parts = []
    lines, positions, bounds = [], [], []
    for index, block in enumerate(blocks):
        if not current(block):
            continue
        prefix = "## " + block["where"] + "\n\n"
        remaining = block["text"]
        offset = 0
        while remaining:
            end = min(len(remaining), PART_CHARS-len(prefix)-16)
            while len((prefix+remaining[:end]).encode()) > PART_BYTES:
                end -= 160
            if end < len(remaining):
                split_at = max(remaining.rfind(ch, end//2, end) for ch in "\n。！？；")
                if split_at != -1:
                    end = split_at + 1
                else:
                    while end > 0 and re.match(r"[A-Za-z0-9_.,-]", remaining[end-1]) and re.match(
                            r"[A-Za-z0-9_.,-]", remaining[end]):
                        end -= 1
                    if end <= 0:
                        raise ValueError("Oversized unbreakable field")
            line = prefix + remaining[:end]
            merged = "\n\n".join([*lines, line])
            if lines and (len(merged) > PART_CHARS or len(merged.encode()) > PART_BYTES):
                parts.append(("\n\n".join(lines).encode(), positions))
                if spans is not None:
                    spans.append(bounds)
                lines, positions, bounds = [], [], []
            lines.append(line)
            positions.append(index)
            bounds.append((index, offset, offset+end))
            offset += end
            remaining = remaining[end:]
    if lines:
        parts.append(("\n\n".join(lines).encode(), positions))
        if spans is not None:
            spans.append(bounds)
    if not parts or len(parts) > 36:
        raise ValueError("Too many parts")
    return [(f"{name[:92]} · {i+1:02d} of {len(parts):02d}.md", payload, positions)
            for i, (payload, positions) in enumerate(parts)], blocks


def reread(folder, item, *, with_cells=False, spans=None):
    data = read_original(folder, item)
    # Reading a published version must never run OCR again or create fresh evidence.
    scans = MappingProxyType(item.get("scans", {}))
    reader = item.get("reader", 1)
    if item.get("parts"):
        parts, blocks = carriers(item["name"], data, with_cells=with_cells, scans=scans, spans=spans, reader=reader)
        actual = [(name, sha256(buf).hexdigest(), anchors) for name, buf, anchors in parts]
        expected = [(part["engine_name"],part["engine_sha256"],part["positions"]) for part in item["parts"]]
        if actual != expected or scans != item.get("scans", {}):
            raise ValueError("Changed source projection")
    else:
        # Older trials stored a single carrier, including for a 3,500-character plain file.
        name, buf, blocks = prepare(item["name"], data, with_cells=with_cells, scans=scans, reader=reader)
        if spans is not None:
            spans.append([(i,0,len(row["text"])) for i,row in enumerate(blocks)])
        if sha256(buf).hexdigest() != item.get("engine_sha256", item["sha256"]):
            raise ValueError("Changed source projection")
    frozen = [{k: x[k] for k in ("where", "text", "aside", "veiled") if k in x} for x in blocks]
    if item.get("locations") and frozen != item["locations"]:
        raise ValueError("Changed source locations")
    return blocks


def save_original(folder, sha, data):
    if not re.fullmatch(r"[a-f0-9]{64}", sha) or sha256(data).hexdigest() != sha:
        raise ValueError("Source hash changed")
    root = folder / "originals"
    root.mkdir(exist_ok=True)
    target = root / sha
    if target.is_symlink() or not target.is_file() or digest(target) != sha:
        # Missing or damaged: the verified bytes take its place whole.
        # A hash plus a suffix could exceed the Windows path limit even
        # when the final name fits. Allocate an exclusive short sibling
        # before cleanup so a collision cannot remove another writer's file.
        staged = tempfile.NamedTemporaryFile(dir=root, prefix=".ft-", delete=False)
        part = Path(staged.name)
        try:
            with staged as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            originals.release(target)  # Windows replaces no file that is marked read-only
            os.replace(part, target)
            originals.keep(target)
        finally:
            part.unlink(missing_ok=True)
    verify(target, sha)


def left_unread(doc):
    """What the reading of a stored document left out, for its row in the library."""
    if doc.get("reader", 1) == 1 and Path(doc["name"]).suffix.lower() == ".docx":
        return ["正文以外的内容（按旧版读法导入）"]
    return doc.get("unread") or []


class SourceUnavailable(ValueError):
    """The registered original cannot be read and verified."""


def read_original(folder, doc):
    sha = doc.get("sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{64}", sha):
        raise SourceUnavailable("Source ID invalid")
    source = folder / "originals" / sha
    if source.parent.is_symlink() or source.is_symlink():
        raise SourceUnavailable("Source outside the edition")
    try:
        data = source.read_bytes()
    except OSError:
        raise SourceUnavailable("Source unavailable") from None
    if sha256(data).hexdigest() != sha:
        raise SourceUnavailable("Source bytes changed")
    return data


def lost(folder, documents):
    """The ids of the documents whose original is missing or damaged in this edition."""
    found = set()
    for doc in documents:
        try:
            read_original(folder, doc)
        except SourceUnavailable:
            found.add(doc["id"])
    return found


def preview_pdf(data, number):
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(data) as pdf:
        if number < 1 or number > len(pdf):
            raise ValueError("Page out of range")
        with closing(pdf[number-1]) as page:
            return base64.b64encode(pdf_bitmap(page, 1800)).decode("ascii")
