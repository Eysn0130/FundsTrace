"""One missing or damaged original withholds its own document and pages only, until the same file is supplied again."""
import json

import pytest
from knowledge_fixtures import FIRST, SECOND, damage_original
from test_knowledge_history_preview import switch
from test_knowledge_service import P, bind, kb
from test_knowledge_wiki_edit import change, desk, post, publish, row

from app.services.knowledge import engine, library, lookup, materials, offline, paths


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
    assert "已损坏或缺失" in canvas_library._quoted(*registered[0])
