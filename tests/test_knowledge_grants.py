"""A page can lose authority without changing the case, edition or running publication."""
import threading
import time

import pytest

from app.services.knowledge import library, lookup, paths, service
from test_knowledge_service import P, bind, home_ticket, kb, opened, plan, wait
from test_knowledge_wiki_edit import change, desk, post, publish, row


def test_old_grant_and_requests_fail_even_on_the_same_edition(desk):
    client, window, old, _ = desk
    grant = lookup.bind("7")
    ticket = home_ticket(client, "b" * 36)
    assert lookup.wiki_page("7", "guide", binding=grant)
    current = bind(client, window, request=3).json()
    assert current["seq"] == old["seq"] == 1
    assert current["page_binding"] != old["page_binding"]
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide", binding=grant)
    assert lookup.wiki_page("7", "guide", binding=lookup.bind("7"))
    for op in ("start", "status", "cancel"):
        assert client.post(P + "/home", json={**ticket, "op": op},
                           headers={"x-ftkb-owner": "desktop-main"}).json() == {"text": service.STALE_QUESTION}
    for retired in (old, {**current, "page_binding": old["page_binding"]}):
        for action, data in (
            ("source", dict(id="doc-1-1")), ("usage", {}), ("versions", dict(id="p-guide")),
            ("organize", dict(action="saved", query="过期", on=True)), ("export", {}),
            ("draft", dict(request=3, stamp=1, draft=change(current))),
            ("review", dict(id="p-claim", resolved=True)), ("note", change(current)), ("rollback", {}),
        ):
            assert post(client, retired, action, **data).status_code == 409, action
    refused = client.post(P + "/rollback", json={"case": "7", "session": old["session"], "seq": 1})
    assert refused.status_code == 409 and refused.headers["X-FTKB-Binding"] == "expired"
    assert post(client, current, "rollback", scope="general").status_code == 409
    assert post(client, current, "rollback", seq=True).status_code == 409
    assert library.state(paths.case_root("7"))["sequence"] == 1
    assert not client.service.task["busy"]
    assert post(client, current, "source", id="doc-1-1").status_code == 200
    assert post(client, current, "organize", action="saved", query="新请求", on=True).json()["saved"] == ["新请求"]
    assert post(client, current, "rollback").json()["seq"] == 2


def test_rebinding_during_wiki_read_discards_the_result(desk, monkeypatch):
    client, window, _, _ = desk
    grant = lookup.bind("7")
    snapshot = library.snapshot

    def read(*args):
        view = snapshot(*args)
        monkeypatch.setattr(library, "snapshot", snapshot)
        assert bind(client, window, request=3).json()["allowed"]
        return view

    monkeypatch.setattr(library, "snapshot", read)
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide", binding=grant)
    assert lookup.wiki_page("7", "guide", binding=lookup.bind("7"))


def test_rebinding_invalidates_version_actions_and_old_page_restore(desk):
    client, window, original, _ = desk
    edited = publish(client, original, **change(original))
    undo = {**edited, **post(client, edited, "rollback").json()}
    current = bind(client, window, request=3).json()
    assert post(client, undo, "restore").status_code == 409
    assert post(client, current, "restore", page_binding=undo["page_binding"]).status_code == 409
    restored = {**current, **post(client, current, "restore").json()}
    assert row(restored) == row(edited)
    assert post(client, restored, "rollback", steps=1).status_code == 200
    fork = publish(client, bind(client, window, request=4).json(), **change(original, "分支内容"))
    number = fork["branches"][0]["number"]
    fresh = bind(client, window, request=5).json()
    assert post(client, fork, "branch", number=number).status_code == 409
    switched = {**fresh, **post(client, fresh, "branch", number=number).json()}
    assert row(switched) == row(edited)
    current = bind(client, window, request=6).json()
    restore = dict(wiki=True, id="p-guide", version=2, restore=1)
    assert post(client, switched, "note", **restore).status_code == 409
    assert row(publish(client, current, **restore))["content"] == row(original)["content"]


def test_session_only_preview_and_window_settings_cannot_follow_a_rebind(kb):
    window, old = opened(kb)
    current = bind(kb, window, request=2).json()
    assert plan(kb, old).status_code == 409
    assert plan(kb, current).status_code == 200
    settings = dict(case="7", window=window, patch={"font": 18})
    assert kb.post(P + "/reading", json={**settings, "page_binding": old["page_binding"]}).status_code == 409
    assert kb.post(P + "/reading", json={**settings, "page_binding": current["page_binding"]}).json()["font"] == 18


def test_preview_finishing_after_rebind_cannot_replace_the_new_page_ticket(kb, monkeypatch):
    window, old = opened(kb)
    inspect = service.intake.inspect
    current = {}

    def rebind(*args):
        preview = inspect(*args)
        current.update(bind(kb, window, request=2).json())
        return preview

    with monkeypatch.context() as patch:
        patch.setattr(service.intake, "inspect", rebind)
        assert plan(kb, old).status_code == 409
    ticket = plan(kb, current).json()["ticket"]
    assert post(kb, old, "discard-plan", ticket=ticket).status_code == 409
    assert kb.service.staging["ticket"] == ticket
    assert post(kb, current, "discard-plan", ticket=ticket).status_code == 200
    assert not kb.service.staging


def test_failed_rebind_grants_neither_page_nor_agent_access(desk, monkeypatch):
    client, window, old, _ = desk
    ticket = home_ticket(client, "c" * 36)
    with monkeypatch.context() as patch:
        def unreadable(*args, **kwargs):
            raise ValueError("synthetic unreadable edition")

        patch.setattr(service.review, "project", unreadable)
        assert bind(client, window, request=3).status_code == 409
    with pytest.raises(lookup.Unavailable):
        lookup.bind("7")
    assert post(client, old, "status").status_code == 409
    assert not client.post(P + "/home", json={**ticket, "op": "catalog"},
                           headers={"x-ftkb-owner": "desktop-main"}).json()["enabled"]
    assert bind(client, window, request=4).json()["allowed"]
    assert lookup.wiki_page("7", "guide", binding=lookup.bind("7"))


@pytest.mark.parametrize("switch", ["same", "away", "roundtrip", "recreated"])
def test_submitted_revision_settles_only_in_its_original_case(desk, monkeypatch, switch):
    client, window, old, _ = desk
    spawn = service.spawn_worker
    release = threading.Event()

    def delayed(payload):
        assert release.wait(20)
        return spawn(payload)

    monkeypatch.setattr(service, "spawn_worker", delayed)
    assert post(client, old, "note", **change(old)).json() == {"started": True}
    try:
        run = post(client, old, "status").json()["run"]
        if switch != "same":
            other = bind(client, window, "8", generation=1, request=3).json()
            assert other["allowed"] and other["seq"] == 0
            status = post(client, other, "status", case="8").json()
            assert "run" not in status and "change" not in status
            assert post(client, other, "cancel", case="8", run=run).status_code == 409
            with pytest.raises(RuntimeError):
                library.own(paths.case_root("7")).close()
        if switch == "recreated":
            client.cases["7"] = "2026-12-20T11:00:00"
        if switch in ("same", "roundtrip"):
            current = bind(client, window, generation=2 if switch == "roundtrip" else 0, request=4).json()
            assert post(client, current, "status").json()["run"] == run
        assert post(client, old, "status").status_code == 409
        assert post(client, old, "cancel", run=run).status_code == 409
    finally:
        release.set()
    if switch in ("away", "recreated"):
        for _ in range(200):
            if not post(client, other, "status", case="8").json()["busy"]:
                break
            time.sleep(0.05)
        else:
            pytest.fail("The original publication did not settle")
        library.own(paths.case_root("7")).close()
    else:
        assert wait(client, current, lambda task: not task["busy"])["event"] == "published"
    if switch != "same":
        assert library.state(paths.case_root("8"))["sequence"] == 0
    if switch == "recreated":
        assert library.state(paths.case_root("7"))["sequence"] == 1
        assert bind(client, window, generation=3, request=5).status_code == 409
        return
    recovered = bind(client, window, generation=3, request=5).json()
    assert recovered["seq"] == 2 and row(recovered)["version"] == 2
    assert post(client, old, "note", **change(old)).status_code == 409
