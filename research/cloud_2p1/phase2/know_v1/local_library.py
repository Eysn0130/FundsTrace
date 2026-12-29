"""Real product case library and keyword lookup on a synthetic local edition.

No embedded question-answer pairs or model service. The actual WeKnora engine is
not started here. The declared SQLite/FTS fixture uses its published table format.
"""
from contextlib import closing, contextmanager
import re
import sqlite3
import tempfile
from pathlib import Path

from app import paths as app_paths
from app.main import app
from app.services import knowledge
from app.services.knowledge import desktop, library, lookup, materials, paths
from app.services.knowledge.service import KnowledgeService

from .. import composition
from ..engine import require
from ..fresh import ROOT, digest

RAIL_SHA = "0b0db0b5f2a01cbd04f61c224f69c8b02000f77e80eb30a2f8f68896845a2fbf"
KB = "synthetic-review-1"
TEXTS = {
    "direction": ("对账金额与方向", "账面发生额须核对单位，试算值与账面值可能仅在末行不同。核对原列号、全列、逐账户逐币种的期初期末变化和时间顺序，保留无法解释的冲突。"),
    "issuer": ("同笔收付核查", "同额或时间接近不能确认为同笔。核对双方原格、跨簿键签发范围、通道、撤销和全部同额竞争。账簿本地编号不等于跨簿键。"),
    "window": ("混合资金区间", "去向核查须回看前笔余额和全部同币种出账。各笔上限不可相加。核对同一版本的时间窗、逐笔余额与联合可行区间。"),
}


@contextmanager
def session(folder):
    """Only bind in a private disposable app. Use the original rail source's window slot."""
    composition.controlled()
    composition.check(folder)
    require(knowledge.ENTRY_OPEN and app_paths.DATA_DIR == folder/"data", "unauthorized library")
    instance = getattr(app.state, "knowledge", None)
    owned = instance is None
    if owned:
        check = desktop.EngineCheck(None, paths.knowledge_root()/"engine-verified.json")
        instance = KnowledgeService(check.folder, desktop.ProductModels(app, check), desktop._case)
    try:
        require(lookup.owners[paths.knowledge_root()] is instance, "foreign owner")
        entry = (ROOT/"frontend/knowledge/rail.mjs").read_bytes()
        require(digest(entry) == RAIL_SHA, "changed window binding")
        # The seat is obtained from the actual host. No UI is executed. The
        # compiled desktop bundle is absent on Linux. Stage the exact entry
        # source under the expected asset name just for open_page.
        bundle = Path(tempfile.mkdtemp(dir=folder, prefix="rail-"))
        asset = bundle/"static/knowledge/rail.js"
        asset.parent.mkdir(parents=True)
        with asset.open("xb") as file:
            file.write(entry)
        prior = app_paths.BUNDLE_DIR
        try:
            app_paths.BUNDLE_DIR = bundle
            page = instance.open_page()
        finally:
            app_paths.BUNDLE_DIR = prior
        prefix, suffix = entry.decode().split("__FTKB_WINDOW__")
        window = page[len(prefix):len(page)-len(suffix)]
        require(re.fullmatch("[a-f0-9]{32}", window) and page == prefix+window+suffix, "window unavailable")
        sequence = 0

        def select(case):
            nonlocal sequence
            sequence += 1
            outcome = instance.bind(dict(window=window, generation=0, request=sequence,
                                         case=str(case), scope="case", background=True))
            require(outcome["allowed"] and instance.valid() and instance.root == paths.case_root(case),
                    "no authority for case")
            return lookup.bind(case)

        yield select
    finally:
        if owned:
            instance.close()


def index(folder, doc):
    """Same FTS5 schema and Han bigrams as the product's offline edition reader."""
    database = folder/"data/weknora.db"
    database.parent.mkdir()
    with closing(sqlite3.connect(database)) as c, c:
        c.execute("""CREATE TABLE lite_embeddings (id INTEGER PRIMARY KEY, source_id TEXT, source_type INTEGER,
                   chunk_id TEXT, knowledge_id TEXT, knowledge_base_id TEXT, tag_id TEXT,
                   content TEXT, is_enabled INTEGER)""")
        c.execute("""CREATE VIRTUAL TABLE lite_embeddings_fts USING fts5(
                    content,source_id,chunk_id,knowledge_id,knowledge_base_id,
                    content='',contentless_delete=1,tokenize='unicode61')""")
        for rowid, chunk in enumerate(doc["chunks"], 1):
            text = doc["name"]+"\n"+chunk["content"]
            identity = [chunk["id"],chunk["id"],doc["id"],KB]
            c.execute("INSERT INTO lite_embeddings VALUES (?,?,0,?,?,?,'',?,1)", [rowid,*identity,text])
            c.execute("INSERT INTO lite_embeddings_fts(rowid,content,source_id,chunk_id,knowledge_id,"
                      "knowledge_base_id) VALUES (?,?,?,?,?,?)",
                      [rowid," ".join(lookup._bigrams(text)),*identity])
    library.check_database(folder)


def publish(case, kind):
    """One controlled edition, no arbitrary text input or external source."""
    composition.controlled()
    grant = lookup.bind(case)
    require(grant and grant.root == paths.case_root(case) and kind in TEXTS, "library mismatch")
    with grant.publication_lock:
        require(lookup.bind(case) == grant, "stale edition")
        title, text = TEXTS[kind]
        raw = text.encode()
        name = title+".txt"
        materials.validate(name, raw)
        head = "edition-"+digest(raw)[:12]
        base = library.state(grant.root)
        folder = grant.root/head
        folder.mkdir(mode=0o700)
        materials.save_original(folder, digest(raw), raw)
        doc = dict(id="reference", name=name, sha256=digest(raw),
                   chunks=[dict(id="rule",knowledge_id="reference",chunk_index=0,content=text)])
        require(materials.read_original(folder, doc) == raw, "missing knowledge source")
        page = dict(id=kind, slug=kind, title=title, content=text, out_links=[], in_links=[],
                    page_type="summary", status="published", source_refs=["reference"])
        library.write(folder/"binding.json", dict(kb=KB))
        library.write(folder/"view.json", dict(documents=[doc],pages=[page],graph=dict(nodes=[],edges=[])))
        index(folder, doc)
        library.activate(grant.root, base, head)
        current = lookup.bind(case)
        require(current.head == head and current.sequence == grant.sequence+1, "wrong publication")
        verify(case, kind, current)
        return current


def verify(case, kind, grant):
    """Do not rely on a wiki title or search result as financial evidence."""
    require(grant == lookup.bind(case) and grant and grant.head, "wrong publication")
    title, text = TEXTS[kind]
    folder = grant.root/grant.head
    doc, = library.snapshot(grant.root, grant.head)["documents"]
    chunk, = doc["chunks"]
    require(materials.read_original(folder, doc) == text.encode() == chunk["content"].encode(), "edited source")
    hit, = lookup.search(case, title, binding=grant, for_review=True)
    page = lookup.wiki_page(case, title, binding=grant)
    # For a risk-marked draft (notably amount claims) the reader must
    # return exactly its labeled source excerpt, never the draft.
    from app.services.knowledge import review
    snapshot = library.snapshot(grant.root, grant.head)
    only, = review.project(snapshot, folder, allow_helper=False)["pages"]
    expected = text
    if only.get("excerpt"):
        require(only["risk"] and only["pending"] and not only["reviewed"] and
                only["anchors"] == {"reference":[0]}, "wrong source span")
        expected = f"## {doc['name']}　原文 · 第 1 至 1 行\n\n{text}"
    require(hit["text"] == text and hit["document"] == doc["id"] and hit["chunk"] == chunk["id"]
            and hit["pages"] == [title] and page and page["title"] == title and
            page["slug"] == kind and page["content"] == only["content"] == expected and
            lookup.bind(case) == grant, "different knowledge")
    return digest(text.encode())
