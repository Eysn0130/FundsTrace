"""Ordinary two-ledger review cards, with synthetic originals and a local stand-in."""
import json

import pytest

from app import db, mirror_pairs
from app.services.decisions import card_queue, pair_group, queue
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import decide
from test_mirror_second_review import A, B, Z, book, row, state
from test_product_card_queue import local, _settled
from test_trace_review import review


def _books(client, make_case, mode="linked"):
    cid = make_case("Synthetic dual ledgers")
    paid = [row("10:00:00", A, B, "借", 43, 957, "SN-P008", "本次收款行交易流水号 SN-R009")]
    received = [row("10:00:45", B, A, "贷", 43, 543, "SN-R009", "本次付款行交易流水号 SN-P008")]
    if mode in {"forced", "ambiguous", "rule"}:
        if mode != "forced":
            paid[0][-1] = received[0][-1] = ""
        paid.append(row("10:02:10" if mode != "ambiguous" else "10:00:55", A, B, "借", 43, 914, "SN-P010"))
        received.append(row("10:02:25" if mode != "ambiguous" else "10:01:05", B, A, "贷", 43, 586, "SN-R011"))
    if mode == "conflict":
        received[0][-1] = "本次付款行交易流水号 SN-P999"
    if mode == "bare":
        paid[0][-1] = received[0][-1] = ""
        paid[0][9] = received[0][9] = "SN-SHARED-010"
        paid[0][0] = received[0][0] = "2041-03-02 10:00"
    if mode == "isolated":
        paid[0][-1] = received[0][-1] = ""
    if mode == "mixed":
        received[0][0] += "+08:00"
    if mode not in {"bare", "isolated"}:
        paid = [row("09:00:00", A, Z, "借", 1, 1000), *paid,
                row("11:00:00", A, Z, "贷", 1, 1001 - len(paid) * 43)]
        received = [row("09:00:00", B, Z, "贷", 1, 500), *received,
                    row("11:00:00", B, Z, "贷", 1, 501 + len(received) * 43)]
    left = register(client, cid, book("debit.csv", paid))
    right = register(client, cid, book("credit.csv", received))
    index = 2 if mode in {"bare", "isolated"} else 3
    return cid, int(left["rows"][index]["flow_id"]), int(right["rows"][index]["flow_id"]), right


def _runtime(local, monkeypatch, choice="R2"):
    monkeypatch.setitem(card_queue._CALIBRATION, pair_group.POLICY, (.75, None))
    runtime = local()
    runtime.response = choice
    return runtime


def _refresh(client, cid, anchor, opened):
    return client.get(f"/api/context/{anchor}", params={"case_id": cid, "review": True},
                      headers={"X-FundsTrace-Review": opened["review"]["token"]})


def test_ordinary_card_cites_two_original_rows_and_user_can_override(client, database, make_case, local, monkeypatch):
    cid, anchor, peer, _ = _books(client, make_case)
    assert state(client, cid) == (6, "90.00", 1)
    runtime = _runtime(local, monkeypatch)
    opened = review(client, cid, anchor)
    check = opened["review"]["model_check"]
    assert check["domain"] == "pair" and check["position"] == "group:" + opened["mirror_groups"][0]["group_key"]
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert state(client, cid) == (5, "47.00", 0)
    assert [call[0] for call in runtime.seen] == ["d1-2b", "d3-nano"]
    assert runtime.seen[0][1:] == runtime.seen[1][1:]
    packet = json.loads(runtime.seen[0][1])
    assert packet["锚点"] == "R1"
    for index, amount, number in ((1, "957", "SN-P008"), (2, "543", "SN-R009")):
        entry = packet["账簿原行"][f"R{index}"]
        assert (entry["表头行"], entry["原行"]) == (1, 3)  # journal ordinal 2, physical line 3
        assert entry["列号、表头、原值"][6:10] == [
            [7, "交易金额", "43.00"], [8, "余额", amount], [9, "币种", "CNY"], [10, "交易流水号", number]]
    [decision] = db.q_raw("select * from mirror_decisions where case_id=?", [cid])
    assert decision["actor"] == "model"
    basis = json.loads(decision["basis_json"])["model_proof"]
    assert len(basis["witnesses"]) == 6 and basis["records"] == 2
    assert not any(text in decision["basis_json"] for text in (A, B, "SN-P008", "SN-R009"))
    refreshed = _refresh(client, cid, anchor, opened).raise_for_status().json()
    receipt = refreshed["review"]["pair_check_receipt"]
    assert receipt["kind"] == "mirror_pair" and receipt["decision_id"] == decision["decision_id"]
    assert receipt["position"] == check["position"] and receipt["member_ids"] == [str(anchor), str(peer)]
    assert receipt["prior_revision"] == opened["analysis_revision"]
    assert receipt["analysis_revision"] == refreshed["analysis_revision"] != opened["analysis_revision"]
    assert refreshed["review"]["pair"]["status"] != "confirmed" and "event_id" not in receipt
    assert {r["mirror_role"] for r in [refreshed["anchor"], *refreshed["rows"]]
            if r["id"] in receipt["member_ids"]} == {"kept", "folded"}
    cold_reopen(database)
    assert state(client, cid) == (5, "47.00", 0)
    [answered] = review(client, cid, peer)["mirror_groups"]
    assert answered["verdict"] == "same" and answered["group_key"] == receipt["group_key"]
    assert decide(client, cid, answered, "separate").status_code == 200
    assert _refresh(client, cid, anchor, opened).status_code == 409
    assert state(client, cid) == (6, "90.00", 0)
    assert "model_check" not in review(client, cid, anchor)["review"] and len(runtime.seen) == 2
    assert [r["actor"] for r in db.q_raw("select actor from mirror_decisions where case_id=? order by seq", [cid])] == [
        "model", "user"]


def test_unmeasured_card_cannot_publish_or_resubmit_on_readback(client, make_case, local, monkeypatch):
    cid, anchor, _, _ = _books(client, make_case)
    runtime = local()
    monkeypatch.delitem(card_queue._CALIBRATION, pair_group.POLICY, raising=False)
    runtime.response = "R2"
    opened = review(client, cid, anchor)
    assert opened["review"]["model_check"]["domain"] == "pair"
    assert _settled(client, cid, "pair")["reason"] == "first_vote_unmeasured"
    card = _refresh(client, cid, anchor, opened).raise_for_status().json()
    assert card["review"]["model_check"]["state"] == "unresolved"
    assert card["analysis_revision"] == opened["analysis_revision"]
    assert len(runtime.seen) == 2 and not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])
    assert state(client, cid) == (6, "90.00", 1)


@pytest.mark.parametrize("mode,choice,accepted", [
    ("forced", "R2", True), ("forced", "R4", False), ("ambiguous", "R2", False),
    ("bare", "R2", False), ("isolated", "R2", False), ("conflict", "R2", False), ("mixed", "R1", False),
])
def test_clock_matching_must_be_forced_in_the_complete_closed_books(
        client, make_case, local, monkeypatch, mode, choice, accepted):
    cid, anchor, peer, _ = _books(client, make_case, mode)
    before = state(client, cid)
    assert before[2] == 1
    runtime = _runtime(local, monkeypatch, choice)
    card = review(client, cid, anchor)
    assert card["review"]["model_check"]["domain"] == "pair"
    result = _settled(client, cid, "pair")
    assert result["outcome"] == ("adopted" if accepted else "undecided")
    assert len(runtime.seen) == 2
    if mode in {"forced", "ambiguous"}:
        assert set(runtime.seen[0][2]) == {"R2", "R4", "DEFER"}
        assert len(json.loads(runtime.seen[0][1])["账簿原行"]) == 4
    if accepted:
        # Two debits, two credits, four one-unit bookends. Only the first
        # pair was proposed. The other one is now isolated and folds by rule.
        assert before == (8, "176.00", 1) and state(client, cid) == (6, "90.00", 0)
        assert len(db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])) == 1
        assert mirror_pairs.groups_for_rows(cid, [peer])[0]["member_ids"] == [str(anchor), str(peer)]
    else:
        assert state(client, cid) == before
        assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


def test_model_folds_expire_on_a_competing_import_and_source_withdrawal(client, make_case, local, monkeypatch):
    cid, anchor, peer, right = _books(client, make_case)
    runtime = _runtime(local, monkeypatch, "R1")
    review(client, cid, peer)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert state(client, cid) == (5, "47.00", 0)
    assert json.loads(runtime.seen[0][1])["锚点"] == "R2"
    monkeypatch.delattr(client.app.state, "model_runtime")
    register(client, cid, book("extra.csv", [row("10:00:50", B, A, "贷", 43, 586, "SN-R012")]))
    assert state(client, cid) == (7, "133.00", 1)
    assert not mirror_pairs.valid_decision_ids(cid)
    assert withdraw(client, cid, right) == 200
    assert not mirror_pairs.valid_decision_ids(cid)
    assert len(db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])) == 1


def test_manual_refusal_before_publication_wins(client, make_case, local, monkeypatch):
    cid, anchor, _, _ = _books(client, make_case)
    runtime = _runtime(local, monkeypatch)
    runtime.release.clear()
    card = review(client, cid, anchor)
    assert card["review"]["model_check"]["state"] == "pending"
    [group] = card["mirror_groups"]
    assert decide(client, cid, group, "separate", revision=card["analysis_revision"]).status_code == 200
    runtime.release.set()
    assert queue.for_app(client.app).wait_idle(20)
    assert _settled(client, cid, "pair")["outcome"] == "stale"
    assert db.q_raw("select actor,verdict from mirror_decisions where case_id=?", [cid]) == [
        {"actor": "user", "verdict": "separate"}]
    assert state(client, cid) == (6, "90.00", 0)


def test_no_partial_originals_go_to_a_model(client, make_case, local, monkeypatch):
    cid, anchor, _, right = _books(client, make_case)
    db.x("update import_sessions set source_state='missing' where case_id=? and import_id=?", [cid, right["source_id"]])
    runtime = _runtime(local, monkeypatch)
    card = review(client, cid, anchor)
    assert card["review"]["model_check"]["state"] == "unresolved" and not runtime.seen
    assert _settled(client, cid, "pair")["reason"] == "pair_original_unavailable"
    assert state(client, cid) == (6, "90.00", 1)


def test_disagreement_enters_review_of_the_same_physical_rows(client, make_case, local, monkeypatch):
    from app.services.desktop_model_trial import Choice

    cid, anchor, _, _ = _books(client, make_case, "forced")
    runtime = _runtime(local, monkeypatch)
    monkeypatch.setitem(card_queue._CALIBRATION, pair_group.POLICY, (.75, .90))
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("R2" if tag == "d1-2b" else "R4", .99)
    asked = []

    def review_originals(text, *args, **kwargs):
        asked.append(text)
        assert "首判候选" not in text and not kwargs.get("tools")
        assert all(number in text for number in ("SN-P008", "SN-P010", "SN-R009", "SN-R011"))
        return {"choice": "R2"}

    runtime.review_counterparty = review_originals
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert len(asked) == 1 and state(client, cid) == (6, "90.00", 0)

def test_clock_unique_silent_group_is_already_settled_by_rule(client, make_case, local):
    cid, anchor, _, _ = _books(client, make_case, "rule")
    assert state(client, cid) == (6, "90.00", 0)
    runtime = local()
    card = review(client, cid, anchor)
    assert not card["review"].get("model_check")
    assert not runtime.seen
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


def test_compact_question_retains_all_competitors_and_physical_cells():
    from types import SimpleNamespace
    rows, originals = [], {}
    for n in range(1, 23):
        rows.append(SimpleNamespace(id=n, trade_no=f"SYN-{n:04}"))
        origin = {"source_id": str(n % 2), "member_path": "ledger.csv", "header_scope": "2", "sheet": None,
                  "source_row": 2 + n}
        raw = [[1, "交易账号", f"00{n}"], [2, "不相关附注", "x" * 1024], [3, "交易金额", "000.07"],
               [4, "交易流水号", f"SYN-{n:04}"], [5, " 摘要 ", None if n % 2 else ""]]
        cells = [{"fields": fields} for fields in (["self_account"], [], ["amount"], [], ["summary"])]
        originals[n] = origin, cells, raw
    packet = pair_group._compact(rows, originals, set(range(1, 12)), "R1")
    assert len(packet["表"]) == 2 and len(packet["账簿原行"]) == 22
    assert len(card_queue._json(packet)) < card_queue.MAX_CARD_CHARS
    for index, (key, (table, line, side, values)) in enumerate(packet["账簿原行"].items(), 1):
        assert (key, line, side) == (f"R{index}", 2 + index, "付" if index <= 11 else "收")
        assert [[col, label, v] for (col, label), v in zip(packet["表"][table]["列号和表头"], values, strict=True)] == [
            row for row in originals[index][2] if row[0] != 2]


@pytest.mark.parametrize("second", ["SYN用途", "SYN摘要", ""])
def test_posting_checks_all_registered_summary_cells(client, make_case, second):
    from copy import deepcopy
    from app.services.decisions import evidence_pair
    from test_mirror_second_review import HEAD

    case = make_case("SYN several summary cells")
    line = row("10:00:00", A, B, "借", 43, 957, "SN-P008", "SYN摘要")
    source = register(client, case, book("debit.csv", [[*line, second]], head=[*HEAD, "用途"]))
    flow = int(source["rows"][2]["flow_id"])
    [posting] = db.q_raw("select * from effective_visible_flows where case_id=? and id=?", [case, flow])
    assert posting["summary"] == ("SYN摘要；SYN用途" if second == "SYN用途" else "SYN摘要")
    records = evidence_pair.load(case, [flow], neighbours=False).records
    original = evidence_pair.originals(case, records)[flow]
    assert len([cell for cell in original[1] if "summary" in cell["fields"]]) == 2
    assert pair_group._posting(posting, True, original)
    for patch in ({"present": False}, {"value": "SYN conflicting reference"}):
        damaged = deepcopy(original)
        damaged[1][-1].update(patch)
        assert not pair_group._posting(posting, True, damaged)
