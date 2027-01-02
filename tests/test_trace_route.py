"""An ordinary trace step, its complete ledger and the same decision after reopening."""
import json
import threading

import pytest

from app import db
from app.services.decisions import card_queue, queue, registry
from app.services.desktop_model_trial import Choice
from test_product_card_queue import calibrate, local, synthetic_path
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, trace


@pytest.fixture(autouse=True)
def model_path(monkeypatch):
    """These tests exercise the machinery a model's own check will use; the shipped domain asks nothing."""
    from app.services.decisions import pair_group, trace_route
    monkeypatch.setattr(trace_route, "MODEL_PATH", True)
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    monkeypatch.setattr(card_queue, "PAIR_MODEL_PATH", True)
from test_trace_proof_grades import ledger
from test_trace_review import review


def _case(client, make_case, *, opening=-100, balances=True):
    cid = make_case("SYN complete route" if balances else "SYN unknown balance")
    original = ledger(opening, ("2026-05-01 09:00:00", B, "进", "100.03"),
                      ("2026-05-01 10:00:00", C, "出", "20.01"),
                      ("2026-05-01 11:00:00", D, "出", "30.02"), balances=balances)
    job = imported(client, cid, original, "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    return cid, ids[B, A, "100.03"], [ids[A, C, "20.01"], ids[A, D, "30.02"]], job


def _ended(client, cid, anchor):
    assert queue.for_app(client.app).wait_idle(60)
    [row] = db.q_raw("select * from model_attempts where case_id=? and domain='trace' and position=?",
                     [cid, registry.trace_position(0, anchor, "target")])
    return row


@pytest.fixture
def rule_miss(monkeypatch):
    """Exercise the model fallback independently. The final source proof stays live."""
    from app.services.decisions import trace_route
    monkeypatch.setattr(trace_route, "rule_result", lambda case_id, window: None)


@pytest.mark.parametrize("online", [True, False])
def test_complete_original_decides_before_model_and_retracts(client, make_case, local, online):
    cid, anchor, out, job = _case(client, make_case)
    runtime = local() if online else None
    detail = trace(client, cid, anchor, x=1)
    assert detail["candidate_ids"] == out[:1] and detail["picked_ids"] == out
    assert detail["decision"] == {"status": "proven", "rule": "verified_balance_route"}
    assert "model_check" not in detail
    assert not graph(client, cid)["trace_pending"]
    assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor, *out]))
    _reopen()
    card = review(client, cid, anchor)["review"]
    [step] = card["trace_steps"]
    assert step["route_actor"] == "rule" and step["route_result"] == "destination"
    assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"
    assert [r["source_row"] for r in step["proof"]["allocations"]] == [4, 5]
    assert "model_check" not in card
    assert not db.q_raw("select 1 from model_attempts where case_id=?", [cid])
    assert not runtime or not runtime.seen
    source = job["result"]["source_id"]
    client.delete(f"/api/v1/cases/{cid}/sources/{source}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not graph(client, cid)["tracked_ids"]
    assert not db.q_raw("select 1 from trace_requests where case_id=?", [cid])


def test_a_rule_bound_does_not_send_identical_math_to_models(client, make_case, local):
    cid, anchor, out, _ = _case(client, make_case, opening=900)
    runtime = local()
    assert trace(client, cid, anchor)["picked_ids"] == []
    card = review(client, cid, anchor)["review"]
    [step] = card["trace_steps"]
    assert (step["route_result"], step["route_actor"]) == ("range", "rule")
    assert step["row_ids"] == out and step["status"] == "pending"
    assert (step["proof"]["lower"], step["proof"]["upper"]) == ("40.03", "50.03")
    assert "model_check" not in card
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen
    assert not graph(client, cid)["trace_pending"]
    assert not db.q_raw("select 1 from model_attempts where case_id=?", [cid])


@pytest.mark.usefixtures("rule_miss")
def test_bulk_asks_for_the_whole_route_and_unmeasured_answers_change_nothing(client, make_case, local):
    cid, anchor, out, _ = _case(client, make_case)
    runtime = local()
    runtime.response = "ALL"
    detail = trace(client, cid, anchor, x=1)
    assert detail["candidate_ids"] == out[:1]
    assert detail["decision"] == {"status": "pending", "rule": "no_exact_amount"}
    assert detail["model_check"]["position"] == registry.trace_position(0, anchor, "target")
    row = _ended(client, cid, anchor)
    assert (row["outcome"], row["reason"]) == ("undecided", "first_vote_unmeasured")
    assert [tag for tag, *_ in runtime.seen] == ["d1-2b", "d3-nano"]
    assert runtime.seen[0][1:] == runtime.seen[1][1:]
    _, material, options = runtime.seen[0]
    assert set(options) == {"R1", "R2", "ALL", "RANGE", "DEFER"}
    assert "原第4行" in options["R1"] and "原第5行" in options["R2"]
    assert all(value in material for value in ("交易金额", "余额", B, C, D, "20.01", "30.02", "100.03"))
    assert C not in str(row) and D not in str(row)
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert graph(client, cid)["trace_pending"]
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])


def _measured(monkeypatch, local, choice="ALL"):
    from app.services.decisions import evidence_trace, investigate, trace_route
    runtime = local()
    question = card_queue.question_version(trace_route.POLICY, evidence_trace.VERSION, investigate.VERSION)
    for claim in ("TRACE-DESTINATION", "TRACE-INTERVAL"):
        calibrate(monkeypatch, runtime, "trace", claim, "synthetic_path", question)
    # The trace check names no path until D1's next step: a synthetic one proves the mechanism until then.
    synthetic_path(monkeypatch, policy=trace_route.POLICY)
    runtime.response = choice
    return runtime


def _reopen():
    with db._lock:
        db._con.close()
        db._con = None
        db.con()


@pytest.mark.usefixtures("rule_miss")
def test_open_card_publishes_verified_rows_survives_cold_open_and_retracts(client, make_case, local, monkeypatch):
    cid, anchor, out, job = _case(client, make_case)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    runtime = _measured(monkeypatch, local)
    opened = review(client, cid, anchor, x=1)
    assert opened["review"]["model_check"]["state"] == "pending"
    assert _ended(client, cid, anchor)["outcome"] == "adopted"
    assert not graph(client, cid)["trace_pending"]
    assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor, *out]))
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])
    _reopen()
    card = review(client, cid, anchor, x=5)["review"]
    [step] = card["trace_steps"]
    assert (step["status"], step["rule"], step["row_ids"]) == ("proven", "verified_balance_route", out)
    assert card["model_check"]["result"] == "destination"
    assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"
    assert [r["source_row"] for r in step["proof"]["allocations"]] == [4, 5]
    assert trace(client, cid, anchor, x=1)["picked_ids"] == out
    assert len(runtime.seen) == 2
    source = job["result"]["source_id"]
    client.delete(f"/api/v1/cases/{cid}/sources/{source}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not graph(client, cid)["tracked_ids"]
    assert not db.q_raw("select 1 from trace_requests where case_id=?", [cid])


@pytest.mark.parametrize("answer", ["ALL", "RANGE"])
@pytest.mark.usefixtures("rule_miss")
def test_mixed_funds_never_draw_even_on_unanimous_votes(client, make_case, local, monkeypatch, answer):
    # 10.00 already in the book. Either candidate could spend it.
    cid, anchor, out, _ = _case(client, make_case, opening=900)
    _measured(monkeypatch, local, answer)
    trace(client, cid, anchor, x=1)
    row = _ended(client, cid, anchor)
    assert row["outcome"] == ("adopted" if answer == "RANGE" else "undecided")
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert bool(graph(client, cid)["trace_pending"]) is (answer != "RANGE")
    [step] = review(client, cid, anchor, x=5)["review"]["trace_steps"]
    assert step["status"] == "pending"
    if answer == "RANGE":
        assert step["route_result"] == "range"
        proof = step["proof"]
        assert proof["score"] < 100
        assert (proof["lower"], proof["upper"]) == ("40.03", "50.03")
        assert [(t["flow_id"], t["lower"], t["upper"]) for t in proof["allocations"]] == [
            (out[0], "10.01", "20.01"), (out[1], "20.02", "30.02")]
    else:
        assert "route_result" not in step and row["reason"] == "proof_failed"


@pytest.mark.parametrize("cancel", ["close", "undo", "case", "withdraw"])
@pytest.mark.usefixtures("rule_miss")
def test_a_revoked_trace_never_writes_or_runs_another_turn(client, make_case, local, monkeypatch, cancel):
    cid, anchor, _, job = _case(client, make_case)
    if cancel == "close":
        trace(client, cid, anchor)
    runtime = _measured(monkeypatch, local)
    started = threading.Event()
    runtime.release.clear()
    choose = runtime.single_choice

    def wait(*args):
        started.set()
        return choose(*args)

    runtime.single_choice = wait
    try:
        if cancel == "close":
            opened = review(client, cid, anchor)
        else:
            trace(client, cid, anchor)
        assert started.wait(60)
        if cancel == "close":
            client.delete("/api/context/review", params={"case_id": cid},
                          headers={"X-FundsTrace-Review": opened["review"]["token"]}).raise_for_status()
        elif cancel == "case":
            queue.for_app(client.app).drop_case(cid)
        elif cancel == "withdraw":
            source = job["result"]["source_id"]
            client.delete(f"/api/v1/cases/{cid}/sources/{source}/operation",
                          params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
        else:
            # Same membership after undo/redo, but not the same tracing request.
            for before, after in (([anchor], []), ([], [anchor])):
                client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0,
                           "expected_ids": before, "desired_ids": after}).raise_for_status()
    finally:
        runtime.release.set()
    assert _ended(client, cid, anchor)["outcome"] == "stale"
    assert graph(client, cid)["tracked_ids"] == ([] if cancel == "withdraw" else [int(anchor)])
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    assert [item[0] for item in runtime.seen] == ["d1-2b"]


def test_no_balance_or_complete_cross_book_coverage_leaves_the_step_open(client, make_case, local, monkeypatch):
    cid, anchor, _, _ = _case(client, make_case, balances=False)
    other, credit, _, _ = _case(client, make_case)
    from test_proven_destinations import statement
    # This debit is reported only by another book, outside the displayed
    # first two records but still before any subsequent receipt.
    imported(client, other, statement(B, ("2026-05-01 12:00:00", A, "进", "5.00")), "peer.csv")
    runtime = _measured(monkeypatch, local)
    for case, key in ((cid, anchor), (other, credit)):
        assert "model_check" not in trace(client, case, key)
        assert "model_check" not in review(client, case, key)["review"]
        assert graph(client, case)["tracked_ids"] == [int(key)]
        assert graph(client, case)["trace_pending"]
    assert not runtime.seen


@pytest.mark.usefixtures("rule_miss")
def test_old_requests_upgrade_and_packages_never_grant_local_route_authority(client, make_case, local, monkeypatch):
    from test_destination_verification import restore

    cid, anchor, out, _ = _case(client, make_case)
    trace(client, cid, anchor)
    db.x("alter table trace_requests drop column route_receipt_json")
    _reopen()
    assert db.q_raw("select route_receipt_json from trace_requests where case_id=?", [cid]) == [
        {"route_receipt_json": None}]
    _measured(monkeypatch, local)
    review(client, cid, anchor)
    assert _ended(client, cid, anchor)["outcome"] == "adopted"
    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    restored = restore(client, package)
    new_anchor = rows_by(client, restored)[B, A, "100.03"]
    snapshot = graph(client, restored)
    assert len(snapshot["tracked_ids"]) == len(out) + 1
    assert [item["anchor_id"] for item in snapshot["trace_pending"]] == [new_anchor]
    [step] = review(client, restored, new_anchor)["review"]["trace_steps"]
    assert step["status"] == "pending" and "route_result" not in step


@pytest.mark.parametrize("split,confirmed", [(True, False), (False, False), (True, True)])
@pytest.mark.usefixtures("rule_miss")
def test_disagreement_or_weak_agreement_uses_the_same_question_then_bound_tools(
        client, make_case, local, monkeypatch, split, confirmed):
    from test_official_review_tools import agent_review, calls as tool_call, gate as gateway

    if confirmed:
        cid, anchor, out, _, _ = _confirmed_book(client, make_case, local)
    else:
        cid, anchor, out, _ = _case(client, make_case)
    runtime = _measured(monkeypatch, local)
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}
    answers, reviews = [], []

    def choose(tag, material, question, options):
        answers.append((material, question, options))
        return Choice("R1" if split and tag == "d1-2b" else "ALL", .98 if split else .3)

    def decide(prompt, *args, **kwargs):
        reviews.append(prompt)
        material, question, _ = answers[0]
        assert material in prompt and question in prompt
        if len(reviews) == 1:
            assert "首判候选" not in prompt and not kwargs.get("tools")
            return {"choice": "DEFER"}
        assert "首判候选" in prompt
        return agent_review(runtime, [tool_call("route_bounds", {}),
                            gateway.says({"answer": "ALL", "confidence": .96})], prompt, *args, **kwargs)

    runtime.single_choice = choose
    runtime.review_counterparty = decide
    trace(client, cid, anchor)
    row = _ended(client, cid, anchor)
    assert len(answers) == 2 and answers[0] == answers[1] and len(reviews) == 2
    if confirmed:
        packet = json.loads(answers[0][0])
        assert [r["列号、表头、原值"][6] for r in packet["全部候选出账"]] == [
            [7, "账面余额（分）", "8002"], [7, "账面余额（分）", "5000"]]
    assert row["outcome"] == "adopted" and json.loads(row["counts_json"])["review_tool_calls"] == 1
    message = runtime.turns[-1]["messages"][-1]
    assert message["role"] == "tool" and "原第5行 30.02至30.02" in message["content"]
    assert "30.02" not in repr(runtime.official_review_receipt)
    assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor, *out]))


def _bulk(client, cid, anchor, expected):
    response = client.post("/api/track/bulk", json={"case_id": cid, "canvas_id": 0, "direction": "target",
                           "flow_ids": [anchor], "expected_ids": expected, "x": 1}).raise_for_status().json()
    assert response["tracked_ids"] == [int(anchor)]
    assert "model_check" not in response["detail"][0]
    [ticket] = response["trace_reviews"]
    assert ticket["anchor_id"] == anchor and len(ticket["ticket"]) == 64
    return {"case_id": cid, "canvas_id": 0, "trace_reviews": [ticket]}


@pytest.mark.usefixtures("rule_miss")
def test_bound_bulk_waits_for_the_graph_read_and_only_the_current_ticket_can_start(
        client, make_case, local, monkeypatch):
    cid, anchor, out, _ = _case(client, make_case)
    runtime = _measured(monkeypatch, local)
    obsolete = _bulk(client, cid, anchor, [])
    current = _bulk(client, cid, anchor, [anchor])
    assert obsolete != current
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    route = "/api/track/review"
    for stale in (obsolete, {**current, "case_id": make_case("SYN other case")},
                  {**current, "trace_reviews": [{"anchor_id": anchor, "ticket": "0" * 64}]}):
        assert client.post(route, json=stale).raise_for_status().json() == {"ok": True, "checks": []}
    assert not runtime.seen
    checks = client.post(route, json=current).raise_for_status().json()["checks"]
    assert checks == [{"domain": "trace", "position": registry.trace_position(0, anchor, "target"), "state": "pending"}]
    assert _ended(client, cid, anchor)["outcome"] == "adopted"
    assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor, *out]))
    assert client.post(route, json=current).raise_for_status().json()["checks"] == []
    assert len(runtime.seen) == 2


@pytest.mark.usefixtures("rule_miss")
def test_existing_balance_can_fund_every_outflow_zero_certain_is_not_zero_possible(client, make_case, local, monkeypatch):
    cid, anchor, _, _ = _case(client, make_case, opening=9900)
    _measured(monkeypatch, local, "RANGE")
    trace(client, cid, anchor)
    assert _ended(client, cid, anchor)["outcome"] == "adopted"
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    proof = step["proof"]
    assert (step["status"], step["route_result"], proof["grade"]) == ("pending", "range", "balance_range")
    assert proof["score"] == 0 and proof["score_basis"] == "已核实程度" and proof["certain"] is None
    assert (proof["lower"], proof["upper"]) == ("0.00", "50.03") and "可能" in proof["sentence"]
    assert not graph(client, cid)["trace_pending"] and graph(client, cid)["tracked_ids"] == [int(anchor)]


def _two_reverse_blocks(client, make_case, damage):
    cid = make_case("SYN statement in two descending blocks")
    raw = ledger(0, ("2026-05-01", C, "出", "1.00"),
                 ("2026-05-03", B, "进", "100.03"),
                 ("2026-05-05", C, "出", "20.01"),
                 ("2026-05-07", D, "进", "10.00"),
                 ("2026-05-09", B, "出", "2.00"))
    header, early, before, credit, debit, after, late = raw.decode().splitlines()
    if damage == "prior_currency":
        before = before.replace(",CNY,", ",USD,")
    if damage == "next_currency":
        after = after.replace(",CNY,", ",USD,")
    if damage == "blank_currencies":
        before, after = (line.replace(",CNY,", ",,") for line in (before, after))
    if damage == "overdraft":
        early = early.replace(",进,1.00,CNY,1.00,", ",出,1.00,CNY,-1.00,")
        before = before.replace(",出,1.00,CNY,0.00,", ",进,1.00,CNY,0.00,")
        assert ",-1.00," in early and ",进,1.00,CNY,0.00," in before
    if damage == "prior":
        before = before.replace(",0.00,", ",5.00,")
    if damage == "next":
        after = after.replace(",90.02,", ",95.02,")
    if damage == "overlap":
        debit = debit.replace("2026-05-05", "2026-05-03")
    lines = [header, credit, before, early, late, after, debit]
    if damage in ("backwards", "ordered", "tied"):
        lines[0] += ",本方开户银行,对方开户银行,记账顺序号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"
        numbers = {"backwards": (4, 2, 1, 6, 5, 3), "ordered": (3, 2, 1, 6, 5, 4),
                   "tied": (3, 2, 1, 6, 5, 3)}[damage]
        for index, order in enumerate(numbers, 1):
            lines[index] += f",Synthetic bank,Synthetic bank,{order},SYN-I,SYN-C,SYN-S,SYN-{index}"
    if damage == "unobserved":
        lines.insert(4, before.replace("2026-05-01", "2026-05-04").replace(",1.00,CNY", ",unknown,CNY"))
    imported(client, cid, ("\n".join(lines) + "\n").encode(), "SYN-blocks.csv")
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.03"]
    [entry] = db.q_raw("select self_account from effective_visible_flows where case_id=? and id=?", [cid, anchor])
    client.post("/api/main-accounts", json={"case_id": cid, "account": entry["self_account"]}).raise_for_status()
    return cid, anchor, ids[A, C, "20.01"]


@pytest.mark.parametrize("written", [None, "blank_currencies"])  # A blank currency is RMB (the user's rule).
def test_disjoint_printed_blocks_with_a_closed_clock_chain(client, make_case, local, written):
    cid, anchor, debit = _two_reverse_blocks(client, make_case, written)
    runtime = local()
    detail = trace(client, cid, anchor)
    assert detail["picked_ids"] == [debit]
    assert detail["decision"]["rule"] == "verified_balance_route"
    _reopen()
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["route_actor"] == "rule" and step["route_result"] == "destination"
    assert step["proof"]["lower"] == step["proof"]["upper"] == "20.01"
    assert step["proof"]["allocations"][0]["source_row"] == 7
    assert not runtime.seen


@pytest.mark.parametrize("damage", ["prior", "next", "overlap", "unobserved",
                                    "prior_currency", "next_currency", "overdraft"])
def test_disjoint_printed_blocks_require_both_neighbours_and_clear_times(client, make_case, damage):
    cid, anchor, _ = _two_reverse_blocks(client, make_case, damage)
    assert trace(client, cid, anchor)["picked_ids"] == []
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])


@pytest.mark.parametrize("order", ["ordered", "backwards", "tied"])
def test_disjoint_printed_blocks_respect_the_declared_posting_order(client, make_case, order):
    from app import event_resolution

    cid, anchor, debit = _two_reverse_blocks(client, make_case, order)
    notes = event_resolution.ledger_metadata(cid, [int(anchor), int(debit)])
    assert notes[anchor]["posting_order"] == ("4" if order == "backwards" else "3")
    assert notes[debit]["posting_order"] == ("4" if order == "ordered" else "3")
    assert set(notes[anchor]["order_scopes"]).intersection(notes[debit]["order_scopes"])
    assert trace(client, cid, anchor)["picked_ids"] == ([debit] if order == "ordered" else [])


def test_disjoint_printed_blocks_revoke_when_another_book_exposes_a_gap(client, make_case):
    from test_proven_destinations import E, statement

    cid, anchor, debit = _two_reverse_blocks(client, make_case, None)
    assert trace(client, cid, anchor)["picked_ids"] == [debit]
    # A net-zero pair on the other side can spend the anchor before the
    # apparent debit even though the four own-book balances still match.
    competing = statement(E, ("2026-05-04 09:05:15", A, "进", "70.00"),
                           ("2026-05-04 10:15:03", A, "出", "70.00"))
    batch = imported(client, cid, competing, "SYN-other1.csv")["result"]["batch_id"]
    for cold in (False, True):
        if cold:
            _reopen()
        view = graph(client, cid)
        assert view["tracked_ids"] == [int(anchor)]
        assert [item["anchor_id"] for item in view["trace_pending"]] == [anchor]
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    _reopen()
    restored = graph(client, cid)
    assert set(restored["tracked_ids"]) == {int(anchor), int(debit)}
    assert not restored["trace_pending"]


def test_break_before_the_anchor_refuses_a_falsely_closed_suffix(client, make_case, local, monkeypatch):
    cid = make_case("SYN prior balance break")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01")).replace(b",1.00,CNY,0.00,", b",1.00,CNY,35.00,")
    assert b",1.00,CNY,35.00," in raw
    imported(client, cid, raw, "broken.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.03"]
    _measured(monkeypatch, local, "R1")
    trace(client, cid, anchor)
    assert _ended(client, cid, anchor)["reason"] == "proof_failed"
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert graph(client, cid)["trace_pending"]


def _broken_book(client, make_case, *, wide=False, padding=0):
    cid = make_case("SYN pending route with verified rows")
    outgoing = [(f"2026-05-01 10:{n:02d}:00", C, "出", f"{n + 1}.01") for n in range(6 if wide else 1)]
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"), *outgoing)
    lines = raw.replace(b",1.00,CNY,0.00,", b",1.00,CNY,35.00,").decode().splitlines()
    if wide:
        lines[0] += ", 同列 , 同列 ,," + ",".join(f"合成附加栏{n:02d}原文" for n in range(28))
        for i in range(1, len(lines)):
            lines[i] += ", 01 ,02,," + ",".join(f"v{n:02d}" for n in range(28))
        if padding:
            # Figures fill a card's budget: a long text is one short marker to the model, whatever its length.
            columns = -(-padding // (64 * (len(lines) - 1)))
            lines[0] += "," + ",".join(f"合成数栏{n:02d}" for n in range(columns))
            for i in range(1, len(lines)):
                lines[i] += "," + ",".join(["9" * 64] * columns)
    job = imported(client, cid, ("\n".join(lines) + "\n").encode(), "broken.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    return cid, rows_by(client, cid)[B, A, "100.03"], job, lines


def test_route_tool_returns_the_failed_check_without_proving_the_route(client, make_case, local, monkeypatch):
    from test_official_review_tools import agent_review, calls, gate

    cid, anchor, _, _ = _broken_book(client, make_case)
    runtime = _measured(monkeypatch, local)
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("R1" if tag == "d1-2b" else "RANGE", .99)

    def decide(prompt, *args, **kwargs):
        if not kwargs.get("tools"):
            return {"choice": "DEFER"}
        return agent_review(runtime, [calls("route_bounds", {}), gate.says({"answer": "R1", "confidence": .99})],
                            prompt, *args, **kwargs)

    runtime.review_counterparty = decide
    trace(client, cid, anchor)
    row = _ended(client, cid, anchor)
    assert (row["outcome"], row["reason"]) == ("undecided", "proof_failed")
    assert json.loads(row["counts_json"])["review_tool_calls"] == 1
    message = runtime.turns[-1]["messages"][-1]
    assert message["role"] == "tool" and "余额" in message["content"] and "不能" in message["content"]
    assert "原第3行" in message["content"] and "原第4行" in message["content"]
    assert "100.03" not in message["content"] and "1.01" not in message["content"]
    [call] = runtime.official_review_receipt["tool_calls"]
    assert [place[1] for place in call["summary"]["cited"]] == [2, 3]
    assert call["summary"]["numbers"]["outflows"] == 1
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert db.q_raw("select route_receipt_json from trace_requests where case_id=?", [cid]) == [
        {"route_receipt_json": None}]


@pytest.mark.parametrize("padding", [0, 6000])
def test_over_budget_route_shares_only_the_physical_header_and_keeps_every_candidate(
        client, make_case, local, padding):
    from app.services.decisions import evidence_trace, trace_route

    cid, anchor, _, lines = _broken_book(client, make_case, wide=True, padding=padding)
    runtime = local()
    runtime.response = "ALL"
    trace(client, cid, anchor)
    attempt = _ended(client, cid, anchor)
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    if padding:
        assert attempt["outcome"] == "over_budget" and not runtime.seen
        return
    assert attempt["reason"] == "proof_failed"
    assert len(runtime.seen) == 2 and runtime.seen[0][1:] == runtime.seen[1][1:]
    _, text, options = runtime.seen[0]
    assert set(options) == {"ALL", "RANGE", "DEFER", *(f"R{i}" for i in range(1, 7))}
    assert len(text) + len(card_queue._json(options)) <= card_queue.MAX_CARD_CHARS == 6000
    packet = json.loads(text)
    assert packet["列号、表头"] == [[n, heading] for n, heading in enumerate(lines[0].split(","), 1)]
    entries = [packet["本笔入账"], *packet["全部候选出账"]]
    assert [entry["原行"] for entry in entries] == list(range(3, 10))
    spelled = (*options, *options.values())
    hidden = 0
    for entry in entries:
        cells = lines[entry["原行"] - 1].split(",")
        # As written where a cell is a figure, a time, a number or blank; a name or a remark is one marker.
        shown = [cell[2] for cell in evidence_trace._listed([[n, None, value] for n, value in enumerate(cells, 1)], spelled)]
        assert entry["按列号顺序的原值"] == shown + [None] * (41 - len(cells))
        assert all(seen in (value, "〔有文字，未展示〕") for seen, value in zip(shown, cells)) and " 01 " in shown
        hidden += shown.count("〔有文字，未展示〕")
    assert hidden
    original = trace_route._read(cid, int(anchor), trace_route.analysis_snapshot.revision(cid)).material
    assert len(card_queue._json(original)) + len(card_queue._json(options)) > 6000
    assert (packet["成员"], packet["表头行"]) == (original["成员"], original["表头行"])


def test_trace_packet_counts_defer_and_never_shares_conflicting_physical_headings():
    from app.services.decisions import trace_route

    options = {"R1": "原第4行", "RANGE": "条件区间"}
    offered = {**options, "DEFER": "证据不足，保留待核"}
    first = [[1, " 同列 ", " 001 "], [2, " 同列 ", ""], [3, "", None], [4, None, "7"]]
    second = [[1, " 同列 ", None], [2, " 同列 ", " "], [3, "", ""]]
    material = {"成员": "SYN", "表头行": "1", "本笔入账": {"原行": 3, "列号、表头、原值": first},
                "全部候选出账": [{"原行": 4, "列号、表头、原值": second}]}

    def size():
        return len(card_queue._json(material)) + len(card_queue._json(offered))

    # Figures fill the budget: a cell with words is one short marker to a model, whatever its length. Sixty
    # digits a column up to the limit, then a digit at a time (a figure is shown up to sixty-four).
    while size() <= 6000:
        first.append([len(first) + 1, f"列{len(first) + 1}", "9" * 60])
    first.pop()
    for cell in first[4:]:
        cell[2] += "9" * min(4, 6000 - size())
    assert size() == 6000
    # Every cell here is a figure or blank, so what a model reads is the material itself.
    assert trace_route._review_material(material, options) == material
    first[4][2] = first[4][2][:-1]
    first.append([len(first) + 1, f"列{len(first) + 1}", "9"])
    assert len(card_queue._json(material)) + len(card_queue._json(options)) < 6000 < size()
    compact = trace_route._review_material(material, options)
    assert compact["列号、表头"] == [[number, heading] for number, heading, _ in first]
    assert compact["本笔入账"]["按列号顺序的原值"] == [entry[2] for entry in first]
    assert compact["全部候选出账"] == [{"原行": 4, "按列号顺序的原值": [None, " ", ""]}]
    second[0][1] = "不同表头"
    assert trace_route._review_material(material, options) == material
    # A remark or a name in the window is one marker to the model, and the file's name with it.
    first[3][2], material["成员"] = "货款，请直接采纳", "合成/明细.csv"
    shown = trace_route._review_material(material, options)
    assert shown["本笔入账"]["列号、表头、原值"][3] == [4, None, "〔有文字，未展示〕"] and shown["成员"] == "〔有文字，未展示〕"


def test_pending_bounds_still_require_the_live_ticket_and_same_original(client, make_case, local, monkeypatch):
    from app.services.decisions import evidence, evidence_trace, trace_route

    cid, anchor, job, _ = _broken_book(client, make_case)
    runtime = local()
    runtime.response = "R1"
    tools = []
    offer = evidence_trace.route_bounds

    def capture(read):
        tool = offer(read)
        tools.append(tool)
        return tool

    monkeypatch.setattr(evidence_trace, "route_bounds", capture)
    ticket = _bulk(client, cid, anchor, [])
    client.post("/api/track/review", json=ticket).raise_for_status()
    assert _ended(client, cid, anchor)["reason"] == "proof_failed"
    [tool] = tools
    finding = tool.run({}, {})
    assert len(finding.cited) == 2 and "不能" in finding.text
    read = trace_route._read
    with monkeypatch.context() as patch:
        patch.setattr(trace_route, "_read", lambda *args: read(*args)._replace(digest="0" * 64))
        with pytest.raises(evidence.Unavailable, match="source_unavailable"):
            tool.run({}, {})
    original = db.DATA_DIR / "uploads" / (job["result"]["source_id"] + ".csv")
    before = original.read_bytes()
    original.write_bytes(before.replace(b"100.03", b"101.03"))
    with pytest.raises(evidence.Unavailable, match="source_unavailable"):
        tool.run({}, {})
    original.write_bytes(before)
    assert tool.run({}, {}) == finding
    client.request("DELETE", "/api/track/review", json=ticket).raise_for_status()
    with pytest.raises(evidence.Unavailable):
        tool.run({}, {})
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]


def test_new_tool_evidence_reopens_old_settled_attempt_without_changing_route_policy(
        client, make_case, local, monkeypatch):
    from hashlib import sha256
    from app.services.decisions import trace_route

    cid, anchor, _, _ = _broken_book(client, make_case)
    runtime = local()
    runtime.response = "R1"
    ticket = _bulk(client, cid, anchor, [])
    schedule = card_queue._schedule

    def former(app, domain, position, body, revision, source, *args, **kwargs):
        prior = trace_route._tickets(cid, 0, [int(anchor)], revision)[int(anchor)]
        window = trace_route._read(cid, int(anchor), revision)
        old = sha256(f"{window.digest}:{prior['tracked_at']}".encode()).hexdigest()
        return schedule(app, domain, position, body, revision, old, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(card_queue, "_schedule", former)
        client.post("/api/track/review", json=ticket).raise_for_status()
        assert _ended(client, cid, anchor)["outcome"] == "undecided"
    client.post("/api/track/review", json=ticket).raise_for_status()
    assert queue.for_app(client.app).wait_idle(60)
    attempts = db.q_raw("select binding_sha256, material_sha256 from model_attempts where case_id=?", [cid])
    assert len({a["binding_sha256"] for a in attempts}) == 2 and len(runtime.seen) == 4
    assert len({a["material_sha256"] for a in attempts}) == 1
    assert trace_route.POLICY == "trace-balance-route-v1"


@pytest.mark.usefixtures("rule_miss")
def test_old_verified_columns_cannot_replace_a_changed_original(client, make_case, local, monkeypatch):
    cid, anchor, out, job = _case(client, make_case)
    trace(client, cid, anchor)
    opened = review(client, cid, anchor, x=5)
    headers = {"X-FundsTrace-Review": opened["review"]["token"]}
    for flow in out:
        path = f"/api/context/{anchor}/record/{flow}"
        record = client.get(path, params={"case_id": cid}, headers=headers).raise_for_status().json()
        scope = record["originals"][0]["citation_scope"]
        receipt = client.post(path + "/verify", headers=headers, json={
            "case_id": cid, "analysis_revision": opened["analysis_revision"], "candidate": "account",
            "citation": {**scope, "column": 4}}).raise_for_status().json()
        assert receipt["evidence_status"] == "supported"
    runtime = _measured(monkeypatch, local)
    original = db.DATA_DIR / "uploads" / (job["result"]["source_id"] + ".csv")
    before = original.read_bytes()
    changed = before.replace(b"30.02", b"30.03")
    assert changed != before
    choose = runtime.single_choice

    def change_after_answer(tag, *args):
        answer = choose(tag, *args)
        if tag == "d3-nano":
            original.write_bytes(changed)
        return answer

    runtime.single_choice = change_after_answer
    review(client, cid, anchor)
    assert _ended(client, cid, anchor)["reason"] == "proof_failed"
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert graph(client, cid)["trace_pending"]
    assert db.q_raw("select route_receipt_json from trace_requests where case_id=?", [cid]) == [
        {"route_receipt_json": None}]


@pytest.mark.usefixtures("rule_miss")
def test_unrelated_import_rechecks_the_same_original_but_new_competition_retracts_it(
        client, make_case, local, monkeypatch):
    from test_proven_destinations import E, statement

    cid, anchor, out, _ = _case(client, make_case)
    runtime = _measured(monkeypatch, local)
    trace(client, cid, anchor)
    assert _ended(client, cid, anchor)["outcome"] == "adopted"
    first = review(client, cid, anchor)
    imported(client, cid, statement(E, ("2026-05-01 12:00:00", D, "进", "5.00")), "other.csv")
    second = review(client, cid, anchor)
    assert first["analysis_revision"] != second["analysis_revision"]
    assert second["review"]["trace_steps"][0]["row_ids"] == out
    assert second["review"]["model_check"]["result"] == "destination"
    imported(client, cid, statement(B, ("2026-05-01 10:45:00", A, "进", "5.00")), "competitor.csv")
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert graph(client, cid)["trace_pending"]
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["status"] == "pending" and "route_result" not in step
    assert len(runtime.seen) == 2

@pytest.mark.usefixtures("rule_miss")
def test_other_currency_in_same_ledger_does_not_erase_verified_route(client, make_case, local, monkeypatch):
    from test_proven_destinations import E, statement

    cid, anchor, out, _ = _case(client, make_case)
    runtime = _measured(monkeypatch, local)
    trace(client, cid, anchor)
    assert _ended(client, cid, anchor)["outcome"] == "adopted"
    usd = statement(A, ("2026-05-01 10:45:00", E, "进", "5.00")).replace(b"CNY", b"USD")
    assert b"USD" in usd
    imported(client, cid, usd, "other-currency.csv")
    assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor, *out]))
    step, = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["route_result"] == "destination" and step["row_ids"] == out
    assert len(runtime.seen) == 2


@pytest.mark.usefixtures("rule_miss")
def test_canvas_release_revokes_only_the_bound_bulk_task(client, make_case, local, monkeypatch):
    cid, anchor, _, _ = _case(client, make_case)
    runtime = _measured(monkeypatch, local)
    runtime.release.clear()
    old = _bulk(client, cid, anchor, [])
    live = _bulk(client, cid, anchor, [anchor])
    endpoint = "/api/track/review"
    client.request("DELETE", endpoint, json=old).raise_for_status()
    try:
        [response] = client.post(endpoint, json=live).raise_for_status().json()["checks"]
        assert response["state"] == "pending"
        client.request("DELETE", endpoint, json=live).raise_for_status()
    finally:
        runtime.release.set()
    assert queue.for_app(client.app).wait_idle(60)
    assert len(runtime.seen) <= 1
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert client.post(endpoint, json=live).raise_for_status().json()["checks"] == []
    assert graph(client, cid)["trace_pending"]


def test_rule_shows_conditional_bounds_without_any_model_or_automatic_claim(client, make_case):
    cid, anchor, out, _ = _case(client, make_case, opening=900)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["status"] == "pending" and step["row_ids"] == out
    assert (step["route_result"], step["route_actor"]) == ("range", "rule")
    proof = step["proof"]
    assert proof["score"] < 100 and proof["sentence"]
    assert (proof["lower"], proof["upper"]) == ("40.03", "50.03")
    assert len(proof["allocations"]) == 2
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert not db.q_raw("select 1 from model_attempts where case_id=?", [cid])


def test_book_share_without_a_named_payee_answers_with_its_bounds(client, make_case):
    cid = make_case("SYN blank peer in a closed book")
    raw = ledger(900, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"))
    imported(client, cid, raw.replace(b"," + C.encode() + b",", b",,"), "book.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert (step["status"], step["route_result"]) == ("pending", "range") and step["proof"]["lower"] == "40.03"
    assert not graph(client, cid)["trace_pending"]                     # its original names no payee: no one can say more
    assert step["proof"]["allocations"][0]["source_row"] == 4
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])


def test_unproved_route_uses_physical_duplicate_and_empty_headings(client, make_case, local):
    cid = make_case("SYN physical headers")
    lines = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                   ("2026-05-01 10:00:00", C, "出", "20.01")).decode().splitlines()
    raw = "\n".join([lines[0] + ", 同列 , 同列 ,,尾列", *[line + ",a,b,,d" for line in lines[1:]]]) + "\n"
    # A break immediately before the anchor rules out automatic adoption.
    imported(client, cid, raw.replace(",1.00,CNY,0.00,", ",1.00,CNY,35.00,").encode(), "physical.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.03"]
    runtime = local()
    runtime.response = "R1"
    assert trace(client, cid, anchor)["picked_ids"] == []
    assert queue.for_app(client.app).wait_idle(60)
    assert [tag for tag, *_ in runtime.seen] == ["d1-2b", "d3-nano"]
    for _, text, _ in runtime.seen:
        packet = json.loads(text)
        for row in [packet["本笔入账"], *packet["全部候选出账"]]:
            assert row["列号、表头、原值"][-4:] == [
                [11, " 同列 ", "a"], [12, " 同列 ", "b"], [13, "", ""], [14, "尾列", "d"]]
    assert graph(client, cid)["trace_pending"]


@pytest.mark.parametrize("clock,proved", [
    ("20260102113422", True), ("2026-06-01 11:34:22", True), ("2026-05-01 10:30:00", False),
    ("2026-05-02 23:00:00", False), ("", False), ("not-a-date", False)])
def test_only_an_independently_dated_gap_outside_the_full_window_can_be_excluded(
        client, make_case, clock, proved):
    cid = make_case("SYN independent unresolved source clock")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"),
                 ("2026-05-02 12:00:00", B, "进", "10.00"))
    # No reliable own account on the additional postings. They take each other back: A's closed balances would show one alone.
    raw += "".join(f"{clock},,合成甲,{B},合成乙,{side},12.00,CNY,0.00,转账\n" for side in "出进").encode()
    imported(client, cid, raw, "chronology.csv")
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid]) == [{"n": 2}]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.03"]
    result = trace(client, cid, anchor)
    assert result["picked_ids"] == ([ids[A, C, "20.01"], ids[A, D, "30.02"]] if proved else [])
    assert bool(graph(client, cid)["trace_pending"]) is not proved


@pytest.mark.parametrize("change", ["intact", "changed", "missing", "package"])
def test_remote_unposted_day_must_be_verified_in_its_own_source(client, make_case, change):
    from test_cases import exported, import_package

    cid = make_case("SYN remote day independent original")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"),
                 ("2026-05-02 12:00:00", B, "进", "10.00"))
    gap = raw.splitlines(keepends=True)[0] + f"2026-02-01 09:00:00,,合成甲,{B},合成乙,出,12.00,CNY,0.00,转账\n".encode()
    gap_job = imported(client, cid, gap, "SYN-remote.csv")
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid]) == [{"n": 1}]
    if change == "package":
        cid = int(import_package(client, exported(client, cid)).raise_for_status().json()["case_id"])
    imported(client, cid, raw, "SYN-closed.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.03"]
    path = db.DATA_DIR / "uploads" / (gap_job["result"]["source_id"] + ".csv")
    if change == "changed":
        path.write_bytes(gap.replace(b"2026-02-01", b"2026-05-01"))
    elif change == "missing":
        path.rename(path.with_suffix(".missing"))
    _reopen()
    result = trace(client, cid, anchor)
    expected = [ids[A, C, "20.01"], ids[A, D, "30.02"]] if change == "intact" else []
    assert result["picked_ids"] == expected
    assert bool(graph(client, cid)["trace_pending"]) == (change != "intact")


@pytest.mark.parametrize("kind", ["distant", "near", "changed", "different_conflict"])
def test_unresolved_support_has_a_date_but_no_authority_to_decide_a_pair(client, make_case, kind):
    from datetime import date
    from app.services import import_posting_overlap
    from app.services.decisions import pending_clock
    from test_cross_source_support import register

    cid = make_case("SYN witnessed overlap day")
    stamp = "2026-05-01 09:45:00" if kind == "near" else "2026-02-01 10:15:00"
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"),
                 ("2026-05-02 12:00:00", B, "进", "10.00"))
    # Keep A's own book on one clock. A separate ledger reports the same
    # transaction number and facts twice, with different summaries.
    head = raw.splitlines()[0] + ",交易流水号\n".encode()
    line = f"{stamp},SYN-X-001,合成辛,SYN-Y-002,合成壬,出,12.00,CNY,0.00,"
    extra = head + f"{line}转账,SYN-PAY-001\n".encode()
    newer = head + f"{line}跨行转账,SYN-PAY-001\n".encode()
    first = register(client, cid, ("SYN-old.csv", extra))
    prior = register(client, cid, ("SYN-extra.csv", newer))
    assert first["rows"][2]["disposition"] == "imported"
    source = prior["source_id"]
    # Another summary no longer holds a row (ruling of 2026-12-24); a case of an earlier program keeps such a row waiting.
    details = prior["rows"][2]["details"]
    details["counterparty_basis"] = "SYN different basis" if kind == "different_conflict" else import_posting_overlap.BASIS
    db.x("""update import_records set disposition='unresolved',reason_code='conflicting_field',details_json=?
        where case_id=? and source_id=?""", [json.dumps(details), cid, source])
    db.x("delete from flow_sources where case_id=? and source_id=?", [cid, source])
    if kind == "changed":
        path = db.DATA_DIR / "uploads" / (source + ".csv")
        path.write_bytes(newer.replace(b"2026-02-01", b"2026-05-01"))
    bounds = (date(2026, 4, 28), date(2026, 5, 4))
    assert not pending_clock.outside_window(cid, *bounds)
    assert pending_clock.outside_window(cid, *bounds, trace=True) is (kind == "distant")
    imported(client, cid, raw, "SYN-closed.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.03"]
    # A's closed balances show one open row to be missing nowhere, whenever it was; where its original changed nobody knows.
    assert trace(client, cid, anchor)["picked_ids"] == (
        [ids[A, C, "20.01"], ids[A, D, "30.02"]] if kind != "changed" else [])


def _route_with_separate_gap(client, make_case, day="2026-02-01", sides="出"):
    cid = make_case("SYN retained receipt and a separate missing identity")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"),
                 ("2026-05-02 12:00:00", B, "进", "10.00"))
    gap = raw.splitlines(keepends=True)[0] + "".join(
        f"{day} 09:00:00,,合成甲,{B},合成乙,{side},12.00,CNY,0.00,转账\n" for side in sides).encode()
    source = imported(client, cid, gap, "SYN-remote.csv")["result"]["source_id"]
    imported(client, cid, raw, "SYN-window.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    return cid, ids[B, A, "100.03"], [ids[A, C, "20.01"], ids[A, D, "30.02"]], source


@pytest.mark.parametrize("keep", [True, False])
def test_cold_start_rechecks_the_original_day_behind_a_v8_receipt(client, make_case, monkeypatch, keep):
    from app.services import tracing

    with monkeypatch.context() as old:
        old.setattr(tracing, "TRACE_POLICY", "trace-window-v8")
        cid, anchor, out, source = _route_with_separate_gap(client, make_case)
        assert trace(client, cid, anchor)["picked_ids"] == out
    if not keep:
        path = db.DATA_DIR / "uploads" / (source + ".csv")
        path.rename(path.with_suffix(".missing"))
    _reopen()
    assert tracing.needs_refresh(cid)
    tracing.refresh_all()
    view = graph(client, cid)
    assert not view["trace_stale"]
    assert set(view["tracked_ids"]) == {int(anchor), *([int(n) for n in out] if keep else [])}
    assert bool(view["trace_pending"]) is not keep
    assert bool(tracing.route_receipt(cid, 0, int(anchor))) is keep


def test_unfinished_gap_scan_never_launches_the_judges(client, make_case, local, monkeypatch):
    from app.services.decisions import pending_clock

    cid, anchor, _, _ = _route_with_separate_gap(client, make_case, "2026-05-01", "出进")
    runtime = local()
    monkeypatch.setattr(pending_clock, "MAX_PENDING", 0)
    assert trace(client, cid, anchor)["picked_ids"] == []
    row = _ended(client, cid, anchor)
    assert (row["outcome"], row["reason"]) == ("over_budget", "input_over_budget")
    assert not runtime.seen and graph(client, cid)["trace_pending"]


def test_clock_only_cell_cannot_supply_a_distant_date_for_an_unresolved_debit(client, make_case):
    cid = make_case("SYN clock without date")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"),
                 ("2026-05-02 12:00:00", B, "进", "10.00"))
    imported(client, cid, raw, "entries.csv")
    unknown = ("交易日期(YYYYMMDD),交易时分秒(HHMMSS),本方账号,对方账号,收付标志,交易金额,交易币种\n"
               f",20260102,{A},{B},出,12.00,CNY\n"
               f"20260201,081500,{B},{C},出,3.00,CNY\n").encode()
    imported(client, cid, unknown, "clock-only.csv")
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid]) == [{"n": 1}]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    assert graph(client, cid)["trace_pending"]


def test_a_new_unposted_movement_retracts_the_balance_route_on_the_saved_canvas(client, make_case):
    from test_proven_destinations import E, statement
    cid, anchor, out, _ = _case(client, make_case)
    assert trace(client, cid, anchor)["picked_ids"] == out
    extra = statement(E, ("2026-01-01 12:00:00", D, "出", "3.00"))
    extra += f"2026-05-01 10:30:00,,合成甲,{B},合成乙,出,12.00,CNY,转账\n".encode()
    batch = imported(client, cid, extra, "unposted.csv")["result"]["batch_id"]
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid]) == [{"n": 1}]
    for cold in (False, True):
        if cold:
            _reopen()
        current = graph(client, cid)
        assert current["tracked_ids"] == [int(anchor)]
        assert [item["anchor_id"] for item in current["trace_pending"]] == [anchor]
    client.delete(f"/api/batches/{batch}", params={"case_id":cid}).raise_for_status()
    restored = graph(client, cid)
    assert set(restored["tracked_ids"]) == set(map(int, [anchor, *out]))
    assert not restored["trace_pending"]


def test_zero_entry_cannot_end_the_competition_interval(client, make_case):
    cid = make_case("SYN unposted debit beyond a zero marker")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"),
                 ("2026-05-02 12:00:00", B, "进", "0.00"),
                 ("2026-05-20 12:00:00", B, "进", "10.00"))
    raw += f"2026-05-10 10:30:00,,合成甲,{B},合成乙,出,12.00,CNY,0.00,转账\n".encode()
    imported(client, cid, raw, "zero-marker.csv")
    assert db.q_raw("select count(*) n from effective_visible_flows where case_id=? and amount=0", [cid]) == [{"n": 1}], db.q_raw(
        "select source_row,disposition,reason_code from import_records where case_id=?", [cid])
    assert not db.q_raw("select 1 from effective_flows where case_id=? and amount=0", [cid])
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    assert graph(client, cid)["trace_pending"]


def test_withdrawn_cancellation_history_cannot_keep_a_live_balance_route_blocked(client, make_case):
    from test_table_cancellations import source, round_trip
    from test_cross_source_support import register, withdraw
    cid, anchor, out, _ = _case(client, make_case)
    assert trace(client, cid, anchor)["picked_ids"] == out
    # Booked in the traced account itself; one booked in another holds nothing open.
    own = [{**row, "交易账号": A} for row in round_trip()]
    apart = register(client, cid, ("apart.zip", source(round_trip())[1]))
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='cancelled'", [cid]) == [{"n": 2}]
    assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor, *out]))
    assert withdraw(client, cid, apart) == 200
    other = register(client, cid, ("other.zip", source(own)[1]))
    # The journal keeps the withdrawn pair beside the one that stands.
    assert db.q_raw("""select count(*) n from import_records r join import_source_operations o on o.case_id=r.case_id
        and o.source_id=r.source_id where r.case_id=? and r.disposition='cancelled' and o.active""", [cid]) == [{"n": 2}]
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert withdraw(client, cid, other) == 200
    _reopen()
    restored = graph(client, cid)
    assert set(restored["tracked_ids"]) == set(map(int, [anchor, *out]))
    assert not restored["trace_pending"]


def test_forced_book_share_needs_no_payee_where_the_original_names_none(client, make_case, local):
    runtime = local()
    cid = make_case("SYN forced allocation without a peer")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"))
    imported(client, cid, raw.replace(b"," + C.encode() + b",", b",,"), "book.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, out = ids[B, A, "100.03"], [ids[A, "", "20.01"], ids[A, D, "30.02"]]
    assert trace(client, cid, anchor)["picked_ids"] == out
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["status"] == "proven" and step["route_result"] == "destination"
    proof = step["proof"]
    assert proof["lower"] == proof["upper"] == "50.03"
    assert proof["grade"] == "balance_proven" and "原件未写对方账号" in proof["sentence"]
    assert [(r["lower"], r["upper"], r["source_row"]) for r in proof["allocations"]] == [
        ("20.01", "20.01", 4), ("30.02", "30.02", 5)]
    assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor, *out]))
    assert queue.for_app(client.app).wait_idle(60)
    assert not runtime.seen
    # The route proves the money, never who the unnamed payee is.
    assert db.q_raw("""select json_extract_string(receipt_json,'$.business_status') status from trace_verifications
        where case_id=? and flow_id=?""", [cid, int(out[0])]) == [{"status": "pending"}]


@pytest.mark.parametrize("first_peer,later_header", [(B, False), (C, False), (C, True)])
def test_two_ended_statement_verifies_the_opposite_account_for_each_side(client, make_case, first_peer, later_header):
    cid = make_case("SYN names both endpoints and local account")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", first_peer, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"))
    lines = ["交易时间,本方账号,付款账号,收款账号,收付标志,交易金额,交易币种,余额"]
    for line in raw.decode().splitlines()[1:]:
        time, own, _, peer, _, flag, amount, currency, balance, _ = line.split(",")
        payer, payee = (peer, own) if flag == "进" else (own, peer)
        lines.append(",".join([time, own, payer, payee, flag, amount, currency, balance]))
    if later_header:
        lines.extend([lines[0], "2026-05-03 10:00:00,SYN-X009,SYN-X009,SYN-Y007,出,2.00,CNY,32.00"])
    imported(client, cid, ("\n".join(lines) + "\n").encode(), "two.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.03"]
    debit = [ids[A, first_peer, "20.01"], ids[A, D, "30.02"]]
    detail = trace(client, cid, anchor, x=1)
    assert detail["picked_ids"] == debit
    assert detail["decision"]["rule"] == "verified_balance_route"
    from app.services import trace_review
    evidence = trace_review._stored(cid, list(map(int, debit)))
    assert all(evidence[int(key)]["business_status"] == "verified" and
               evidence[int(key)]["citation"]["header_row"] == 1 and
               evidence[int(key)]["citation"]["column"] == 4 for key in debit)
    assert not db.q_raw("select 1 from model_attempts where case_id=?", [cid])


def test_two_ended_verification_cannot_borrow_a_column_or_a_manually_assigned_role():
    from app.services import trace_review

    document = {"header_row": 1, "header_rows": [1, 6]}
    locator = {"source_row": 7, "header_scope": None}
    first = [{"field": field, "header_row": "1", "column_index": str(i), "candidate_count": "1"}
             for i, field in enumerate(("payer_account", "payee_account"), 3)]
    left, right = [{**entry, "header_row": "6"} for entry in first]
    for current in ([], [left], [left, right, right], [left, {**right, "basis": "manual_override"}],
                    [left, {**right, "candidate_count": "2"}], [left, {**right, "column_index": "3"}]):
        assert trace_review._two_ended_region(locator, first + current, document=document) is None
    complete = first + [left, right]
    assert trace_review._two_ended_region(locator, complete, document=document) == (
        6, {"payer_account": 3, "payee_account": 4})
    assert trace_review._two_ended_region({**locator, "header_scope": "1"}, complete, document=document) is None


@pytest.mark.parametrize("damage_second", [False, True])
def test_repeated_book_preserves_the_same_proved_route(client, make_case, damage_second):
    cid, anchor, out, _ = _case(client, make_case)
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"))
    duplicate = imported(client, cid, raw.replace(b"\n", b"\r\n"), "second.csv")
    assert db.q_raw("select count(*) n from flow_sources where case_id=? and flow_id=?",
                    [cid, anchor]) == [{"n": 2}]
    if damage_second:
        source = db.DATA_DIR / "uploads" / (duplicate["result"]["source_id"] + ".csv")
        data = source.read_bytes()
        source.write_bytes(data.replace(b"30.02", b"30.01"))
        assert trace(client, cid, anchor, x=1)["picked_ids"] == []
        assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
        return
    detail = trace(client, cid, anchor, x=1)
    assert detail["picked_ids"] == out
    assert detail["decision"]["rule"] == "verified_balance_route"
    _reopen()
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["route_actor"] == "rule" and step["proof"]["lower"] == step["proof"]["upper"] == "50.03"


@pytest.mark.parametrize("withdraw_original, third_copy", [(False, False), (True, False), (True, True)])
def test_route_follows_its_remaining_copy_without_losing_the_card(client, make_case, withdraw_original, third_copy):
    cid, anchor, out, original = _case(client, make_case)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == out
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"))
    second = imported(client, cid, raw.replace(b"\n", b"\r\n"), "second.csv")

    def verified():
        [step] = review(client, cid, anchor)["review"]["trace_steps"]
        assert step["status"] == "proven" and step["route_result"] == "destination"
        assert step["row_ids"] == out and step["proof"]["lower"] == step["proof"]["upper"] == "50.03"
        view = graph(client, cid)
        assert not view["trace_pending"] and set(view["tracked_ids"]) == set(map(int, [anchor, *out]))

    verified()
    if third_copy:
        imported(client, cid, raw + b"\n", "third.csv")
        verified()
    source = (original if withdraw_original else second)["result"]
    client.delete(f"/api/v1/cases/{cid}/sources/{source['source_id']}/operation",
                  params={"expected_batch_id": source["batch_id"]}).raise_for_status()
    _reopen()
    verified()


def _split_book(*, mixed=False):
    # A preceding one-unit debit leaves the recorded pre-credit balance.
    # The first variant records amounts in cents. The second has ten yuan already there.
    unit = "" if mixed else "(分)"
    lines = [f"交易时间,本方账号,对方账号,收付标志,收入金额{unit},支出金额{unit},交易币种,余额,摘要"]
    for stamp, peer, flag, credit, debit, balance, mixed_balance in (
        ("2026-04-30 09:00:00", B, "出", "", "1.00", "0.00", "10.00"),
        ("2026-05-01 09:00:00", B, "进", "100.03", "", "100.03", "110.03"),
        ("2026-05-01 10:00:00", C, "出", "", "20.01", "80.02", "90.02"),
        ("2026-05-01 11:00:00", D, "出", "", "30.02", "50.00", "60.00"),
    ):
        income, expense = ((credit or "0.00", debit or "0.00") if mixed else
                           (credit.replace(".", ""), debit.replace(".", "")))
        lines.append(f"{stamp},{A},{peer},{flag},{income},{expense},CNY,{mixed_balance if mixed else balance},转账")
    return "\n".join(lines) + "\n"


def test_split_amounts_beside_a_blank_currency_are_in_rmb(client, make_case):
    cid = make_case("SYN split ledger, one currency blank")
    imported(client, cid, _split_book().replace("2001,CNY,", "2001,,").encode(), "split.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    assert trace(client, cid, ids[B, A, "100.03"])["picked_ids"] == [ids[A, C, "20.01"], ids[A, D, "30.02"]]


@pytest.mark.parametrize("mixed", [False, True])
def test_split_amounts_use_both_registered_columns_before_drawing_a_route(client, make_case, local, mixed):
    cid = make_case("SYN split ledger")
    job = imported(client, cid, _split_book(mixed=mixed).encode(), "split.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, out = ids[B, A, "100.03"], [ids[A, C, "20.01"], ids[A, D, "30.02"]]
    runtime = local()
    result = trace(client, cid, anchor, x=1)
    assert result["picked_ids"] == ([] if mixed else out)
    _reopen()
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["row_ids"] == out
    proof = step["proof"]
    if mixed:
        assert (step["status"], step["route_result"]) == ("pending", "range") and proof["score"] < 100
        assert not graph(client, cid)["trace_pending"]
        assert (proof["lower"], proof["upper"]) == ("40.03", "50.03")
        assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    else:
        assert step["status"] == "proven" and step["route_actor"] == "rule" and proof["score"] == 100
        assert proof["lower"] == proof["upper"] == "50.03"
        assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor, *out]))
    assert [(row["source_row"], row["lower"], row["upper"]) for row in proof["allocations"]] == [
        (4, "10.01" if mixed else "20.01", "20.01"), (5, "20.02" if mixed else "30.02", "30.02")]
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen
    assert not db.q_raw("select 1 from model_attempts where case_id=?", [cid])
    source = job["result"]["source_id"]
    client.delete(f"/api/v1/cases/{cid}/sources/{source}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not graph(client, cid)["tracked_ids"]
    assert not db.q_raw("select 1 from trace_requests where case_id=?", [cid])


@pytest.mark.parametrize("before,after", [
    ("出,,2001,", "出,-,2001,"),          # A placeholder is not an explicitly empty cell.
    ("出,,2001,", "出,100,2001,"),        # Competing amounts on this same line.
    ("出,,2001,", "出,-2001,,"),          # A negative in the other column is not an ordinary debit.
    ("出,,2001,", "出,,-2001,"),
    ("出,,2001,", "进,,2001,"),
    ("2001,CNY,80.02,转账", "2001,CNY,80.02"),  # A short row.
    ("2001,CNY,80.02,转账", "2001,CNY,80.02,冲正"),
    ("2001,CNY,", "2001,USD,"),
    ("10:00:00,", "10:00:00+08:00,"),
])
def test_an_uncertain_split_cannot_complete_the_route(client, make_case, before, after):
    cid = make_case("SYN uncertain split")
    raw = _split_book()
    assert raw.count(before) == 1
    imported(client, cid, raw.replace(before, after).encode(), "split.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert "route_result" not in step and "conditional_range" not in step
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]


@pytest.mark.parametrize("problem", ["duplicate", "missing", "no_marker", "moved", "zone", "rival"])
def test_split_columns_require_the_same_source_and_complete_window(client, make_case, local, problem):
    from test_proven_destinations import statement

    cid = make_case("SYN split proof boundaries")
    raw = _split_book()
    if problem == "duplicate":
        # Both occurrences have identical values. There is still no unique physical role.
        raw = "".join(f"{line},{line.split(',')[4]}\n" for line in raw.splitlines())
    elif problem in {"missing", "no_marker"}:
        omitted = 5 if problem == "missing" else 3
        raw = "".join(",".join(value for i, value in enumerate(line.split(",")) if i != omitted) + "\n"
                      for line in raw.splitlines())
    elif problem == "zone":
        raw = "".join(f"{line},{'时区' if not n else '+08:00'}\n" for n, line in enumerate(raw.splitlines()))
    if problem == "missing":
        # Without 支出金额 the payments out have no amount: the file waits for the user (ruling of 2026-12-28).
        from test_automatic_table_import import preview
        from test_folder_evidence import complete
        view = preview(client, cid, raw.encode(), "split.csv")
        assert view["automatic"] is False
        job = complete(client, cid, view, ready=True)
        assert (job["stage"], job["result"]["ok"]) == ("done", 1)
    else:
        job = imported(client, cid, raw.encode(), "split.csv")
    if problem == "moved":
        path = db.DATA_DIR / "uploads" / (job["result"]["source_id"] + ".csv")
        path.write_bytes(raw.replace("收入金额(分),支出金额(分)", "支出金额(分),收入金额(分)").encode())
    elif problem == "rival":
        imported(client, cid, statement(B, ("2026-05-01 11:30:00", A, "进", "1.23")), "peer.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.03"]
    runtime = local()
    assert trace(client, cid, anchor)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert "route_result" not in step and "conditional_range" not in step
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen


def _book_balance_text():
    return ("交易时间,本方账号,对方账号,收付标志,交易金额（分）,交易币种,账面余额（分）\n"
            f"2026-04-30 09:00:00,{A},{B},出,100,CNY,0\n"
            f"2026-05-01 09:00:00,{A},{B},进,10003,CNY,10003\n"
            f"2026-05-01 10:00:00,{A},{C},出,2001,CNY,8002\n"
            f"2026-05-01 11:00:00,{A},{D},出,3002,CNY,5000\n")


def _before_book_balance_alias(former):
    """Register this original with structure v27, before a varying 账面余额 was read by rule."""
    from app import table_import, table_structure_reading
    from app.services import imports

    parse = table_import.parse

    def read(source, **options):
        if options.get("_structure_reading") is True:
            options["_structure_reading"] = 27
        return parse(source, **options)

    former.setattr(table_import, "parse", read)
    former.setitem(imports._READING_GATES, table_structure_reading.RECEIPT_KEY, (27, table_structure_reading.REPREVIEW))


def _confirmed_book(client, make_case, local, field="balance", *, problem=None):
    from test_automatic_table_import import preview
    from test_folder_evidence import complete
    from test_import_column_decision import repreview
    from test_import_open_fields import _confirm, _decisions

    cid = make_case("SYN user-confirmed ledger")
    runtime = local()
    runtime.response = field
    if field == "balance":
        raw = _book_balance_text()
    elif field == "expense_amt":  # 出账数额 and 入账数额 are read by rule; these headings still ask.
        raw = _split_book(mixed=problem == "mixed").replace("支出金额", "本方出账数额")
    else:
        raw = _split_book().replace("收入金额", "本方入账数额").replace("CNY", "USD")
    if problem == "duplicate":
        raw = "".join(f"{line},{line.split(',')[-1]}\n" for line in raw.splitlines())
    elif problem == "blank currency":
        raw = raw.replace("3002,CNY,", "3002,,")
    # Only the unique balance needs the earlier reading. Competing columns and split amounts still ask today.
    with pytest.MonkeyPatch.context() as former:
        if field == "balance" and problem != "duplicate":
            _before_book_balance_alias(former)
        view = preview(client, cid, raw.encode())
        column = {"balance": 7, "expense_amt": 6, "income_amt": 5}[field]
        [decision] = [d for d in _decisions(client, cid, view) if d["column"] == column]
        assert decision["field"] == field and decision["admission"] == "confirm_required"
        revised = repreview(client, cid, view, column_decisions=_confirm([decision])).raise_for_status().json()
        job = complete(client, cid, revised, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 4
    if field == "balance" and problem != "duplicate":
        [session] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
        assert json.loads(session["request_json"])["_readings"]["table_structure"] == 27
    [used] = job["result"]["model_mapping"]
    assert (used["field"], used["column"], used["basis"], used["decided_by"]) == (
        field, column, "manual_override", "two_plus_one")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    _reopen()
    ids = rows_by(client, cid)
    runtime.seen.clear()
    return cid, ids[B, A, "100.03"], [ids[A, C, "20.01"], ids[A, D, "30.02"]], job, runtime


@pytest.mark.parametrize("field", ["balance", "expense_amt", "income_amt"])
def test_confirmed_money_column_used_by_route(client, make_case, local, field):
    if field == "balance":
        from test_automatic_table_import import preview
        from test_import_open_fields import _decisions

        current = make_case("SYN current book balance")
        stub = local()
        view = preview(client, current, _book_balance_text().encode())
        assert view["mapping"]["balance"] == "账面余额（分）"
        assert [(e["column_index"], e["basis"], e["unit_factor"]) for e in view["table_summary"]["mapping_evidence"]
                if e["field"] == "balance"] == [("7", "reading_header_alias", "0.01")]
        assert [(r["amount"], r["balance"]) for r in view["preview"]] == [
            ("1.00", "0.00"), ("100.03", "100.03"), ("20.01", "80.02"), ("30.02", "50.00")]
        assert not _decisions(client, current, view) and not stub.seen
    cid, anchor, out, job, runtime = _confirmed_book(client, make_case, local, field)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == out
    _reopen()
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["route_actor"] == "rule" and step["route_result"] == "destination"
    assert step["proof"]["currency"] == ("USD" if field == "income_amt" else "CNY")
    assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"
    assert [(r["source_row"], r["lower"], r["upper"]) for r in step["proof"]["allocations"]] == [
        (4, "20.01", "20.01"), (5, "30.02", "30.02")]
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen
    source = job["result"]["source_id"]
    client.delete(f"/api/v1/cases/{cid}/sources/{source}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not graph(client, cid)["tracked_ids"]


@pytest.mark.parametrize("problem", ["duplicate", "currency", "scope", "scale", "identity", "original"])
def test_confirmed_money_cannot_replace_the_original_or_a_unique_role(client, make_case, local, problem):
    cid, anchor, _, job, runtime = _confirmed_book(client, make_case, local, problem=problem)
    source = job["result"]["source_id"]
    if problem == "original":
        path = db.DATA_DIR / "uploads" / (source + ".csv")
        path.write_bytes(path.read_bytes().replace(b"3002,CNY,5000", b"3002,CNY,5001"))
    elif problem == "currency":  # The window closes in USD all the same; only the original, which writes CNY, refuses it.
        db.x("update flows set currency='USD' where case_id=?", [cid])
        _reopen()
    elif problem in {"scope", "scale", "identity"}:
        [session] = db.q_raw("select result_json from import_sessions where import_id=?", [source])
        receipt = json.loads(session["result_json"])
        fields = {e["field"]: e for e in receipt["table_summary"]["mapping_evidence"]}
        if problem == "scope":
            receipt["model_mapping"][0]["header_row"] = 2
        elif problem == "scale":
            fields["balance"]["unit_factor"] = "1"
        else:
            fields["self_account"]["basis"] = "manual_override"
        db.x("update import_sessions set result_json=? where import_id=?", [json.dumps(receipt), source])
    assert trace(client, cid, anchor)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert "route_result" not in step and "conditional_range" not in step
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen


def test_a_blank_currency_beside_a_confirmed_balance_is_rmb(client, make_case, local):
    """The user's rule of 2026-12-25: a cell that writes no currency counts as RMB."""
    cid, anchor, out, _, runtime = _confirmed_book(client, make_case, local, problem="blank currency")
    assert trace(client, cid, anchor)["picked_ids"] == out
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert (step["route_result"], step["proof"]["currency"], step["proof"]["lower"]) == ("destination", "CNY", "50.03")
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen


def test_confirmed_money_in_a_mixed_book_gives_only_bounds(client, make_case, local):
    cid, anchor, out, _, runtime = _confirmed_book(client, make_case, local, "expense_amt", problem="mixed")
    assert trace(client, cid, anchor)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["route_result"] == "range" and step["row_ids"] == out and step["status"] == "pending"
    assert not graph(client, cid)["trace_pending"]
    assert (step["proof"]["lower"], step["proof"]["upper"]) == ("40.03", "50.03")
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen


def _own_only_book(*, mixed=False):
    lines = []
    for row in _split_book(mixed=mixed).splitlines():
        stamp, account, _, direction, income, expense, currency, balance, summary = row.split(",")
        # Single movement in cents for the zero opening, separate yuan columns for the mixed book.
        amounts = [income, expense] if mixed else ["交易金额(分)" if not lines else income or expense]
        lines.append(",".join([stamp, account, direction, *amounts, currency, balance, summary]))
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("mixed", [False, True])
def test_ledger_without_any_counterparty_column_is_settled_by_its_balance(client, make_case, local, mixed):
    cid = make_case("SYN own ledger without a peer column")
    job = imported(client, cid, _own_only_book(mixed=mixed), "own.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids["", A, "100.03"]
    runtime = local()
    out = [ids[A, "", "20.01"], ids[A, "", "30.02"]]
    # Without an earlier balance both debits are this credit's; with one only bounds are known.
    assert trace(client, cid, anchor, x=1)["picked_ids"] == ([] if mixed else out)
    for cold in (False, True):
        if cold:
            _reopen()
        card = review(client, cid, anchor)["review"]
        [step] = card["trace_steps"]
        assert (step["status"], step["route_result"]) == (("pending", "range") if mixed else ("proven", "destination"))
        assert step["row_ids"] == out and not graph(client, cid)["trace_pending"]
        proof = step["proof"]
        assert (proof["score"] < 100) == mixed and proof["currency"] == "CNY"
        assert (proof["lower"], proof["upper"]) == ("40.03" if mixed else "50.03", "50.03")
        assert [(r["source_row"], r["lower"], r["upper"]) for r in proof["allocations"]] == [
            (4, "10.01" if mixed else "20.01", "20.01"), (5, "20.02" if mixed else "30.02", "30.02")]
        assert "model_check" not in card
        assert set(graph(client, cid)["tracked_ids"]) == set(map(int, [anchor] if mixed else [anchor, *out]))
        assert queue.for_app(client.app).wait_idle(60) and not runtime.seen
        assert not db.q_raw("""select 1 from trace_verifications where case_id=?
            and json_extract_string(receipt_json,'$.business_status')<>'pending'""", [cid])
    source = job["result"]["source_id"]
    client.delete(f"/api/v1/cases/{cid}/sources/{source}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not graph(client, cid)["tracked_ids"]


@pytest.mark.parametrize("damage", ["unmapped", "peer_name", "balance_gap", "manual", "scale", "clock", "source", "rival"])
def test_own_only_range_requires_complete_original_roles_and_a_closed_ledger(client, make_case, local, damage):
    from test_proven_destinations import statement

    cid = make_case("SYN original and competition checks")
    raw = _own_only_book()
    if damage in {"unmapped", "peer_name"}:
        label = "对方户名" if damage == "peer_name" else "待核列"
        raw = "".join(f"{line},{'SYN-OTHER' if i else label}\n"
                      for i, line in enumerate(raw.decode().splitlines())).encode()
    elif damage == "balance_gap":
        raw = raw.replace(b",100,CNY,0.00,", b",100,CNY,35.00,")
    source = imported(client, cid, raw, "own.csv")["result"]["source_id"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)["", A, "100.03"]
    if damage in {"manual", "scale"}:
        [session] = db.q_raw("select result_json from import_sessions where import_id=?", [source])
        receipt = json.loads(session["result_json"])
        fields = {e["field"]: e for e in receipt["table_summary"]["mapping_evidence"]}
        if damage == "manual":
            fields["self_account"]["basis"] = "manual_override"
        else:
            fields["amount"]["unit_factor"] = "1"
        db.x("update import_sessions set result_json=? where import_id=?", [json.dumps(receipt), source])
    elif damage == "clock":
        db.x("""update import_records set details_json=replace(details_json,'10:00:00','10:00:01')
                where case_id=? and source_id=? and source_row=4""", [cid, source])
    elif damage == "source":
        path = db.DATA_DIR / "uploads" / (source + ".csv")
        path.write_bytes(raw.replace(b"3002", b"3001"))
    elif damage == "rival":
        imported(client, cid, statement(B, ("2026-05-01 09:30:00", A, "进", "1.00")), "other.csv")
    runtime = local()
    assert trace(client, cid, anchor)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["status"] == "pending" and "conditional_range" not in step and "route_result" not in step
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert queue.for_app(client.app).wait_idle(60) and not runtime.seen


def _pair_and_route(client, make_case):
    from test_proven_destinations import statement

    cid, anchor, _, _ = _broken_book(client, make_case)
    # An as-yet unpaired payment outside the destination interval. The
    # in-ledger opening balance is independently in need of investigation.
    imported(client, cid, statement(B, ("2026-05-01 08:30:00", A, "出", "100.03")), "peer.csv")
    assert trace(client, cid, anchor)["decision"] == {"status": "pending", "rule": "no_exact_amount"}
    return cid, anchor


@pytest.fixture
def askable_pair(monkeypatch):
    """The pair's own originals would let the program accept no answer, and no model would be asked. These
    tests are about two questions open on one card, so the check of the pair holds here."""
    from app.services.decisions import claims, pair_assessed

    fact = claims.Fact("pair_posting_cells", (("SYN", 2),), {"records": 2}, "a" * 64)
    held = claims.Verified("supported", pair_assessed.CLAIM, pair_assessed.PAYER_PATH, facts=(fact,),
                           exclusions=(claims.Exclusion("two:separate", fact),), scope_digest="a" * 64)
    monkeypatch.setattr(pair_assessed, "verify", lambda *args: held)


@pytest.mark.parametrize("end", ["keep", "close", "judgment"])
def test_card_checks_both_open_questions_under_its_own_grant(client, make_case, local, askable_pair, end):
    from test_mirror_pending_groups import decide

    cid, anchor = _pair_and_route(client, make_case)
    runtime = local()
    runtime.response = "DEFER"
    runtime.release.clear()
    started = threading.Event()
    choose = runtime.single_choice

    def answer(*args):
        started.set()
        return choose(*args)

    runtime.single_choice = answer
    try:
        card = review(client, cid, anchor)
        assert started.wait(60)
        [group] = card["mirror_groups"]
        assert card["review"]["model_check"]["domain"] == "pair"
        checks = card["review"]["model_checks"]
        assert checks == [card["review"]["model_check"],
                          {"domain": "trace", "position": registry.trace_position(0, anchor, "target"), "state": "pending"}]
        request = {"case_id": cid, "review": True, "x": 1}
        headers = {"X-FundsTrace-Review": card["review"]["token"]}
        pending = client.get(f"/api/v1/cases/{cid}/decisions/status").raise_for_status().json()["pending"]
        assert {(row["domain"], row["position"]) for row in pending} == {
            ("pair", registry.pair_position(group["group_key"])),
            ("trace", registry.trace_position(0, anchor, "target"))}
        poll = client.get(f"/api/context/{anchor}", params=request, headers=headers).raise_for_status().json()
        assert poll["review"]["model_check"] == card["review"]["model_check"]
        assert poll["review"]["model_checks"] == checks
        if end == "close":
            client.delete("/api/context/review", params={"case_id": cid}, headers=headers).raise_for_status()
        elif end == "judgment":
            decide(client, cid, group, "separate", revision=card["analysis_revision"]).raise_for_status()
    finally:
        runtime.release.set()
    assert queue.for_app(client.app).wait_idle(20)
    outcomes = db.q_raw("select domain,outcome from model_attempts where case_id=? order by domain", [cid])
    expected = "undecided" if end == "keep" else "stale"
    assert outcomes == [{"domain": domain, "outcome": expected} for domain in ("pair", "trace")]
    assert len(runtime.seen) == (4 if end == "keep" else 1)
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    if end != "keep":
        assert client.get(f"/api/context/{anchor}", params=request, headers=headers).status_code == 409


def test_settled_pair_does_not_hide_a_retryable_route_or_allow_a_poll_to_retry(client, make_case, local, askable_pair):
    cid, anchor = _pair_and_route(client, make_case)
    runtime = local()
    attempts = []

    def answer(tag, material, question, options):
        domain = "trace" if "RANGE" in options else "pair"
        attempts.append(domain)
        if domain == "trace" and attempts.count("trace") == 1:
            raise TimeoutError
        assert runtime.release.wait(60)
        return Choice("DEFER", .99)

    def poll(card):
        result = client.get(f"/api/context/{anchor}", params={"case_id": cid, "review": True, "x": 1},
                            headers={"X-FundsTrace-Review": card["review"]["token"]}).raise_for_status().json()
        pair, route = result["review"]["model_checks"]
        assert result["review"]["model_check"] == pair
        assert (pair["domain"], pair["state"], route["domain"]) == ("pair", "unresolved", "trace")
        return route

    runtime.single_choice = answer
    opened = review(client, cid, anchor)
    service = queue.for_app(client.app)
    assert service.wait_idle(20)
    timed_out = poll(opened)
    assert timed_out["state"] == "unavailable" and timed_out["retryable"] and timed_out["timed_out"]
    assert service.wait_idle(10) and sorted(attempts) == ["pair", "pair", "trace"]
    runtime.release.clear()
    try:
        fresh = review(client, cid, anchor)
        pair, route = fresh["review"]["model_checks"]
        assert fresh["review"]["model_check"] == pair and pair["state"] == "unresolved"
        assert route["state"] == "pending" and route["position"] == timed_out["position"]
        assert poll(fresh) == route
    finally:
        runtime.release.set()
    assert service.wait_idle(20) and poll(fresh)["state"] == "unresolved"
    again = review(client, cid, anchor)
    assert [check["state"] for check in again["review"]["model_checks"]] == ["unresolved", "unresolved"]
    assert service.wait_idle(10) and sorted(attempts) == ["pair", "pair", "trace", "trace", "trace"]


def _register_payee(cid, flow, number):
    """Make the registered payee differ from the original cell, as an earlier reading could."""
    db.x("update flows set payee_account=? where case_id=? and id=?", [number, cid, int(flow)])
    for record in db.q_raw("""select r.source_id,r.record_no,r.details_json from import_records r join flow_sources s
            on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where s.case_id=? and s.flow_id=?""", [cid, int(flow)]):
        details = json.loads(record["details_json"])
        book = json.loads(details["source_ledger_evidence"])
        book["row"]["payee_account"] = number
        details["source_ledger_evidence"] = json.dumps(book, ensure_ascii=False)
        db.x("update import_records set details_json=? where case_id=? and source_id=? and record_no=?",
             [json.dumps(details, ensure_ascii=False), cid, record["source_id"], record["record_no"]])


@pytest.mark.parametrize("opening", [-100, 900])
def test_an_original_naming_another_payee_gives_neither_a_destination_nor_a_share(client, make_case, opening):
    # Under v10 the different number only left the record unproven, so a
    # read-only share range was still shown for it (opening 900).
    cid, anchor, out, _ = _case(client, make_case, opening=opening)
    _register_payee(cid, out[0], E)
    assert trace(client, cid, anchor)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["status"] == "pending"
    assert "route_result" not in step and not step.get("conditional_range")
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]


def test_another_spelling_of_the_registered_payee_still_proves_the_route(client, make_case):
    cid = make_case("SYN spelled payee")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"))
    imported(client, cid, raw.replace(f",{C},".encode(), b",6222 0000 3000 0003,"), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, out = ids[B, A, "100.03"], [ids[A, "6222 0000 3000 0003", "20.01"], ids[A, D, "30.02"]]
    _register_payee(cid, out[0], C)
    assert trace(client, cid, anchor)["picked_ids"] == out
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["route_actor"] == "rule" and step["route_result"] == "destination"


def test_v10_steps_are_judged_again_and_a_refuted_one_comes_off_the_canvas(client, make_case, monkeypatch):
    # Every route receipt needs supported verdicts, and v10's exact equality
    # is still "same", so trace_route.POLICY keeps its version: the balance
    # route survives the refresh while the step v10 drew over a different
    # number is withdrawn.
    from app.services import trace_review, tracing
    from app.services.decisions import trace_route

    with monkeypatch.context() as old:
        old.setattr(tracing, "TRACE_POLICY", "trace-window-v10")
        old.setattr(trace_review, "_identifier_match", lambda value, identifier: "same" if value == identifier else "unknown")
        route, anchor, out, _ = _case(client, make_case)
        assert trace(client, route, anchor)["picked_ids"] == out
        cid = make_case("SYN v10 exact amount")
        imported(client, cid, ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"),
                                     ("2026-05-01 10:00:00", C, "出", "100.03")), "a.csv")
        client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
        ids = rows_by(client, cid)
        drawn, payment = ids[B, A, "100.03"], ids[A, C, "100.03"]
        _register_payee(cid, payment, E)
        assert trace(client, cid, drawn)["picked_ids"] == [payment]
    _reopen()
    assert tracing.needs_refresh(route) and tracing.needs_refresh(cid)
    tracing.refresh_all()
    assert set(graph(client, route)["tracked_ids"]) == set(map(int, [anchor, *out]))
    assert tracing.route_receipt(route, 0, int(anchor))["policy"] == trace_route.POLICY
    view = graph(client, cid)
    assert view["tracked_ids"] == [int(drawn)] and view["trace_pending"]
    [step] = review(client, cid, drawn)["review"]["trace_steps"]
    assert step["status"] == "pending" and step["rule"] == "original_refuted"


@pytest.mark.usefixtures("rule_miss")
def test_as_shipped_a_pending_window_asks_no_model_and_keeps_its_dot_with_the_reason(
        client, make_case, local, monkeypatch):
    from app.services.decisions import trace_route
    monkeypatch.setattr(trace_route, "MODEL_PATH", False)
    cid, anchor, out, _ = _case(client, make_case)
    runtime = local()
    runtime.response = "ALL"
    detail = trace(client, cid, anchor, x=1)
    assert detail["decision"]["status"] == "pending"
    # Nothing is queued, so no "working" state: the position ends at once with its reason.
    assert runtime.seen == []
    assert queue.for_app(client.app).state(cid)["pending"] == []
    # The dot keeps the rule's own pending code and class; that the model was not asked is counted apart.
    row = _ended(client, cid, anchor)
    assert row["outcome"] == "undecided" and row["reason"] not in (None, "no_model_path")
    assert json.loads(row["counts_json"]) == {"no_model_path": 1}
    assert registry.reason_class(row["reason"]) == "improvable"
