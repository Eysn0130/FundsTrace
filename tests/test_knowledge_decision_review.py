"""Published case library through the real decision queues and loopback MCP gateway."""
import json
import shutil
import subprocess

import pytest

from app import db, paths as app_paths
from app.services import knowledge, trial_pair_decision
from app.services.decisions import import_queue, investigate, procedures
from app.services.desktop_model_trial import Choice
from app.services.knowledge import desktop, library, lookup, paths
from app.services.knowledge.service import KnowledgeService
from test_automatic_table_import import preview
from test_decisions_import_queue import NO_DIRECTION
from test_decisions_queue import make_queue
from test_decisions_review import Answers, direction_attempt, runtime
from test_knowledge_lookup import _edition
from test_knowledge_service import Models
from test_official_review_tools import agent_review, calls, gate, hands_in
from test_product_card_queue import _settled, local, model_paths
from test_proven_destinations import trace
from test_trace_review import review
from test_trace_route import _broken_book, _ended
from test_trial_pair_decision import create_scope, note


@pytest.fixture
def published(tmp_path, monkeypatch, database, request):
    with monkeypatch.context() as setup:
        if getattr(request, "param", None) in TITLES:
            import test_knowledge_lookup as source
            first, other = source.PAGES
            original, title, _ = TITLES[request.param]
            setup.setattr(source, "PAGES", [dict(first, title=title, content=title), other])
            setup.setitem(source.DOCS[0]["chunks"][0], "content",
                          source.DOCS[0]["chunks"][0]["content"] + "\n" + original)
        folder = _edition(tmp_path / "fixture", setup)
    bundle = tmp_path / "bundle"
    # Exercise the installed review path with the actual pinned procedures.
    shutil.copytree(app_paths.BUNDLE_DIR / procedures.FOLDER, bundle / procedures.FOLDER)
    (bundle / "static/knowledge").mkdir(parents=True)
    (bundle / "static/knowledge/rail.js").write_text("__FTKB_WINDOW__", "utf8")
    monkeypatch.setattr(app_paths, "DATA_DIR", (tmp_path / "wiki").resolve())
    monkeypatch.setattr(app_paths, "BUNDLE_DIR", bundle)
    monkeypatch.setattr(knowledge, "ENTRY_OPEN", True)
    service = KnowledgeService(tmp_path / "engine", Models(), desktop._case)

    def publish(case):
        assert service.bind(dict(window=service.open_page(), generation=0, request=1,
                                 case=str(case), scope="case", background=True))["allowed"]
        root = paths.case_root(case)
        folder.rename(root / folder.name)
        library.write(root / "current.json", library.state(folder.parent))
        expected = lookup.bind(case)
        if publish.variant not in ("normal", "unpaid"):
            hit, = lookup.search(case, "预付款", binding=expected, for_review=True)
            publish.target = hit["pages"][0]
            peer = lookup.wiki_page(case, "投资收益", binding=expected)
            publish.backlink, = peer["in_links"]
        grants = []

        def next_attempt():
            nonlocal expected
            expected = lookup.bind(case)
            grants.clear()

        publish.next_attempt = next_attempt

        def observed(read):
            def call(key, *args, binding, **kwargs):
                assert key == case and binding == expected
                if grants:
                    assert binding is grants[0]
                grants.append(binding)
                print("lookup", read.__name__, "case", key, "edition", binding.head, "sequence", binding.sequence)
                return read(key, *args, binding=binding, **kwargs)
            return call

        monkeypatch.setattr(lookup, "search", observed(lookup.search))
        monkeypatch.setattr(lookup, "wiki_page", observed(lookup.wiki_page))
        return service

    publish.variant = getattr(request, "param", "normal")
    publish.target = "投资收益"
    yield publish
    service.close()


def _script(provider, case, blind, answer, *, mixed=False, page="投资收益"):
    provider.host = provider
    provider.available = lambda: None
    provider.status = lambda: {"state": "ready", "review": {"state": "ready"}}
    provider.offered, provider.asked = [], []

    def decide(prompt, *args, **kwargs):
        tools = kwargs.get("tools", ())
        provider.offered.append([t.name for t in tools])
        provider.asked.append(prompt)
        if not tools:
            return {"choice": blind}
        assert args[-1]["case_id"] == int(case)
        provider.lent = {t.name: t for t in tools}
        second = calls("group_list", {}, "call_2") if mixed else calls("wiki_page", {"ref": page}, "call_2")
        return agent_review(provider, [calls("knowledge_search", {"query": "预付款"}), second,
                                       answer if isinstance(answer, bytes) else gate.says(answer)],
                            prompt, *args, **kwargs)
    provider.review_counterparty = decide


UNSUPPORTED = "合同 A 张三是实际付款人"
COLON = "合同 A：张三是实际付款人"
UNPAID = "合同 A 张三未支付100元。"
TRANSFER = "合同 A 张三已向李四支付100元。"
REFUND = "合同 A 退款已完成，退款不属于投资收益。"
DAYS = "合同 A 昨日退款已完成。合同 A 今日退款已完成。其性质为投资收益。"
CHAIN = "合同 A 今日退款已完成。该笔退款属于投资收益。该笔退款不属于投资收益。"
TITLES = {
    "disputed-unit": ("合同 A、B（两份合计金额900元）。合同 A、B 每份金额450美元。", "合同 A 币种为美元。", False),
    "unpaid": (UNPAID, UNSUPPORTED, False),
    "colon": (UNPAID, COLON, False),
    "roles": (TRANSFER, "合同 A：王五是付款人，李四是收款人", False),
    "nature": (REFUND, "合同 A 退款已完成，其性质为投资收益", False),
    "roles-ok": (TRANSFER, "合同 A：张三是付款人，李四是收款人", True),
    "nature-ok": (REFUND, "合同 A 退款已完成，其性质不属于投资收益", True),
    "annotated": (TRANSFER, "合同 A：王五是付款人（已支付100元），李四是收款人", False),
    "annotated-ok": (TRANSFER, "合同 A：张三是付款人（已支付100元），李四是收款人", True),
    "dated": (DAYS, "合同 A 昨日退款属于投资收益。", False),
    "dated-ok": (DAYS, "合同 A 今日退款属于投资收益。", True),
    "paired": (TRANSFER, "合同 A：李四是收款人、王五是付款人（已支付100元）", False),
    "paired-ok": (TRANSFER, "合同 A：李四是收款人、张三是付款人（已支付100元）", True),
    "chain": (CHAIN, "合同 A 今日退款是投资收益。", False),
    "chain-ok": (CHAIN, "合同 A 今日退款已完成。", True),
}
VARIANTS = ["normal", *TITLES]
title_variants = pytest.mark.parametrize("published", VARIANTS, indirect=True)


def _check(provider, published=None, handed=()):
    """`handed`: the call an import answer is handed in by, after the two reads."""
    variant = published.variant if published else "normal"
    blind, offered = provider.offered
    assert not blind and {"knowledge_search", "wiki_page"} <= set(offered)
    receipt = provider.official_review_receipt
    assert receipt["native_and_host_proposal_identical"] and receipt["tool_count"] == 2 + len(handed)
    assert [call["tool"] for call in receipt["tool_calls"]] == ["knowledge_search", "wiki_page", *handed]
    assert len(provider.turns) == 3
    with pytest.raises(investigate.ReviewToolFailure, match="stale"):
        provider.lent["knowledge_search"].run({"query": "旧回调"})
    page_content = "收益页"
    if variant in TITLES:
        original, assertion, allowed = TITLES[variant]
        if variant != "unpaid":
            page_content = assertion if allowed else original
    for turn, call, expected in zip(provider.turns[1:], receipt["tool_calls"][:2], ("预付款返还应", page_content)):
        message = turn["messages"][-1]
        assert message["role"] == "tool" and expected in message["content"] and "仅供定位" in message["content"]
        assert not call["summary"]["cited"]
        assert "text_sha256" in next(iter(call["target"].values()))
    assert all(text not in repr(receipt) for text in ("预付款", "投资收益", "收益页", "合同摘要"))
    if variant in TITLES:
        search, page = (turn["messages"][-1]["content"] for turn in provider.turns[1:])
        assert original in search and "投资收益" in search
        assert UNSUPPORTED not in search + page + repr(receipt)
        assert COLON not in search + page + repr(receipt)
        title = json.loads(search.split("\n", 1)[1])[0]["关联页"][0]
        received = json.loads(page.split("\n", 1)[1])
        if allowed:
            assert title == received["title"] == received["content"] == assertion
        else:
            assert assertion not in search + page + repr(receipt)
            assert title.startswith("待核：") and "review/" in page
            if variant != "unpaid":
                assert received["title"] == title and original in received["content"]
        if variant != "unpaid":
            assert published.backlink == "pre-payment" if allowed else published.backlink.startswith("review/")
    print("MCP", [(call["tool"], call["result_chars"], call["summary"]["cited"]) for call in receipt["tool_calls"][:2]],
          "turns", len(provider.turns))


def _import(client, runtime, case, page="投资收益"):
    provider = Answers({"d1-2b": ("direction", .9), "d3-nano": ("NEW", .6)}, {})
    _script(provider, case, "NONE", hands_in("direction"), page=page)
    runtime(provider)
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 15)
    return provider


@title_variants
def test_import_review(client, make_case, runtime, published):
    case = make_case()
    published(case)
    _check(_import(client, runtime, case, published.target), published, handed=("submit_verdict",))
    assert direction_attempt(case) == ("undecided", "review_vote_unmeasured", False, 1)
    assert not db.q_raw("select 1 from import_column_decisions where case_id=?", [case])


def test_keyword_reply_only_includes_published_reader_titles(client, make_case, runtime, request, monkeypatch):
    import test_knowledge_lookup as source

    unsafe, safe = "合同 X 已支付900元", "原文指引"
    first, other = source.PAGES
    monkeypatch.setattr(source, "PAGES", [dict(first, title=unsafe, content=unsafe),
                                        dict(other, title=safe, slug="投资收益")])
    case = make_case()
    request.getfixturevalue("published")(case)
    provider = _import(client, runtime, case)
    _check(provider, handed=("submit_verdict",))
    search = provider.turns[1]["messages"][-1]["content"]
    assert safe in search and "待核：" in search
    assert all(unsafe not in turn["messages"][-1]["content"] for turn in provider.turns[1:])
    assert unsafe not in repr(provider.official_review_receipt)
    assert direction_attempt(case) == ("undecided", "review_vote_unmeasured", False, 1)


@pytest.mark.parametrize("mixed,published", [(False, v) for v in VARIANTS] + [(True, "normal")],
                         indirect=["published"])
def test_pair_review(client, make_case, local, published, monkeypatch, mixed):
    case, body, offer, _, _ = create_scope(client, make_case, monkeypatch, note())
    plan, witness = trial_pair_decision.explicit_claim(case, body, offer["scope_sha256"])
    assert witness != "W1"
    monkeypatch.setattr(trial_pair_decision, "explicit_claim", lambda *_: None)
    published(case)
    provider = local()
    provider.single_choice = lambda *_: Choice(plan + "W1", .55)
    _script(provider, case, "DEFER", {"confidence": .96, "answer": plan + (witness if mixed else "W1")},
            mixed=mixed, page=published.target)
    review(client, case, body.anchor_id, x=30)
    row = _settled(client, case, "pair")
    counts = json.loads(row["counts_json"])
    if "review_cited" in counts:
        print("mixed", mixed, "cited", counts["review_cited"], "source reads", counts["review_source_reads"])
        assert counts["review_cited"] == counts["review_source_reads"] == int(mixed)
    if mixed:
        search, original = provider.official_review_receipt["tool_calls"]
        assert search["tool"] == "knowledge_search" and not search["summary"]["cited"]
        assert original["tool"] == "group_list" and original["summary"]["cited"]
        assert (row["outcome"], row["reason"]) == ("undecided", "review_vote_unmeasured")
        return
    _check(provider, published)
    assert (row["outcome"], row["reason"]) == ("undecided", "proof_failed")


@title_variants
def test_trace_review(client, make_case, local, published):
    case, anchor, _, _ = _broken_book(client, make_case)
    published(case)
    provider = local()
    provider.single_choice = lambda tag, *_: Choice("R1" if tag == "d1-2b" else "RANGE", .99)
    _script(provider, case, "DEFER", {"answer": "R1", "confidence": .99}, page=published.target)
    trace(client, case, anchor)
    row = _ended(client, case, anchor)
    _check(provider, published)
    assert (row["outcome"], row["reason"]) == ("undecided", "proof_failed")


def _republish(case):
    root = paths.case_root(case)
    before = library.state(root)
    library.switch(root, before, [], before["lineage"], [])
    library.switch(root, library.state(root), before["lineage"], [], [])
    assert library.state(root)["head"] == before["head"]
    assert library.state(root)["sequence"] == before["sequence"] + 2


def _bind(service, case, n, scope="case"):
    service.bind(dict(window=service.active["window"], generation=n, request=n,
                      case=str(case), scope=scope))


@pytest.mark.parametrize("change", ["general", "other", "closed", "marker"])
def test_unauthorized_library_is_told_of_and_the_review_goes_on_without_it(client, make_case, runtime, published,
                                                                          change):
    case = make_case()
    service = published(case)
    if change == "general":
        _bind(service, case, 2, "general")
    elif change == "other":
        _bind(service, make_case("other"), 2)
    elif change == "closed":
        service.close()
    else:
        library.write(service.root / "case.json", {"case_id": str(case), "created_at": "old"})
    provider = _import(client, runtime, case)
    # The blind vote, then the investigation with the column tools and no library tool: the library is never
    # read, the model is told it could not be (never that it holds nothing), and the receipt counts it.
    assert provider.offered[0] == [] and len(provider.offered) == 2
    assert provider.offered[1] and not set(provider.offered[1]) & {"knowledge_search", "wiki_page"}
    assert "本案知识库现在读不了" in provider.asked[1] and "不等于资料里没有" in provider.asked[1]
    assert "本案知识库" not in provider.asked[0]
    [row] = [row for row in db.q_raw("select reason, counts_json from model_attempts where case_id=?", [case])
             if json.loads(row["counts_json"]).get("review_asked")]
    assert row["reason"] != "investigation_tool_failed" and json.loads(row["counts_json"])["review_library_unread"] == 1


def test_an_unread_library_never_settles_a_cannot_tell(client, make_case, runtime, published):
    """The library could not be read and the review, after its own column reads, says the originals cannot
    tell: unfinished and asked again, never settled as if nothing were to be found."""
    case = make_case()
    published(case).close()
    runtime(Answers({"d1-2b": ("direction", .9), "d3-nano": ("NEW", .6)}, {"choice": "NONE"}))
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 15)
    [row] = [row for row in db.q_raw("select outcome, reason, counts_json from model_attempts where case_id=?", [case])
             if json.loads(row["counts_json"]).get("review_asked")]
    counts = json.loads(row["counts_json"])
    assert (row["outcome"], row["reason"]) == ("failed", "investigation_tool_failed")
    assert counts["review_library_unread"] == 1 and counts["review_stage_locating_tool_unread"] == 1


@pytest.mark.parametrize("change", ["edition", "case_back", "task"])
def test_revocation_inside_read_prevents_delivery(make_case, published, monkeypatch, change):
    from app.services.decisions import evidence_pair, gates, queue

    case, other = make_case(), make_case("other")
    service = published(case)
    search, ran, live = lookup.search, [], [True]

    def revoke(*args, **kwargs):
        result = search(*args, **kwargs)
        ran.append(len(result))
        if change == "edition":
            _republish(case)
        elif change == "case_back":
            _bind(service, other, 2)
            _bind(service, case, 3)
        else:
            live.clear()
        return result

    monkeypatch.setattr(lookup, "search", revoke)
    provider = Answers({}, {})
    _script(provider, case, "NONE", {"answer": "A"})
    decision = queue.Decision(gates.Gate(False, None, "first_disagree"), {}, {}, "d" * 64)
    result = investigate.agent(provider, decision, "合成材料", "问题", {"A": "待核"},
                               {"group_list": evidence_pair.TOOLS["group_list"]},
                               {"group_list": evidence_pair.schema("group_list", 2)},
                               {"case_id": case}, lambda: bool(live))
    assert ran == [1] and (result.reason, result.answer) == ("stale", None)
    assert not hasattr(provider, "official_review_receipt")


@pytest.mark.parametrize("change", ["none", "edition", "session"])
def test_final_transaction_rechecks_after_the_model_lease(make_case, make_queue, published, change):
    from test_decisions_queue import Domain, Runtime, receipt, run

    case = make_case()
    service = published(case)
    item = Domain(case)
    answer = item.answer

    def answered(*args):
        decision = answer(*args)
        decision.wiki.offer({"case_id": case}, lambda: True, {}, {})
        assert decision.wiki.grant.head
        if change == "edition":
            _republish(case)
        elif change == "session":
            _bind(service, case, 2)
        return decision

    item.answer = answered
    assert run(make_queue(Runtime()), item.item()) == [True]
    assert receipt(item)["outcome"] == ("adopted" if change == "none" else "stale")
    assert bool(item.adopted) is (change == "none")


def test_no_entry_no_library_and_authorized_empty_lend_nothing(make_case, published, monkeypatch):
    from app.services.decisions.knowledge_review import ReviewLibrary

    case = make_case()
    published(case)
    key = make_case("empty")
    assert not ReviewLibrary().offer({"case_id": key}, lambda: True, {}, {})[0]
    with monkeypatch.context() as closed:
        closed.setattr(knowledge, "ENTRY_OPEN", False)
        closed.setattr(lookup, "bind", lambda *_: pytest.fail("closed entry touched knowledge"))
        assert not ReviewLibrary().offer({"case_id": case}, lambda: True, {}, {})[0]
    root = paths.case_root(case)
    library.switch(root, library.state(root), [], [], [])
    assert not ReviewLibrary().offer({"case_id": case}, lambda: True, {}, {})[0]


def test_bound_tools_cannot_change_scope_launch_processes_or_cite_an_orphan(make_case, published, monkeypatch):
    import socket
    from app.services.decisions.knowledge_review import ReviewLibrary

    case = make_case()
    service = published(case)
    scope = {"case_id": case}
    wiki = ReviewLibrary()
    tools, schemas = wiki.offer(scope, lambda: True, {}, {})
    lent = {t.name: t for t in investigate.as_review_tools(tools, schemas, scope)}

    def refuse(*args, **kwargs):
        pytest.fail("a read tried to reach an engine or model")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    for name, target in [("knowledge_search", {"query": "预付款"}), ("wiki_page", {"ref": "投资收益"})]:
        tool = lent[name]
        for extra in ({"case_id": case}, {"scope": "general"}, {"head": wiki.grant.head}):
            with pytest.raises(investigate.ReviewToolFailure, match="target_invalid"):
                tool.run({**target, **extra})
        text, summary = tool.run(target)
        assert "投资收益" in text and summary["cited"] == []
    assert lent["knowledge_search"].run({"query": "无此内容"})[1]["numbers"] == {"hits": 0}
    folder = service.root / wiki.grant.head
    doc = library.snapshot(service.root, wiki.grant.head)["documents"][0]
    original = folder / "originals" / doc["sha256"]
    saved = original.read_bytes()
    original.unlink()
    requests = [("knowledge_search", {"query": "预付款"}), ("wiki_page", {"ref": "投资收益"})]
    # This review saw a different set of available originals. A lost grant
    # cannot retry a locating tool as if the binding were still current.
    for name, target in requests:
        with pytest.raises(investigate.ReviewToolFailure, match="^stale$"):
            lent[name].run(target)
    assert not wiki.valid_for(case)

    # A separate review starts with the file already missing. It must still
    # distinguish an unread reference from a successful empty search.
    published.next_attempt()
    new = ReviewLibrary()
    fresh, schema = new.offer(scope, lambda: True, {}, {})
    rebound = {tool.name: tool for tool in investigate.as_review_tools(fresh, schema, scope)}
    assert new.grant != wiki.grant and new.valid_for(case)
    for name, target in requests:
        with pytest.raises(investigate.ReviewToolFailure, match="^knowledge_unavailable$"):
            rebound[name].run(target)
    original.write_bytes(saved)
    # Restoring the same bytes cannot revive either displaced permission.
    for prior in (lent, rebound):
        for name, target in requests:
            with pytest.raises(investigate.ReviewToolFailure, match="^stale$"):
                prior[name].run(target)
    assert not wiki.valid_for(case) and not new.valid_for(case)
    published.next_attempt()
    again = ReviewLibrary()
    offered, schema = again.offer(scope, lambda: True, {}, {})
    latest = {tool.name: tool for tool in investigate.as_review_tools(offered, schema, scope)}
    assert again.valid_for(case)
    for name, target in requests:
        text, summary = latest[name].run(target)
        assert "投资收益" in text and summary["cited"] == []


@pytest.mark.parametrize("source", ["none", "missing", "page", "other", "wrong_digest", "column", "both"])
def test_direction_hint_needs_delivery_of_its_own_column(client, make_case, runtime, published, source):
    from test_decisions_import_queue import staged
    from test_import_column_decision import repreview

    case = make_case()
    published(case)
    p = Answers({"d1-2b": ("direction", .90), "d3-nano": ("direction", .68)}, {})
    reads = {
        "none": [],
        "missing": [("knowledge_search", {"query": "SYN-ZERO-HITS-123"})],
        "page": [("knowledge_search", {"query": "预付款"}), ("wiki_page", {"ref": "投资收益"})],
        "other": [("column_profile", {"column": 5})],
        "wrong_digest": [("column_profile", {"column": 3})],
        "column": [("column_profile", {"column": 3})],
        "both": [("knowledge_search", {"query": "预付款"}), ("column_profile", {"column": 3})],
    }[source]

    def decide(prompt, *args, **kwargs):
        if not kwargs.get("tools"):
            return {"choice": "direction"}
        requests = [calls(name, target, f"call_{i}") for i, (name, target) in enumerate(reads, 1)]
        reply = agent_review(p, [*requests, hands_in("direction")], prompt, *args, **kwargs)
        if source == "wrong_digest":
            p.official_review_receipt["tool_calls"][0]["result_sha256"] = "0" * 64
        return reply

    p.review_counterparty = decide
    runtime(p)
    raw = NO_DIRECTION.replace("对方".encode(), "附注码".encode()) if source == "other" else NO_DIRECTION
    view = preview(client, case, raw)
    assert import_queue.settle(client.app, 20)
    receipt = p.official_review_receipt
    assert receipt["native_and_host_proposal_identical"]
    # The answer is handed in as a call of its own, after the reads.
    assert [call["tool"] for call in receipt["tool_calls"]] == [*(name for name, _ in reads), "submit_verdict"]
    if source == "other":
        assert receipt["tool_calls"][0]["summary"]["cited"]
    eligible = source in ("column", "both")
    assert direction_attempt(case) == (("suggested", None, True, 1) if eligible else
                                       ("undecided", "review_vote_unmeasured", False, 1))
    offers = staged(client, case, view).raise_for_status().json()["decisions"]
    if eligible:
        [offer] = offers
        assert offer["status"] == "suggested" and offer["material_counts"]["review_column_delivered"] == 3
        assert repreview(client, case, view, column_decisions=[
            {"receipt_id": offer["position"], "confirmed_by_user": True}]).status_code == 200
        assert len(db.q_raw("select 1 from import_column_memory")) == 1
    else:
        assert not offers and not db.q_raw("select 1 from import_column_memory")
    assert not db.q_raw("select 1 from flows")
