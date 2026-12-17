"""Reader projection, review of drafts against sources, notes protection and exports."""
import base64
import hashlib
import json
import re

import pytest
from knowledge_fixtures import DRAFT, SECOND, edition

from app import paths as app_paths
from app.services.knowledge import evidence, library, materials, notes, offline, organize, paths, review, vault, wiki_links

HEAD = "edition-" + "c" * 12


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(app_paths, "DATA_DIR", (tmp_path / "data").resolve())
    root = paths.case_root("21")
    library.seed(root)
    view = edition(root, HEAD)
    library.activate(root, library.state(root), HEAD)
    return root, view


def test_ungrounded_draft_is_shown_only_as_source_excerpt(workspace):
    root, view = workspace
    library.check_citations(view)
    shown = review.project(view, root / HEAD)
    pages = {p["id"]: p for p in shown["pages"]}
    claim = pages["p-claim"]
    assert claim["pending"] and claim["excerpt"] and claim["risk"] == "result" and claim["riskText"] == "已到账"
    assert claim["draft"] == DRAFT and DRAFT not in claim["content"]
    assert "不能确认是否实际到账" in claim["content"] and SECOND[0] in claim["content"]
    assert not pages["p-guide"].get("pending") and pages["p-guide"]["content"].startswith("文件编号 QH-GD-11")
    assert pages["p-index"]["navigation"] and "[[claim|补充登记结论]]" in pages["p-index"]["content"]
    assert set(shown["_decision_keys"]) == {"p-claim"}

    # A recorded decision applies only to this exact page and source scope.
    decided = {**view, "resolutions": {"p-claim": shown["_decision_keys"]["p-claim"]}}
    assert next(p for p in review.project(decided, root / HEAD)["pages"] if p["id"] == "p-claim")["reviewed"]
    bumped = json.loads(json.dumps(decided))
    bumped["pages"][1]["version"] = 2
    assert next(p for p in review.project(bumped, root / HEAD)["pages"] if p["id"] == "p-claim")["pending"]


def test_project_masks_a_title_that_asserts_an_unsupported_result(workspace):
    root, view = workspace
    view["pages"][1]["title"] = "退款已到账"
    shown = review.project(view, root / HEAD)
    masked = next(p for p in shown["pages"] if p["id"] == "p-claim")
    assert masked["masked"] and masked["title"].startswith("待核条目 ") and masked["slug"].startswith("review/")
    assert "退款已到账" not in json.dumps(shown["graph"], ensure_ascii=False)


def test_citations_must_point_to_known_sources(workspace):
    _, view = workspace
    for refs, chunks in ((["doc-9-1|x"], []), (["doc-1-1|x"], ["chunk-2-1"]), (["doc-1-1|x"], ["missing"])):
        bad = json.loads(json.dumps(view))
        bad["pages"][0].update(source_refs=refs, chunk_refs=chunks)
        with pytest.raises(ValueError):
            library.check_citations(bad)


def test_risk_signals():
    source = SECOND[1].decode()
    assert review.risk("登记金额为人民币 8600.00 元，补件代码 YS-4826。", source) is None
    assert review.risk("退款已到账。", source) == "result"
    assert review.risk("登记金额为人民币 9600.00 元。", source) == "amount"
    assert review.risk("补件代码 YS-4827。", source) == "identifier"
    assert review.risk("材料存放在青禾档案库。", source) == "custody"
    assert review.risk("申请人必须到场。", source) == "qualification"
    assert review.risk("无法确认是否已到账。", source) is None


def test_evidence_helpers():
    from decimal import Decimal
    assert evidence.amounts_in_yuan("金额为人民币 8,600.00 元，另 1.2 万元，编号 2026") == {
        Decimal("8600.00"), Decimal("12000.0")}
    assert evidence.asserts_paid("款项已到账。") and not evidence.asserts_paid("不能确认是否已到账。")
    assert not evidence.asserts_paid("是否已到账？")
    assert evidence.CODE.findall("登记编号 QH-RX-739，原订单 QH-0071。") == ["QH-RX-739", "QH-0071"]


def _reply(doc, chunk):
    body = (f'<chunk chunk_id="{chunk["id"]}" knowledge_id="{chunk["knowledge_id"]}" chunk_index="0">'
            f'<content>{chunk["content"]}</content></chunk>')
    return json.dumps([{"type": "text", "text": body}], ensure_ascii=False)


def test_verified_answer_only_passes_claims_found_in_retrieved_originals(workspace):
    root, view = workspace
    folder, docs = root / HEAD, view["documents"]
    proof = [_reply(docs[1], docs[1]["chunks"][0])]
    question = "登记编号 QH-RX-739 的退款申请金额是多少？"
    answer, refs, held = evidence.verified_answer(
        folder, docs, proof, question, "《青禾补充登记.txt》记载登记金额为人民币 8600.00 元，补件代码 YS-4826。")
    assert not held and refs == ["doc-2-1"] and "8600.00" in answer
    for wrong, reason in (("登记金额为人民币 9600.00 元。", "amount_from_other_source"),
                          ("款项已到账。", "payment_not_proven"),
                          ("补件代码 YS-9999。", "unverified_identifier")):
        diagnostics = {}
        _, _, held = evidence.verified_answer(folder, docs, proof, question, wrong, diagnostics=diagnostics)
        assert held and diagnostics["guard_reason"] == reason
    diagnostics = {}
    evidence.verified_answer(folder, docs, [], question, "8600.00 元", diagnostics=diagnostics)
    assert diagnostics["guard_reason"] == "identifier_not_in_retrieved_chunks"
    # A reply that does not match the stored chunk text is not evidence.
    forged = [_reply(docs[1], {**docs[1]["chunks"][0], "content": "金额为人民币 1.00 元"})]
    assert evidence.matched_chunks(docs, forged) == []


def test_manual_notes_cannot_change_without_an_explicit_edit(workspace):
    _, view = workspace
    note = {"id": "n1", "slug": "synthesis/ft-1", "title": "笔记", "page_type": "synthesis", "version": 1,
            "status": "published", "content": "见 [[guide]]", "aliases": [], "source_refs": [], "chunk_refs": [],
            "out_links": ["guide"]}
    old = {**view, "pages": [*view["pages"], note], "note_ids": ["n1"], "resolutions": {"p-claim": "k"}}
    same = json.loads(json.dumps(old))
    del same["note_ids"], same["resolutions"]
    library.preserve_notes(old, same)
    assert same["note_ids"] == ["n1"] and same["resolutions"] == {"p-claim": "k"}
    for change in ({"content": "改写"}, {"version": 2}, {"source_refs": ["doc-1-1|x"]}):
        edited = json.loads(json.dumps(old))
        edited["pages"][-1].update(change)
        with pytest.raises(ValueError, match="Manual note"):
            library.preserve_notes(old, edited)
        library.preserve_notes(old, edited, except_id="n1")
    lost = {**old, "pages": view["pages"]}
    with pytest.raises(ValueError, match="Manual note"):
        library.preserve_notes(old, lost)
    clash = json.loads(json.dumps(old))
    clash["pages"].append({**view["pages"][0], "id": "p-other", "slug": "Guide"})
    with pytest.raises(ValueError, match="ambiguous"):
        library.preserve_notes(old, clash)


def test_note_fields_are_validated_once():
    assert notes.fields({"title": " 笔记 ", "content": "正文", "aliases": ["别名", "别名", " 笔记 "]}) == {
        "title": "笔记", "content": "正文", "aliases": ["别名"]}
    for bad in ({"title": "a[b]", "content": "x", "aliases": []}, {"title": "", "content": "x", "aliases": []},
                {"title": "t", "content": "x" * 24001, "aliases": []}, {"title": "t", "content": "x", "aliases": "a"}):
        with pytest.raises(ValueError):
            notes.fields(bad)


def test_note_drafts_and_organizer_preferences(workspace):
    root, view = workspace
    version = library.state(root)
    organize.save_draft(root, version, view, {"title": "草稿", "content": "x", "aliases": []})
    assert organize.draft(root, version) == {"title": "草稿", "content": "x", "aliases": [], "id": None,
                                             "version": None}
    with pytest.raises(ValueError):
        organize.save_draft(root, version, view, {"id": "p-guide", "version": 1, "title": "t", "content": "x",
                                                  "aliases": []})
    organize.save_draft(root, version, view, None)
    assert organize.draft(root, version) is None
    shown = organize.update(root, view["pages"], {"id": "p-guide", "action": "favorites", "on": True})
    assert shown["favorites"] == ["p-guide"]
    with pytest.raises(ValueError):
        organize.update(root, view["pages"], {"id": "gone", "action": "favorites", "on": True})
    shown = organize.reading(root, True)
    assert shown["model"] == "9b" and shown["choice"] is False
    with pytest.raises(ValueError):
        organize.reading(root, True, {"model": "4b"})


def test_wiki_links_without_code_need_no_helper(monkeypatch):
    monkeypatch.delenv("FUNDS_TRACE_NODE", raising=False)
    assert wiki_links.rewrite("见 [[a|甲]] 与 [[b]]", lambda m: "<" + m[1] + ">") == "见 <a|甲> 与 <b>"
    with pytest.raises(RuntimeError, match="FUNDS_TRACE_NODE"):
        wiki_links.links("`[[a]]` [[b]]")
    monkeypatch.setenv("FUNDS_TRACE_NODE", "node")
    with pytest.raises(RuntimeError, match="FUNDS_TRACE_NODE"):
        paths.node_command()


def test_vault_export_writes_only_source_excerpts_for_pending_pages(workspace):
    root, view = workspace
    shown = review.project(view, root / HEAD)
    folder = vault.export(root, 1, shown)
    manifest = json.loads((folder / "manifest.json").read_text("utf8"))
    exported = "\n".join(p.read_text("utf8") for p in folder.glob("*.md"))
    assert DRAFT not in exported and "待核。本页仅导出原文摘录" in exported
    assert set(manifest["types"]) == {"摘要.md", "目录.md"} and len(manifest["pages"]) == 3
    assert manifest["resolved"] == 2 and manifest["unlinked"] == 0
    for name, digest in manifest["pages"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest
    with pytest.raises(ValueError, match="verified reader projection"):
        vault.export(root, 1, view)


@pytest.fixture
def assets(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    folder = bundle / "static" / "knowledge"
    folder.mkdir(parents=True)
    marked = b"window.marked={parse:function(s){return s}};"
    files = {"marked.umd.js": marked, "MARKED-LICENSE": b"Synthetic marked license.",
             "reader.js": b"document.getElementById('reader').textContent='ok';</script>",
             "reader.css": b"main{color:CanvasText}", "inter.woff2": b"wOF2synthetic",
             "THIRD_PARTY_NOTICES.txt": b"Synthetic notices <b>."}
    for name, data in files.items():
        (folder / name).write_bytes(data)
    monkeypatch.setattr(app_paths, "BUNDLE_DIR", bundle)
    monkeypatch.setattr(offline, "MARKED_SHA256", hashlib.sha256(marked).hexdigest())
    return folder


def test_offline_export_is_self_contained(workspace, assets):
    root, view = workspace
    version = library.state(root)
    shown = review.project(view, root / HEAD)
    target = offline.export(root, version, shown, {"p-guide": ["退款"]})
    page = target.read_text("utf8")
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page)[1]
    assert policy.startswith("default-src 'none';") and "connect-src 'none'" in policy
    assert len(re.findall(r"'sha256-[A-Za-z0-9+/=]+'", policy)) == 2
    assert not re.search(r"https?://", page, re.I)
    assert "<\\/script" in page and "Synthetic notices &lt;b&gt;." in page
    snapshot = json.loads(re.search(r'<script id="snapshot" type="application/json">(.*?)</script>', page)[1])
    claim = next(p for p in snapshot["views"][0]["pages"] if p["id"] == "p-claim")
    assert "draft" not in claim and DRAFT not in page
    assert target.parent == root / "exports" and target.name.startswith("knowledge-v1-")


def test_offline_export_refuses_unverified_input(workspace, assets, monkeypatch):
    root, view = workspace
    version = library.state(root)
    with pytest.raises(ValueError, match="engine snapshot"):
        offline.export(root, version, view, {})
    shown = review.project(view, root / HEAD)
    with monkeypatch.context() as patch:
        patch.setattr(offline, "MAX_DATA", 1000)
        with pytest.raises(offline.SnapshotTooLarge):
            offline.export(root, version, shown, {})
    assert not list((root / "exports").glob("*.html"))
    (assets / "marked.umd.js").write_bytes(b"tampered")
    monkeypatch.setattr(offline, "MARKED_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="Digest mismatch"):
        offline.render([], {}, [])


def test_offline_export_bounds_image_previews(workspace, assets, monkeypatch):
    from io import BytesIO
    from PIL import Image
    root, view = workspace
    out = BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, "PNG")
    folder = root / HEAD
    digest = hashlib.sha256(out.getvalue()).hexdigest()
    materials.save_original(folder, digest, out.getvalue())
    image = {"id": "doc-img", "name": "回单.png", "sha256": digest, "bytes": len(out.getvalue()),
             "locations": [{"where": "图片 · 本机识别", "text": "回单"}], "scans": {"1": "回单"}}
    shown = review.project(view, folder)
    shown["documents"].append(image)
    sources = {}
    data = offline.projection(folder, shown, sources, previews=True)
    assert base64.b64decode(sources["doc-img"]["previews"][0]).startswith(b"\x89PNG")
    assert data["documents"][-1]["scans"] == {"1": True}
    monkeypatch.setattr(offline, "MAX_PREVIEWS", 10)
    with pytest.raises(offline.SnapshotTooLarge):
        offline.projection(folder, shown, {}, previews=True)
