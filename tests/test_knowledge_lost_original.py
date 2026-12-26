"""One missing or damaged original withholds its own document and pages only, until the same file is supplied again."""
import json
import re

import pytest
from knowledge_fixtures import SECOND, damage_original, page
from test_knowledge_history_preview import switch
from test_knowledge_service import P, bind, kb
from test_knowledge_wiki_edit import change, desk, post, publish, row

from app.services.knowledge import engine, library, lookup, materials, notes, offline, paths


def path_of(bound, number, head=None):
    root = paths.case_root("7")
    return root / (head or library.state(root)["head"]) / "originals" / bound["view"]["documents"][number]["sha256"]


def supply(client, bound, ident, data, name="原件.txt"):
    return client.post(P + "/supply", data={"case": "7", "scope": "case", "session": bound["session"], "seq": bound["seq"],
                                            "page_binding": bound["page_binding"], "id": ident}, files={"document": (name, data)})


@pytest.mark.parametrize("mode", ["missing", "missing_changed"])
def test_only_the_document_and_its_pages_are_withheld(desk, mode):
    client, window, intact, _ = desk
    root = paths.case_root("7")
    saved = (root / library.state(root)["head"] / "view.json").read_bytes()
    damage_original(path_of(intact, 1), mode)
    now = bind(client, window, request=3)
    assert now.status_code == 200, now.text
    now = now.json()

    guide, claim, other, index = (row(now, key) for key in ("p-guide", "p-claim", "other", "p-index"))
    assert guide == row(intact, "p-guide")
    first, second = now["view"]["documents"]
    assert first == intact["view"]["documents"][0]
    assert second["unavailable"] and second["name"] == SECOND[0] and not second["locations"] and not second["chunks"]
    for page in (claim, other):
        assert page["risk"] == "source" and page["pending"] and page["masked"] and not page.get("editable")
        assert page["source_refs"] == [second["id"]] and "draft" not in page
    assert {claim["title"], other["title"]} == {f"待补原件：{SECOND[0]}", f"待补原件：{SECOND[0]}（2）"}
    assert guide["title"] in index["content"] and claim["title"] in index["content"]
    # No word of what nobody can check now: not from the document, the draft made of it, its title or its address.
    text = json.dumps(now["view"], ensure_ascii=False)
    for block in intact["view"]["documents"][1]["locations"]:
        assert block["text"] not in text
    assert row(intact, "other")["title"] not in text and "整理说明" not in text and '"Topic"' not in text

    base = dict(case="7", seq=now["seq"], scope="case", session=now["session"], page_binding=now["page_binding"])
    assert client.post(P + "/source", json={**base, "id": first["id"]}).status_code == 200
    assert client.post(P + "/source", json={**base, "id": second["id"]}).status_code == 409
    reader = offline.projection(root / library.state(root)["head"], now["view"], sources := {}, previews=True)
    assert reader["documents"][1]["unavailable"] and sources[second["id"]]["blocks"] == []
    assert post(client, now, "export").status_code == 200

    # The stored edition is as it was, so the same bytes bring everything back.
    wrong = supply(client, now, second["id"], SECOND[1] + b" ")
    assert wrong.status_code == 400 and SECOND[0] in wrong.json()["detail"]
    assert supply(client, now, "unknown", SECOND[1]).status_code == 404
    restored = supply(client, now, second["id"], SECOND[1])
    assert restored.status_code == 200, restored.text
    assert restored.json()["manifest"]["view"] == intact["view"]
    assert (root / library.state(root)["head"] / "view.json").read_bytes() == saved
    assert path_of(intact, 1).read_bytes() == SECOND[1]
    assert supply(client, {**now, "session": "stale"}, second["id"], SECOND[1]).status_code == 409


def test_work_goes_on_and_every_edition_gets_the_original_back(desk):
    client, window, intact, _ = desk
    root = paths.case_root("7")
    damage_original(path_of(intact, 1), "missing")
    before = bind(client, window, request=3).json()
    edited = publish(client, before, **change(before, "补充整理顺序。"))
    assert row(edited)["edited"] and row(edited, "p-claim")["risk"] == "source"
    assert edited["history"][0] == {"unavailable": True}
    # An edition without all its originals is never returned to.
    assert post(client, edited, "rollback").status_code == 409

    done = supply(client, edited, edited["view"]["documents"][1]["id"], SECOND[1]).json()["manifest"]
    assert not any(d.get("unavailable") for d in done["view"]["documents"])
    assert row({"view": done["view"]}, "p-claim") == row(intact, "p-claim")
    for head in library.state(root)["lineage"]:
        assert path_of(intact, 1, head).read_bytes() == SECOND[1]
    back = switch(client, {**edited, **done}, "rollback")
    assert back["view"] == intact["view"]


def test_an_original_lost_during_a_change_still_stops_it(desk, monkeypatch):
    _, _, intact, _ = desk
    root = paths.case_root("7")
    head = library.state(root)["head"]
    view = library.snapshot(root, head)
    damage_original(path_of(intact, 1), "missing")
    assert materials.lost(root / head, view["documents"]) == {view["documents"][1]["id"]}
    with pytest.raises(materials.SourceUnavailable):
        library.verify_candidate(root, head, view, engine=None)
    library.verify_candidate(root, head, view, engine=None, missing={view["documents"][1]["id"]})


def test_a_damaged_copy_is_replaced_whole(tmp_path):
    from hashlib import sha256
    digest = sha256(b"SYN").hexdigest()
    materials.save_original(tmp_path, digest, b"SYN")
    (tmp_path / "originals" / digest).write_bytes(b"damaged")
    materials.save_original(tmp_path, digest, b"SYN")
    assert [p.name for p in (tmp_path / "originals").iterdir()] == [digest]
    with pytest.raises(ValueError):
        materials.save_original(tmp_path, digest, b"other")


def test_the_review_and_the_canvas_never_get_its_text(tmp_path, monkeypatch):
    from app.services import canvas_library
    from test_knowledge_lookup import _edition
    folder = _edition(tmp_path, monkeypatch)
    doc = library.read(folder / "view.json")["documents"][0]
    (folder / "originals" / doc["sha256"]).unlink()
    [hit] = lookup.search("7", "预付款")
    assert hit["unavailable"] and hit["text"] == ""
    with pytest.raises(lookup.Unavailable):
        lookup.search("7", "预付款", for_review=True)
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "pre-payment")
    # The other document of the same case is found as before.
    assert lookup.search("7", "A股账户", for_review=True)[0]["document"] == "doc-b"
    registered = canvas_library.documents("7").all
    assert [bool(clauses) for _, clauses in registered] == [False, True]
    assert "已损坏或缺失" in canvas_library._unread(canvas_library._gone(doc for doc, _ in registered))


def test_an_edited_page_keeps_the_words_of_its_links(desk):
    client, window, intact, _ = desk
    linked = publish(client, intact, **change(intact, "整理。参见 [[关联页]]，又见 [[关联页|这一页]]。"))
    before = row(linked)["content"]
    assert "|关联页]]" in before and "|这一页]]" in before
    for head in library.state(paths.case_root("7"))["lineage"]:
        damage_original(path_of(intact, 1, head), "missing")
    now = bind(client, window, request=3).json()
    shown = row(now)["content"]
    assert "关联页" not in shown and "|这一页]]" in shown
    # Nothing but the reader's own words differs, so there is nothing to save.
    assert post(client, now, "note", **change(now, shown)).status_code == 400
    edited = publish(client, now, **change(now, shown.replace("整理", "整理补充")))
    done = supply(client, edited, edited["view"]["documents"][1]["id"], SECOND[1]).json()["manifest"]
    assert row({"view": done["view"]})["content"] == before.replace("整理", "整理补充")
    assert not row({"view": done["view"]}).get("revision_held")


def test_a_note_keeps_the_words_of_its_links(desk):
    client, window, intact, _ = desk
    root = paths.case_root("7")
    path = root / library.state(root)["head"] / "view.json"
    view = engine.read(path)
    text = "先看 [[Topic|关联页]]，再看 [[claim]]，另见 [[Topic|退款情况]]。"
    view["pages"].append(page("n1", "synthesis/ft-1", "我的笔记", "synthesis", text))
    view["note_ids"] = ["n1"]
    view["graph"]["nodes"].append({"slug": "synthesis/ft-1"})
    engine.write(path, view)
    damage_original(path_of(intact, 1), "missing")
    now = bind(client, window, request=3).json()
    shown = row(now, "n1")["content"]
    assert "待补原件" in shown

    def prepare(content):
        return notes.prepare(root, library.state(root), dict(id="n1", version=1, title="我的笔记", aliases=[], content=content))["content"]

    assert prepare("说明。" + shown) == "说明。" + text.replace("[[claim]]", f"[[claim|{row(intact, 'p-claim')['title']}]]")
    # A link made while the original is lost keeps no word of the reader's notice either.
    assert "待补原件" not in prepare(shown + f"[[{row(now, 'other')['title']}]]")


def test_an_amount_never_moves_to_another_link(desk):
    client, window, intact, _ = desk
    root = paths.case_root("7")
    path = root / library.state(root)["head"] / "view.json"
    view = engine.read(path)
    first, last = "[[Topic|人民币 500.00 元]]", "[[Topic|人民币 900.00 元]]"
    text = f"# 首期\n见 {first}\n\n见 {last}，标题是 [[Topic|关联页]]。"
    view["pages"].append(page("n1", "synthesis/ft-1", "我的笔记", "synthesis", text))
    view["note_ids"] = ["n1"]
    view["graph"]["nodes"].append({"slug": "synthesis/ft-1"})
    engine.write(path, view)
    damage_original(path_of(intact, 1), "missing")
    now = bind(client, window, request=3).json()
    shown = row(now, "n1")["content"]
    one, two, plain = re.findall(r"\[\[.+?\]\]", shown)
    assert "人民币" not in shown and "关联页" not in shown and len({one, two, plain}) == 3

    def prepare(content):
        return notes.prepare(root, library.state(root), dict(id="n1", version=1, title="我的笔记", aliases=[], content=content))["content"]

    assert prepare(shown + "补充") == text + "补充"
    # However the text around them changes, each link is the one it was.
    assert prepare(shown.replace("# 首期\n", "# 首期\n\n")) == text.replace("# 首期\n", "# 首期\n\n")
    assert prepare(f"见 {two}") == f"见 {last}"
    assert prepare(f"尾期 {two}，首期 {one}，又 {two}") == f"尾期 {last}，首期 {first}，又 {last}"
    assert prepare(f"新 {plain}") == "新 [[Topic|关联页]]"
    # In another note it still is that link, or none.
    assert notes.prepare(root, library.state(root), dict(title="另存", aliases=[], content=one))["content"] == first
    with pytest.raises(ValueError, match="无法核对"):
        prepare(one.replace("原显示文字 ", "原显示文字 0"))
    # Words around the notice are neither dropped nor allowed to replace the hidden label.
    for label in ("见" + one.partition("|")[2][:-2], "《" + one.partition("|")[2][:-2] + "》",
                  plain.partition("|")[2][:-2] + "的合同"):
        with pytest.raises(ValueError, match="无法核对"):
            prepare(one.partition("|")[0] + "|" + label + "]]")
    # A draft kept until the original is back is not saved with the reader's notice in it.
    assert supply(client, now, now["view"]["documents"][1]["id"], SECOND[1]).status_code == 200
    with pytest.raises(ValueError):
        prepare(shown)
    with pytest.raises(ValueError, match="无法核对"):
        prepare("见 [[Topic|" + one.partition("|")[2])


def test_a_label_in_a_table_is_hidden_and_a_bracketed_title_stays_whole(desk):
    client, window, intact, _ = desk
    root = paths.case_root("7")
    path = root / library.state(root)["head"] / "view.json"
    view = engine.read(path)
    next(p for p in view["pages"] if p["id"] == "other")["title"] = "关联[附件]页"
    text = "| 期 | 款 |\n| --- | --- |\n| 首 | [[Topic\\|人民币 500.00 元]] |\n\n[[Topic]]"
    view["pages"].append(page("n1", "synthesis/ft-1", "我的笔记", "synthesis", text))
    view["note_ids"] = ["n1"]
    view["graph"]["nodes"].append({"slug": "synthesis/ft-1"})
    engine.write(path, view)
    damage_original(path_of(intact, 1), "missing")
    shown = row(bind(client, window, request=3).json(), "n1")["content"]
    assert "500" not in shown and "附件" not in shown and "\\|待补原件" in shown
    saved = notes.prepare(root, library.state(root), dict(id="n1", version=1, title="我的笔记", aliases=[], content=shown + "。"))
    assert saved["content"].endswith("[[Topic|关联［附件］页]]。") and "人民币 500.00 元]] |" in saved["content"]


def test_adding_the_lost_file_again_points_to_its_document(desk):
    client, window, intact, _ = desk
    damage_original(path_of(intact, 1), "missing")
    now = bind(client, window, request=3).json()
    plan = client.post(P + "/plan", data={"case": "7", "session": now["session"], "seq": now["seq"]},
                       files=[("documents", (SECOND[0], SECOND[1]))])
    assert "补回原件" in plan.json()["items"][0]["error"]


def test_a_page_may_have_a_title_like_the_notice(desk):
    client, window, intact, _ = desk
    root = paths.case_root("7")
    path = root / library.state(root)["head"] / "view.json"
    view = engine.read(path)
    for number, title in enumerate(("待补原件：甲公司合同", f"待补原件：{SECOND[0]}", "说明（原显示文字 不清）"), 1):
        view["pages"].append(page(f"n{number}", f"synthesis/ft-{number}", title, "synthesis", "合成。"))
        view["graph"]["nodes"].append({"slug": f"synthesis/ft-{number}"})
    view["note_ids"] = ["n1", "n2", "n3"]
    engine.write(path, view)
    text = f"见 [[待补原件：甲公司合同]] 和 [[待补原件：{SECOND[0]}]]"

    def prepare(content):
        return notes.prepare(root, library.state(root), dict(title="另存", aliases=[], content=content))["content"]

    saved = prepare(text)
    assert saved == f"见 [[synthesis/ft-1|待补原件：甲公司合同]] 和 [[synthesis/ft-2|待补原件：{SECOND[0]}]]"
    assert prepare(saved) == saved
    mark = prepare("[[说明（原显示文字 不清）]]")
    # Renamed since: the label it was given stays the user's own.
    view["pages"][-1].update(title="改名", content=mark + saved)
    view["pages"][-2]["title"] = "也改名"
    engine.write(path, view)
    assert prepare(mark + saved) == mark + saved
