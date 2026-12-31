"""合成原件的查证、回查与撤回。"""
from contextlib import nullcontext
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest
from knowledge_fixtures import document, page
from test_knowledge_service import P, bind, home_ticket, kb, opened, settle  # noqa: F401, F811

from app import originals
from app.services import canvas_answer, canvas_flows, canvas_library
from app.services.knowledge import engine, evidence, library, lookup, materials, paths, service

HEAD = "edition-000000000050"
PRICE = "合同 HT-0050 价款为人民币 120.03 元。"
TEXT = "甲方：合成甲\n乙方：合成丙物流\n" + PRICE
QUESTION = "合同 HT-0050 价款与合成甲付给合成丙物流的流水一致吗？"


def publish(kb, scope="case", extra=()):
    window, _ = opened(kb)
    root = paths.case_root("7") if scope == "case" else paths.general_root()
    folder = root / HEAD
    folder.mkdir()
    docs = [document(folder, i, f"合成合同{i}.txt", text.encode()) for i, text in enumerate((TEXT, *extra), 1)]
    doc = docs[0]
    article = page("甲", "合同", "合成合同", "summary", PRICE, [doc["id"]], [doc["chunks"][0]["id"]])
    engine.write(folder / "view.json", {"documents": docs, "pages": [article],
                                        "graph": {"nodes": [{"slug": "合同"}], "edges": []}})
    library.activate(root, library.state(root), HEAD)
    bound = bind(kb, window, request=2, scope=scope).raise_for_status().json()
    return window, bound, folder, docs


def damage(path, mode):
    originals.release(path)
    if mode == "删除":
        path.unlink()
    else:
        replacement = path.with_suffix(".新")
        replacement.write_bytes(TEXT.replace("120.03", "920.03").encode())
        replacement.replace(path)


def change_source(folder, doc, mode):
    if mode == "重新登记":
        view = engine.read(folder / "view.json")
        view["documents"][0] = document(folder, 1, doc["name"], TEXT.replace("120.03", "920.03").encode())
        engine.write(folder / "view.json", view)
    else:
        damage(folder / "originals" / doc["sha256"], mode)


def proof(docs):
    return [json.dumps(f'<chunk chunk_id="{c["id"]}" chunk_index="0"><content>{c["content"]}</content></chunk>')
            for doc in docs for c in doc["chunks"]]


def ask(kb, monkeypatch, scope="case"):
    window, bound, folder, docs = publish(kb, scope)
    question = "合同 HT-0050 价款是多少？"
    hits = proof(docs)
    text, ids, held = evidence.verified_answer(folder, docs, hits, question, PRICE)
    assert not held and text == PRICE and ids == [docs[0]["id"]]
    positions = evidence.source_positions(evidence.matched_chunks(docs, hits), question)
    # 使用合成工作进程回执，保留查证、轮询、定位及原件核对。
    reply = dict(event="answer", text=text, ids=ids, positions=positions, trace={"source_guard": held})
    monkeypatch.setattr(kb.service, "harness", {"node": "合成"})
    monkeypatch.setattr(service, "spawn_worker", lambda _: nullcontext(
        SimpleNamespace(stdout=[json.dumps(reply)], wait=lambda: 0)))
    ticket = home_ticket(kb, "5" * 36, scope)

    def home(op, **values):
        body = {**ticket, "op": op, **values}
        if op == "catalog":
            body.pop("binding")
        return kb.post(P + "/home", headers={"x-ftkb-owner": "desktop-main"}, json=body).raise_for_status().json()

    assert home("start", question=question, skipped=0, model="9b") == {"busy": True}
    settle(kb)
    result = home("status")
    assert result["text"] == PRICE and result["binding"] == ticket["binding"]
    ref, = result["references"]
    assert ref["name"] == "合成合同1.txt · 第 1 至 3 行"
    assert ref["position"] == [0, 19, 26] and TEXT[19:26] == "HT-0050"
    click = dict(window=window, case="7", scope=scope, generation=0, request=3,
                 page_binding=bound["page_binding"], citation=ref["locator"])
    return home, result, click, folder / "originals" / docs[0]["sha256"], bound


def source(bound, citation):
    return dict(case="7", session=bound["session"], scope=bound["scope"], seq=bound["seq"],
                page_binding=bound["page_binding"], id=bound["view"]["documents"][0]["id"], citation=citation)


def comparison(facts, currency="CNY"):
    total = canvas_flows.Total("合成甲", "合成丙物流", None, currency, Decimal("120.02"), 1)
    facts.paid[total.payer, total.payee] = [total]
    facts.blocks.append(f"新流水：合成甲付给合成丙物流 {currency} 120.02。")
    return canvas_answer.answer(facts, "")


@pytest.mark.parametrize("scope", ["case", "general"])
@pytest.mark.parametrize("mode", ["替换", "删除", "重新登记"])
def test_last_catalog_cannot_release_stale_answer(kb, monkeypatch, scope, mode):
    home, answer, _, path, bound = ask(kb, monkeypatch, scope)
    assert home("catalog")["binding"] == answer["binding"]
    assert home("status", scope="general" if scope == "case" else "case") == {"text": service.STALE_QUESTION}
    change_source(path.parent.parent, bound["view"]["documents"][0], mode)
    # 桌面在收到答复之后、显示之前，再用同一题号查一次目录。
    last = home("catalog")
    assert home("status") == {"text": service.SOURCE_UNAVAILABLE}
    assert last == {"text": service.SOURCE_UNAVAILABLE}


@pytest.mark.parametrize("mode", ["替换", "删除"])
def test_stale_click_preserves_current_page(kb, monkeypatch, mode):
    _, _, click, path, bound = ask(kb, monkeypatch)
    damage(path, mode)
    assert kb.post(P + "/bind", json=click).status_code == 409
    old = source(bound, click["citation"])
    assert kb.post(P + "/status", json=old).status_code == 200
    assert kb.post(P + "/source", json=old).status_code == 409


def test_physical_position_and_late_loss(kb, monkeypatch):
    _, _, click, path, _ = ask(kb, monkeypatch)
    current = kb.post(P + "/bind", json=click).raise_for_status().json()
    body = source(current, click["citation"])
    assert kb.post(P + "/source", json=body).json() == {
        "blocks": [{"where": "原文 · 第 1 至 3 行", "text": TEXT}], "position": [0, 19, 26]}
    assert kb.post(P + "/source", json={**body, "scope": "general"}).status_code == 409
    reread = materials.reread

    def after_read(*args, **kwargs):
        result = reread(*args, **kwargs)
        damage(path, "替换")
        return result

    monkeypatch.setattr(materials, "reread", after_read)
    response = kb.post(P + "/source", json=body)
    assert response.status_code == 409 and PRICE not in response.text


def test_edition_and_page_lifetimes(kb, monkeypatch):
    home, answer, click, _, bound = ask(kb, monkeypatch)
    grant = lookup.bind(7)
    assert PRICE in lookup.wiki_page(7, "合同", binding=grant)["content"]
    window = click["window"]
    assert bind(kb, window, "8", request=3).json()["allowed"]
    assert home("status") == answer
    assert kb.post(P + "/source", json=source(bound, click["citation"])).status_code == 409
    back = bind(kb, window, request=4).json()
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page(7, "合同", binding=grant)
    assert kb.post(P + "/bind", json={**click, "request": 5}).status_code == 409
    current = source(back, click["citation"])
    assert kb.post(P + "/source", json=current).status_code == 200
    assert kb.post(P + "/rollback", json=current).json()["seq"] == 2
    assert lookup.wiki_page(7, "合同") is None
    monkeypatch.setattr(library, "verify_candidate", lambda *a, **kw: None)
    assert kb.post(P + "/restore", json={**current, "seq": 2}).json()["seq"] == 3
    assert kb.post(P + "/source", json={**current, "seq": 3}).status_code == 409
    assert home("status") == {"text": service.STALE_QUESTION}
    assert home("catalog")["binding"] != answer["binding"]
    assert PRICE in lookup.wiki_page(7, "合同")["content"]


def test_conflicting_prices_are_not_settled(kb):
    _, _, folder, docs = publish(kb, extra=(TEXT.replace("120.03", "920.03"),))
    text, ids, held = evidence.verified_answer(folder, docs, proof(docs), "合同 HT-0050 的价款是多少？", PRICE)
    assert held and set(ids) == {doc["id"] for doc in docs} and "120.03" not in text
    facts = canvas_flows.Facts(question=QUESTION)
    canvas_library.ahead(7, canvas_library.documents(7), facts, ["HT-0050"], [], [], [])
    assert facts.agreed.open and "两数" not in comparison(facts)


@pytest.mark.parametrize("mode", ["替换", "删除", "重新登记"])
def test_previous_document_cannot_supply_new_comparison(kb, mode):
    _, _, folder, docs = publish(kb)
    known = canvas_library.documents(7)
    for currency, expected in (("CNY", "比合同价款少 CNY 0.01"), ("USD", "与合同币种不同，没有比对")):
        facts = canvas_flows.Facts(question=QUESTION)
        canvas_library.ahead(7, known, facts, ["HT-0050"], [], [], [])
        assert expected in comparison(facts, currency)
    change_source(folder, docs[0], mode)
    fresh = canvas_flows.Facts(question=QUESTION)
    with pytest.raises(lookup.Unavailable):
        canvas_library.ahead(7, known, fresh, ["HT-0050"], [], [], [])
    assert not fresh.documents and fresh.agreed is None
    assert lookup.bind(7) != known.grant
    clauses = canvas_library.documents(7).all[0][1]
    if mode == "重新登记":
        assert "920.03" in "".join(clauses)
    else:
        assert not clauses


def test_lookup_checks_again_after_projection(kb, monkeypatch):
    _, _, folder, docs = publish(kb)
    grant = lookup.bind(7)
    project = lookup.review.project

    def after_projection(*args, **kwargs):
        view = project(*args, **kwargs)
        damage(folder / "originals" / docs[0]["sha256"], "删除")
        return view

    monkeypatch.setattr(lookup.review, "project", after_projection)
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page(7, "合同", binding=grant)


def test_grant_after_projection(kb, monkeypatch):
    window, _, folder, docs = publish(kb)
    project = service._desk_view

    def after_projection(*args):
        view = project(*args)
        damage(folder / "originals" / docs[0]["sha256"], "替换")
        return view

    monkeypatch.setattr(service, "_desk_view", after_projection)
    response = bind(kb, window, request=3)
    assert response.status_code == 409 and PRICE not in response.text
    with pytest.raises(lookup.Unavailable):
        lookup.bind(7)


@pytest.mark.parametrize("stage", ["换案", "打开", "轮询"])
def test_gate_after_manifest(kb, monkeypatch, stage):
    window, bound, folder, docs = publish(kb)
    manifest = kb.service.manifest

    def after_read(version):
        result = manifest(version)
        if stage == "换案":
            kb.cases["7"] = "2026-12-31T11:00:00"
        else:
            change_source(folder, docs[0], "删除")
        return result

    monkeypatch.setattr(kb.service, "manifest", after_read)
    if stage == "打开":
        response = bind(kb, window, request=3)
    else:
        response = kb.post(P + "/status", json=dict(case="7", session=bound["session"], seq=0))
    assert response.status_code == 409 and PRICE not in response.text


@pytest.mark.parametrize("mode", ["替换", "删除", "重新登记"])
def test_same_sequence_cannot_uncover_old_text(kb, mode):
    _, bound, folder, docs = publish(kb)
    body = dict(case="7", scope="case", page_binding=bound["page_binding"], session=bound["session"], seq=1)
    assert "manifest" not in kb.post(P + "/status", json=body).json()
    change_source(folder, docs[0], mode)
    response = kb.post(P + "/status", json=body)
    if mode == "重新登记":
        assert response.status_code == 409 and PRICE not in response.text
        assert kb.post(P + "/source", json={**body, "id": docs[0]["id"]}).status_code == 409
        return
    reply = response.raise_for_status().json()
    assert "manifest" in reply and reply["manifest"]["seq"] == 1
    assert PRICE not in json.dumps(reply, ensure_ascii=False)
    assert reply["manifest"]["view"]["documents"][0]["unavailable"]
    again = kb.post(P + "/status", json=body).raise_for_status().json()
    assert again["manifest"]["view"] == reply["manifest"]["view"]


def test_home_source_changes_after_positions(kb, monkeypatch):
    home, _, _, path, _ = ask(kb, monkeypatch)
    links = evidence.reference_links

    def changed(*args):
        result = links(*args)
        damage(path, "删除")
        return result

    monkeypatch.setattr(evidence, "reference_links", changed)
    assert home("status") == {"text": service.SOURCE_UNAVAILABLE}


def test_discarded_question_cannot_get_the_same_binding(kb, monkeypatch):
    home, answer, _, path, _ = ask(kb, monkeypatch)
    for digit in "01234678":
        ticket = home_ticket(kb, digit * 36)
        assert kb.service.home({**ticket, "op": "start", "model": "9b", "question": "合同价款是多少？",
                                "skipped": 0}) == {"busy": True}
        settle(kb)
    assert kb.service.home({**ticket, "op": "status"})["text"] == PRICE
    assert home_ticket(kb, ticket["id"]) == ticket
    damage(path, "删除")
    assert home("status") == {"text": service.STALE_QUESTION}
    assert home("catalog").get("binding") != answer["binding"]


def test_repair_keeps_independent_document(kb):
    _, bound, folder, docs = publish(kb, extra=("合成备忘：另件仍有效。",))
    first, second = docs
    change_source(folder, first, "替换")
    body = dict(case="7", scope="case", page_binding=bound["page_binding"], session=bound["session"], seq=1)
    reply = kb.post(P + "/source", json={**body, "id": second["id"]}).raise_for_status().json()
    assert reply["blocks"] == second["locations"]
    grant = lookup.bind(7)
    with pytest.raises(lookup.Unavailable):
        lookup.wiki_page(7, "合同", binding=grant)

    def supply(data):
        return kb.post(P + "/supply", data={**body, "id": first["id"]}, files={"document": (first["name"], data)})

    assert supply(TEXT.replace("120.03", "920.03").encode()).status_code == 400
    restored = supply(TEXT.encode()).raise_for_status().json()["manifest"]
    assert restored["view"] == bound["view"] and restored["seq"] == 1
    assert lookup.bind(7) != grant
    assert PRICE in lookup.wiki_page(7, "合同")["content"]


@pytest.mark.parametrize("mode", ["撤回", "切案", "删除", "替换", "重新登记"])
def test_copied_quote_after_withdrawal(kb, mode):
    window, bound, folder, docs = publish(kb)
    facts = canvas_flows.Facts(question=QUESTION)
    known = canvas_library.documents(7)
    canvas_library.ahead(7, known, facts, ["HT-0050"], [], [], [])
    assert facts.agreed.amount == Decimal("120.03")
    if mode == "撤回":
        body = dict(case="7", session=bound["session"], seq=1)
        assert kb.post(P + "/rollback", json=body).json()["seq"] == 2
        assert lookup.wiki_page(7, "合同") is None
    elif mode == "切案":
        assert bind(kb, window, "8", request=3).json()["allowed"]
    else:
        change_source(folder, docs[0], mode)
    shown = comparison(facts)
    assert PRICE not in shown and "比合同价款少" not in shown


def test_price_is_checked_again_after_building_the_final_answer(kb, monkeypatch):
    window, bound, folder, docs = publish(kb)
    facts = canvas_flows.Facts(question=QUESTION)
    known = canvas_library.documents(7)
    canvas_library.ahead(7, known, facts, ["HT-0050"], [], [], [])
    assert "CNY 120.03" in comparison(facts)
    compared = canvas_library.compared

    def change_after_comparison(value):
        result = compared(value)
        assert "CNY 120.03" in result
        change_source(folder, docs[0], "删除")
        return result

    monkeypatch.setattr(canvas_library, "compared", change_after_comparison)
    assert comparison(facts) == canvas_answer.LIBRARY_CHANGED
    assert canvas_answer.beside(facts, PRICE, "原文") == canvas_answer.LIBRARY_CHANGED


def test_a_new_case_cannot_renew_an_earlier_quote(kb):
    window, bound, folder, docs = publish(kb)
    facts = canvas_flows.Facts(question=QUESTION)
    quotes = canvas_library.look(7, "HT-0050", facts)
    assert PRICE in quotes
    facts.blocks.append(quotes)
    facts.documents.append(quotes)
    ask_again = canvas_flows.Facts(question="刚才的原文", earlier=facts)
    assert PRICE in canvas_answer.answer(ask_again, "想再确认一下")
    assert bind(kb, window, "8", request=3).json()["allowed"]
    assert bind(kb, window, "7", request=4).json()["allowed"]
    assert not canvas_library.current(facts, 7)
    assert canvas_answer.answer(ask_again, "再问") == canvas_answer.LIBRARY_CHANGED
    with pytest.raises(lookup.Unavailable):
        canvas_library.look(7, "HT-0050", facts)
    assert PRICE in canvas_library.look(7, "HT-0050", canvas_flows.Facts(question=QUESTION))
