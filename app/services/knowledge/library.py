"""An isolated version is an entire WeKnora data folder. Publish with one atomic pointer."""
from contextlib import closing, contextmanager
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import time
import re

from . import paths
from .evidence import check_citations
from .materials import READER, SourceUnavailable, carriers, lost, reread, save_original, read_original
from .relay import unanswered
from .review import StoredRevision, folded_slug, page_base, project
from .engine import WeKnora, read, write, port


def own(root):
    """Keep the returned handle alive for the entire desktop or command lifetime."""
    return paths.own(paths.check_workspace(root))


def seed(root):
    paths.check_workspace(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.mkdir(exist_ok=False)
    cfg = {"aes": secrets.token_hex(16), "password": secrets.token_hex(14) + "yY0!",
           "key": secrets.token_hex(24), "port": port()}
    write(root / "private.json", cfg)
    write(root / "current.json", {"format": paths.FORMAT, "head": None, "sequence": 0, "lineage": []})
    return cfg


def state(root):
    if (root / "current.json").is_symlink():
        raise ValueError("Invalid revision pointer")
    data = read(root / "current.json")
    layout = data.get("format", 1)
    if type(layout) is not int or layout < 1:
        raise ValueError("Invalid revision pointer")
    if layout > paths.FORMAT:
        raise ValueError("Newer knowledge-base format")
    history = data["lineage"]
    if (not isinstance(history, list) or data["head"] != (history[-1] if history else None)
            or type(data["sequence"]) is not int or data["sequence"] < 0):
        raise ValueError("Invalid revision pointer")
    for chain in [data, *data.get("branches", [])]:
        for head in [*chain["lineage"], *chain.get("undone", [])]:
            if (not isinstance(head,str) or not re.fullmatch(r"edition-[0-9a-f]{12}",head)
                    or (root / head).resolve() != root / head):
                raise ValueError("Invalid edition reference")
    return data


def snapshot(root, head):
    if head is None:
        return {"pages": [], "documents": [], "graph": {"nodes": [], "edges": []}}
    if (root / head / "view.json").is_symlink():
        raise ValueError("Invalid edition view")
    view = read(root / head / "view.json")
    # Carry provenance only in memory, including when a different page is
    # edited. A submitted JSON field cannot make a new revision historical.
    edits = view.get("page_edits") if isinstance(view, dict) else None
    if isinstance(edits, dict):
        for key, edit in edits.items():
            if isinstance(edit, dict):
                edits[key] = StoredRevision(edit)
    return view


def check_database(folder):
    path = folder / "data/weknora.db"
    with sqlite3.connect(path.as_uri() + "?mode=rw", uri=True) as db:
        if db.execute("pragma wal_checkpoint(truncate)").fetchone()[0] != 0:
            raise RuntimeError("SQLite still in use")
        if db.execute("pragma quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Invalid SQLite snapshot")
    db.close()


@contextmanager
def serve(root, head, *, engine, create=False):
    folder = root / head
    store = WeKnora(folder, engine)
    store.start(read(root / "private.json"), register=create)
    try:
        if not create:
            store.kb = read(folder / "binding.json")["kb"]
        yield store
    finally:
        store.close()


def original_copy(store, item):
    source = store.original(item["id"])
    if hashlib.sha256(source).hexdigest() != (item.get("engine_sha256") or item["sha256"]):
        raise RuntimeError("Source revision mismatch")
    return source


def collect(store, docs):
    pages = store.pages()
    graph = store.wiki("graph?mode=overview&limit=500")
    for key in ("nodes", "edges"):
        if graph.get(key) is None:
            graph[key] = []
    return {"pages": pages, "graph": graph, "documents": docs}


def page_links(view):
    rows = {p["slug"]: p for p in view["pages"]}
    edges = {(p["slug"], target) for p in rows.values() for target in p.get("out_links") or []
             if target in rows and target != p["slug"]}
    recorded = {(source, p["slug"]) for p in rows.values() for source in p.get("in_links") or []
                if source in rows and source != p["slug"]}
    return edges, recorded


def consistent_view(store, docs):
    """An incoming list can lag the sources. Repair with the public API, in staging only."""
    view = collect(store, docs)
    explicit, incoming = page_links(view)
    if explicit == incoming:
        return view
    store.api("/knowledgebase/" + store.kb + "/wiki/rebuild-links", {})
    verified = collect(store, docs)
    expected, both = page_links(verified)
    prior, after = integrity(view), integrity(verified)
    def content(records):
        return [{k:v for k,v in row.items() if k != "in_links"} for row in records]
    if (expected != both or explicit != expected or prior[1:] != after[1:]
            or content(prior[0]) != content(after[0])):
        raise ValueError("Backlink repair would modify more than inbound references")
    verified["repaired_links"] = len(explicit ^ incoming)
    return verified


def pending(store):
    # Lite's public /stats reports ingest only. v0.9.1 commits a separate,
    # durable wiki:finalize job that can change pages long after the document
    # completes. One read-only, fail-closed dependency on this pinned schema.
    path = store.root / "data/weknora.db"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return dict(db.execute("SELECT task_type,count(*) FROM task_pending_ops "
                               "WHERE scope_id=? AND task_type LIKE 'wiki:%' GROUP BY task_type",
                               (store.kb,)).fetchall())


def wait_document(store, did, provider, progress, timeout=2700):
    deadline = time.monotonic() + timeout
    seen = None
    settled = 0
    looked = time.monotonic()
    while time.monotonic() < deadline:
        if getattr(provider, "model_failed", False):
            raise RuntimeError(MODEL_FAILED)
        row = store.api("/knowledge/" + did)
        phase = row["parse_status"]
        calls = provider.summarize()
        waiting = bool(getattr(provider, "waiting", False))
        now = time.monotonic()
        if waiting:
            deadline += now - looked  # the limit is for the work, not for the wait for the model
        looked = now
        tasks = pending(store) if phase == "completed" else {}
        current = (phase, row.get("pending_subtasks_count"), calls["count"], calls["inflight"], tasks, waiting)
        if current != seen:
            progress("processing", phase=phase, pending=current[1], calls=calls, wiki_tasks=tasks, waiting=waiting)
            seen = current
        if phase in ("failed", "cancelled", "deleting"):
            error = row.get("error_message", "").lower()
            raise RuntimeError("Document failed: " + next((k for k in (
                "embedding", "parser", "model", "wiki", "timeout", "sqlite", "chunk") if k in error), "unknown"))
        if phase == "completed" and not current[1] and not calls["inflight"] and not tasks:
            if not settled:
                settled = time.monotonic()
            if time.monotonic() - settled > 4:
                return
        else:
            settled = 0
        time.sleep(2)
    raise TimeoutError("Wiki ingest timeout")


def staging_bytes(root, old, incoming=0):
    """Budget a complete staging copy plus temporary journal and indexing headroom."""
    prior_size = 0
    if old:
        for name in ("data", "originals"):
            path = root / old / name
            prior_size += sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return prior_size + incoming * 4 + 512 * 1024**2


def require_capacity(root, old, incoming=0, copies=1):
    """`copies`: 2 when a batch also keeps the database as it was before the file in hand (_checkpoint)."""
    needed = staging_bytes(root, old, incoming)
    if copies > 1:
        needed += incoming * 4 + ((root / old / "data/weknora.db").stat().st_size if old else 0)
    if shutil.disk_usage(root).free < needed:
        raise ValueError("Insufficient space for staging")
    return needed


def stage(root, old, operation=None):
    require_capacity(root, old)
    if operation:
        from .staging import reserve
        base = state(root)
        if base["head"] != old:
            raise RuntimeError("Changed before staging")
        folder = reserve(root, operation, base)
        head = folder.name
    else:
        head = "edition-" + secrets.token_hex(6)
        folder = root / head
        folder.mkdir()
    if old:
        check_database(root / old)
        shutil.copytree(root / old / "data", folder / "data")
        shutil.copyfile(root / old / "binding.json", folder / "binding.json")
        if (root / old / "originals").is_dir():
            shutil.copytree(root / old / "originals", folder / "originals", ignore_dangling_symlinks=True)
    return head, folder


def preserve_notes(old, next_view, except_id=None):
    expected = {p["id"]: p for p in old["pages"] if p["id"] in old.get("note_ids", [])}
    actual = {p["id"]: p for p in next_view["pages"]}
    for key, note in expected.items():
        if key == except_id:
            continue
        if key not in actual or any(note.get(k) != actual[key].get(k) for k in
                                    ("page_type", "slug", "title", "content", "aliases", "version",
                                     "status", "source_refs", "chunk_refs")):
            raise ValueError("Manual note would change without an explicit edit")
    if old.get("resolutions"):
        next_view["resolutions"] = dict(old["resolutions"])
    for key, edit in old.get("page_edits", {}).items():
        native = actual.get(key)
        if not native or native.get("status") != "published":
            raise ValueError("Manual note would change: missing Wiki original")
        base = page_base(native, next_view)
        if base != edit["base"]:
            if edit["content"] is not None:
                raise ValueError("Manual note would change: regenerated Wiki original")
            # After a return to the original the engine may generate a fresh
            # page. Keep desk version numbers monotonic across native changes.
            edit = dict(edit, version=max(edit["version"], native["version"]) + 1,
                        base=base, updated_at=native.get("updated_at"))
        next_view.setdefault("page_edits", {})[key] = edit
    if expected:
        # A new lowercase address must not steal an older mixed-case reference.
        # Never change the stored page or choose a target by title to disambiguate.
        def targets(view):
            result = {}
            for page in view["pages"]:
                result.setdefault(folded_slug(page["slug"]), set()).add(page["id"])
            return result
        before, after = targets(old), targets(next_view)
        for note in expected.values():
            if note["id"] == except_id:
                continue
            for link in note.get("out_links") or []:
                prior = before.get(folded_slug(link))
                if prior and (len(prior) != 1 or after.get(folded_slug(link)) != prior):
                    raise ValueError("A manual link would become ambiguous or change its destination")
        next_view["note_ids"] = list(expected)


def set_wiki_mode(store, automatic):
    path = "/knowledge-bases/" + store.kb
    before = store.api(path)
    if before.get("id") != store.kb or not before.get("indexing_strategy", {}).get("wiki_enabled"):
        raise ValueError("Unrecognized Wiki capabilities")
    store.api(path, {"wiki_config":{"auto_generate":automatic}}, "PATCH")
    after = store.api(path)
    if (after.get("id") != store.kb or after.get("wiki_config", {}).get("auto_generate") is not automatic
            or any(before.get(k) != after.get(k) for k in ("embedding_model_id","summary_model_id","indexing_strategy"))
            or any(before["wiki_config"].get(k) != after["wiki_config"].get(k) for k in
                   ("synthesis_model_id","ingest_batch_size","ingest_max_inflight","max_pages_per_ingest"))):
        raise ValueError("Wiki configuration was not preserved")


# The library as it was before the file being added, kept only while a batch of several is staged.
CHECKPOINT = "checkpoint.db"
MODEL_FAILED = "Local model failed repeatedly"


def _checkpoint(folder):
    """Copy the engine's database between two files, while no document is being processed.

    Returns the engine's own files at that moment. A file that cannot be added is taken out by going back to this copy:
    deleting it through the engine would leave its traces in the Wiki pages it had already touched."""
    source, target = folder / "data/weknora.db", folder / CHECKPOINT
    target.unlink(missing_ok=True)
    if shutil.disk_usage(folder).free < source.stat().st_size + 512 * 1024**2:
        raise ValueError("Insufficient space for staging")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as live, closing(sqlite3.connect(target)) as copy:
        live.backup(copy)
    return {path for path in (folder / "data").rglob("*") if path.is_file()}


def _roll_back(store, folder, files, keys, provider):
    try:
        store.close()
    except RuntimeError:
        store.proc = None  # it had to be killed; its database is replaced below in any case
    provider.abandon()
    for attempt in range(20):
        try:
            for path in list((folder / "data").rglob("*")):
                if path.is_file() and path not in files:
                    path.unlink()
            for tail in ("-wal", "-shm"):
                (folder / ("data/weknora.db" + tail)).unlink(missing_ok=True)
            os.replace(folder / CHECKPOINT, folder / "data/weknora.db")
            break
        except PermissionError:
            # On Windows a virus scanner can hold a file for a moment.
            if attempt == 19:
                raise
            time.sleep(.5)
    store.start(keys)


def _answered(calls):
    lacking = unanswered([c for c in calls if c["role"] in ("wiki", "embedding")])
    if lacking:
        raise RuntimeError("Incomplete model request in this batch" if lacking == "length" else
                           "Unanswered model request in this batch")


def _grounded(view):
    grounded = {r.partition("|")[0] for p in view["pages"] for r in p.get("source_refs") or []}
    if any(part["id"] not in grounded for d in view["documents"] if not d.get("index_only")
           for part in d.get("parts") or [d]):
        raise RuntimeError("No generated Wiki page with this document as a source")


def _settled(store, previous, docs, calls, index_only):
    """What the finished edition is checked for, asked after each file of a batch, while its cause is still one file."""
    _answered(calls)
    if not index_only:
        view = {"pages": store.pages(), "documents": docs}
        preserve_notes(previous, view)
        check_citations(view)
        _grounded(view)


def _admit(store, entry, recompile, provider, progress, index_only):
    """Give one file to the engine part by part and describe it as a document of this edition."""
    name, data, digest, plan, blocks, scans, reading = entry
    pieces, collected = [], []
    for index, (engine_name, engine_data, positions) in enumerate(plan, 1):
        if recompile:
            prior = recompile["parts"][index-1]
            did = prior["id"]
            if original_copy(store, prior) != engine_data or prior["positions"] != positions:
                raise ValueError("Changed source projection")
            result = store.api(f"/knowledge/{did}/reparse", {})
            if result["id"] != did:
                raise ValueError("Changed deferred source")
        else:
            result = store.upload(engine_name, engine_data, f"{digest[:16]}-{index}")
            did = result["id"]
        progress("uploaded", bytes=len(engine_data), sha256=digest, part=index, parts=len(plan))
        wait_document(store, did, provider, progress)
        chunks = store.api(f"/chunks/{did}?page=1&page_size=100")
        if not chunks or len(chunks) >= 100:
            raise RuntimeError("Unexpected chunk count for one physical section")
        if any(c["knowledge_id"] != did or c["knowledge_base_id"] != store.kb for c in chunks):
            raise RuntimeError("Cross-library chunk")
        pieces.append({"id": did, "engine_name": engine_name, "positions": positions,
                       "engine_sha256": hashlib.sha256(engine_data).hexdigest()})
        collected.extend({k:c[k] for k in ("id", "knowledge_id", "chunk_index", "content")} for c in chunks)
    return {"id": pieces[0]["id"], "name": name, "sha256": digest, "bytes": len(data),
            "engine_name": pieces[0]["engine_name"], "engine_sha256": pieces[0]["engine_sha256"],
            "locations": blocks, "parts": pieces, "chunks": collected, "scans": scans, "index_only":index_only,
            **reading}


def add(root, inputs, provider, progress, base=None, publish=True, *, engine, embedding, transcripts=None,
        index_only=False, compile_id=None, operation=None, rejected=None):
    """Stage one edition with these files, or with one deferred document compiled, and publish it unless told not to.

    A file of a batch that cannot be added is left out and listed in `rejected` as (name, error), and the others go on.
    An edition is refused as a whole only for a cause that no single file has, or when no file is left."""
    rejected = [] if rejected is None else rejected
    inputs = list(inputs)
    several = len(inputs) > 1
    before = state(root)
    if base is not None and before != base:
        raise RuntimeError("Library changed")
    call_start = len(provider.calls)
    old = before["head"]
    view = snapshot(root, old)
    docs = list(view["documents"])
    missing = lost(root / old, docs) if old else set()
    known = {d["sha256"] for d in docs}
    batch = []
    for name, data in inputs:
        digest = hashlib.sha256(data).hexdigest()
        if digest in known:
            raise ValueError("Duplicate source")
        if Path(name).name != name or any(c in name for c in ('"', '/', '\\', ':', '\x00', '\n', '\r')):
            raise ValueError("Invalid name")
        known.add(digest)
        # Finish parsing the entire batch before the first call to a model.
        scans = dict((transcripts or {}).get(digest, {}))
        unread = []
        try:
            plan, blocks = carriers(name, data, scans=scans, unread=unread)
            if transcripts is not None and scans != transcripts.get(digest, {}):
                raise ValueError("Changed source: the scan was not previewed")
        except Exception as error:
            error.unreadable = True  # for a cause that has no code of its own
            if not several:
                raise
            rejected.append((name, error))
            progress("skipped")
            continue
        batch.append((name, data, digest, plan, blocks, scans, {"reader": READER, "unread": unread}))
    recompile = None
    if compile_id:
        recompile = next((d for d in docs if d["id"]==compile_id and d.get("index_only")), None)
        if not recompile or batch or index_only:
            raise ValueError("Stale deferred document")
        data = read_original(root / old, recompile)
        scans = dict(recompile.get("scans", {}))
        plan, blocks = carriers(recompile["name"], data, scans=scans, reader=recompile.get("reader", 1))
        if len(plan) != len(recompile["parts"]):
            raise ValueError("Changed source sections")
        batch.append((recompile["name"], data, recompile["sha256"], plan, blocks, scans,
                      {k: recompile[k] for k in ("reader", "unread") if k in recompile}))
    if not batch:
        raise rejected[0][1] if rejected else ValueError("Missing sources")
    require_capacity(root, old, sum(len(item[1]) for item in batch), copies=2 if several else 1)
    head, folder = stage(root, old, operation)
    progress("stage", edition=head, count=len(batch))
    with serve(root, head, create=not old, engine=engine) as store:
        if not old:
            bound = store.create(provider.port, provider.key, provider.model, embedding)
            write(folder / "binding.json", bound)
        else:
            store.keep_waiting(read(folder / "binding.json").get("embedding"))
        if index_only:
            set_wiki_mode(store, False)
        progress("ready", prior=len(docs))
        # Only the model requests of documents that stay count for this edition.
        counted, mark = [], len(provider.calls)
        stuck = 0  # files in a row on which the model kept failing or did not finish in time
        for entry in batch:
            if stuck == 2:
                # Two different files: it is the model, not the file. The rest would only wait for it again and again.
                rejected.append((entry[0], RuntimeError("Not tried after two failures in a row")))
                progress("skipped")
                continue
            files = _checkpoint(folder) if several else None
            try:
                item = _admit(store, entry, recompile, provider, progress, index_only)
                asked = provider.calls[mark:]
                if several:
                    _settled(store, view, [*docs, item], asked, index_only)
                mark += len(asked)
            except Exception as error:
                if not several or isinstance(error, sqlite3.Error) or (
                        isinstance(error, OSError) and not isinstance(error, (TimeoutError, ConnectionError))):
                    raise  # nothing else to keep, or the disk, where no other file would fare better
                failed = bool(getattr(provider, "model_failed", False))
                stuck = stuck + 1 if failed or isinstance(error, TimeoutError) else 0
                rejected.append((entry[0], RuntimeError(MODEL_FAILED) if failed else error))
                _roll_back(store, folder, files, read(root / "private.json"), provider)
                mark = len(provider.calls)
                progress("skipped")
            else:
                stuck = 0
                save_original(folder, entry[2], entry[1])
                progress("chunks", count=len(item["chunks"]))
                counted.extend(asked)
                if recompile:
                    docs[docs.index(recompile)] = item
                else:
                    docs.append(item)
        (folder / CHECKPOINT).unlink(missing_ok=True)
        if several and len(rejected) == len(inputs):
            raise rejected[0][1]
        if index_only:
            if any(c.get("role")=="wiki" for c in provider.calls[call_start:]):
                raise ValueError("Unexpected generation request")
            set_wiki_mode(store, True)
        for doc in docs:
            for part in doc.get("parts") or [doc]:
                carrier = original_copy(store, part)
                if part.get("engine_sha256", doc["sha256"]) == doc["sha256"]:
                    save_original(folder, doc["sha256"], carrier)
            _readable(folder, doc, missing)
        previous = view
        view = consistent_view(store, docs)
        preserve_notes(previous, view)
        if view.get("page_edits"):
            view["desk_edges"] = len(project(view, folder, workspace=True)["graph"]["edges"])
        if index_only and integrity(view) != integrity(previous):
            raise ValueError("An index-only operation changed the Wiki")
        counts = dict(pages=len(view["pages"]), nodes=len(view["graph"]["nodes"]),
                      edges=len(view["graph"]["edges"]),
                      citations=sum(len(p.get("chunk_refs") or []) for p in view["pages"]))
        progress("candidate", **counts)
        view["generation"] = {"model": None if index_only else provider.model, "embedding": embedding,
                              "mode": "index" if index_only else "compile" if recompile else "wiki",
                              "target": recompile["id"] if recompile else None}
        write(folder / "view.json", view)
        check_citations(view)
        _grounded(view)
    verify_candidate(root, head, view, engine=engine, missing=missing)
    _answered([*counted, *provider.calls[mark:]])
    progress("cold_verified", **counts)
    if before != state(root):
        raise RuntimeError("Library changed before publication")
    if not publish:
        return head
    activate(root, before, head)
    progress("published", **counts)
    return view


def _readable(folder, doc, missing):
    """Check a stored original. Only one that was already unreadable before this change may stay so: its document
    and the pages that use it are withheld (review.project), the rest of the library goes on."""
    try:
        reread(folder, doc)
    except SourceUnavailable:
        if doc["id"] not in missing:
            raise


def verify_candidate(root, head, view, *, engine, missing=frozenset()):
    folder, docs = root / head, view["documents"]
    check_database(folder)
    with serve(root, head, engine=engine) as cold:
        from .engine import mcp
        if cold.api("/knowledge-bases/" + cold.kb)["id"] != cold.kb:
            raise ValueError("Knowledge base identity mismatch")
        tools = sorted(t["name"] for t in mcp(cold)["tools"])
        if tools != ["read_document", "search_knowledge", "wiki_read_page", "wiki_search"]:
            raise ValueError("Unverified MCP binding")
        for doc in docs:
            _readable(folder, doc, missing)
            for segment in doc.get("parts") or [doc]:
                original_copy(cold, segment)
                did = segment["id"]
                parts = cold.api("/chunks/" + did + "?page=1&page_size=100")
                actual = [(c["id"], c["knowledge_id"], c["knowledge_base_id"], c["chunk_index"], c["content"]) for c in parts]
                expected = [(c["id"], did, cold.kb, c["chunk_index"], c["content"]) for c in doc["chunks"]
                            if c.get("knowledge_id", doc["id"]) == did]
                if not actual or actual != expected:
                    raise RuntimeError("Chunk or source drift on reopen")
        if pending(cold):
            raise RuntimeError("Incomplete Wiki jobs on reopen")
        recovered = collect(cold, docs)
        if integrity(recovered) != integrity(view):
            raise RuntimeError("Knowledge changed after restart")
        preserve_notes(view, recovered)


def resolve_page(root, before, page_id, resolved, progress, *, engine, operation=None):
    """Record an explicit decision to use only source excerpts. Never promote a generated claim."""
    if not before["head"] or before != state(root) or type(resolved) is not bool:
        raise ValueError("Stale review")
    old = before["head"]
    raw = snapshot(root, old)
    visible = project(raw, root / old, workspace=True)
    selected = next((p for p in visible["pages"] if p.get("id") == page_id), None)
    if not selected or not selected.get("excerpt") or selected["pending"] != resolved:
        raise ValueError("Stale review")
    progress("writing")
    head, folder = stage(root, old, operation)
    decisions = dict(raw.get("resolutions", {}))
    if resolved:
        decisions[page_id] = visible["_decision_keys"][page_id]
    else:
        decisions.pop(page_id, None)
    change = {"kind": "exclude" if resolved else "reconsider", "id":page_id, "title":selected["title"],
              "version":selected["version"]}
    result = {**raw, "change":change, "resolutions":decisions}
    write(folder / "view.json", result)
    verification = project(result, folder, workspace=True)
    match = next(p for p in verification["pages"] if p["id"] == page_id)
    if match.get("reviewed") != resolved or match["content"] != selected["content"]:
        raise ValueError("Review projection changed")
    progress("candidate")
    verify_candidate(root, head, result, engine=engine, missing=lost(root / old, raw["documents"]))
    progress("cold_verified")
    return head, change


def verify_snapshot(root, head, *, engine, missing=frozenset()):
    if not re.fullmatch(r"edition-[0-9a-f]{12}", head) or (root / head).resolve() != root / head:
        raise ValueError("Invalid edition")
    current = snapshot(root, head)
    try:
        check_citations(current)
        verify_candidate(root, head, current, engine=engine, missing=missing)
        project(current, root / head, workspace=True)
    except Exception as error:
        raise ValueError("Previous edition cannot be re-opened safely") from error
    return current


def switch(root, before, lineage, undone, branches):
    if state(root) != before:
        raise RuntimeError("Stale revision")
    pointer = {"format":paths.FORMAT, "head":lineage[-1] if lineage else None, "sequence":before["sequence"]+1,
               "lineage":lineage}
    if undone:
        pointer["undone"] = undone
    if branches:
        pointer["branches"] = branches
    write(root / "current.json", pointer)


def activate(root, before, head):
    branches = list(before.get("branches", []))
    if before.get("undone"):
        # Reuse the existing, immutable chain. An edit after undo must not lose
        # the only pointer to more recent human work.
        branches.append({"number":before["sequence"], "lineage":before["lineage"]+before["undone"]})
    switch(root, before, before["lineage"]+[head], [], branches)


def select_branch(root, before, number, *, engine):
    branches = before.get("branches", [])
    selected = next((b for b in branches if type(number) is int and b["number"]==number),None)
    if not selected or state(root)!=before:
        raise ValueError("Unknown revision history")
    target = selected["lineage"]
    if target:
        verify_snapshot(root, target[-1], engine=engine)
    saved = [b for b in branches if b is not selected]
    saved.append({"number":before["sequence"], "lineage":before["lineage"],
                  "undone":before.get("undone",[])})
    switch(root,before,target,selected.get("undone",[]),saved)


def integrity(view):
    """Full semantic content, references, page versions and directed edges."""
    graph = view["graph"]
    pages = [{k: p.get(k) for k in ("id", "slug", "title", "content", "summary", "page_type", "version",
                                     "status", "source_refs", "chunk_refs", "in_links", "out_links")}
             for p in view["pages"]]
    return (sorted(pages, key=lambda p: p["slug"]),
            sorted(n["slug"] for n in graph.get("nodes") or []),
            sorted((e["source"], e["target"]) for e in graph.get("edges") or []))


def rollback(root, base, steps=1, *, engine):
    if state(root) != base or type(steps) is not int or not 1 <= steps <= len(base["lineage"]):
        raise RuntimeError("Stale or empty rollback")
    prior = base["lineage"][:-steps]
    target = prior[-1] if prior else None
    if target:
        verify_snapshot(root, target, engine=engine)
    switch(root,base,prior,[*base["lineage"][-steps:],*base.get("undone",[])],base.get("branches",[]))
    return snapshot(root, target)


def restore(root, base, *, engine):
    if state(root) != base or not base.get("undone"):
        raise RuntimeError("No restorable revision")
    target, *remaining = base["undone"]
    view = verify_snapshot(root, target, engine=engine)
    switch(root,base,[*base["lineage"],target],remaining,base.get("branches",[]))
    return view


def supply(root, version, sha, data):
    """Put a missing or damaged original back in every edition that registers it. The bytes are those of `sha`."""
    chains = [version["lineage"], version.get("undone", []),
              *(b[key] for b in version.get("branches", []) for key in ("lineage", "undone") if b.get(key))]
    for head in dict.fromkeys(head for chain in chains for head in chain):
        try:
            registered = any(doc["sha256"] == sha for doc in snapshot(root, head)["documents"])
        except (OSError, ValueError, KeyError, TypeError):
            continue  # an old edition that cannot be opened anyway
        if registered:
            save_original(root / head, sha, data)


def size(folder):
    from .staging import plain
    if not folder.exists():
        return 0
    def fail(error):
        raise error
    total = 0
    for path, sub, files in os.walk(folder, onerror=fail, followlinks=False):
        root = Path(path)
        sub[:] = [name for name in sub if plain(root / name)]
        total += sum((root / f).stat().st_size for f in files if plain(root / f))
    return total


def usage(root, current):
    """Count a version once even if multiple branches refer to it. No paths leave the service."""
    from .staging import plain
    versions = {head for chain in [current, *current.get("branches", [])]
                for head in [*chain["lineage"], *chain.get("undone", [])]}
    sizes = {}
    for head in versions:
        folder = root / head
        if not plain(folder):
            raise ValueError("Changed snapshot")
        sizes[head] = size(folder)
    active = sizes.get(current["head"], 0)
    return {"active": active, "history": sum(sizes.values()) - active, "versions": len(versions),
            "free": shutil.disk_usage(root).free, "needed": staging_bytes(root, current["head"])}
