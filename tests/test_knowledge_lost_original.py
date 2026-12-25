"""One missing or damaged original withholds its own document and pages only, until the same file is supplied again."""
import json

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

    assert prepare("说明。\n\n" + shown) == "说明。\n\n" + text
    # A link made while the original is lost keeps no word of the reader's notice either.
    assert "待补原件" not in prepare(shown + f"[[{row(now, 'other')['title']}]]")


def test_an_amount_never_moves_to_another_link(desk):
    client, window, intact, _ = desk
    root = paths.case_root("7")
    path = root / library.state(root)["head"] / "view.json"
    view = engine.read(path)
    first = "首期退款 1,000 元，\n见 [[Topic|人民币 500.00 元]]。尾期退款，另见 [[Topic|人民币 900.00 元]]。"
    last = "- 甲 [[Topic|人民币 1.00 元]]\n- 甲 [[Topic|人民币 2.00 元]]"
    view["pages"].append(page("n1", "synthesis/ft-1", "我的笔记", "synthesis", first + "\n\n" + last))
    view["note_ids"] = ["n1"]
    view["graph"]["nodes"].append({"slug": "synthesis/ft-1"})
    engine.write(path, view)
    damage_original(path_of(intact, 1), "missing")
    now = bind(client, window, request=3).json()
    shown = row(now, "n1")["content"]
    one, two = shown.split("\n\n")
    link = one[one.index("[["):one.index("]]") + 2]
    assert "人民币" not in shown and shown.count(link) == 4

    def prepare(content):
        return notes.prepare(root, library.state(root), dict(id="n1", version=1, title="我的笔记", aliases=[], content=content))["content"]

    assert prepare(two) == last
    assert prepare(two + "\n\n" + one) == last + "\n\n" + first
    assert prepare("补充。\n\n" + shown + "\n\n再补充。") == "补充。\n\n" + first + "\n\n" + last + "\n\n再补充。"
    # In a paragraph that changed, which of them a link was cannot be told: nothing is guessed.
    for content in (one.replace("首期", "尾期").replace("1,000", "2,000"), "首期退款，另见" + one.split("另见")[1],
                    "首期退款 1,000 元，\n另见" + one.split("另见")[1], two.split("\n")[1], "合计 " + link, shown + "\n\n合计 " + link):
        with pytest.raises(ValueError, match="先补回原件"):
            prepare(content)
    # The user can always say it anew.
    assert prepare(two.split("\n")[1].replace(row(now, "other")["title"], "第二笔")) == "- 甲 [[Topic|第二笔]]"


def test_adding_the_lost_file_again_points_to_its_document(desk):
    client, window, intact, _ = desk
    damage_original(path_of(intact, 1), "missing")
    now = bind(client, window, request=3).json()
    plan = client.post(P + "/plan", data={"case": "7", "session": now["session"], "seq": now["seq"]},
                       files=[("documents", (SECOND[0], SECOND[1]))])
    assert "补回原件" in plan.json()["items"][0]["error"]
