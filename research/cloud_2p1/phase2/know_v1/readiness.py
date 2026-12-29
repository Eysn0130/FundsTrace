"""Admit only questions still open after registered application checks. No answer file."""
from contextlib import contextmanager, ExitStack
from dataclasses import asdict
import os
import sys

from .. import compare, composition, fresh, intake
from ..engine import evaluate, require


def samples(packets):
    return {k:fresh.Sample(p["kind"], tuple(x.encode() for x in p["documents"]),
                           tuple(p["ids"]), tuple(p["manifest"])) for k,p in sorted(packets.items())}


def public():
    from . import native_author
    return samples(native_author.generate("public-development-probe")[0])


def packet(q, sample):
    from .. import packet_audit
    doc = dict(sources=sample.identity(), request_sha256=fresh.digest(q.body), request_bytes=len(q.body),
               request_json=q.body.decode(), abstain=q.abstain, threshold=q.threshold, targets=q.targets,
               options=list(q.options), presentation=q.presentation())
    packet_audit.check(doc, sample)
    return doc


def issue_column(case, source, view, service, initial):
    from app import analysis_snapshot
    from app.services import imports
    from app.services.decisions import import_queue as queue, import_columns
    from .. import columns
    from ..measure import Question
    from ..inventory import ensure
    uid = view["import_id"]
    layout = queue._layout(case, uid, view)
    ensure(layout, "layout_unavailable")
    initial["extension"] = columns.offer(case, view) is not None
    initial["mapping"] = bool(view["mapping"].get("direction"))
    if initial["mapping"] or initial["extension"]:
        return
    asks, _ = queue.plan(case, uid, view, layout=layout)
    offered = [item for item in asks if item[1][2] == "C3" and "direction" in item[3]["fields"]]
    ensure(len(offered) == 1, "no_native_column_question")
    pos, (member, header, _), cols, scope, headings = offered[0]
    revision = layout[2]
    ensure(header == 1 and scope["source_sha256"] == fresh.digest(source) and
           scope["region_last_row"] == len(source.decode().splitlines()), "incomplete_column")
    region = queue._whole_region(case, uid, scope)
    ensure(region and not region.outside and tuple(region.rows) == tuple(range(2,scope["region_last_row"]+1)),
           "unbound_region")
    automatic, _ = queue.balance_rule(region, scope["region_fields"], imports._table_profile(layout[0]))
    initial["settled_balance"] = bool(automatic.get("direction")) if automatic else False
    if initial["settled_balance"]:
        return
    asked = queue._question(3, cols, scope["fields"], header, scope["sample_rows"],
                           region_fields=scope["region_fields"] if scope["fields"] != scope["region_fields"] else None)
    ensure(not isinstance(asked, str), "no_authorized_column")
    current = analysis_snapshot.revision(case)
    item = queue._item(case, uid, revision, view["table_summary"]["profile"], current, pos, 3, cols, scope,
                       headings, service, layout[4][(member, header)])
    ticket = item.evidence()
    ensure(not isinstance(ticket, str) and ticket.digest == asked.sha256, "no_live_ticket")
    ensure(ticket.binding["review"] != "none", "review_not_ready")

    def active():
        return (not service._cancelled_now(item) and analysis_snapshot.revision(case) == current
                and queue._live(case, uid, revision, scope["source_sha256"]))

    return Question(asked.text, asked.question, asked.options, active, lambda provider:item.answer(provider, ticket),
                    import_columns.THRESHOLD, import_columns.ABSTAIN, {"direction":3},
                    coverage=dict(rows=scope["region_last_row"]-header, shown=list(scope["sample_rows"]),
                                  columns=len(headings), shown_columns=sorted(asked.shown_columns)))


def issue_ledger(case, sample, sources, revision, initial):
    from app import analysis_snapshot, db, ledger_navigation as ledger
    from app.services.decisions import trace_route
    from .. import ordinary, issuer, routes, material
    from ..inventory import check_flows, ensure, inventory, Incomplete
    current = inventory(case, sources)
    require(tuple(current.originals) == sample.originals(), "published sources changed")
    table = check_flows(case, current, sample.kind)
    initial.update(rows=len(table), registered=True)

    def active():
        try:
            with db._lock:
                return (analysis_snapshot.revision(case) == revision and inventory(case, sources) == current)
        except Incomplete:
            return False

    if sample.kind == "issuer":
        initial.update(native=ordinary.pair(case,sources) is not None, extension=issuer.offer(case,sources) is not None,
                       folded=len(db.q_raw("select 1 from mirror_pairs where case_id=?", [case])))
        if initial["folded"] or initial["extension"] or initial["native"]:
            return
        groups = db.q_raw("select * from mirror_groups where case_id=?", [case])
        ensure(len(groups)==1 and not groups[0]["oversize"] and groups[0]["candidates_complete"]
               and groups[0]["verdict"] is None and groups[0]["question"]=="same_transfer", "not_pending")
        members = db.q_raw("select flow_id,side from mirror_group_members where case_id=? and group_key=?",
                           [case,groups[0]["group_key"]])
        ensure(len(members) == len(table) and {r["flow_id"] for r in members} == set(table), "missing_group_member")
        return material._pair(case, sources, active, revision, current)
    ensure(sample.kind == "window" and sample.manifest == sample.ids and
           len(set(sample.ids)) == len(sample.ids) == len(table)-1, "incomplete_manifest")
    ensure(intake.automatic_owner(case, current.cells[0,3][1]), "not_automatic")
    raw, = sources
    initial.update(native=ordinary.offer(case, raw, sample.ids, sample.manifest) is not None,
                   extension=routes.offer(case, raw, sample.ids, sample.manifest) is not None)
    ordered = [table[current.id((0, n))] for n in range(3,len(table)+2)]
    anchor = ordered[0]
    with ledger.one_reading():
        native = ledger.proven(case,anchor["self_account"],anchor,"target")
        window = trace_route._originals(case, revision, ordered)
        ensure(window and window.material is not None, "no_registered_window")
        reading = trace_route.rule_result(case,window)
        initial.update(ledger=native["status"], rule=reading.get("result") if reading else None,
                       settled_range=trace_route.settled_range(reading))
    if (initial["native"] or initial["extension"] or initial["settled_range"]
            or initial["rule"] == "destination" or native["status"] == "proven"):
        return
    return material._window(case, sources, active, revision, current)


@contextmanager
def registered(folder, client, runtime, sample, record):
    from app import analysis_snapshot, db
    from app.services.decisions import queue
    from app.services.knowledge import lookup
    from ..inventory import inventory
    from . import local_library
    composition.check(folder)
    compare.authorization()
    case = intake.new_case(client)
    record.update(case=case, sources=sample.identity(), registered=[], ready=[])
    initial = record["rules"] = dict(frozen=evaluate(sample.kind, sample.originals(),
                                                    ids=sample.ids, manifest=sample.manifest))
    with ExitStack() as stack:
        sources = []
        if sample.kind == "direction":
            view = intake.preview(client, case, sample.bodies[0], "deposit.csv")
            record["ready"].append(view["import_id"])
        else:
            for i,raw in enumerate(sample.bodies):
                src = intake.register(client, case, raw, f"book{i}.csv", window=sample.kind=="window")
                record["registered"].append(asdict(src))
                sources.append(src)
        revision = analysis_snapshot.revision(case)
        record["revision"] = revision
        if sample.kind == "direction":
            service = queue.DecisionQueue(lambda: runtime)
            stack.callback(service.close)
            q = issue_column(case, sample.bodies[0], view, service, initial)
        else:
            q = issue_ledger(case, sample, tuple(sources), revision, initial)
        if not q:
            record["admission"] = "rule_present"
            yield None
        else:
            require(initial["frozen"]["status"] == "withheld", "proof already present")
            select = stack.enter_context(local_library.session(folder))
            grant = select(case)
            require(grant and not grant.head and grant.sequence == 0, "new case has history")
            edition = local_library.publish(case,sample.kind)
            mark = local_library.verify(case, sample.kind, edition)
            record.update(edition=mark, admission="open")
            require(q.active() and edition == lookup.bind(case), "stale before question")
            record["packet"] = packet(q, sample)
            yield q
            require(q.active() and mark == local_library.verify(case,sample.kind,edition)
                    and record["packet"] == packet(q,sample), "changed source, question or library")
        require(revision == analysis_snapshot.revision(case), "changed revision")
        if sources:
            require(inventory(case,tuple(sources)).originals == sample.originals(), "missing payment")
        else:
            require(not db.q_raw("select 1 from flows where case_id=?", [case]), "unexpected import")
        for table in ("mirror_decisions","trace_requests","trace_judgments"):
            require(not db.q_raw(f"select 1 from {table} where case_id=?", [case]), "unauthorized decision")
        compare.authorization()


def pilot(store, client):
    from .. import linux_review, linux_runtime
    from ..inventory import Incomplete
    from app.services.decisions.evidence import Unavailable
    host = linux_review.LinuxReview()
    with linux_runtime.engine(review_host=host) as runtime:
        require(runtime.status()["review"]["state"] == "ready", "no review")
        for key,sample in public().items():
            record = {}
            print("start", "pilot", sample.kind, flush=True)
            try:
                with registered(store,client,runtime,sample,record) as q:
                    if q:
                        print("packet", sample.kind,len(q.body),fresh.digest(q.body), q.coverage, flush=True)
            except (Incomplete, Unavailable) as error:
                require("admission" not in record, "failed after admission")
                record.update(admission="unavailable", reason=str(error))
            fresh.save(store/f"probe-{key}.json", record)
            print("done", "pilot", sample.kind, record["admission"], record.get("reason"),
                  record.get("rules"), flush=True)
        require(not host.events, "pilot invoked inference")


if __name__ == "__main__":
    require(len(sys.argv) == 1, "public non-inference pilot only")
    os.umask(0o077)
    store = composition.create()
    print("application",store.name,flush=True)
    with composition.application(store, policy="observe") as client:
        pilot(store, client)
