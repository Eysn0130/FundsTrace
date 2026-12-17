"""Read-only lookups in one case's knowledge base for the background review: keyword search and wiki pages.

Neither starts the engine or any model. `search` runs the engine's own keyword query (WeKnora Lite
v0.9.1, internal/application/repository/retriever/sqlite: the FTS5 table it fills with CJK bigrams, ranked
by bm25) on the published edition's database, opened read-only; `wiki_page` reads the page from the
edition's view. So the embedding model is never asked for anything: there is no model client here at all.
Results name the document, chunk and its text, which the caller can check against the original
(evidence.matched_chunks). Only the published head is read, never staging.
"""
from pathlib import Path
import sqlite3
import unicodedata
from urllib.parse import unquote

from . import library, paths

LIMIT = 20
# The Han script (Go's unicode.Han, Unicode 15.1), which the engine indexes as bigrams.
_HAN = ((0x2E80, 0x2E99), (0x2E9B, 0x2EF3), (0x2F00, 0x2FD5), (0x3005, 0x3005), (0x3007, 0x3007),
        (0x3021, 0x3029), (0x3038, 0x303B), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFA6D),
        (0xFA70, 0xFAD9), (0x16FE2, 0x16FE3), (0x16FF0, 0x16FF1), (0x20000, 0x2A6DF), (0x2A700, 0x2B739),
        (0x2B740, 0x2B81D), (0x2B820, 0x2CEA1), (0x2CEB0, 0x2EBE0), (0x2EBF0, 0x2EE5D), (0x2F800, 0x2FA1D),
        (0x30000, 0x3134A), (0x31350, 0x323AF))
# The engine's keywordsRetrieve, with the results kept to this edition's documents by the caller.
_QUERY = """
    SELECT e.chunk_id, e.knowledge_id, e.content, (bm25(lite_embeddings_fts) * -1000000.0) AS score
    FROM lite_embeddings_fts
    JOIN lite_embeddings e ON e.id = lite_embeddings_fts.rowid
    WHERE lite_embeddings_fts MATCH ?
    AND (e.is_enabled IS NULL OR e.is_enabled = 1)
    AND e.knowledge_base_id = ?
    ORDER BY score DESC LIMIT ?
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


def _published(case):
    root = paths.case_root(case)
    if not (root / "current.json").is_file():
        return None, None
    head = library.state(root)["head"]
    if head is None:
        return None, None
    return root / head, library.snapshot(root, head)


def search(case, query, limit=LIMIT):
    """Keyword search of the case's published knowledge base: a list of {document, name, chunk, index, text,
    score}, best first. Empty when the case has no knowledge base or the query has no searchable terms."""
    if not isinstance(query, str) or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid search")
    folder, view = _published(case)
    expression = fts_query(query)
    if folder is None or not expression:
        return []
    chunks = {c["id"]: (doc, c) for doc in view["documents"] for c in doc["chunks"]}
    kb = library.read(folder / "binding.json")["kb"]
    database = Path(folder / "data/weknora.db").resolve()
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute(_QUERY, (expression, kb, limit * 4)).fetchall()
    db.close()
    found = []
    for chunk_id, document_id, text, score in rows:
        doc, chunk = chunks.get(chunk_id, (None, None))
        # Only chunks this edition lists for that document, with the same text.
        if doc is None or doc["id"] != document_id or chunk["content"] != text:
            continue
        found.append({"document": doc["id"], "name": doc["name"], "chunk": chunk_id,
                      "index": chunk["chunk_index"], "text": text, "score": score})
        if len(found) == limit:
            break
    return found


def wiki_page(case, ref):
    """The published wiki page named by its slug, its title or a link to it ([[title]], [[slug|label]], a
    percent-encoded slug): {slug, title, content, out_links, in_links}, or None."""
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("Invalid page")
    folder, view = _published(case)
    if folder is None:
        return None
    name = unquote(ref.strip())
    if name.startswith("[[") and name.endswith("]]"):
        name = name[2:-2].split("|", 1)[0].split("#", 1)[0].strip()
    pages = view["pages"]
    page = (next((p for p in pages if p.get("slug") == name), None)
            or next((p for p in pages if p.get("title") == name), None))
    if page is None:
        return None
    return {key: page.get(key) for key in ("slug", "title", "content", "out_links", "in_links")}
