"""Exercise genuine review lookups and stale edition/analysis/case refusals. No inference."""
from argparse import ArgumentParser

from .. import composition, intake
from ..engine import require
from ..fresh import binary, digest
from . import data


def expect(error, fn):
    try:
        fn()
    except error:
        return
    raise ValueError("sensitive read should be refused")


def run(folder):
    with composition.application(folder, policy="observe") as client:
        from app import analysis_snapshot, db
        from app.services.decisions import knowledge_review, evidence, investigate
        from app.services.knowledge import library, lookup
        from . import local_library as lib
        results = {}
        with lib.session(folder) as select:
            original = intake.new_case(client)
            peer = intake.new_case(client)
            for i, kind in enumerate(lib.TEXTS):
                case = original if i == 0 else intake.new_case(client)
                first = select(case)
                require(first and not first.head, "new library already published")
                revision = analysis_snapshot.revision(case)
                binding = dict(case_id=case, analysis_revision=revision)

                def active():
                    return analysis_snapshot.revision(case) == revision

                require(knowledge_review.ReviewLibrary().offer(binding, active, {}, {}) == ({}, {}),
                        "unpublished knowledge offered")
                edition = lib.publish(case, kind)
                text_hash = lib.verify(case, kind, edition)
                reviewer = knowledge_review.ReviewLibrary()
                tools, schemas = reviewer.offer(binding, active, {}, {})
                require(set(tools) == knowledge_review.NAMES and reviewer.valid_for(case)
                        and not reviewer.valid_for(peer), "wrong tool set")
                offered = investigate.as_review_tools(tools, schemas, binding)
                title, body = lib.TEXTS[kind]
                checked = {}
                for tool in offered:
                    request = {"query":title} if tool.name == "knowledge_search" else {"ref":title}
                    text, meta = tool.run(request)
                    require(knowledge_review._HINT in text and body in text and not meta["truncated"]
                            and meta["numbers"]["hits"] == 1 and not meta["cited"] and
                            meta["finding_sha256"] == digest(text.encode()), "lookup or false credit")
                    expect(evidence.Unavailable,
                           lambda: tools[tool.name].run(dict(binding, case_id=peer), request))
                    checked[tool.name] = meta["finding_sha256"]
                require(set(checked) == knowledge_review.NAMES, "missing delivery control")
                expect(evidence.Unavailable, lambda: reviewer.read(binding, {"query":" "}))
                expect(lookup.Unavailable, lambda: lookup.search(peer, title, binding=edition))
                with db.transaction():
                    analysis_snapshot.invalidate(case, refresh_source_index=False)
                expect(evidence.Unavailable, lambda: reviewer.read(binding, {"query":title}))
                current = knowledge_review.ReviewLibrary()
                now = analysis_snapshot.revision(case)
                newer = dict(case_id=case, analysis_revision=now)
                current.offer(newer, lambda: analysis_snapshot.revision(case) == now, {}, {})
                require(current.read(newer, {"query":title}).numbers["hits"] == 1, "new decision denied")
                with edition.publication_lock:
                    # Single-edition rollback to empty uses no engine or model.
                    library.rollback(edition.root, library.state(edition.root), engine=None)
                require(not lookup.bind(case).head and not current.current(), "rollback not visible")
                expect(evidence.Unavailable, lambda: current.read(newer, {"query":title}))
                expect(lookup.Unavailable, lambda: lookup.wiki_page(case, title, binding=edition))
                # Reactivate the very same verified synthetic bytes. A previous
                # grant cannot resurrect even when the visible head is identical.
                with edition.publication_lock:
                    library.activate(edition.root, library.state(edition.root), edition.head)
                rebound = lookup.bind(case)
                require(rebound.head == edition.head and rebound.sequence > edition.sequence
                        and lib.verify(case,kind,rebound) == text_hash and not current.current(), "replay")
                expect(lookup.Unavailable, lambda: lookup.search(case, title, binding=edition))
                select(peer)
                expect(lookup.Unavailable, lambda: lookup.bind(case))
                require(not lookup.search(peer, title) and lookup.wiki_page(peer,title) is None, "case leak")
                results[kind] = dict(source=text_hash, returned=checked, original_citations=0,
                                     editions=[first.sequence,edition.sequence,rebound.sequence],
                                     checks=["no_draft","actual_lookup","target","cross_case","revision",
                                             "rollback","same_head_new_epoch","case_switch"])
                print("checked", kind, flush=True)
        require(not db.q_raw("select 1 from flows"), "knowledge wrote a payment")
        return dict(controls=results, rail=lib.RAIL_SHA, official_fts=lookup.PORTED_FROM,
                    model_delivery=False, source="synthetic local FTS5 edition", authority="hints only")


def main():
    parser = ArgumentParser()
    parser.add_argument("--record", action="store_true")
    record = parser.parse_args().record
    folder = composition.create()
    print("application", folder.name, flush=True)
    raw = binary(run(folder))
    path = data.HERE/"lookup.json"
    if record:
        with path.open("xb") as target:
            target.write(raw)
    require(path.read_bytes() == raw, "different lookup controls")
    print("verified", digest(raw))


if __name__ == "__main__":
    main()
