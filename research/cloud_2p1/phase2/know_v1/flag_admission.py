"""Single-use admission of an already automatic, full-source native decision.

Used only by the isolated two-flag study. No new authority, model request,
manual mapping, substitute upload, approval persisting across starts or
modification of application code.
"""
from dataclasses import dataclass
import json

from .. import composition, intake
from ..engine import require
from ..fresh import binary, digest
from . import flag_guard as gate


@dataclass(frozen=True)
class Permit:
    case: int
    upload: str
    analysis: str
    revision: str
    source: str
    preview: str
    rule: str
    proof: str


def frozen(case, upload, raw, stage, finding):
    """Verify the saved stock decision with the exact original on each use."""
    from app.services import imports, import_column_decision as decisions
    from app.services.decisions import import_agreement, import_queue as queue
    composition.controlled()
    require(finding.column in gate.FLAGS and finding.reason == "eligible", "incomplete admission")
    session = imports._session(case, upload)
    sha = digest(raw)
    require(session["stage"] == stage and session["mode"] == "B" and session["suffix"] == ".csv"
            and session["size_bytes"] == len(raw) and session["sha256"] == sha, "different source")
    with imports._source(session, snapshot=True) as stream:
        require(stream.read() == raw, "different original")
    data = json.loads(session["request_json"] or "{}")
    entries = decisions.frozen(data)
    require(len(entries) == 1 and not decisions.frozen_readings(data) and not data.get("_table_overrides"),
            "different readings")
    entry = entries[0]
    rule = entry["decision"]
    column = finding.column
    rows = gate.read(raw)
    physical = gate.prepared(rows)
    scope = rule["scope"]
    require(rule["field"] == entry["field"] == "direction" and rule["column"] == entry["column"] == column
            and entry["decided_by"] == "rule" and entry["basis"] == decisions.RULE
            and not entry["model_suggested"] and rule["basis"] == queue.BALANCE_RULE
            and rule["admission"] == "auto" and rule["first"] == [] and rule["review"] is None
            and scope["source_sha256"] == sha and scope["header_row"] == 1
            and scope["region_last_row"] == len(rows)+1 and scope["preview_revision"]
            and scope["member_path"] == entry["member_path"] == "table.csv", "not native authority")
    require(rule["header_sha256"] == queue._header_digest(physical.headings)
            and rule["heading_sha256"] == queue._heading_digest(gate.HEADER[column-1])
            and not import_agreement.withdrawn(rule["header_sha256"], "direction", column),
            "changed or withdrawn column")
    result = queue.balance_rule(physical, ("direction",), imports._table_profile(session))
    require(result == ({"direction": column}, rule["proof"])
            and rule["proof"] == json.loads(finding.evidence)["proof"], "different application proof")
    return digest(binary(entry))


def confirm(case, raw, view):
    from app import analysis_snapshot
    from app.services import imports
    from app.services.decisions import import_queue as queue
    composition.controlled()
    require(view.get("automatic") is True and int(view["case_id"]) == case, "wrong case or preview")
    revision = view["ready_evidence"]["revision"]
    upload = view["import_id"]
    summary = view["table_summary"]
    rows = gate.read(raw)
    finding = gate.inspect(raw)
    require(finding.column in gate.FLAGS and len(summary["documents"]) == 1
            and summary["accepted"] == len(rows) and summary.get("unresolved") == 0
            and view["mapping"].get("direction") == gate.HEADER[finding.column-1], "partial preview")
    stored = frozen(case, upload, raw, "ready", finding)
    session = imports._session(case, upload)
    require(json.loads(session["mapping_json"]) == view["mapping"] and view["mode"] == session["mode"]
            and queue._live(case, upload, revision, digest(raw)), "stale posting")
    scope = dict(preview_revision=revision, member_path="table.csv", header_row=1,
                 region_last_row=len(rows)+1, source_sha256=digest(raw))
    region = queue._whole_region(case, upload, scope)
    template = gate.prepared(rows)
    require(region and not region.outside and region.rows == template.rows
            and dict(region.headings) == template.headings
            and {k: tuple(v) for k, v in region.cells.items()} == template.cells, "different physical cells")
    return Permit(case, upload, analysis_snapshot.revision(case), revision, digest(raw),
                  digest(binary(view)), stored, digest(finding.evidence))


class Review:
    """One local scope. Invalidation also drops the current permit."""

    def __init__(self, client):
        self.client = client
        self.case = intake.new_case(client)
        self.pending = None
        self.closed = False

    def preview(self, raw):
        require(not self.closed and self.pending is None, "inactive")
        finding = gate.inspect(raw)
        if finding.column is None:
            self.closed = True
            return finding, None, None
        view = intake.preview(self.client, self.case, raw, "deposit.csv")
        self.pending = confirm(self.case, raw, view)
        return finding, view, self.pending

    def revoke(self):
        self.closed = True
        self.pending = None

    def post(self, raw, view, grant):
        # The application still owns the revision check at the actual write.
        require(not self.closed and self.pending is not None and grant is self.pending, "inactive")
        require(grant.source == digest(raw) and grant.preview == digest(binary(view))
                and grant.case == self.case, "different request")
        current = confirm(self.case, raw, view)
        require(not self.closed and self.pending == current == grant, "stale posting")
        self.revoke()
        return intake.commit(self.client, self.case, view, raw)
