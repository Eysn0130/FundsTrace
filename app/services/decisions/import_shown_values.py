"""The original values the user sees beside a suggested column before confirming it.

A suggestion records the rows on which the column's first different values
stand, found when the whole region was read for the question: posting rows only,
never a total, a signature or another table's title. The values themselves are
read here from the retained original of the bound preview, on request, and
returned to the caller only: no table, log, receipt, export or case package
holds them.
"""
from __future__ import annotations

import csv
import json
import time
import zipfile
import zlib
from xml.etree.ElementTree import ParseError

from app import db, import_originals
from ..cases import ServiceError

CHARS = 64
# After this no further table is opened in one request; the caller asks again for the rest.
SECONDS = 10
_READ_ERRORS = (ValueError, LookupError, TypeError, RuntimeError, StopIteration, csv.Error, zipfile.BadZipFile,
                ParseError, zlib.error)


def _entries(session):
    """The table regions of the ready preview or of the committed import; none while the import runs."""
    from .. import import_ready_evidence

    if session["stage"] == "ready":
        manifest = json.loads(session["request_json"] or "{}").get(import_ready_evidence._KEY) or {}
        return [*manifest.get("layout_members", ()), *manifest.get("regions", ()),
                *manifest.get(import_ready_evidence.FURTHER, ())]
    summary = json.loads(session["result_json"] or "{}").get("table_summary") or {}
    encodings = {member["member_path"]: member["encoding"] for member in summary.get("members", ())}
    return [{"scope": document, "document": document, "encoding": encodings[document["member_path"]]}
            for document in summary.get("documents", ()) if document["member_path"] in encodings]


def _text(cells, column):
    """The cell as the source record's own view shows it: a workbook's date as a date, not its day number."""
    cell = next((cell for cell in cells if cell["column"] == column), None)
    return "" if cell is None else str(cell.get("shown") or cell["value"] or "").strip()


def read(case_id, import_id, revision, positions):
    from .. import imports
    from . import import_queue

    with db.read_snapshot():
        session = import_queue._require(case_id, import_id, revision, history=True)
        decisions, issue = import_queue._staged_for_display(case_id, import_id, revision, session)
    offers = {} if issue or session["revoked_revision"] == revision else {
        row["position"]: row for row in decisions if row["status"] == "suggested" and row["position"] in positions}
    found, tables = {}, {}
    entries = _entries(session)
    for position, row in offers.items():
        scope = row["scope"]
        if not row.get("shown_rows"):
            found[position] = []
            continue
        entry = next((entry for entry in entries if entry["scope"]["member_path"] == scope["member_path"]
                      and scope["header_row"] in entry["document"]["header_rows"]), None)
        if entry is not None:
            tables.setdefault(id(entry), (entry, {}))[1][position] = row
    if tables:
        profile, started = imports._table_profile(session), time.monotonic()
        with imports._source(session, snapshot=True) as source:
            for count, (entry, rows) in enumerate(tables.values()):
                if count and time.monotonic() - started > SECONDS:
                    break
                source.seek(0)
                try:
                    cells = import_originals.read_cells(
                        source, session["suffix"], {"member_path": entry["scope"]["member_path"], "encoding": entry["encoding"]},
                        entry["document"], [], {number for row in rows.values() for number in row["shown_rows"]}, profile,
                        physical_presence=True, shown_dates=True, blank_shared_formulas=True)
                    read_now = {position: [(number, text) for number in row["shown_rows"]
                                           if (text := _text(cells[number], row["column"]))]
                                for position, row in rows.items()}
                except OSError:
                    continue  # The file couldn't be opened this time: left out, so the caller asks again.
                except _READ_ERRORS:
                    # Not readable cell by cell: these suggestions stay, shown by their heading.
                    read_now = dict.fromkeys(rows, [])
                found.update(read_now)
        # The preview may have been replaced or the import withdrawn while the file was read.
        if not import_queue._live(case_id, import_id, revision, session["sha256"]):
            raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    if found:
        # Scope alone cannot distinguish a later proposal for the same
        # position. Compare the actual receipts again after original I/O.
        with db.read_snapshot():
            current = import_queue._require(case_id, import_id, revision, history=True)
            if current["revoked_revision"] == revision or current["sha256"] != session["sha256"]:
                raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
            rows, issue = import_queue._staged_for_display(case_id, import_id, revision, current)
            live = {} if issue else {row["position"]: row for row in rows if row["status"] == "suggested"}
            found = {position: cells for position, cells in found.items() if live.get(position) == offers[position]}
    return {"revision": revision, "columns": [
        {"position": position, "values": [
            {"source_row": number, "value": text[:CHARS], "excerpt": len(text) > CHARS} for number, text in values]}
        for position, values in sorted(found.items())]}
