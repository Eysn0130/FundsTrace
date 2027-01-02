"""A virtual, read-only view of one retained physical sheet, never of the case ledger.

The viewport never chooses a file or row. Resolve them from the current flow, keep
every literal cell including unbooked rows and verify the binding again on return.
Only a bounded viewport travels to the renderer. No index is saved in the case.
"""
from array import array
from bisect import bisect_left, bisect_right
from contextlib import nullcontext
from itertools import islice
import csv
import io
import json
import os
import stat
from tempfile import SpooledTemporaryFile
import threading
import time
from hashlib import sha256
import zipfile

from fastapi import HTTPException

from .. import db, import_originals as raw, native, rar_archive, table_import, transaction_time
from . import imports, trace_review
from .cases import ServiceError

_MAX_ROWS = 1_048_576
_BATCH = 1024 * 1024
_WALL = 1 << 60
_UNDATED = _WALL * 2
# Neither FE nor FF is a byte of any valid UTF-8 string, even one with embedded
# tabs, quotes, line breaks, nulls or the Unicode replacement character.
_CELL, _END = b"\xfe", b"\xff"


def _kernel(name):
    # The ordinary path can accelerate a display index over already-read
    # cells. The alternate CSV reader still requires its own explicit opt-in.
    mode = os.environ.get("FUNDS_TRACE_SOURCE_SHEET")
    if mode == "1" or (mode is None and name in {
            "original_order", "original_ranks", "original_hits", "original_hit_order", "original_decoded_rows"}):
        return getattr(native.module, name, None)
    return None


def _order(clocks):
    if (sort := _kernel("original_order")) and clocks.itemsize == 8 and array("I").itemsize == 4:
        try:
            return array("I", sort(clocks.tobytes()))
        except native.module.Declined:
            pass
    return array("I", sorted(range(len(clocks)), key=clocks.__getitem__))


def _ranks(order):
    invert = _kernel("original_ranks")
    if invert is not None and order.itemsize == 4:
        try:
            return array("I", invert(order.tobytes()))
        except native.module.Declined:
            pass
    ranks = array("I", [0]) * len(order)
    for rank, index in enumerate(order):
        ranks[index] = rank
    return ranks


def _hits(chunk, phrase):
    if (find := _kernel("original_hits")) and array("I").itemsize == 4:
        try:
            indexes = iter(array("I", find(chunk, phrase)))
        except native.module.Declined:
            pass
        else:
            yield from zip(indexes, indexes, strict=True)
            return
    for i, row in enumerate(chunk.split(_END)[:-1]):
        index = row.lower().find(phrase.lower())
        if index >= 0:
            yield i, row.count(_CELL, 0, index)


def _time_columns(entries, header, names):
    roles = {}
    for item in entries:
        field = item.get("field")
        if field not in ("trade_date", "trade_time", "time_part", "_time2"):
            continue
        if item.get("header_row") is not None and str(item["header_row"]) != str(header):
            continue
        position = item.get("column_index")
        if position is not None and str(position).isdigit() and 1 <= int(position) <= len(names):
            index = int(position) - 1
        elif position is None and item.get("column") and names.count(item["column"]) == 1:
            index = names.index(item["column"])
        else:
            continue
        roles.setdefault(field, set()).add(index)
    if "trade_time" not in roles and "trade_date" not in roles:
        return ()
    if any(len(indices) != 1 for indices in roles.values()):
        return ()
    return tuple(dict.fromkeys(next(iter(roles[k])) for k in ("trade_date", "trade_time", "time_part", "_time2") if k in roles))


def _clock(values, columns):
    # Only a frozen time mapping can set presentation order. Never consult a
    # different posting of a duplicate or invent a timezone for an unzoned row.
    if not columns or max(columns) >= len(values):
        return _UNDATED
    text = " ".join(values[i].strip() for i in columns).strip()
    if not text or len(text) > 96:
        return _UNDATED
    try:
        if len(text) >= 10 and text[4] == "-" and text[7] == "-" and (
                len(text) == 10 or text[10] in " T"):
            dt = transaction_time.bound(text)
        else:
            dt = table_import._time(text, compact_dated_clock=True)
        if dt is None:
            return _UNDATED
        base = _WALL
        if dt.tzinfo is not None:
            dt, base = transaction_time.utc_bound(dt), 0
        return base + ((dt.toordinal() * 86400 + dt.hour * 3600 + dt.minute * 60 + dt.second)
                       * 1_000_000 + dt.microsecond)
    except (ValueError, OverflowError, TypeError):
        return _UNDATED


def _legacy(stream, place):
    # As in trace_review._legacy_csv_cells, reproduce the unique registered
    # headings and the physical anchor before admitting a historical CSV.
    columns = json.loads(place["columns_json"] or "[]")
    if not columns or len(set(columns)) != len(columns) or not all(columns):
        raise ValueError
    for codec in ("utf-8-sig", "gbk", "gb18030", "utf-8", "utf-16"):
        for sep in (",", "\t", ";", "|", None):
            stream.seek(0)
            text = io.TextIOWrapper(stream, encoding=codec, newline="")
            try:
                if sep is None:
                    sep = csv.Sniffer().sniff(text.read(65536)).delimiter
                    text.seek(0)
                for number, row in enumerate(csv.reader(text, delimiter=sep), 1):
                    if number > 20 or number >= place["source_row"]:
                        break
                    if [v.strip() for v in row] == columns:
                        return codec, sep, number
            except (csv.Error, UnicodeError):
                continue
            finally:
                text.detach()
    raise ValueError


class _Cells(list):
    """Non-literal workbook states stay attached to the physical column."""
    def __init__(self, cells):
        super().__init__(cells.get(i, ("", ""))[1] for i in range(1, max(cells, default=0)+1))
        self.states = {i-1: state for i, (state, _) in cells.items()
                       if state in {"formula", "saved", "unavailable", "error"}}


def _records(stream, place, document, legacy):
    if legacy:
        codec, separator, _ = legacy
        text = io.TextIOWrapper(stream, encoding=codec, newline="")
        try:
            yield from enumerate(raw._csv_records(text, separator), 1)
        finally:
            text.detach()
    elif place["encoding"] in ("xls", "xlsx"):
        previous = 0
        for no, cells in raw.iter_region_rows(stream, place["suffix"], place, document, place["parser_version"],
                                               1, _MAX_ROWS, review_dates=True):
            yield no, _Cells(cells)
            previous = no
        # Historical imports also use the XLS reader for HTML and XML exports.
        # Never certify a prefix when a known registered position is absent.
        if previous < (document.get("source_rows") or 0) and place["encoding"] == "xls":
            raise ValueError("原表未完整读回")
    else:
        member = raw._member(stream, place["member_path"]) if place["suffix"] in rar_archive.ARCHIVE_SUFFIXES else nullcontext(stream)
        with member as source, raw.csv_original_records(source, place["encoding"], document, place["parser_version"]) as rows:
            yield from enumerate(rows, 1)


class Sheet:
    """Store one byte image and narrow locators. A large sheet spills to an anonymous file."""
    def __init__(self, rows, headers, entries, *, typed=None, plain=None, defer=None, decoded_csv=False):
        self.data = SpooledTemporaryFile(max_size=4 * _BATCH, mode="w+b", dir=db.DATA_DIR)
        self.offsets, self.physical = array("Q", [0]), array("I")
        self.order = array("I")
        self.headers = []
        self.widths = []
        self.states = {}
        self.clocks = set()
        self.ordered = set()
        self.last_search = None
        self.last_hits = None
        self.lock = threading.Lock()
        self.identity = None
        self.accelerated = plain is not None
        try:
            if plain is not None:
                self._plain(rows, *plain)
            else:
                self._load(rows, headers, entries, typed or {}, defer, decoded_csv)
            self._finish()
        except BaseException:
            self.data.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.data.close()

    def _plain(self, stream, reader, separator, labels, col):
        """A byte-identical subset of _load. Discard the entire view on a decline."""
        self.headers.append((0, 1, labels, (col,)))
        clocks = array("Q")
        width = 0
        while chunk := stream.read(_BATCH):
            if not chunk.endswith(b"\n"):
                chunk += stream.readline(raw.MAX_PAGE_BYTES + 1)
            data, ends, keys, columns, domains = reader(chunk, separator, col, self.offsets[-1])
            self.offsets.frombytes(ends)
            clocks.frombytes(keys)
            if len(clocks) > _MAX_ROWS - 1 or self.offsets[-1] > 4 * table_import.MAX_BYTES:
                raise ValueError
            self.data.write(data)
            width = max(width, columns)
            self.clocks.update(n for n in (0, 1) if domains & (1 << n))
        self.physical = array("I", range(2,len(clocks)+2))
        self.widths = [0]*width
        for i in range(min(len(clocks),192)):
            for j, cell in enumerate(self._row(i)):
                self.widths[j] = max(self.widths[j], min(64,len(cell)))
        self.order = _order(clocks)
        if self.clocks:
            self.ordered.add(1)

    def _decoded_tail(self, rows, clocks, pack, column):
        """Consume complete pages, or return the first unaccepted page and the rest.

        The caller is enumerating the registered CSV decoder. Its first
        192 data rows have already established header widths and order.
        A fallback must never decode a second time or lose a quoted row.
        """
        while True:
            first = len(self.physical) + 2
            batch = []
            chars = 0
            for number, values in rows:
                if (number != first + len(batch) or number > _MAX_ROWS
                        or len(values) > table_import.MAX_COLUMNS):
                    raise ValueError
                batch.append(values)
                chars += sum(map(len, values))
                if len(batch) == 512 or chars >= _BATCH // 4:
                    break
            if not batch:
                return
            try:
                data, ends, keys, width, domains = pack(batch, column, self.offsets[-1])
            except native.module.Declined:
                yield from enumerate(batch, first)
                yield from rows
                return
            self.offsets.frombytes(ends)
            if self.offsets[-1] > 4 * table_import.MAX_BYTES:
                raise ValueError
            self.data.write(data)
            self.physical.extend(range(first, first + len(batch)))
            clocks.frombytes(keys)
            if width > len(self.widths):
                self.widths.extend([0] * (width - len(self.widths)))
            if domains & 3:
                self.ordered.add(1)
                self.clocks.update(n for n in (0, 1) if domains & (1 << n))

    def _load(self, rows, header_numbers, entries, typed, defer, decoded_csv):
        clocks = array("Q")
        columns = ()
        previous = 0

        def flush():
            if clocks:
                start = len(self.order)
                self.order.extend(start + i for i in _order(clocks))
                del clocks[:]

        def decoded(source, pack):
            # Never override a recorded time mapping, including one that
            # was loaded lazily while reading the initial sample.
            yield from islice(source, 193)
            if typed or len(columns) != 1 or len(self.physical) != 192:
                yield from source
            else:
                yield from self._decoded_tail(source, clocks, pack, columns[0])

        if (decoded_csv and not typed and header_numbers == {1}
                and array("Q").itemsize == 8 and array("I").itemsize == 4
                and (pack := _kernel("original_decoded_rows")) is not None):
            rows = decoded(iter(rows), pack)
        for number, values in rows:
            if not previous < number <= _MAX_ROWS or len(values) > table_import.MAX_COLUMNS:
                raise ValueError
            previous = number
            if getattr(values, "states", None):
                self.states[number] = values.states
            if number in header_numbers:
                if sum(len(v.encode("utf-8")) for v in values) > raw.MAX_PAGE_BYTES:
                    raise ValueError
                flush()
                columns = _time_columns(entries, number, values)
                self.headers.append((len(self.physical), number, values, columns))
                # The first heading is sticky. A later region's heading stays
                # at its physical boundary. Do not mix dissimilar table layouts.
                if len(self.headers) == 1:
                    continue
            if len(values) > len(self.widths):
                self.widths.extend([0] * (len(values) - len(self.widths)))
            if len(self.physical) < 192 or number in header_numbers:
                for i, value in enumerate(values):
                    self.widths[i] = max(self.widths[i], min(64, len(value)))
            if number in header_numbers:
                self.order.append(len(self.physical))
            else:
                if number in typed:
                    clock = typed[number]
                elif any(col in self.states.get(number, {}) for col in columns):
                    clock = _UNDATED
                else:
                    clock = _clock(values, columns)
                    # Some date conventions are knowable only from other
                    # entries in this region. Read the recorded decision once,
                    # when a literal alone is insufficient. Never adopt an
                    # unqualified posting clock from another carrier.
                    if clock == _UNDATED and defer and any(
                            col < len(values) and values[col].strip() for col in columns):
                        typed = defer()
                        defer = None
                        clock = typed.get(number, _UNDATED)
                if clock < _UNDATED:
                    if self.headers:
                        self.ordered.add(self.headers[-1][1])
                    self.clocks.add(clock // _WALL)
                clocks.append(clock)
            payload = b"".join(value.encode("utf-8") + _CELL for value in values) + _END
            if len(payload) > raw.MAX_PAGE_BYTES or self.offsets[-1] + len(payload) > 4 * table_import.MAX_BYTES:
                raise ValueError
            self.physical.append(number)
            self.data.write(payload)
            self.offsets.append(self.offsets[-1] + len(payload))
        flush()
        if not self.headers or len(self.headers) != len(header_numbers) or len(self.order) != len(self.physical):
            raise ValueError

    def _finish(self):
        self.rank = _ranks(self.order)
        self.header_lines = {row for _, row, _, _ in self.headers}
        self.widths += [0] * (max(len(h[2]) for h in self.headers) - len(self.widths))
        for _, _, labels, _ in self.headers:
            for i, value in enumerate(labels):
                self.widths[i] = max(self.widths[i], min(64, len(value)))
        self.sections = [h[0] for h in self.headers]

    def _read(self, first, end):
        self.data.seek(self.offsets[first])
        size = self.offsets[end] - self.offsets[first]
        batch = self.data.read(size)
        if len(batch) != size or not batch.endswith(_END):
            raise ValueError
        return batch

    def _search(self, text):
        if text == self.last_search:
            return self.last_hits
        phrase = text.encode("utf-8")
        headings = [(pos, col) for pos, _, names, _ in self.headers
                    for col, value in enumerate(names) if phrase.lower() in value.encode("utf-8").lower()]
        hits = self._hit_order(phrase)
        self.last_search = text
        self.last_hits = headings, hits
        return headings, hits

    def _chunks(self):
        start = 0
        while start < len(self.physical):
            end = max(start + 1, bisect_right(self.offsets, self.offsets[start] + _BATCH, lo=start + 1) - 1)
            yield start, end, self._read(start, end)
            start = end

    def _hit_order(self, phrase):
        find = _kernel("original_hits")
        project = _kernel("original_hit_order")
        if find is not None and project is not None and self.order.itemsize == 4:
            try:
                parts = [(a, b, find(batch, phrase)) for a, b, batch in self._chunks()]
                count = sum(len(matches) // 8 for _, _, matches in parts)
                # A sparse search needs only a few rank lookups. Avoid copying the
                # whole order when there are no matches or only a few of them.
                if count <= len(self.order) // 128:
                    hits = array("I")
                    for start, _, matches in parts:
                        indexes = iter(array("I", matches))
                        for delta, col in zip(indexes, indexes, strict=True):
                            index = start + delta
                            if self.physical[index] not in self.header_lines:
                                hits.append((self.rank[index] << 8) | col)
                    return array("I", sorted(hits))
                # The sticky first header is absent from the physical records.
                # Later headers are stored at their section boundaries.
                excluded = array("I", self.sections[1:]).tobytes()
                return array("I", project(self.order.tobytes(), excluded, parts))
            except native.module.Declined:
                # Reread from slot zero. No partial result enters the search cache.
                pass
        hits = array("I")
        for start, _, batch in self._chunks():
            for delta, col in _hits(batch, phrase):
                if self.physical[start + delta] not in self.header_lines:
                    hits.append((self.rank[start + delta] << 8) | col)
        return array("I", sorted(hits))

    def _row(self, i):
        return [s.decode("utf-8") for s in self._read(i, i+1)[:-1].split(_CELL)[:-1]]

    def value(self, rank, column):
        with self.lock:
            if not 0 <= rank < len(self.order):
                raise ValueError
            i = self.order[rank]
            fields = self._row(i)
            if not 0 <= column < len(fields):
                raise ValueError
            return {"line": self.physical[i], "column": column, "value": fields[column]}

    def page(self, source_row, request):
        with self.lock:
            return self._page(source_row, request)

    def _page(self, source_row, request):
        slot = bisect_left(self.physical, source_row)
        if slot == len(self.physical) or self.physical[slot] != source_row:
            raise ValueError
        total, anchor = len(self.order), self.rank[slot]
        focus, match = anchor, None
        if request.query:
            headings, hits = self._search(request.query)
            count = len(headings) + len(hits)
            if count:
                i = request.hit % count
                if i < len(headings):
                    focus, column = headings[i]
                else:
                    focus, column = divmod(hits[i - len(headings)], 256)
                match = {"rank": focus, "column": column, "header": i < len(headings), "index": i, "total": count}
        focus = min(focus if request.center is None else request.center, total-1)
        limit = max(48, min(96, 5000 // max(1, len(self.widths))))
        start = max(0, min(focus - limit // 2, total - limit))
        end = min(total, start + limit)
        section = max(0, bisect_right(self.sections, focus) - 1)
        _, active_line, headers, columns = self.headers[section]
        first = max(0, bisect_right(self.sections, start) - 1)
        bands = [{"start": pos, "line": line, "headers": titles, "column": cols[0] if cols and line in self.ordered else None}
                 for pos, line, titles, cols in self.headers[first:bisect_left(self.sections,end)]]
        page = []
        # Reserve a bounded word preview in every visible slot. A single
        # oversized value must not replace neighbouring rows with spacers.
        slots = self.order[start:end]
        size = sum(self.offsets[i+1] - self.offsets[i] for i in slots)
        quota = (max(16, min(512, (raw.MAX_PAGE_BYTES//8)//(len(slots)*max(1,len(self.widths)))))
                 if size > raw.MAX_PAGE_BYTES//2 else None)
        for i in slots:
            line = self.physical[i]
            values = self._row(i)
            item = {"line":line, "values":values, "heading":line in self.header_lines}
            if line in self.states:
                item["kinds"] = self.states[line]
            if quota:
                clipped = [j for j,text in enumerate(values) if len(text)>quota]
                if clipped:
                    item["clipped"] = clipped
                    for j in clipped:
                        values[j] = values[j][:quota]
            page.append(item)
        return {"headers": headers, "sections":bands, "widths": self.widths, "rows": page, "offset": start,
                "anchor": anchor, "count": total, "match": match, "center": focus,
                "column": columns[0] if columns and active_line in self.ordered else None,
                "mixed": len(self.clocks) > 1, "key": self.identity}


# A busy table reader never holds the database lock while indexing or doing
# a text search. Bounds cover both the number of open byte images and idle use.
_CACHE = {}
_CACHE_LOCK = threading.Lock()
_LOADERS = [threading.Lock() for _ in range(8)]
_TTL = 90


def _expire():
    with _CACHE_LOCK:
        now = time.monotonic()
        for key, (until, _) in list(_CACHE.items()):
            if now >= until:
                _CACHE.pop(key)
        if _CACHE:
            _arm()


def _arm():
    timer = threading.Timer(_TTL, _expire)
    timer.daemon = True
    timer.start()


def _stamp(case_id, source):
    session = imports._source_session(case_id, source)
    if session["source_state"] != "retained" or session["stage"] != "done":
        raise ValueError
    path = imports._path(session["import_id"], session["suffix"])
    file = path.lstat()
    if not stat.S_ISREG(file.st_mode) or file.st_size != session["size_bytes"]:
        raise ValueError
    return (session["sha256"], file.st_dev, file.st_ino, file.st_size, file.st_mtime_ns, file.st_ctime_ns)


def _identity(place):
    from .case_database_drill import Place
    return Place(place["flow_id"], place["source_id"], place["record_no"], place["member_path"], place["source_row"])


def _evidence(place):
    from . import upgrade_reread
    stamp = upgrade_reread._support_stamp(place["source_id"], place["suffix"])
    if stamp:
        return (place["sha256"], place["parser_version"], place["member_sha256"], place["record_key"],
                place["filename"], place["sheet"], place["encoding"], place["disposition"], place["batch_id"],
                place["revoked_revision"], stamp)


def citation_evidence(case_id, records):
    wanted = set(records)
    places = trace_review._locators(case_id, {r.flow for r in wanted}, include_ledger=True, every_source=True, cited=True)
    return {key: _evidence(place) for place in places if (key := _identity(place)) in wanted}


def _unavailable():
    return HTTPException(409, "引用的原件或画布已变化，请重新查证。")


def cited(queries, request, flow_id, membership):
    """Under the database lock, check the published answer against the current case and drawing."""
    link = request.citation
    if queries is None or request.position != 1:
        raise _unavailable()
    [case] = db.q("select created_at from cases where id=?", [request.case_id])
    key = (f"{request.case_id}-{case['created_at']}", str(request.canvas_id), link.session_id, request.analysis_revision)
    # The tool grant ends with the prompt. Only a published read, in
    # Main's same live generation, can identify a place in the answer.
    with queries.lock:
        read = queries.read.get(key)
        if not read or read.facts.generation != link.generation:
            raise _unavailable()
        entry = read.facts.cited.get(link.reference)
        if not entry or entry.retired.is_set() or entry.place.flow != flow_id:
            raise _unavailable()
        if (not entry.drawing.matches(request.case_id, request.canvas_id, membership)
                or read.facts.drawing and not read.facts.drawing.matches(request.case_id, request.canvas_id, membership)):
            entry.retired.set()
            raise _unavailable()
        return read


def _check_grants(read, citation, case_id):
    # A library lookup may check the case under its own lock. Never
    # enter it holding the database or registration lock.
    if not read:
        return
    from . import canvas_library, case_database
    if not case_database.support_current(read.facts.carrier_stamps) or not canvas_library.current(read.facts, case_id):
        citation.retired.set()
        raise _unavailable()


def _one(case_id, flow_id, position, citation=None):
    places = trace_review._locators(case_id, [flow_id], include_ledger=True, every_source=True, cited=citation is not None)
    if citation is not None:
        # A qualified jump has exactly one origin. Never use its ordinal
        # in the list of copies, including on retry, search or file open.
        places = [place for place in places if _identity(place) == citation.place]
        if (len(places) != 1 or not citation.evidence or _evidence(places[0]) != citation.evidence
                or citation.retired.is_set()):
            citation.retired.set()
            raise _unavailable()
    if places:
        if position > len(places):
            raise HTTPException(404, "没有该原行位置")
        place = places[position - 1]
        return len(places), place, trace_review._original_display(place)
    if position != 1:
        raise HTTPException(404, "没有该原行位置")
    legacy = trace_review._legacy_csv_locator(case_id, flow_id)
    if not legacy:
        return 0, None, None
    return 1, legacy, trace_review._legacy_csv_display(legacy)


def _recorded_order(case_id, place, entries, *, force=False):
    """Complex clock choices come from this physical registration only.

    The one-column literal case does not need a second scan. For several
    candidates the frozen source ledger carries the actual chosen clock.
    Incompatible interpretations on the same line cannot silently win.
    """
    roles = [item for item in entries if item.get("field") in ("trade_date", "trade_time", "time_part", "_time2")]
    if not force and len(roles) == 1 and roles[0].get("field") == "trade_time" and not (
            roles[0].get("time_role") in ("posting", "processing", "acceptance")
            or roles[0].get("basis") == "manual_override"):
        return {}
    if "record_no" not in place:
        return {}
    clocks = {}
    # Decoding one physical journal column keeps a companion posting out of
    # the sort. Do not join on flow_id: two sources can report different times.
    snapshot = nullcontext() if db.in_read_snapshot() else db.read_snapshot()
    with snapshot, db.raw_rows("""select source_row,
            json_extract_string(details_json,'$.source_ledger_evidence') as proof,
            reason_code
        from import_records where case_id=? and source_id=? and member_path=?
          and disposition<>'removed'""", [case_id, place["source_id"], place["member_path"]]) as records:
        for record in records:
            line = record["source_row"]
            if not record["proof"]:
                if record["reason_code"] in {"invalid_time", "conflicting_time", "unsupported_time_role"}:
                    clocks[line] = _UNDATED
                continue
            receipt = json.loads(record["proof"])
            row = receipt.get("row") or {}
            value = row.get("trade_time_utc")
            if value:
                key = _clock([str(value).removesuffix("Z") + "Z"], (0,))
            elif row.get("trade_time"):
                key = _clock([str(row["trade_time"])], (0,))
            else:
                key = _UNDATED
            clocks[line] = key if clocks.get(line, key) == key else _UNDATED
    return clocks


def _member_label(session, path):
    summary = json.loads(session["result_json"] or "{}").get("table_summary") or {}
    text = (summary.get("member_names") or {}).get(path)
    return text if isinstance(text, str) and text and len(text.split("/")) == len(path.split("/")) else path


def _plain_candidate(stream, place, document, entries, headers):
    """Decide the dialect with the registered reader itself, not a new guess."""
    reader = _kernel("original_plain_rows")
    if not reader or headers != {1} or document.get("header_row") != 1 or not document.get("columns"):
        return None
    if place.get("encoding") not in {"utf-8", "utf-8-sig"} or place.get("suffix") not in {".csv",".tsv",".txt"}:
        return None
    if array("Q").itemsize != 8 or array("I").itemsize != 4:
        return None
    with raw.csv_original_records(stream, place["encoding"], document, place["parser_version"]) as rows:
        labels = next(rows)
    stream.seek(0)
    line = stream.readline(raw.MAX_PAGE_BYTES+1)
    if len(line) > raw.MAX_PAGE_BYTES or b'"' in line or len(labels) < 2 or len(labels)>table_import.MAX_COLUMNS:
        return None
    text = line.decode(place["encoding"]).removesuffix("\n").removesuffix("\r")
    dialect = [ord(c) for c in (",","\t",";","|") if text.split(c) == labels]
    cols = _time_columns(entries,1,labels)
    if len(dialect) == len(cols) == 1:
        return reader,dialect[0],labels,cols[0]
    return None


def _from_stream(stream, place, document, entries, headers, legacy, typed, defer=None):
    if not typed and not legacy and (plain := _plain_candidate(stream,place,document,entries,headers)):
        try:
            return Sheet(stream, headers, entries, plain=plain)
        except native.module.Declined:
            pass
    stream.seek(0)
    return Sheet(_records(stream, place, document, legacy), headers, entries, typed=typed, defer=defer,
                 decoded_csv=not legacy and place["encoding"] not in ("xls", "xlsx"))


def _build(case_id, place):
    with db.read_lock():
        session = imports._source_session(case_id, place["source_id"])
        if "member_path" in place:
            document, entries = trace_review._original_layout(case_id, place)
    # Read, hash and copy the verified bytes without holding the database.
    # The caller checks the registration, physical position and revision again.
    with imports._source(session, snapshot=True) as stream:
        legacy = None
        if "member_path" not in place:
            legacy = _legacy(stream, place)
            stream.seek(0)
            document = {"header_row": legacy[2]}
            entries = [{"field": k, "column": v} for k, v in json.loads(place["mapping_json"] or "{}").items()]
        headers = {n for n in (document.get("header_row"), *(document.get("header_rows") or ()))
                   if type(n) is int and n > 0}
        if not headers:
            scoped = str(place.get("header_scope") or "")
            if scoped.isdecimal() and 0 < int(scoped) < place["source_row"]:
                headers.add(int(scoped))
            else:
                raise ValueError
        typed = _recorded_order(case_id, place, entries)
        def deferred_clocks():
            return _recorded_order(case_id, place, entries, force=True)

        table = _from_stream(stream, place, document, entries, headers, legacy, typed,
                             None if typed or legacy else deferred_clocks)
        table.member_label = _member_label(session, place.get("member_path") or "")
        return table


def _lookup(key, case_id, place):
    with _LOADERS[hash(key) % len(_LOADERS)]:
        with _CACHE_LOCK:
            current = _CACHE.get(key)
            if current and current[0] > time.monotonic():
                _CACHE[key] = time.monotonic() + _TTL, current[1]
                return current[1]
        sheet = _build(case_id, place)
        # A clean eviction is not revocation. Rebuilding identical, checked
        # bytes may continue at the same position without confusing two scopes.
        sheet.identity = sha256(repr(key).encode("utf-8")).hexdigest()[:32]
        with _CACHE_LOCK:
            if not _CACHE:
                _arm()
            _CACHE[key] = time.monotonic() + _TTL, sheet
            while len(_CACHE) > 2:
                _CACHE.pop(min(_CACHE, key=lambda k: _CACHE[k][0]))
        return sheet


def read(flow_id, request, check):
    case_id = request.case_id
    with db.read_lock():
        owner = check()
        citation = owner.facts.cited[request.citation.reference] if owner else None
        total, place, origin = _one(case_id, flow_id, request.position, citation)
    _check_grants(owner, citation, case_id)
    if not place:
        return {"total": 0, "original": None}
    source = place["source_id"]
    result = dict(origin, source_id=source, table=None, verified=False)
    stamp = None
    try:
        stamp = _stamp(case_id, source)
        key = (str(db.DB_PATH), case_id, request.canvas_id, request.analysis_revision,
               request.membership_digest, source, place.get("member_path"), place.get("parser_version"),
               place.get("member_sha256"), stamp)
        sheet = _lookup(key, case_id, place)
        if request.key and request.key != sheet.identity:
            raise HTTPException(409, "原表已更新，请重新打开")
        if request.column is not None:
            if not request.key or request.center is None:
                raise HTTPException(422, "完整单元格须绑定当前原表")
            page = {"key":sheet.identity, "cell":sheet.value(request.center, request.column)}
        else:
            page = sheet.page(origin["source_row"], request)
        _check_grants(owner, citation, case_id)
        with db.read_lock():
            after, binding, _ = _one(case_id, flow_id, request.position, citation)
            if after != total or place != binding or stamp != _stamp(case_id, source) or check() is not owner:
                raise HTTPException(409, "原件或画布已变化，请重新打开")
            result.update(table=page, verified=True, member_label=sheet.member_label)
    except (ServiceError, OSError, ValueError, UnicodeError, LookupError, StopIteration,
            csv.Error, zipfile.BadZipFile, raw.ET.ParseError):
        # Never silently substitute a similar member or fall through to the
        # previous viewport. Preserve the exact registered position for retry.
        if stamp and not request.key:
            # A damaged table layout may still have a fully verified source
            # file. Keep only the ordinary import action, never stale cells.
            try:
                session = imports._source_session(case_id, source)
                imports._source(session)
                if stamp == _stamp(case_id, source):
                    result.update(verified=True, member_label=_member_label(session, place.get("member_path") or ""))
            except (ServiceError, OSError, ValueError, LookupError):
                pass
        _check_grants(owner, citation, case_id)
        with db.read_lock():
            current_total, current, _ = _one(case_id, flow_id, request.position, citation)
            if current_total != total or place != current or check() is not owner:
                raise HTTPException(409, "原件或画布已变化，请重新打开") from None
        if request.key:
            raise HTTPException(409, "原表暂不可读取，请重新打开") from None
    reply = {"total": total, "original": result}
    if citation:
        reply["citation"] = {"reference": citation.reference, "label": citation.label}
    return reply
