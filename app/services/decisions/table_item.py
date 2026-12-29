"""The background question about one unread table (`table_ask`), as the import's queue runs it.

Asked once per table, after the rules, and only where no layout is offered already. What all three say and the whole
table bears out is staged as filled-in columns in the mapping form, like the layout the program finds by itself; the
user confirms them, and nothing here enters a case. An entry in `calibration` for this unit will be what lets a result
in without the user: there is none, and this module does not write one in."""
from dataclasses import replace
import json
import logging

from . import calibration, evidence_import, gates, heading_meaning, investigate, procedures, review, review_trace, shown_text
from . import table_ask, table_layout, table_question
from .knowledge_review import ReviewLibrary
from .queue import Decision, Evidence, Pending, runtime_revision

CLAIM = "IMPORT-TABLE-MONEY"
PROCEDURE = "import-column"
_log = logging.getLogger(__name__)


def make(case_id, import_id, revision, policy, analysis, position, scope, headings, asked, encoding, sheet, service, taken):
    """The queue's item for one `table_ask.Question`. ``scope`` binds the table as for a column question."""
    from . import import_queue as queue

    runtime = service._runtime
    member, header, last = scope["member_path"], scope["header_row"], scope["region_last_row"]
    binding = {"source_revision": scope["source_sha256"], "analysis_revision": analysis, "policy": policy,
               "packet_version": table_ask.VERSION, "question_version": table_ask.VERSION, "fields": "amount",
               "threshold": str(table_ask.THRESHOLD), "preview_revision": revision, "shown_text": shown_text.VERSION}
    unit = None

    def rebind():
        nonlocal unit
        unit = calibration.model_revision(runtime(), review.REVIEW_VERSION)
    rebind()

    def live():
        return queue._live(case_id, import_id, revision, scope["source_sha256"])

    def active():
        return not service._cancelled_now(item) and live() and not service._cancelled_now(item)

    def evidence():
        if not queue._live(case_id, import_id, revision) or calibration.model_revision(runtime(), review.REVIEW_VERSION) != unit:
            return "stale"
        current = {**binding, "review": review.binding(runtime())}
        if current["review"] != "none":
            current.update(investigation=investigate.VERSION, column_tools=evidence_import.VERSION,
                           procedure=procedures.digest(PROCEDURE), delivery=procedures.DELIVERY)
        return Evidence(current, asked.digest)

    def ended(stage, reason, judges, counts, **more):
        """A table that stays open: what stopped it goes into the receipt."""
        return Decision(gates.Gate(False, None, reason), table_ask.formed(judges), {**counts, f"stopped_by_{stage}": 1},
                        asked.digest, **more)

    def looked(provider, decision):
        """What the review says of the document after reading the original with its tools: (answer, counts, reason)."""
        region = queue._region_binding(case_id, import_id, scope)
        region["columns"] = sorted(n for n, heading in headings.items() if not queue._private_identity(heading))
        expected, open_ = {**region, "columns": list(region["columns"])}, True

        def read_region(bound):
            grant = {key: value for key, value in bound.items() if key != "seen"}
            if grant != expected or not open_ or not active():
                raise evidence_import.Unavailable("stale")
            return evidence_import._read(expected, allow_committed=True)

        tools = {name: tool._replace(run=evidence_import._run(name, read_region=read_region))
                 for name, tool in evidence_import.TOOLS.items() if name != "declarations"}
        schemas = {name: evidence_import.schema(name, region["columns"]) for name in tools}
        rows = evidence_import.RegionRows(region["columns"], withheld=queue._private_identity)
        tools[evidence_import.QUERY_TOOL] = rows.tool(read_region)
        schemas[evidence_import.QUERY_TOOL] = tools[evidence_import.QUERY_TOOL].target_schema
        material, question, options = asked.packets()[table_ask.DOCUMENT][0]
        try:
            result = investigate.agent(
                provider, replace(decision, first=table_ask.UNTOLD, counts={}, wiki=ReviewLibrary()), material, question,
                {**options, table_ask.OPEN: heading_meaning._OPEN}, tools, schemas, region, active,
                supplement=rows.brief() + procedures.block(PROCEDURE), abstain=(table_ask.OPEN,),
                witness=lambda finding: any(evidence_import.shows_column(finding, region, n) for n in region["columns"]),
                trace=review_trace.sink(queue.DOMAIN, active))
        except procedures.ProcedureMismatch:
            result = investigate.AgentResult(None, "investigation_tool_failed", stage="procedure_mismatch")
        finally:
            open_ = False
            rows.close()
        if result.answer is None or result.answer == table_ask.OPEN:
            return None, result.counts, result.reason or "review_abstained"
        if not (result.terminal_matched and result.witness_delivered):
            return None, result.counts, "review_vote_unmeasured"
        return result.answer, result.counts, None

    def answer(provider, evidence):
        found = table_ask.judged(provider, asked, active)
        if found is None:
            return "stale"
        judges, counts = found
        open_to_review = table_ask.candidates(asked, judges)
        if not open_to_review and not table_ask.REVIEW_STOPPED:
            return ended("judges", table_ask.JUDGES_OPEN, judges, counts)
        if evidence.binding["review"] == "none":
            return ended("review", "review_vote_unmeasured", judges, {**counts, "review_pending": 1})
        if not review.ready(provider):
            return ended("review", review.UNAVAILABLE, judges, counts)
        decision = ended("review", table_ask.REVIEW_OPEN, judges, counts)
        look, more, reason = looked(provider, decision)
        counts.update(more)
        if reason:
            return ended("review", reason, judges, {**counts, "review_asked": 1})
        said = table_ask.reviewed(provider, asked, table_ask.review_places(asked, judges if open_to_review else None), active, look=look)
        if said is None or not active():
            return "stale"
        review_said, more, failure = said
        counts.update(more)
        if failure:
            return ended("review", failure, judges, counts)
        if not open_to_review:
            return ended("judges", table_ask.JUDGES_OPEN, judges, counts)
        checked, meanings = table_ask.settled(asked, judges, review_said)
        if checked.state != "supported":
            return ended("review", table_ask.REVIEW_OPEN, judges, counts)
        columns = table_layout.told(asked.rows, policy, header, meanings)
        if not columns:
            return ended("check", table_ask.reason("columns_not_told"), judges, counts)
        count = queue.read_with(case_id, import_id, revision, scope, columns, taken,
                                lambda plan: table_ask.agrees(plan, member, header, last, checked.moved))
        if count == "stale" or not active():
            return "stale"
        if count is None:
            return ended("check", table_ask.ROWS_DIFFER, judges, counts)
        yes = gates.Gate(True, "TABLE", None)
        return Decision(yes, table_ask.formed(judges), {**counts, "rows_agree": count, "claim_supported": 1}, asked.digest,
                        {"columns": columns, "said": {str(place): meaning for place, meaning in meanings.items()}},
                        review="TABLE", review_gate=yes)

    def adopt(decision, _evidence):
        if not queue._live(case_id, import_id, revision):
            return "stale"
        columns, said = decision.payload["columns"], decision.payload["said"]
        session = queue._current(case_id, import_id, revision)
        left = session and queue._still_open(json.loads(session[0]["request_json"] or "{}"), member, header, columns, taken)
        if not left:
            return "stale"
        for number, (field, column) in enumerate(left.items()):
            staged = table_layout.staged(scope, asked.rows[header], field, column, columns, encoding, sheet, said=said)
            staged["material_sha256"], staged["runtime_revision"] = decision.material_sha256, runtime_revision(runtime())
            # The first one stands at the question's own place, so that its cell shows it answered.
            queue._stage(case_id, import_id, revision, f"{position.rsplit(':', 1)[0]}:layout:{field}" if number else position, staged)
        return None

    item = Pending(int(case_id), queue.DOMAIN, position, evidence, answer, adopt, suggestion_only=True, rebind=rebind)
    return item
