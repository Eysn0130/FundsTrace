"""History previews must describe the edition that the desk will actually open."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
from original_fixtures import overwrite
from test_knowledge_service import Models, bind, kb, opened
from test_knowledge_wiki_edit import HEAD, change, desk, old_edition, post, publish, row

from app.services.knowledge import engine, library, paths, review, routes, service


def switch(client, bound, action, **fields):
    response = post(client, bound, action, **fields)
    assert response.status_code == 200, response.text
    return {**bound, **response.json()}


def reopen(client, request):
    client.service.close()
    fresh = service.KnowledgeService(client.service.engine, Models(), client.service.case_lookup)
    request.addfinalizer(fresh.close)
    app = FastAPI()
    routes.mount_entry(app)
    routes.attach(app, fresh)
    app.state.knowledge = fresh
    client = TestClient(app)
    return client, opened(client)[1]


def test_held_title_and_link_follow_the_target_edition_across_branches(desk, request):
    client, _, _, _ = desk
    folder = old_edition(desk)
    # An older writer accepted the title as well as the body. Keep a valid
    # binding to the native page, including its original (now unsafe) title.
    wrong = "合同001金额*900*元"
    saved = {}
    for path in (folder / "data/native.json", folder / "view.json"):
        view = engine.read(path)
        guide = view["pages"][0]
        guide["title"] = wrong
        if "change" in view:
            view["change"]["title"] = wrong
            view["page_edits"]["p-guide"]["base"] = review.page_base(guide, view)
        engine.write(path, view)
        saved[path] = path.read_bytes()

    client, old = reopen(client, request)
    masked = row(old)["title"]
    assert masked.startswith("待核：合同001金额100元") and row(old)["revision_held"]
    assert old["history"][-1]["change"]["title"] == masked
    assert wrong not in str(old)
    assert old["view"]["graph"]["edges"] == [{"source": "claim", "target": "Topic"}]
    assert not row(old)["out_links"] and not row(old, "other")["in_links"]

    before = switch(client, old, "rollback")
    assert row(before)["title"] == "清单摘要"
    assert before["restore_preview"]["change"]["title"] == masked
    assert before["restore_preview"]["edges"] == 1
    fork = publish(client, before, **change(before))
    assert fork["history"][-1]["change"]["title"] == "清单摘要"
    assert row(fork)["out_links"] == ["Topic"] and row(fork, "other")["in_links"] == ["guide"]
    assert fork["history"][-1]["edges"] == len(fork["view"]["graph"]["edges"]) == 2
    branch = fork["branches"][0]
    assert branch["title"] == masked and branch["edges"] == 1 and wrong not in str(fork)
    chosen = switch(client, fork, "branch", number=branch["number"])
    assert chosen["view"] == old["view"]
    assert post(client, fork, "rollback").status_code == 409
    other = chosen["branches"][0]
    assert other["title"] == "清单摘要" and other["edges"] == 2
    back = switch(client, chosen, "branch", number=other["number"])
    assert back["view"] == fork["view"] and back["branches"][0]["title"] == masked
    assert all(path.read_bytes() == content for path, content in saved.items())


def test_undo_and_sequential_restore_use_the_projected_graph(desk, request):
    client, window, _, _ = desk
    folder = old_edition(desk)
    saved = (folder / "view.json").read_bytes()
    old = bind(client, window, request=3).json()
    new = publish(client, old, **change(old, "合同002金额900元。参见 [[关联页]]"))
    assert [item["edges"] for item in new["history"]] == [1, 1, 2]
    assert "旧修订专词" not in str(new)
    undo = switch(client, new, "rollback", steps=2)
    client, cold = reopen(client, request)
    assert cold["restore_preview"] == undo["restore_preview"] == new["history"][1]
    first = switch(client, cold, "restore")
    assert first["view"] == old["view"] and not row(first, "other")["in_links"]
    assert first["restore_preview"] == new["history"][2]
    second = switch(client, first, "restore")
    assert second["view"] == new["view"] and row(second, "other")["in_links"] == ["guide"]
    assert not second["redo"] and not second.get("restore_preview")
    assert (folder / "view.json").read_bytes() == saved


def test_unverifiable_history_does_not_leak_raw_counts_or_block_intact_editions(desk):
    client, window, initial, _ = desk
    first = publish(client, initial, **change(initial))
    second = publish(client, first, **change(first, "无双链的修订"))
    root = paths.case_root("7")
    target = root / library.state(root)["lineage"][1]
    doc = first["view"]["documents"][0]
    overwrite(target / "originals" / doc["sha256"], b"damaged")
    current = bind(client, window, request=3).json()
    assert current["history"][1] == {"unavailable": True}
    assert current["view"] == second["view"]
    assert post(client, current, "rollback").status_code == 409
    assert library.state(root)["sequence"] == second["seq"]
    earlier = switch(client, current, "rollback", steps=2)
    assert earlier["view"] == initial["view"]
    assert earlier["restore_preview"] == {"unavailable": True}
    assert post(client, earlier, "restore").status_code == 409
    assert library.state(root)["sequence"] == earlier["seq"]


def test_unreadable_branch_is_refused_without_changing_the_current_edition(desk):
    client, window, initial, _ = desk
    first = publish(client, initial, **change(initial))
    root = paths.case_root("7")
    target = root / library.state(root)["head"]
    prev = switch(client, first, "rollback")
    fork = publish(client, prev, **change(prev, "另一版本"))
    number = fork["branches"][0]["number"]
    overwrite(target / "originals" / first["view"]["documents"][0]["sha256"], b"damaged")
    current = bind(client, window, request=3).json()
    assert current["branches"] == [{"number": number, "unavailable": True}]
    assert post(client, current, "branch", number=number).status_code == 409
    assert bind(client, window, request=4).json()["view"] == fork["view"]


def test_hidden_page_and_cached_edges_do_not_reappear_on_restore_from_empty(desk):
    client, window, _, raw = desk
    folder = paths.case_root("7") / HEAD
    raw["pages"][-1]["status"] = "draft"
    raw.update(desk_edges=1, change=dict(kind="edit", id="other", version=1, title="未发布的旧标题"))
    for name in ("view.json", "data/native.json"):
        engine.write(folder / name, raw)
    current = bind(client, window, request=3).json()
    summary = current["history"][0]
    assert "无法核验" in summary["change"]["title"] and "未发布的旧标题" not in str(current)
    assert summary["pages"] == 3 and summary["edges"] == current["view"]["desk_edges"] == 0
    empty = switch(client, current, "rollback")
    assert empty["history"] == [] and empty["restore_preview"] == summary
    restored = switch(client, empty, "restore")
    assert restored["view"] == current["view"] and not restored["view"]["graph"]["edges"]
