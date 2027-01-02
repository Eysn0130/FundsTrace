"""Read-only lookups in one case's knowledge base for the background review: keyword search and wiki pages.

Neither starts the engine or any model. `search` runs the engine's own keyword query (WeKnora Lite
v0.9.1, internal/application/repository/retriever/sqlite: the FTS5 table it fills with CJK bigrams, ranked
by bm25) on the published edition's database, opened read-only; `wiki_page` reads the page from the
edition's view. So the embedding model is never asked for anything: there is no model client here at all.
Results name the document, chunk and its text, which the caller can check against the original
(evidence.matched_chunks). Only the published head is read, never staging. A chunk's text has no length
limit here: whoever offers these lookups to a model cuts them to that question's budget.

A case with no knowledge base yet has nothing to find (an empty list, None). A knowledge base that is there
but cannot be read (a damaged or unexpected database, a broken pointer) raises Unavailable, so a review
records the lookup as not done rather than as finding nothing.
"""
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from weakref import WeakValueDictionary
import sqlite3
import unicodedata
from urllib.parse import unquote

from . import engine, evidence, library, materials, paths, review

LIMIT = 20
# The engine release the query below is ported from; tests fail once scripts/knowledge/upstream.json moves.
PORTED_FROM = ("v0.9.1", "71c32af9273482e0dad013d0e3bea2f4d719516c")


class Unavailable(RuntimeError):
    """The case's knowledge base exists but could not be read: the lookup did not happen."""

# The Han script (Go's unicode.Han, Unicode 15.1), which the engine indexes as bigrams.
_HAN = ((0x2E80, 0x2E99), (0x2E9B, 0x2EF3), (0x2F00, 0x2FD5), (0x3005, 0x3005), (0x3007, 0x3007),
        (0x3021, 0x3029), (0x3038, 0x303B), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFA6D),
        (0xFA70, 0xFAD9), (0x16FE2, 0x16FE3), (0x16FF0, 0x16FF1), (0x20000, 0x2A6DF), (0x2A700, 0x2B739),
        (0x2B740, 0x2B81D), (0x2B820, 0x2CEA1), (0x2CEB0, 0x2EBE0), (0x2EBF0, 0x2EE5D), (0x2F800, 0x2FA1D),
        (0x30000, 0x3134A), (0x31350, 0x323AF))
# The engine's keywordsRetrieve, with the results kept to this edition's documents by the caller.
_QUERY = """
    SELECT e.chunk_id, e.knowledge_id, (bm25(lite_embeddings_fts) * -1000000.0) AS score
    FROM lite_embeddings_fts
    JOIN lite_embeddings e ON e.id = lite_embeddings_fts.rowid
    WHERE lite_embeddings_fts MATCH ?
    AND (e.is_enabled IS NULL OR e.is_enabled = 1)
    AND e.knowledge_base_id = ?
    ORDER BY score DESC
"""


def _han(char):
    code = ord(char)
    return any(low <= code <= high for low, high in _HAN)


def _bigrams(text):
    """tokenizeCJKBigram: Han runs become overlapping pairs, other runs split on space, punctuation, symbols."""
    parts, han, other = [], [], []

    def flush_han():
        if len(han) == 1:
            parts.append(han[0])
        parts.extend(han[i] + han[i + 1] for i in range(len(han) - 1))
        han.clear()

    def flush_other():
        if other:
            parts.append("".join(other))
            other.clear()

    for char in text:
        if _han(char):
            flush_other()
            han.append(char)
        elif char.isspace() or unicodedata.category(char)[0] in "PS":
            flush_han()
            flush_other()
        else:
            flush_han()
            other.append(char)
    flush_han()
    flush_other()
    return parts


def fts_query(query):
    """sanitizeFTS5Query: quoted terms joined by OR, a lone Han character as a prefix, content column only."""
    terms = []
    for part in _bigrams(query.strip()):
        term = '"' + part.replace('"', '""') + '"'
        if len(part) == 1 and _han(part):
            term += "*"
        terms.append(term)
    return "content : (" + " OR ".join(terms) + ")" if terms else ""


# The workspace lock has one owner. Do not open a second database or retain the service
# after shutdown. A path (or a case number supplied by a tool) is never a grant.
owners = WeakValueDictionary()


@dataclass(frozen=True)
class Binding:
    root: Path
    created_at: str
    session: str = field(repr=False)
    page_binding: str = field(repr=False)
    head: str | None
    sequence: int
    publication_lock: AbstractContextManager = field(repr=False)
    sources: tuple = field(default=(), repr=False)


def _current(root):
    owner = owners.get(paths.knowledge_root())
    if owner is None:
        raise Unavailable("No active case library")
    with owner.lock:
        session = owner.active["session"]
        page = owner.active.get("page_binding")
        if not session or not page or owner.root != root or owner.active["scope"] != "case" or not owner.valid():
            raise Unavailable("Case binding changed")
        version = library.state(root)
        return Binding(root, owner.active["case"]["created_at"], session, page,
                       version["head"], version["sequence"], owner.lock)


def busy_elsewhere(case):
    """Whether the library cannot be read now because another case's is being worked on.
    The page that runs such a task keeps its library until the task ends."""
    try:
        owner = owners.get(paths.knowledge_root())
    except (OSError, ValueError):
        return False
    if owner is None or not owner.task.get("busy") or owner.task.get("home_id"):
        return False
    other = owner.task.get("case") or owner.active["case"]
    return bool(other) and str(other["id"]) != str(case)


def _snapshot(case, binding=None, *, read=False):
    root = paths.case_root(case)
    try:
        paths.check_workspace(root)
        current = _current(root) if root.exists() else None
        if binding is not None and (not isinstance(binding, Binding) or replace(binding, sources=()) != current):
            raise Unavailable("查证授权已失效。")
        if current is None or not current.head:
            return current, None
        folder = root / current.head
        path = folder / "view.json"
        if path.is_symlink():
            raise Unavailable("资料目录无法核验。")
        # 只复用同一登记文件中列出的摘要。每次都按内容核对登记文件和原件。
        active = owners[paths.knowledge_root()].active
        fingerprint = engine.digest(path)
        cached, hashes = active.get("registered", (None, ()))
        view = None
        if read or binding is not None or cached != fingerprint:
            view = library.snapshot(root, current.head)
            if not isinstance(view["documents"], list):
                raise Unavailable("资料目录无法核验。")
            hashes = tuple(d["sha256"] for d in view["documents"])
        missing = materials.lost(folder, ({"id": sha, "sha256": sha} for sha in hashes))
        sources = fingerprint, frozenset(missing)
        # 同一会话的空库仍可返回空结果，交付任何资料都必须核对原登记。
        if binding is not None and (hashes or view["pages"]) and binding.sources != sources:
            raise Unavailable("查证来源已变更。")
        if view is not None and (path.is_symlink() or engine.digest(path) != fingerprint):
            raise Unavailable("资料目录已变更。")
        with current.publication_lock:
            if current != _current(root):
                raise Unavailable("查阅期间知识库已变更。")
            active["registered"] = fingerprint, hashes
        return replace(current, sources=sources), view
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise Unavailable("Knowledge base could not be read") from error


def bind(case):
    """冻结本案、会话、发布序号、登记原件和可读状态。"""
    return _snapshot(case)[0]


@contextmanager
def _published(case, binding):
    current, view = _snapshot(case, binding, read=True)
    try:
        if current is None or current.head is None:
            yield None, None
        else:
            folder = current.root / current.head
            if (not isinstance(view["documents"], list) or not isinstance(view["pages"], list)
                    or not all(isinstance(p, dict) for p in view["pages"])):
                raise ValueError("Unexpected view")
            for doc in view["documents"]:
                if (not isinstance(doc["name"], str) or not isinstance(doc["chunks"], list)
                        or not all(isinstance(c["content"], str) and type(c["chunk_index"]) is int
                                   for c in doc["chunks"])):
                    raise ValueError("Unexpected view")
            yield folder, view
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, sqlite3.Error) as error:
        raise Unavailable("Knowledge base could not be read") from error
    if current != bind(case):
        raise Unavailable("Knowledge binding changed during lookup")


def search(case, query, limit=LIMIT, *, binding=None, for_review=False):
    """Return one hit per chunk, with both original document and engine section (knowledge_id).

    The text of a document whose original is missing or damaged is never returned: a review's lookup counts as
    not done, any other caller gets the hit with "unavailable" and no text."""
    if not isinstance(query, str) or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid search")
    with _published(case, binding) as (folder, view):
        expression = fts_query(query)
        if folder is None or not expression:
            return []
        chunks = evidence.chunk_owners(view["documents"])
        if (folder / "binding.json").is_symlink():
            raise ValueError("Invalid edition binding")
        kb = library.read(folder / "binding.json")["kb"]
        database = folder / "data/weknora.db"
        if not isinstance(kb, str) or not kb or database.resolve(strict=True) != database:
            raise ValueError("Invalid knowledge base")
        # An immutable connection leaves no WAL. A live engine's WAL needs a read-only reader.
        live = database.with_name(database.name + "-wal").exists()
        db = sqlite3.connect(database.as_uri() + ("?mode=ro" if live else "?immutable=1"), uri=True)
        found = {}
        try:
            # Apply the limit after filtering stale rows and generated questions for the same chunk.
            for chunk_id, part_id, score in db.execute(_QUERY, (expression, kb)):
                if chunk_id not in chunks or chunk_id in found:
                    continue
                doc, chunk, part = chunks[chunk_id]
                if part != part_id:
                    continue
                found[chunk_id] = {"document": doc["id"], "knowledge_id": part, "name": doc["name"],
                                   "chunk": chunk_id, "index": chunk["chunk_index"],
                                   "text": chunk["content"], "score": score}
                if len(found) == limit:
                    break
        finally:
            db.close()
        gone = materials.lost(folder, [doc for doc in view["documents"] if doc["id"] in {hit["document"] for hit in found.values()}])
        if gone and for_review:
            raise ValueError("Source unavailable")
        for hit in found.values():
            if hit["document"] in gone:
                hit.update(text="", unavailable=True)
        if for_review and found:
            # The native reader rechecks the carriers and titles in this
            # snapshot. Keep the part references before projection folds
            # them to document IDs. No body, desk revision or helper is needed.
            published = [p for p in view["pages"] if p["status"] == "published"]
            pages = [{**p, "content": ""} for p in published]
            safe = review.project({**view, "pages": pages}, folder, allow_helper=False)["pages"]
            titles = {p["id"]: p["title"] for p in safe}
            if len(titles) != len(published):
                raise ValueError("Ambiguous Wiki page")
            for hit in found.values():
                hit["pages"] = [titles[p["id"]] for p in published
                                if any(ref.partition("|")[0] == hit["knowledge_id"]
                                       for ref in p.get("source_refs") or [])][:4]
        return list(found.values())


def wiki_page(case, ref, *, binding=None):
    """Return only the published reader projection. Drafts are never source evidence."""
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("Invalid page")
    with _published(case, binding) as (folder, view):
        if folder is None:
            return None
        name = unquote(ref.strip())
        if name.startswith("[[") and name.endswith("]]"):
            name = name[2:-2].split("|", 1)[0].split("#", 1)[0].strip()
        published = [p for p in view["pages"] if p["status"] == "published"]
        visible = {p["slug"] for p in published}
        if len(visible) != len(published):
            raise ValueError("Ambiguous Wiki page")
        # Resolve only a unique engine slug, never a case variant of a title.
        if name not in visible and not any(p["title"] == name for p in published):
            folded = review.folded_slug(name)
            aliases = [slug for slug in visible if review.folded_slug(slug) == folded]
            if len(aliases) == 1:
                name = aliases[0]
        # Let the reader repair unique outbound aliases and their backlinks
        # before discarding dangling links. Never parse other bodies or drafts.
        pages = [{**p, "content": p["content"] if name in (p["slug"], p["title"]) else ""}
                 for p in published]
        pages = review.project({**view, "pages": pages}, folder, allow_helper=False)["pages"]
        asked = {p["id"] for p in published if name in (p["slug"], p["title"])}
        if any(p.get("risk") == "source" and (p["id"] in asked or name in (p["slug"], p["title"])) for p in pages):
            raise ValueError("Source unavailable")
        matches = [p for p in pages if p["slug"] == name] or [p for p in pages if p["title"] == name]
        if len(matches) != 1:
            return None
        page = matches[0]
        visible = {p["slug"] for p in pages}
        return {**{key: page[key] for key in ("slug", "title", "content")},
                **{key: [slug for slug in page.get(key) or [] if slug in visible]
                   for key in ("out_links", "in_links")}}
