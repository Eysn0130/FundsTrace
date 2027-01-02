"""Read a PDF's visible characters and ruled lines in a process of its own.

PDFium parses untrusted bytes, so it never runs inside the application: a crash,
an endless page or a memory blow-up ends this child only. The original arrives on
standard input and is never written to disk. ``pages`` yields one dictionary a page:

``number``, ``width``, ``height``
    Page number from one; the size as read (text runs left to right).
``runs``
    ``[text, baseline, size, object, faint, [left ...], [right ...]]`` with one left
    and one right edge a character, from the top left corner in points. A blank the
    page writes stays in the text. ``faint`` marks white or transparent text.
``rules``
    ``[vertical, position, start, end]`` of drawn straight lines.
``picture``, ``pictures``
    The share of the page its pictures cover, and ``[share, top, bottom]`` of each.
``shapes``
    Drawn figures that are no straight lines (a text turned into outlines is many of them).
``unmapped``, ``hidden``, ``turned``, ``fields``
    Characters without a readable code (also ``\\ufffd`` in the runs), characters
    drawn invisibly, characters at another angle than the page's text (a watermark),
    and form fields or notes that hold a value outside the page's own text.
``unseen``
    Strings the machine cannot place because it has no font for their characters.
``aside``
    The lines left out of the runs, as text: invisible, off the page, or at another
    angle than the text.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time

ARGUMENT = "--pdf-glyphs"
MAX_PAGES = 5000
MAX_PAGE_CHARACTERS = 60_000
MAX_PAGE_BYTES = 16 * 1024 * 1024
MAX_PAGE_RULES = 12_000
MAX_ASIDE_LINES = 2_000
MEMORY_BYTES = 2 * 1024 * 1024 * 1024
IDLE_SECONDS = 90
TOTAL_SECONDS = 45 * 60

PASSWORD = "这份 PDF 需要密码，请用密码打开后另存为不加密的 PDF 再导入"
DAMAGED = "PDF 文件损坏或不完整，未导入"
TOO_LARGE = "PDF 页数或单页内容超出可处理范围，请拆分后导入"
STALLED = "PDF 读取超时，未导入，请拆分后重试"
BROKEN = "PDF 读取中断，未导入，请重试"
UNAVAILABLE = "PDF 读取组件无法启动，未导入"
CANCELLED = "已取消读取 PDF"
_MESSAGES = {"password": PASSWORD, "damaged": DAMAGED, "large": TOO_LARGE, "unavailable": UNAVAILABLE}
# Failures of the reading itself: the same original may well be read the next time.
PASSING = frozenset((STALLED, BROKEN, UNAVAILABLE, CANCELLED))
_cancelled = ContextVar("pdf_cancelled", default=None)


@contextmanager
def cancellable(event):
    """Stop reading a PDF, and end the child, once ``event`` is set."""
    token = _cancelled.set(event)
    try:
        yield
    finally:
        _cancelled.reset(token)


class PdfReadError(ValueError):
    """The original cannot be read; the message is shown to the user."""


def _limit_memory():
    """Cap this process, so a hostile page fails here instead of exhausting the machine."""
    if os.name == "nt":
        from . import windows_import_job
        windows_import_job.limit_current_process(MEMORY_BYTES)
    elif sys.platform == "darwin":
        # Darwin aliases RLIMIT_AS to RSS and rejects the two-GiB limit
        # on current macOS. The parent samples this child independently.
        # Also check the child's peak before parsing and emitting each page.
        _check_peak()
    else:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))


def _check_peak():
    if sys.platform == "darwin":
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # bytes on Darwin
        if peak <= 0:
            raise PdfReadError("unavailable")
        if peak >= MEMORY_BYTES:
            raise MemoryError


def _darwin_usage(pid):
    """Both resident bytes and physical footprint of the specific reader child."""
    import ctypes

    # sys/resource.h, rusage_info_v0: UUID, six accounting counters,
    # resident bytes, physical footprint, start and exit times.
    usage = (ctypes.c_uint64 * 12)()
    measure = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pid_rusage
    measure.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_void_p)
    measure.restype = ctypes.c_int
    if measure(pid, 0, ctypes.byref(usage)) != 0:
        raise OSError(ctypes.get_errno(), "PDF worker measurement failed")
    return max(usage[8], usage[9])


def _matrix(outer, inner):
    a, b, c, d, e, f = inner
    p, q, r, s, t, u = outer
    return (a * p + b * r, a * q + b * s, c * p + d * r, c * q + d * s, e * p + f * r + t, e * q + f * s + u)


def _apply(matrix, x, y):
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def _spoken(glyphs):
    """Characters as the lines they stand in, whatever order the page prints them in, apart where it leaves a gap."""
    pieces, last = {}, None
    for char, x, y, width, size, angle, *_rest in glyphs:
        turn = math.radians(angle)
        along, across = x * math.cos(turn) + y * math.sin(turn), y * math.cos(turn) - x * math.sin(turn)
        if last is None or angle != last[0] or abs(across - last[1]) > 0.3 * size or abs(along - last[2][2]) > 0.3 * size:
            last = angle, across, [along, [], along, size]
            pieces.setdefault(angle, []).append((across, last[2]))
        last[2][1].append(char)
        last[2][2] = along + width
    lines = []
    for placed in pieces.values():
        placed.sort(key=lambda piece: -piece[0])
        rows = []
        for across, piece in placed:
            if not rows or rows[-1][-1][0] - across > 0.3 * piece[3]:
                rows.append([])
            rows[-1].append((across, piece))
        lines += [" ".join("".join(piece[1]) for _across, piece in sorted(row, key=lambda item: item[1][0])).strip()[:400] for row in rows]
    return list(filter(None, lines))


class _Reader:
    def __init__(self, raw):
        import ctypes
        import pypdfium2 as pdfium
        import pypdfium2.raw as api
        self.c, self.api, self.fontless = ctypes, api, {}
        try:
            self.document = pdfium.PdfDocument(raw)
        except pdfium.PdfiumError:
            raise PdfReadError("password" if api.FPDF_GetLastError() == api.FPDF_ERR_PASSWORD else "damaged") from None

    def __len__(self):
        return len(self.document)

    def page(self, index):
        try:
            page = self.document[index]
        except Exception:
            raise PdfReadError("damaged") from None
        try:
            left, bottom, right, top = page.get_cropbox()
            text = page.get_textpage()
            try:
                glyphs, unmapped, hidden, lost, seen = self._glyphs(text, (left, bottom, right, top))
            finally:
                text.close()
            # Text direction decides how the page is read, whatever its /Rotate says.
            votes = {}
            for glyph in glyphs:
                if glyph[0] != " ":
                    votes[glyph[5]] = votes.get(glyph[5], 0) + 1
            turn = max((angle for angle in votes if angle % 90 == 0), key=votes.get, default=0)
            place = self._placer(turn, left, bottom, right, top)
            quarter = turn % 180 != 0
            width, height = (top - bottom, right - left) if quarter else (right - left, top - bottom)
            rules, covered, pictures, shapes, unseen = self._drawings(page, place, width * height, seen)
            kept = [glyph for glyph in glyphs if glyph[5] == turn]
            aside = [glyph for glyph in glyphs if glyph[5] != turn]
            return {"number": index + 1, "width": round(width, 2), "height": round(height, 2),
                    "runs": self._runs(kept, place), "rules": rules, "picture": round(min(1.0, covered), 3),
                    "pictures": pictures, "shapes": shapes,
                    "unmapped": unmapped, "hidden": hidden, "unseen": unseen,
                    "turned": sum(count for angle, count in votes.items() if angle != turn),
                    "aside": [*_spoken(aside), *_spoken(lost)][:MAX_ASIDE_LINES],
                    "fields": self._fields(page)}
        finally:
            page.close()

    @staticmethod
    def _placer(turn, left, bottom, right, top):
        """From page space to a frame whose text runs to the right and whose origin is the top left corner."""
        return {0: lambda x, y: (x - left, top - y), 90: lambda x, y: (y - bottom, x - left),
                180: lambda x, y: (right - x, y - bottom), 270: lambda x, y: (top - y, right - x)}[turn]

    def _glyphs(self, text, box):
        c, api = self.c, self.api
        count = text.count_chars()
        if count > MAX_PAGE_CHARACTERS:
            raise PdfReadError("large")
        handle, objects = text.raw, {}
        x, y, loose, matrix = c.c_double(), c.c_double(), api.FS_RECTF(), api.FS_MATRIX()
        px, py, ploose, pmatrix = c.byref(x), c.byref(y), c.byref(loose), c.byref(matrix)
        red, green, blue, alpha = (c.c_uint() for _ in range(4))
        wide, advances = c.c_float(), {}
        pwide = c.byref(wide)
        glyphs, unmapped, hidden, lost = [], 0, 0, []
        left, bottom, right, top = box
        for index in range(count):
            if api.FPDFText_IsGenerated(handle, index) == 1:
                continue
            code = api.FPDFText_GetUnicode(handle, index)
            if code in (0x0A, 0x0D):
                continue
            item = api.FPDFText_GetTextObject(handle, index)
            key = c.cast(item, c.c_void_p).value if item else 0
            known = objects.get(key)
            if known is None:
                mode = api.FPDFTextObj_GetTextRenderMode(item) if item else 0
                faint = 0
                if item and api.FPDFPageObj_GetFillColor(item, red, green, blue, alpha):
                    faint = int(alpha.value < 40 or min(red.value, green.value, blue.value) >= 245)
                known = objects[key] = (len(objects), mode in (3, 7), faint, api.FPDFTextObj_GetFont(item) if item else None)
            number, invisible, faint, font = known
            if not api.FPDFText_GetCharOrigin(handle, index, px, py) or not api.FPDFText_GetLooseCharBox(
                    handle, index, ploose):
                unmapped += 1
                continue
            blank = chr(code).isspace() or code == 0xA0
            api.FPDFText_GetMatrix(handle, index, pmatrix)
            em = api.FPDFText_GetFontSize(handle, index)
            size, stretch = em * math.hypot(matrix.c, matrix.d), em * math.hypot(matrix.a, matrix.b)
            angle = round(math.degrees(math.atan2(matrix.b, matrix.a)) % 360, 1) % 360
            if abs(angle - 90 * round(angle / 90)) <= 0.2:
                angle = 90 * round(angle / 90) % 360
            # An embedded font measures alike everywhere. For any other the box would come from the font this machine
            # puts in its place, and the same original would read differently elsewhere: the stated advance counts.
            face = (c.cast(font, c.c_void_p).value if font else 0), code
            if face not in advances:
                stated = (font and api.FPDFFont_GetIsEmbedded(font) == 0
                          and api.FPDFFont_GetGlyphWidth(font, code, 1000.0, pwide))
                advances[face] = wide.value / 1000 if stated and wide.value > 0 else None
            advance = advances[face]
            width = (advance * stretch if advance is not None
                     else loose.right - loose.left if angle % 180 == 0 else loose.top - loose.bottom)
            if invisible or not left - 1 <= x.value <= right + 1 or not bottom - 1 <= y.value <= top + 1:
                hidden += invisible and not blank
                lost.append((" " if blank else chr(code), x.value, y.value, width, size, angle))
                continue
            unreadable = (code < 0x20 or code in (0xFFFD, 0xFFFE, 0xFFFF) or 0xE000 <= code <= 0xF8FF
                          or api.FPDFText_HasUnicodeMapError(handle, index) == 1)
            if unreadable and not blank:
                unmapped += 1
            char = " " if blank else "\ufffd" if unreadable else chr(code)
            glyphs.append((char, x.value, y.value, width, size, angle, number, faint))
        return glyphs, unmapped, hidden, lost, objects

    @staticmethod
    def _runs(glyphs, place):
        placed = []
        for char, x, y, width, size, _angle, number, faint in glyphs:
            left, base = place(x, y)
            placed.append((char, left, left + width, base, size, number, faint))
        runs, current, last = [], None, None
        for char, left, right, base, size, number, faint in placed:
            if (current is None or number != current[3] or faint != current[4] or abs(base - current[1]) > 0.05
                    or abs(size - current[2]) > 0.05 or left < last - 0.5 * size):
                current = [[], round(base, 2), round(size, 2), number, faint, [], []]
                runs.append(current)
            elif left < current[6][-1] and left - current[5][-1] > 0.4 * (current[6][-1] - current[5][-1]):
                current[6][-1] = round(left, 2)  # One string set tight: each character ends where the next begins.
            current[0].append(char)
            current[5].append(round(left, 2))
            current[6].append(round(right, 2))
            last = right
        return [["".join(run[0]), *run[1:]] for run in runs if "".join(run[0]).strip()]

    def _fontless(self, item):
        """Whether a string is set in Chinese type that neither the document nor this machine provides.

        PDFium leaves such a string out of the text when it is a single character.
        """
        api, c = self.api, self.c
        font = api.FPDFTextObj_GetFont(item)
        if not font:
            return False
        key = c.cast(font, c.c_void_p).value
        if key not in self.fontless:
            width, probe = c.c_float(), ord("日")
            chinese = api.FPDFFont_GetGlyphWidth(font, probe, 1000.0, c.byref(width)) and width.value >= 900
            drawn = api.FPDFFont_GetGlyphPath(font, probe, 1000.0) if chinese and api.FPDFFont_GetIsEmbedded(font) == 0 else True
            self.fontless[key] = not drawn or drawn is not True and api.FPDFGlyphPath_CountGlyphSegments(drawn) <= 0
        return self.fontless[key]

    def _drawings(self, page, place, area, seen):
        api, c = self.api, self.c
        rules, covered, pictures, shapes, unseen = [], 0.0, [], 0, 0
        identity = (1, 0, 0, 1, 0, 0)
        stack = [(api.FPDFPage_GetObject(page, index), identity, 0) for index in range(api.FPDFPage_CountObjects(page))]
        own = api.FS_MATRIX()
        while stack:
            item, outer, depth = stack.pop()
            kind = api.FPDFPageObj_GetType(item)
            if kind == api.FPDF_PAGEOBJ_TEXT:
                unseen += c.cast(item, c.c_void_p).value not in seen and self._fontless(item)
            if kind not in (api.FPDF_PAGEOBJ_PATH, api.FPDF_PAGEOBJ_IMAGE, api.FPDF_PAGEOBJ_FORM):
                continue
            if not api.FPDFPageObj_GetMatrix(item, c.byref(own)):
                continue
            matrix = _matrix(outer, (own.a, own.b, own.c, own.d, own.e, own.f))
            if kind == api.FPDF_PAGEOBJ_FORM:
                if depth < 8:
                    stack.extend((api.FPDFFormObj_GetObject(item, index), matrix, depth + 1)
                                 for index in range(api.FPDFFormObj_CountObjects(item)))
            elif kind == api.FPDF_PAGEOBJ_IMAGE:
                corners = [place(*_apply(matrix, x, y)) for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))]
                wide = max(x for x, _ in corners) - min(x for x, _ in corners)
                top, bottom = min(y for _, y in corners), max(y for _, y in corners)
                share = wide * (bottom - top) / area if area else 0.0
                covered += share
                if share > 0.005 and len(pictures) < 1000:
                    pictures.append([round(min(share, 1.0), 4), round(top, 1), round(bottom, 1)])
            else:
                before = len(rules)
                self._path(item, matrix, place, rules)
                shapes += len(rules) == before
                if len(rules) > MAX_PAGE_RULES:
                    raise PdfReadError("large")
        return rules, covered, pictures, shapes, unseen

    def _path(self, item, matrix, place, rules):
        api, c = self.api, self.c
        fill, stroke = c.c_int(), c.c_int()
        if not api.FPDFPath_GetDrawMode(item, fill, stroke) or not (fill.value or stroke.value):
            return
        count = api.FPDFPath_CountSegments(item)
        if count > MAX_PAGE_RULES:
            raise PdfReadError("large")
        x, y, figures = c.c_float(), c.c_float(), []
        for index in range(count):
            segment = api.FPDFPath_GetPathSegment(item, index)
            if not api.FPDFPathSegment_GetPoint(segment, x, y):
                continue
            kind = api.FPDFPathSegment_GetType(segment)
            point = place(*_apply(matrix, x.value, y.value))
            if kind == api.FPDF_SEGMENT_MOVETO or not figures:
                figures.append([point])
            elif kind == api.FPDF_SEGMENT_LINETO:
                figures[-1].append(point)
            else:
                figures[-1].append(None)
            if api.FPDFPathSegment_GetClose(segment) and figures[-1][0] is not None:
                figures[-1].append(figures[-1][0])
        for figure in figures:
            points = [point for point in figure if point is not None]
            if len(points) < 2:
                continue
            left, right = min(p[0] for p in points), max(p[0] for p in points)
            high, low = min(p[1] for p in points), max(p[1] for p in points)
            if not stroke.value:
                # A filled shape draws a line only when it is as thin as one.
                if right - left <= 1.6 < low - high:
                    rules.append([1, round((left + right) / 2, 2), round(high, 2), round(low, 2)])
                elif low - high <= 1.6 < right - left:
                    rules.append([0, round((high + low) / 2, 2), round(left, 2), round(right, 2)])
                continue
            for start, end in zip(figure, figure[1:]):
                if start is None or end is None:
                    continue
                if abs(start[0] - end[0]) <= 0.3 and abs(start[1] - end[1]) > 0.3:
                    rules.append([1, round(start[0], 2), round(min(start[1], end[1]), 2), round(max(start[1], end[1]), 2)])
                elif abs(start[1] - end[1]) <= 0.3 and abs(start[0] - end[0]) > 0.3:
                    rules.append([0, round(start[1], 2), round(min(start[0], end[0]), 2), round(max(start[0], end[0]), 2)])

    def _fields(self, page):
        """Form fields and free text notes that hold a value; a signature field holds none."""
        api, c = self.api, self.c
        found = 0
        for index in range(api.FPDFPage_GetAnnotCount(page)):
            note = api.FPDFPage_GetAnnot(page, index)
            if not note:
                continue
            try:
                kind = api.FPDFAnnot_GetSubtype(note)
                key = {api.FPDF_ANNOT_WIDGET: b"V", api.FPDF_ANNOT_FREETEXT: b"Contents"}.get(kind)
                if key and api.FPDFAnnot_GetStringValue(note, key, None, 0) > 2:
                    found += 1
            finally:
                api.FPDFPage_CloseAnnot(note)
        return found


def main():
    """The child: the original on standard input, one JSON line a page on standard output."""
    output = sys.stdout.buffer
    raw = sys.stdin.buffer.read()

    def send(value):
        output.write(json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode() + b"\n")
        output.flush()

    # A page that never ends holds this process only: it gives up by itself, also when nobody reads any more.
    beat = [time.monotonic()]

    def watch():
        while time.monotonic() - beat[0] < IDLE_SECONDS + 30:
            time.sleep(5)
        os._exit(3)

    threading.Thread(target=watch, daemon=True).start()
    try:
        try:
            _limit_memory()
        except MemoryError:
            raise
        except Exception:
            raise PdfReadError("unavailable") from None
        reader = _Reader(raw)
        _check_peak()
        if not len(reader):
            raise PdfReadError("damaged")
        if len(reader) > MAX_PAGES:
            raise PdfReadError("large")
        send({"pages": len(reader)})
        for index in range(len(reader)):
            page = reader.page(index)
            _check_peak()
            beat[0] = float("inf")  # Waiting for the reader is no stall.
            send(page)
            beat[0] = time.monotonic()
    except PdfReadError as error:
        send({"error": str(error)})
    except MemoryError:
        send({"error": "large"})


def _command():
    if getattr(sys, "frozen", False):
        # desktop_backend.py runs main() for this argument, before it reads any bootstrap.
        return [sys.executable, ARGUMENT]
    from . import paths
    # -I drops the working directory from sys.path, so name the source root explicitly.
    entry = "import sys; sys.path.insert(0, sys.argv.pop(1)); from app import pdf_glyphs; pdf_glyphs.main()"
    return [sys.executable, "-I", "-c", entry, str(paths.ROOT)]


def pages(raw):
    """Yield the pages of a PDF in order; a page never comes back partly read."""
    child = subprocess.Popen(_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    lines = queue.Queue(maxsize=4)
    stopped = threading.Event()

    def put(value):
        while not stopped.is_set():
            try:
                return lines.put(value, timeout=0.2)
            except queue.Full:
                continue

    def feed():
        try:
            view = memoryview(raw)
            while view:
                view = view[child.stdin.write(view[:1024 * 1024]):]
            child.stdin.close()
        except OSError:
            pass  # The child has ended; its last line or its silence tells why.

    def collect():
        try:
            line = bytearray()
            while piece := child.stdout.read(1024 * 1024):
                line += piece
                while (end := line.find(b"\n")) >= 0:
                    put(bytes(line[:end + 1]))
                    del line[:end + 1]
                if len(line) > MAX_PAGE_BYTES:
                    put(b"large")
                    return
        except (OSError, ValueError):
            pass
        put(b"")

    failure = []

    def check_memory():
        try:
            usage = _darwin_usage(child.pid)
            if 0 < usage < MEMORY_BYTES:
                return True
            if usage <= 0 and child.poll() is not None:
                return False
            reason = TOO_LARGE if usage >= MEMORY_BYTES else UNAVAILABLE
        except (OSError, AttributeError):
            if child.poll() is not None:
                return False
            reason = UNAVAILABLE
        failure.append(reason)
        child.kill()
        return False

    def guard():
        # The consumer may be busy processing a previous page. Keep
        # watching even while it does not ask this generator for input.
        while not stopped.wait(0.05) and child.poll() is None:
            if not check_memory():
                return

    workers = [threading.Thread(target=target, daemon=True) for target in (feed, collect)]
    if sys.platform == "darwin":
        if not check_memory():
            child.wait()
            child.stdin.close()
            child.stdout.close()
            raise PdfReadError(failure[0] if failure else BROKEN)
        workers.append(threading.Thread(target=guard, daemon=True))
    for worker in workers:
        worker.start()
    # Only time the child spends counts: the reader may pause between pages.
    remaining, expected, done, cancelled = float(TOTAL_SECONDS), None, 0, _cancelled.get()
    try:
        while expected is None or done < expected:
            started = time.monotonic()
            while True:
                if cancelled is not None and cancelled.is_set():
                    raise PdfReadError(CANCELLED)
                try:
                    line = lines.get(timeout=0.2)
                    break
                except queue.Empty:
                    if time.monotonic() - started > min(IDLE_SECONDS, remaining):
                        raise PdfReadError(STALLED) from None
            remaining -= time.monotonic() - started
            if failure:
                raise PdfReadError(failure[0])
            if not line:
                raise PdfReadError(BROKEN)
            if not line.endswith(b"\n"):
                raise PdfReadError(TOO_LARGE)
            try:
                value = json.loads(line)
            except ValueError:
                raise PdfReadError(BROKEN) from None
            if "error" in value:
                raise PdfReadError(_MESSAGES[value["error"]])
            if expected is None:
                expected = value["pages"]
                continue
            done += 1
            if value["number"] != done:
                raise PdfReadError(BROKEN)
            yield value
    finally:
        stopped.set()
        if child.poll() is None:
            child.kill()
        child.wait()
        for worker in workers:
            worker.join(timeout=5)
        child.stdout.close()


if __name__ == "__main__":
    main()
