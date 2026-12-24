"""A page can lose authority without changing the case, edition or running publication."""
import threading
import time

import pytest

from app.services.knowledge import library, lookup, organize, paths, service
from test_knowledge_service import P, bind, fake_worker, home_ticket, kb, open_page, opened, plan, upload_body, wait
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
    # The earlier question's binding is gone; only a new question may connect the case again.
    assert client.post(P + "/home", json={**ticket, "op": "start", "question": "退款", "model": "9b", "skipped": 0},
                       headers={"x-ftkb-owner": "desktop-main"}).json() == {"text": "查证请求已经失效。"}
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


def test_window_order_survives_peer_takeover_and_case_roundtrip(desk):
    client, first, old, _ = desk
    second = open_page(client)
    away = bind(client, first, "8", generation=1, request=3).json()
    current = bind(client, first, generation=2, request=5).json()
    peer = bind(client, second, generation=0, request=1).json()
    grant = lookup.bind("7")
    for generation, request in [(1, 9), (2, 4), (2, 5)]:
        assert bind(client, first, "8", generation=generation, request=request).status_code == 409
        assert post(client, peer, "status").status_code == 200
        assert lookup.bind("7") == grant
    assert post(client, away, "status", case="8").status_code == 409
    settings = client.post(P + "/reading", json=dict(case="7", window=first, page_binding=current["page_binding"],
                                                     patch={"font": 18}))
    assert settings.status_code == 409 and settings.headers["X-FTKB-Binding"] == "expired"
    for retired in (old, current):
        assert post(client, retired, "draft", draft=change(old), request=1, stamp=1).status_code == 409
    returned = bind(client, first, generation=2, request=6).json()
    assert post(client, returned, "status").status_code == 200 and not returned["draft"]
    assert post(client, peer, "status").status_code == 409
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page("7", "guide", binding=grant)


def test_background_navigation_retires_older_binds_without_revoking_active_peer(kb):
    first, _ = opened(kb)
    _, peer = opened(kb)
    response = kb.post(P + "/bind", json=dict(window=first, generation=2, request=3, case="7", background=True))
    assert response.json() == {"allowed": False, "busy": True}
    assert bind(kb, first, "8", generation=1, request=2).status_code == 409
    for _ in range(31):
        open_page(kb)
    assert bind(kb, first, generation=3, request=4).json()["detail"] == "原页面已关闭。"
    assert post(kb, peer, "status").status_code == 200


def test_busy_bind_retires_older_orders_but_only_its_own_target_can_retry(kb, monkeypatch):
    first, _ = opened(kb)
    _, peer = opened(kb)
    ticket = plan(kb, peer).json()["ticket"]
    fake_worker(monkeypatch, 'import json,time;print(json.dumps({"event":"loading"}),flush=True);time.sleep(30)')
    assert kb.post(P + "/upload", json=upload_body(peer, ticket)).json() == {"started": True}
    active = wait(kb, peer, lambda s: s.get("event") == "loading" and kb.service.task.get("process"))
    assert bind(kb, first, "7", generation=2, request=3).json()["detail"] == service.OTHER_WINDOW_BUSY
    assert post(kb, peer, "cancel", run=active["run"]).json() == {"cancelled": True}
    wait(kb, peer, lambda s: not s["busy"])
    grant = lookup.bind("7")
    for generation, request in [(1, 4), (2, 2), (2, 3)]:
        assert bind(kb, first, "8", generation=generation, request=request).status_code == 409
        assert post(kb, peer, "status").status_code == 200
        assert lookup.bind("7") == grant
    assert bind(kb, first, "7", generation=2, request=3).json()["allowed"]
    assert bind(kb, first, "7", generation=2, request=3).status_code == 409
    assert bind(kb, first, "8", generation=2, request=4).json()["allowed"]


def test_copy_scope_survives_editions_but_not_scope_or_case_reuse(desk):
    client, window, old, _ = desk
    edited = publish(client, old, **change(old))
    prior = {**edited, **post(client, edited, "rollback").json()}
    restored = post(client, prior, "restore").json()
    editions = [old, edited, prior, restored]
    assert len({b["draft_scope"] for b in editions}) == 1
    assert len({b["draft_context"] for b in editions}) == len(editions)
    assert post(client, old, "draft", draft=change(old), request=2, stamp=1).status_code == 409
    general = bind(client, window, scope="general", request=3).json()
    away = bind(client, window, "8", generation=1, request=4).json()
    client.cases["7"] = "2026-12-20T11:00:00"
    paths.case_root("7").rename(paths.case_root("7").with_name("retired-synthetic"))
    fresh = bind(client, window, generation=2, request=5).json()
    assert len({b["draft_scope"] for b in (old, general, away, fresh)}) == 4
    assert not fresh["draft"] and not fresh["view"]["pages"]


def test_draft_recovery_compares_the_shown_revision_before_writing(desk):
    client, first, original, _ = desk
    local, newer = change(original, "本窗改动"), change(original, "另窗暂存")
    second, peer = opened(client)
    saved = post(client, peer, "draft", request=1, stamp=1, draft=newer).json()
    again = bind(client, first, request=3).json()
    assert again["draft_context"] == original["draft_context"]
    assert again["draft_revision"] == saved["draft_revision"] != original["draft_revision"]
    assert again["draft"] == newer
    root = paths.case_root("7")
    for value in (local, None):
        refused = post(client, again, "draft", request=3, stamp=1, draft=value,
                       draft_revision=original["draft_revision"])
        assert refused.status_code == 409
        assert organize.draft(root, library.state(root)) == newer
    # The decision itself may have been delayed while another window took over.
    peer = bind(client, second, request=2).json()
    assert post(client, again, "draft", request=3, stamp=2, draft=local,
                draft_revision=again["draft_revision"]).status_code == 409
    assert post(client, peer, "draft", request=2, stamp=1, draft=None).status_code == 200
    cleared = bind(client, first, request=4).json()
    assert cleared["draft"] is None and cleared["draft_revision"] != original["draft_revision"]
    assert post(client, cleared, "draft", request=4, stamp=1, draft=local,
                draft_revision=original["draft_revision"]).status_code == 409
    accepted = post(client, cleared, "draft", request=4, stamp=2, draft=local,
                    draft_revision=cleared["draft_revision"]).json()
    final = bind(client, first, request=5).json()
    assert final["draft"] == local and final["draft_revision"] == accepted["draft_revision"]
    assert row(final) == row(original)
