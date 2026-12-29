"""Read-only native questions on separately registered synthetic originals.

Import uses the product Pending item. Pair and trace do not expose a writable
model path in this build. Their measurement uses the same card question,
dossier, abstention, tools, confidence routing and proof APIs, with no
calibration unit, publisher, scheduler or grant to write any decision.
"""
from contextlib import contextmanager
from hashlib import sha256
import json

from app import analysis_snapshot, db, mirror_pairs
from app.services.decisions import (card_queue, evidence_pair, evidence_trace, import_columns, import_queue,
                                   pair_group, queue, trace_route)
from . import intake, issuer, matrix
from .engine import require
from .inventory import Incomplete, check_flows, ensure, inventory
from .measure import Question


def _column(client, case, source, service):
    view = intake.preview(client, case, source, "deposit.csv")
    uid = view["import_id"]
    layout = import_queue._layout(case, uid, view)
    ensure(layout, "layout_unavailable")
    tasks, _ = import_queue.plan(case, uid, view, layout=layout)
    match = [entry for entry in tasks if entry[1][2] == "C3" and "direction" in entry[3]["fields"]]
    ensure(len(match) == 1, "no_native_column_question")
    position, (member, header, _), columns, scope, headings = match[0]
    revision = layout[2]
    ensure(scope["source_sha256"] == sha256(source).hexdigest() and
           scope["region_last_row"] == len(source.decode().splitlines()), "incomplete_column")
    asked = import_queue._question(3, columns, scope["fields"], header, scope["sample_rows"],
                                   region_fields=scope["region_fields"] if scope["fields"] != scope["region_fields"]
                                   else None)
    current = analysis_snapshot.revision(case)
    item = import_queue._item(case, uid, revision, view["table_summary"]["profile"], current, position, 3,
                              columns, scope, headings, service, layout[4][(member, header)])
    ticket = item.evidence()
    ensure(not isinstance(ticket, str) and ticket.digest == asked.sha256, "no_live_ticket")
    ensure(ticket.binding["review"] != "none", "review_not_ready")

    def active():
        return (not service._cancelled_now(item) and analysis_snapshot.revision(case) == current
                and import_queue._live(case, uid, revision, scope["source_sha256"]))

    return Question(asked.text, asked.question, asked.options, active, lambda provider: item.answer(provider, ticket),
                    import_columns.THRESHOLD, import_columns.ABSTAIN, {"direction": 3},
                    coverage=dict(rows=scope["region_last_row"]-header, shown=list(scope["sample_rows"]),
                                  columns=len(headings), shown_columns=sorted(asked.shown_columns)))


def _cells(current, place):
    member, _ = place
    headings = current.originals[member].data.decode().splitlines()[0].split(",")
    values = current.cells[place]
    ensure(len(headings) == len(values), "incomplete_original_row")
    return [[i, h, value] for i, (h, value) in enumerate(zip(headings, values, strict=True), 1)]


def _card(kind, reference, question, choices, scope, tools, schemas, active, verify, targets, coverage, **extra):
    original_options, original_over = card_queue._offer(reference, choices)
    ensure(not original_over, "input_over_budget")
    text = matrix.card(kind, json.loads(reference))
    options, over = card_queue._offer(text, choices)
    require(options == original_options, "changed choices")
    ensure(not over, "input_over_budget")
    digest = sha256(text.encode()).hexdigest()

    def read(provider):
        result = card_queue._answer(provider, text, question, options, digest, tools, schemas, scope, active,
                                    verify, unit=None, **extra)
        require(isinstance(result, str) or result.payload is None, "unexpected model grant")
        return result

    return Question(text, question, options, active, read, card_queue._THRESHOLD, card_queue._ABSTAIN,
                    targets, coverage, reference)


def _pair(case, sources, active, revision, current):
    require(not pair_group.MODEL_PATH, "re-audit enabled scheduling")
    ids = [str(current.by_position[p]) for p in sorted(current.by_position)]
    loaded = evidence_pair.load(case, ids, neighbours=False)
    originals = evidence_pair.originals(case, loaded.records)
    ensure(originals and set(originals) == set(current.by_id), "incomplete_group")
    choices, targets, anchors = {}, {}, []
    for n, record in enumerate(loaded.records, 1):
        alias = f"R{n}"
        locator, _, cells = originals[int(record.id)]
        position = current.by_id[int(record.id)]
        ensure(locator["source_row"] == position[1] and locator["source_id"] == sources[position[0]].upload
               and cells == _cells(current, position), "locator_changed")
        if record.side == "payer":
            anchors.append(alias)
            continue
        ensure(record.side == "payee", "wrong_side")
        choices[alias] = f"收方账本 #{n}，原第 {locator['source_row']} 行"
        targets[alias] = list(position)
    ensure(len(anchors) == 1 and len(choices) + 1 == len(ids), "incomplete_competition")
    options, _ = card_queue._offer("", choices)
    anchor, = anchors
    doc, rows = evidence_pair.dossier(case, loaded, int(anchor[1:])-1, options)
    ensure(not doc.over, "input_over_budget")
    inquiry = evidence_pair.inquiry(doc, anchor, options, card_queue._ABSTAIN)
    tools = {name: evidence_pair.TOOLS[name] for name in evidence_pair.REVIEW_TOOLS}
    schemas = {name: evidence_pair.schema(name, len(ids)) for name in tools}
    scope = dict(case_id=case, analysis_revision=revision, policy=mirror_pairs.POLICY,
                 group_key=mirror_pairs.group_key(ids), member_ids=ids)

    def verify(code):
        if not active() or code not in targets:
            return "insufficient"
        # This diagnostic cannot issue a model grant. In addition to the registered
        # originals, require the actual pending application group and every member.
        with db._lock:
            try:
                witness = issuer._witness(case, sources)
                issuer._pending(case, witness)
            except Incomplete:
                return "insufficient"
            if not active():
                return "insufficient"
            return "supported" if current.id(targets[code]) == witness.receiver else "refuted"

    return _card("issuer", doc.text, pair_group._QUESTION, choices, scope, tools, schemas, active, verify, targets,
                 dict(rows=len(ids), columns=len(_cells(current, position)), rivals=len(choices)),
                 inquiry=inquiry, rows=rows)


def _window(case, sources, active, revision, current):
    require(not trace_route.MODEL_PATH, "re-audit enabled scheduling")
    table = check_flows(case, current, "window")
    rows = [table[current.id((0, i))] for i in range(3, len(table)+2)]
    window = trace_route._originals(case, revision, rows)
    ensure(window and window.material is not None, "no_registered_window")
    entries = [window.material["本笔入账"], *window.material["全部候选出账"]]
    for n, entry in enumerate(entries, 3):
        ensure(entry["原行"] == n and entry["列号、表头、原值"] == _cells(current, (0, n)),
               "different_original_cells")
    positions = [entry["原行"] for entry in window.material["全部候选出账"]]
    ensure(positions == list(range(4, len(table)+2)), "incomplete_window")
    # R1 means the entire debit came from this deposit. It cannot express
    # a smaller deposit completely spent in one larger clearing debit.
    ensure(len(positions) != 1 or rows[1]["balance"] != 0 or rows[1]["amount"] <= rows[0]["amount"],
           "cleared_share_outside_card")
    choices = {f"R{i}": f"仅原第{n}行的出账全部来自本笔" for i, n in enumerate(positions, 1)}
    cited = "、".join(map(str, positions))
    if len(positions) > 1:
        choices["ALL"] = f"原第{cited}行的全部出账均来自本笔"
    choices["RANGE"] = f"原第{cited}行只能给出条件区间，不认定唯一去向"
    material = trace_route._review_material(window.material, choices)
    # Never re-pack an already packed or over-budget original.
    ensure(material == window.material, "outside_original_card_budget")
    scope = dict(case_id=case, analysis_revision=revision, anchor_id=str(rows[0]["id"]),
                 record_ids=[str(row["id"]) for row in rows[1:]])

    def reread():
        with db._lock:
            if active():
                latest = trace_route._originals(case, revision, rows)
                if (latest and latest.digest == window.digest and active()
                        and not any(v["reason"] in {"original_unavailable","original_unreadable"}
                                    for v in latest.verdicts.values())):
                    result, failure = trace_route._assess(case, latest.rows, latest.verdicts)
                    return result, latest, failure

    def verify(code):
        fresh = reread()
        if not fresh or not fresh[0]:
            return "insufficient"
        expected = "RANGE" if fresh[0]["result"] == "range" else "ALL" if len(rows) > 2 else "R1"
        return "supported" if code == expected else "refuted"

    tools = {**evidence_trace.TOOLS, "route_bounds": evidence_trace.route_bounds(reread)}
    return _card("window", card_queue._json(material), trace_route._QUESTION, choices, scope, tools,
                 {name: tool.target_schema for name, tool in tools.items()}, active, verify,
                 {**{f"R{i}": n for i, n in enumerate(positions, 1)},
                  **({"ALL": "destination"} if "ALL" in choices else {}), "RANGE": "range"},
                 dict(rows=len(entries), columns=len(_cells(current, (0, 3))), targets=len(positions)))


@contextmanager
def question(client, runtime, f):
    """One disposable case, with all candidate rows, for the two independent read-only arms."""
    case = intake.new_case(client)
    if f.kind == "direction":
        service = queue.DecisionQueue(lambda: runtime)
        try:
            result = _column(client, case, f.bodies[0], service)
            yield result
            require(not db.q_raw("select 1 from flows where case_id=?", [case]), "diagnostic wrote a payment")
        finally:
            service.close()
        return
    require(f.kind in ("window", "issuer"), "domain")
    sources = tuple(intake.register(client, case, data, f"book{i}.csv", window=(f.kind=="window"))
                    for i, data in enumerate(f.bodies))
    current = inventory(case, sources)
    if f.kind == "window":
        ensure(f.manifest == f.ids and len(set(f.ids)) == len(f.ids) == len(current.by_id)-1, "incomplete_manifest")
        ensure(intake.automatic_owner(case, current.cells[0, 3][1]), "not_automatic")
    revision = analysis_snapshot.revision(case)

    def active():
        try:
            with db._lock:
                return (analysis_snapshot.revision(case) == revision and inventory(case, sources) == current)
        except Incomplete:
            return False

    ask = _pair if f.kind == "issuer" else _window
    result = ask(case, sources, active, revision, current)
    yield result
    require(active() and all(not db.q_raw(f"select 1 from {name} where case_id=?", [case])
                             for name in ("mirror_decisions", "trace_requests", "trace_judgments")),
            "diagnostic wrote a decision")
