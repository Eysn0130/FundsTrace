"""The original values the user sees beside a suggested column before confirming it.

Read on request from the retained original of the bound preview and returned to
the caller only: no table, log, receipt, export or case package holds them.
"""
from __future__ import annotations

import csv
import json
import zipfile
import zlib
from xml.etree.ElementTree import ParseError

from app import db, import_originals
from ..cases import ServiceError

SHOWN = 3
# A column whose first rows are blank is looked at this far, never the whole table.
ROWS = 200
CHARS = 64
_READ_ERRORS = (OSError, ValueError, KeyError, csv.Error, zipfile.BadZipFile, ParseError, zlib.error)


def _entries(session):
    """The table regions of the ready preview, or of the committed import once its preview is gone."""
    from .. import import_ready_evidence

    if session["stage"] == "ready":
        manifest = json.loads(session["request_json"] or "{}").get(import_ready_evidence._KEY) or {}
        return [*manifest.get("regions", ()), *manifest.get("layout_members", ()),
                *manifest.get(import_ready_evidence.FURTHER, ())]
    summary = json.loads(session["result_json"] or "{}").get("table_summary") or {}
    encodings = {member["member_path"]: member["encoding"] for member in summary.get("members", ())}
    return [{"scope": document, "document": document, "encoding": encodings[document["member_path"]]}
            for document in summary.get("documents", ()) if document["member_path"] in encodings]


def _entry(entries, scope):
    return next((entry for entry in entries if entry["scope"]["member_path"] == scope["member_path"]
                 and scope["header_row"] in entry["document"]["header_rows"]), None)


def _first(source, session, profile, entry, scope, columns):
    """The first SHOWN different values of each column below the heading, with their physical rows."""
    found = {column: [] for column in columns}
    first, last = scope["header_row"] + 1, min(scope["region_last_row"], scope["header_row"] + ROWS)
    skipped = set(entry["document"].get("tier_parent_rows") or ())
    source.seek(0)
    for number, cells in import_originals.iter_region_rows(
            source, session["suffix"], {"member_path": scope["member_path"], "encoding": entry["encoding"]},
            entry["document"], profile, first, last):
        if number in skipped:
            continue
        for column, seen in found.items():
            text = str(cells.get(column, (None, None))[1] or "").strip()
            if text and len(seen) < SHOWN and text not in (value for _row, value in seen):
                seen.append((number, text))
        if all(len(seen) == SHOWN for seen in found.values()):
            break
    return found


def read(case_id, import_id, revision):
    from .. import imports
    from . import import_queue

    with db.read_snapshot():
        session = import_queue._require(case_id, import_id, revision, history=True)
        decisions, issue = import_queue._staged_for_display(case_id, import_id, revision, session)
    offers = {} if issue or session["revoked_revision"] == revision else {
        row["position"]: row for row in decisions if row["status"] == "suggested"}
    regions = {}
    for row in offers.values():
        scope = row["scope"]
        if type(scope.get("region_last_row")) is int:
            regions.setdefault((scope["member_path"], scope["header_row"]), (scope, set()))[1].add(row["column"])
    found = {}
    if regions:
        profile, entries = imports._table_profile(session), _entries(session)
        with imports._source(session, snapshot=True) as source:
            for key, (scope, columns) in regions.items():
                if (entry := _entry(entries, scope)) is None:
                    continue
                try:
                    found[key] = _first(source, session, profile, entry, scope, columns)
                except _READ_ERRORS:
                    # Not readable cell by cell: the suggestion stays, shown by its heading.
                    continue
        # The preview may have been replaced or the import withdrawn while the file was read.
        if not import_queue._live(case_id, import_id, revision, session["sha256"]):
            raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    return {"revision": revision, "columns": [
        {"position": position, "values": [
            {"source_row": number, "value": text[:CHARS], "excerpt": len(text) > CHARS}
            for number, text in found.get((row["scope"]["member_path"], row["scope"]["header_row"]), {}).get(row["column"], ())]}
        for position, row in sorted(offers.items())]}
