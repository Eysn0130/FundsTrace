"""Ordinary two-ledger review cards, with synthetic originals and a local stand-in."""
from datetime import date
import json
import time

import pytest

from app import db, mirror_mutual, mirror_pairs
from app.services.decisions import card_queue, pair_group, pending_clock, queue, registry
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import decide
from test_mirror_second_review import A, B, Z, book, row, state


@pytest.fixture(autouse=True)
def model_path(monkeypatch):
    """These tests exercise the machinery a model's own check will use; the shipped domain asks nothing."""
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
from test_product_card_queue import calibrate, local, _settled
from test_trace_review import review


# The closure proof refuses with its bare code; the check of one posting on each side names what is missing.
REFUSED = {"proof_failed", "pair_text_objects", "pair_ledger_open", "pair_shape_unsupported", "pair_unread_open",
           "pair_unread_unchecked"}


# The modes that wait for one reason that no remark states: the payment's local number stands on an equal receipt
# of months before too, so the rules cannot tell which one it names (number_outside_window). That receipt is outside
# the pending group and outside its closed books; it adds one record of 43.00 to every total of these modes.
# The remarks below still matter: the closure proof of two records reads that each names the other (_reciprocal).
NUMBERED_ELSEWHERE = {"linked", "forced", "forced-empty", "conflict", "extended", "one-edge-missing", "zoned"}


def _books(client, make_case, mode="linked"):
    cid = make_case("Synthetic dual ledgers")
    paid = [row("10:00:00", A, B, "借", 43, 957, "SN-P008", "本次收款行交易流水号 SN-R009")]
    received = [row("10:00:45", B, A, "贷", 43, 543, "SN-R009", "本次付款行交易流水号 SN-P008")]
    if mode in {"forced", "forced-empty", "ambiguous", "rule"}:
        if mode not in {"forced", "forced-empty"}:
            paid[0][-1] = received[0][-1] = ""
        # By the rule alone, over an hour later: closer, each receipt might be the other payment's, delayed (v42).
        later = {"ambiguous": ("10:00:55", "10:01:05"), "rule": ("12:17:10", "12:17:25")}.get(mode, ("10:02:10", "10:02:25"))
        paid.append(row(later[0], A, B, "借", 43, 914, "SN-P010"))
        received.append(row(later[1], B, A, "贷", 43, 586, "SN-R011"))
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
                row("13:00:00", A, Z, "贷", 1, 1001 - len(paid) * 43)]
        received = [row("09:00:00", B, Z, "贷", 1, 500), *received,
                    row("13:00:00", B, Z, "贷", 1, 501 + len(received) * 43)]
    if mode == "extended":
        paid[0][0] = "2041-02-01 09:00:00"
        received[-1][0] = "2041-04-01 11:00:00"
    if mode == "one-edge-missing":
        received.pop()
    if mode in NUMBERED_ELSEWHERE:
        received.insert(0, row("2040-08-01 09:00:00", B, A, "贷", 43, 499, "SN-P008"))
    if mode == "zoned":
        for item in [*paid, *received]:
            item[0] += "+08:00"
    if mode == "forced-empty":
        from test_feedback31_reference import payload, row as native
        paid[2][9] = ""  # Competing debit has a slip and a log number but no transaction ID.
        entries = [native(交易时间=stamp, 交易账号=own, 交易卡号="", 交易方户名=name, 交易对手账卡号=other,
                          对手户名=peer, 收付标志="出" if marker == "借" else "入", 交易金额=amount,
                          交易余额=balance, 交易流水号=serial, 凭证号="", 摘要说明=summary, 交易类型=kind,
                          传票号="SYN-SLIP1" if amount == "43.00" and not serial else "",
                          日志号="SYN-LOG1" if amount == "43.00" and not serial else "")
                   for stamp, own, name, other, peer, marker, amount, balance, _, serial, kind, summary in paid]
        left = register(client, cid, ("debit.csv", payload(entries)))
        assert left["rows"][4]["details"]["trade_no_basis"] == "none"
    else:
        left = register(client, cid, book("debit.csv", paid))
    right = register(client, cid, book("credit.csv", received))
    index = 2 if mode in {"bare", "isolated"} else 3
    return (cid, int(left["rows"][index]["flow_id"]),
            int(right["rows"][index + (mode in NUMBERED_ELSEWHERE)]["flow_id"]), right)


def _question():
    from app.services.decisions import evidence_pair, investigate, pair_assessed, procedures
    return card_queue.question_version(pair_group.POLICY, evidence_pair.DOSSIER, evidence_pair.VERSION, investigate.VERSION,
                                       investigate.VERDICT, procedures.DELIVERY,
                                       procedures.digest(evidence_pair.PROCEDURE), pair_assessed.VERSION)


def _runtime(local, monkeypatch, choice="R2", reviewed=None):
    runtime = local()
    calibrate(monkeypatch, runtime, "pair", "PAIR-SAME", "ledger_closure", _question(), reviewed=reviewed)
    runtime.response = choice
    return runtime


def _refresh(client, cid, anchor, opened):
    return client.get(f"/api/context/{anchor}", params={"case_id": cid, "review": True},
                      headers={"X-FundsTrace-Review": opened["review"]["token"]})


def test_a_models_answer_has_the_steps_it_reaches_decided_again_at_once(client, database, make_case, local, monkeypatch):
    """The queue enters ``tracing.following`` before its transaction: the case never waits for the background."""
    from app.services import tracing
    cid, anchor, _, _ = _books(client, make_case)
    [row] = database.q_raw("select payer_account,payee_account from flows where id=?", [anchor])
    for account in row.values():
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [anchor], "direction": "target", "x": 5}).raise_for_status()
    before = client.get("/api/graph", params={"case_id": cid}).json()
    assert before["trace_stale"] is False
    asked, differ, seen = [], tracing._differ, []
    monkeypatch.setattr(tracing, "refresh_later", asked.append)
    monkeypatch.setattr(tracing, "_differ", lambda *args, **kwargs: seen.append(differ(*args, **kwargs)) or seen[-1])
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    deadline = time.monotonic() + 60
    # The receipt commits with the answer; the steps follow it.
    while ((after := client.get("/api/graph", params={"case_id": cid}).json())["trace_stale"] or not seen) and time.monotonic() < deadline:
        time.sleep(.05)
    assert (asked, after["trace_stale"], after["analysis_revision"] != before["analysis_revision"]) == ([], False, True)


def test_ordinary_card_cites_two_original_rows_and_user_can_override(client, database, make_case, local, monkeypatch):
    cid, anchor, peer, _ = _books(client, make_case)
    assert state(client, cid) == (7, "133.00", 1)
    assert mirror_pairs.unproven_reasons(cid) == {"number_outside_window": 1}
    runtime = _runtime(local, monkeypatch)
    opened = review(client, cid, anchor)
    check = opened["review"]["model_check"]
    assert check["domain"] == "pair" and check["position"] == "group:" + opened["mirror_groups"][0]["group_key"]
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert state(client, cid) == (6, "90.00", 0)
    assert [call[0] for call in runtime.seen] == ["d1-2b", "d3-nano"]
    assert runtime.seen[0][1:] == runtime.seen[1][1:]
    packet = json.loads(runtime.seen[0][1])
    assert packet["锚点"] == "R1"
    for index, line, amount, number in ((1, 3, "957", "SN-P008"), (2, 4, "543", "SN-R009")):
        entry = packet["记录"][f"R{index}"]
        table = packet["表"][entry["表"]]
        assert (table["表头行"], entry["原行"]) == (1, line)  # one more than its journal ordinal
        assert [[*column[:2], value] for column, value in
                zip(table["列号、原表头、用途"], entry["按列顺序的原值"], strict=True)][6:10] == [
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
    assert state(client, cid) == (6, "90.00", 0)
    [answered] = review(client, cid, peer)["mirror_groups"]
    assert answered["verdict"] == "same" and answered["group_key"] == receipt["group_key"]
    assert decide(client, cid, answered, "separate").status_code == 200
    assert _refresh(client, cid, anchor, opened).status_code == 409
    assert state(client, cid) == (7, "133.00", 0)
    assert "model_check" not in review(client, cid, anchor)["review"] and len(runtime.seen) == 2
    assert [r["actor"] for r in db.q_raw("select actor from mirror_decisions where case_id=? order by seq", [cid])] == [
        "model", "user"]


def test_unmeasured_card_cannot_publish_or_resubmit_on_readback(client, make_case, local, monkeypatch):
    cid, anchor, _, _ = _books(client, make_case)
    runtime = local()
    runtime.response = "R2"
    opened = review(client, cid, anchor)
    assert opened["review"]["model_check"]["domain"] == "pair"
    assert _settled(client, cid, "pair")["reason"] == "first_vote_unmeasured"
    card = _refresh(client, cid, anchor, opened).raise_for_status().json()
    assert card["review"]["model_check"]["state"] == "unresolved"
    assert card["analysis_revision"] == opened["analysis_revision"]
    assert len(runtime.seen) == 2 and not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])
    assert state(client, cid) == (7, "133.00", 1)


@pytest.mark.parametrize("mode,choice,accepted", [
    ("forced", "R2", True), ("forced", "R4", False), ("ambiguous", "R2", False),
    ("forced-empty", "R2", True), ("forced-empty", "R4", False),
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
    # Where the program could accept no answer at all, no model is asked.
    asked = mode in {"forced", "forced-empty"} or accepted
    assert len(runtime.seen) == (2 if asked else 0)
    if mode in {"forced", "forced-empty"}:
        assert set(runtime.seen[0][2]) == {"R2", "R4", "DEFER"}
        assert len(json.loads(runtime.seen[0][1])["记录"]) == 4
    if mode == "forced-empty":
        assert "SYN-SLIP1" in runtime.seen[0][1] and "SYN-LOG1" in runtime.seen[0][1]
    if accepted:
        # Two debits, two credits, four one-unit bookends, the distant receipt. Only the first
        # pair was proposed. The other one is now isolated and folds by rule.
        assert before == (9, "219.00", 1) and state(client, cid) == (7, "133.00", 0)
        assert len(db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])) == 1
        assert mirror_pairs.groups_for_rows(cid, [peer])[0]["member_ids"] == [str(anchor), str(peer)]
    else:
        assert state(client, cid) == before
        assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


def test_model_folds_expire_on_a_competing_import_and_source_withdrawal(client, make_case, local, monkeypatch):
    cid, anchor, peer, right = _books(client, make_case)
    runtime = _runtime(local, monkeypatch)
    review(client, cid, peer)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert state(client, cid) == (6, "90.00", 0)
    # One payment and one receipt are one question, whichever of them is opened.
    assert json.loads(runtime.seen[0][1])["锚点"] == "R1"
    monkeypatch.delattr(client.app.state, "model_runtime")
    register(client, cid, book("extra.csv", [row("10:00:50", B, A, "贷", 43, 586, "SN-R012")]))
    assert state(client, cid) == (8, "176.00", 1)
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
    assert state(client, cid) == (7, "133.00", 0)


def test_no_partial_originals_go_to_a_model(client, make_case, local, monkeypatch):
    cid, anchor, _, right = _books(client, make_case)
    db.x("update import_sessions set source_state='missing' where case_id=? and import_id=?", [cid, right["source_id"]])
    runtime = _runtime(local, monkeypatch)
    card = review(client, cid, anchor)
    assert card["review"]["model_check"]["state"] == "unresolved" and not runtime.seen
    assert _settled(client, cid, "pair")["reason"] == "pair_original_unavailable"
    assert state(client, cid) == (7, "133.00", 1)


@pytest.mark.parametrize("read,confidence,reason", [
    (True, .90, None),
    (True, .89, "confidence_below_gate"),
    (False, .99, "review_evidence_missing"),
])
def test_disagreement_enters_review_of_the_same_physical_rows(client, make_case, local, monkeypatch,
                                                             read, confidence, reason):
    from app.services.desktop_model_trial import Choice
    from test_official_review_tools import agent_review, calls, wire

    cid, anchor, _, _ = _books(client, make_case, "forced")
    assert state(client, cid) == (9, "219.00", 1)
    runtime = _runtime(local, monkeypatch, reviewed=.90)
    runtime.host = runtime
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}
    runtime.single_choice = lambda tag, *_: Choice("R2" if tag == "d1-2b" else "R4", .99)
    asked = []

    def review_originals(text, *args, **kwargs):
        asked.append(text)
        assert all(number in text for number in ("SN-P008", "SN-P010", "SN-R009", "SN-R011"))
        if not kwargs.get("tools"):
            assert "首判候选" not in text
            return {"choice": "R2"}
        assert "首判候选" in text
        replies = [calls("compare_cells", {"record": 1, "other": 2})] if read else []
        replies.append(calls(wire.SUBMIT, {"answer": "R2", "confidence": confidence, "basis": ["R1", "R2"],
                                           "excluded": []}, "call_2"))
        return agent_review(runtime, replies, text, *args, **kwargs)

    runtime.review_counterparty = review_originals
    review(client, cid, anchor)
    row = _settled(client, cid, "pair")
    assert state(client, cid) == ((7, "133.00", 0) if reason is None else (9, "219.00", 1))
    assert (row["outcome"], row["reason"]) == ("adopted" if reason is None else "undecided", reason)
    assert len(asked) == 2
    counts = json.loads(row["counts_json"])
    assert counts["review_asked"] == 1 and counts["review_tools_forwarded"] == int(read)
    assert bool(db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])) is (reason is None)


def test_clock_unique_silent_group_is_already_settled_by_rule(client, make_case, local):
    cid, anchor, _, _ = _books(client, make_case, "rule")
    assert state(client, cid) == (6, "90.00", 0)
    runtime = local()
    card = review(client, cid, anchor)
    assert not card["review"].get("model_check")
    assert not runtime.seen
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


def test_an_over_long_question_asks_no_model(client, make_case, local, monkeypatch):
    from app.services.decisions import evidence
    cid, anchor, _, _ = _books(client, make_case, "forced")
    runtime = local()
    monkeypatch.setattr(evidence, "DOSSIER_CHARS", 200)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == "input_over_budget" and not runtime.seen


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


@pytest.mark.parametrize("native28,paying", [(False, True), (False, False), (True, True)],
                         ids=["bank31", "bank31-empty-cells", "reordered-bank28"])
def test_closed_posting_uses_the_frozen_transaction_and_untrimmed_summary(client, make_case, native28, paying):
    import csv
    import io
    from copy import deepcopy
    from app import feedback_import
    from app.services.decisions import evidence_pair
    from test_source_contract_68 import HEADERS, POSTINGS, payload

    case = make_case("SYN native references")
    summary = "  SYN原摘要  " if paying else ""
    changes = {"摘要说明": summary, "备注": "SYN independent remark", "收付标志": "出" if paying else "入"}
    if paying:
        changes.update({"日志号": "SYN-LOG1", "传票号": "SYN-SLIP1", "凭证种类": "SYN-TYPE"})
    data = payload(changes=changes, postings=POSTINGS[:1])
    if native28:
        _, line = csv.reader(io.StringIO(data.decode("utf-8-sig")))
        headers = list(reversed(feedback_import.COLUMNS))
        _, data = book("native.csv", [[line[HEADERS.index(name)] for name in headers]],
                       head=[f" {name} " if name in {"摘要说明", "交易流水号"} else name for name in headers])
    source = register(client, case, ("native.csv", data))
    flow = int(source["rows"][2]["flow_id"])
    [posting] = db.q_raw("select * from effective_visible_flows where case_id=? and id=?", [case, flow])
    records = evidence_pair.load(case, [flow], neighbours=False).records
    original = evidence_pair.originals(case, records)[flow]
    assert posting["trade_no"] == "SYN-P1" and posting["summary"] == summary
    locator, cells, raw = original
    evidence = json.loads(locator["field_evidence"])
    primary, = [entry for entry in evidence if entry["role"] == "source_transaction_id"]
    assert [cell["header"] for cell in cells if "trade_no" in cell["fields"]] == (
        ["日志号", "交易流水号", "传票号"] if native28 else ["传票号", "交易流水号", "日志号"])
    assert raw[primary["column_index"] - 1][1] == (" 交易流水号 " if native28 else "交易流水号")
    assert pair_group._posting(posting, paying, original)

    def rejected(entries):
        changed = {**locator, "field_evidence": json.dumps(entries)}
        assert not pair_group._posting(posting, paying, (changed, cells, raw))

    rejected([])
    rejected([*evidence, primary])
    for entry in evidence:
        others = [item for item in evidence if item is not entry]
        rejected(others)
        for patch in ({"column_index": 0}, {"column_index": float(entry["column_index"])},
                      {"column": "SYN-other1"}, {"raw": entry["raw"] + " "}, {"field": "other"},
                      {"role": "source_transaction_id" if entry != primary else "source_log_reference"}):
            rejected([*others, {**entry, **patch}])
        pos = entry["column_index"] - 1
        for patch in ({"present": False}, {"column": 0}, {"header_row": 2}, {"header": "other"},
                      {"fields": ["trade_no", "summary"]}, {"value": "SYN forged"}):
            damaged = deepcopy(original)
            damaged[1][pos].update(patch)
            assert not pair_group._posting(posting, paying, damaged)
        for index, replacement in enumerate((0, "other", "SYN forged")):
            damaged = deepcopy(original)
            damaged[2][pos][index] = replacement
            assert not pair_group._posting(posting, paying, damaged)

    for patch in ({"summary": summary.strip()}, {"summary": "SYN independent remark"},
                  {"trade_no": "SYN-SLIP1"}, {"trade_no": "SYN-LOG1"}, {"trade_no": "SYN-VOUCHER1"}):
        if patch == {"summary": summary}:
            continue
        ledger = json.loads(locator["ledger_evidence"])
        ledger["row"].update(patch)
        changed = {**locator, "ledger_evidence": json.dumps(ledger)}
        assert not pair_group._posting({**posting, **patch}, paying, (changed, cells, raw))


def test_unserialled_posting_does_not_require_reference_excerpts_or_borrow_a_slip(client, make_case):
    from app.services.decisions import evidence_pair
    from test_source_contract_68 import POSTINGS, payload

    case = make_case("SYN blank primary")
    data = payload(changes={"交易流水号": "", "凭证号": "", "传票号": "SYN-SLIP1", "日志号": "SYN-LOG1",
                            "摘要说明": "SYN ordinary"}, postings=POSTINGS[:1])
    source = register(client, case, ("empty.csv", data))
    flow = int(source["rows"][2]["flow_id"])
    [posting] = db.q_raw("select * from effective_visible_flows where case_id=? and id=?", [case, flow])
    assert not posting["trade_no"]
    records = evidence_pair.load(case, [flow], neighbours=False).records
    locator, cells, raw = evidence_pair.originals(case, records)[flow]
    assert pair_group._posting(posting, True, (locator, cells, raw))
    assert pair_group._posting(posting, True, ({**locator, "field_evidence": None}, cells, raw))
    for serial in ("SYN-SLIP1", "SYN-LOG1"):
        ledger = json.loads(locator["ledger_evidence"])
        ledger["row"]["trade_no"] = serial
        changed = {**locator, "ledger_evidence": json.dumps(ledger)}
        assert not pair_group._posting({**posting, "trade_no": serial}, True, (changed, cells, raw))


@pytest.mark.parametrize("prior", ["mirror-group-correspondence-v1", "mirror-group-correspondence-v2",
                                    "mirror-group-correspondence-v3", "mirror-group-correspondence-v4"])
def test_failed_proof_is_preserved_but_does_not_suppress_unmeasured_v5(client, make_case, local, monkeypatch, prior):
    cid, anchor, _, _ = _books(client, make_case, "forced")
    runtime = local()
    with monkeypatch.context() as former:
        former.setattr(pair_group, "POLICY", prior)
        runtime.response = "R4"
        review(client, cid, anchor)
        assert _settled(client, cid, "pair")["reason"] in REFUSED
    assert pair_group.POLICY == "mirror-group-correspondence-v5"
    runtime.response = "R2"
    review(client, cid, anchor)
    assert queue.for_app(client.app).wait_idle(20)
    attempts = db.q_raw("""select position,binding_sha256,material_sha256,outcome,reason from model_attempts
                           where case_id=? and domain='pair'""", [cid])
    assert len(runtime.seen) == 4 and len(attempts) == 2
    assert len({item["position"] for item in attempts}) == len({item["material_sha256"] for item in attempts}) == 1
    assert len({item["binding_sha256"] for item in attempts}) == 2
    assert {(item["outcome"], item["reason"]) for item in attempts} == {
        ("undecided", "proof_failed"), ("undecided", "first_vote_unmeasured")}
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


def _gaps(client, cid, *stamps):
    rows = [row("2040-10-01 09:00:00", Z, A, "贷", 2, 100)]
    for n, stamp in enumerate(stamps):
        gap = row(stamp, A, B, "借", 43, 957, f"SN-GAP-{n}")
        gap[1] = ""  # no usable own account
        rows.append(gap)
    source = register(client, cid, book("gap.csv", rows))
    assert [r["disposition"] for r in source["rows"].values()] == ["imported"] + ["unresolved"] * len(stamps)
    return source


def test_only_distant_original_days_allow_the_ordinary_pair_to_settle(client, database, make_case, local, monkeypatch):
    cid, anchor, peer, _ = _books(client, make_case)
    _gaps(client, make_case("SYN other case"), "2041-03-02 10:00:20")
    # Physical rows 3 and 4, journal ordinals 2 and 3. Keep both unknown postings in the journal.
    source = _gaps(client, cid, "2041-01-01 10:00:00.123456", "2041-03-13")
    assert state(client, cid) == (8, "135.00", 1)
    runtime = _runtime(local, monkeypatch)
    opened = review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    receipt = _refresh(client, cid, anchor, opened).raise_for_status().json()["review"]["pair_check_receipt"]
    assert receipt["member_ids"] == [str(anchor), str(peer)]
    assert len(runtime.seen) == 2 and all("SN-GAP" not in material for _, material, _ in runtime.seen)
    cold_reopen(database)
    assert state(client, cid) == (7, "92.00", 0)
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid]) == [{"n": 2}]
    assert withdraw(client, cid, source) == 200
    assert not mirror_pairs.valid_decision_ids(cid)
    assert state(client, cid) == (7, "133.00", 1)


@pytest.mark.parametrize("mode,stamp", [
    ("linked", "2041-03-02 10:00:44.999999"),
    ("linked", "2041-03-12 23:59:59.999999"),  # still a candidate in the ten-day group
    ("extended", "2041-01-30 00:00:00"),    # two days before the payer's first witness
    ("extended", "2041-04-03 23:59:59.999999"),  # two days after the payee's last witness
    ("linked", ""),
    ("linked", "2041-01-01 10:00:00+08:00"),
    ("extended", "2041-02-10"),
    ("extended", "2041-03-20"),
    ("zoned", "2041-01-01"),
    ("one-edge-missing", "2041-01-01"),
    ("ambiguous", "2041-01-01"),
])
def test_the_entire_pair_and_both_bookends_must_exclude_every_gap(
        client, make_case, local, monkeypatch, mode, stamp):
    cid, anchor, _, _ = _books(client, make_case, mode)
    _gaps(client, cid, "2040-12-01 10:00:00", stamp)
    if mode == "extended":
        # More than three days from the pair, the unread row hides nothing the rule for two books that write each
        # other asks of them. The model's proof reads each book from bookend to bookend, and is asked without the rule.
        assert {row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=?", [cid])} == {"mutual"}
        monkeypatch.setattr(mirror_mutual, "folds", lambda *_, **__: [])
        with db.transaction():
            mirror_pairs.rebuild(cid)
    before = state(client, cid)
    assert before[2] == 1
    _runtime(local, monkeypatch)
    assert review(client, cid, anchor)["review"]["model_check"]["domain"] == "pair"
    assert _settled(client, cid, "pair")["reason"] in REFUSED
    assert state(client, cid) == before
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


@pytest.mark.parametrize("damage", ["package", "changed", "wrong_position", "false_date", "prior_conflict"])
def test_a_journal_claim_cannot_exclude_a_rival_without_the_matching_local_cell(
        client, make_case, local, monkeypatch, damage):
    from test_cases import exported, import_package

    cid = make_case("SYN original gap")
    source = _gaps(client, cid, "10:00:15" if damage == "false_date" else "2041-01-01")
    if damage == "package":
        cid = import_package(client, exported(client, cid)).raise_for_status().json()["case_id"]
    elif damage == "changed":
        path = db.DATA_DIR / "uploads" / (source["source_id"] + ".csv")
        path.write_bytes(path.read_bytes().replace(b"2041-01-01", b"2041-03-02"))
    elif damage == "prior_conflict":
        db.x("""update import_records set reason_code='registered_original_unreadable'
                where case_id=? and disposition='unresolved'""", [cid])
    elif damage == "wrong_position":
        db.x("update import_records set source_row=2 where case_id=? and disposition='unresolved'", [cid])
    else:
        db.x("""update import_records set details_json=replace(details_json, '2041-03-02', '2041-01-01')
                where case_id=? and disposition='unresolved'""", [cid])
    _, anchor, _, _ = _books(client, lambda _: cid)
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] in REFUSED
    assert state(client, cid) == (8, "135.00", 1)


def test_a_split_clock_cannot_supply_the_missing_day_even_if_its_digits_look_like_a_date(
        client, make_case, local, monkeypatch):
    from test_mirror_second_review import HEAD

    cid, anchor, _, _ = _books(client, make_case)
    filler = row("", Z, A, "贷", 2, 100)
    filler[0] = "20401001"
    gap = row("", A, B, "借", 43, 957)
    split = book("split.csv", [[*filler, "090000"], [*gap, "20410101"]],
                 head=["交易日期(YYYYMMDD)", *HEAD[1:], "交易时分秒(HHMMSS)"])
    source = register(client, cid, split)
    assert source["rows"][2]["disposition"] == "imported"
    assert source["rows"][3]["disposition"] == "unresolved"
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] in REFUSED
    assert state(client, cid) == (8, "135.00", 1)


def _count_snapshots(monkeypatch):
    from app.services import imports

    seen = []
    original = imports.get_source_file

    def snapshot(case, identifier):
        seen.append((case, identifier))
        return original(case, identifier)

    monkeypatch.setattr(imports, "get_source_file", snapshot)
    return seen


def test_gap_days_stream_past_the_page_limit_and_check_the_last_journal_batch(client, make_case, monkeypatch):
    from app import import_originals
    from test_mirror_second_review import HEAD

    cid = make_case("SYN multi-page gap dates")
    # 1,025 gaps cross db.raw_rows' 1,024-row boundary. Their complete
    # source rows exceed the viewer page limit, but each date is short.
    filler = row("2040-10-01 09:00:00", Z, A, "贷", 2, 100)
    gap = row("20410101123456", A, B, "借", 43, 957)
    gap[1] = ""
    last = ["2041-03-02", *gap[1:]]
    raw = book("large.csv", [[*r, "x" * 2048] for r in [filler, *([gap] * 1024), last]], head=[*HEAD, "附记"])
    assert len(raw[1]) > import_originals.MAX_PAGE_BYTES
    source = register(client, cid, raw, timeout=60)["source_id"]
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'",
                    [cid]) == [{"n": 1025}]
    seen = _count_snapshots(monkeypatch)
    assert pending_clock.outside_window(cid, date(2041, 5, 1), date(2041, 5, 20))
    assert seen == [(cid, source)]
    # Make only the very last journal claim look distant from the money.
    # The local cell still shows March 2, so it remains a competitor.
    db.x("""update import_records set details_json=replace(details_json, '2041-03-02', '2041-01-01')
            where case_id=? and source_row=1027""", [cid])
    assert not pending_clock.outside_window(cid, date(2041, 3, 1), date(2041, 3, 3))
    assert seen == [(cid, source)] * 2


def test_over_budget_gaps_are_unfinished_and_never_excluded(client, make_case, local, monkeypatch):
    cid, anchor, _, _ = _books(client, make_case, "forced")
    assert pending_clock.outside_window(cid, None, None)
    _gaps(client, cid, "20410101123456", "2041-06-01 11:34:22")
    assert not pending_clock.outside_window(cid, None, None)
    assert not pending_clock.over_budget(cid)
    with monkeypatch.context() as narrow:
        narrow.setattr(pending_clock, "MAX_BYTES", 1)
        assert pending_clock.over_budget(cid)
        assert not pending_clock.outside_window(cid, date(2041, 3, 1), date(2041, 3, 3))
    monkeypatch.setattr(pending_clock, "MAX_PENDING", 1)
    assert pending_clock.over_budget(cid)
    assert not pending_clock.outside_window(cid, date(2041, 3, 1), date(2041, 3, 3))
    before = state(client, cid)
    runtime = _runtime(local, monkeypatch)
    assert review(client, cid, anchor)["review"]["model_check"]["state"] == "unresolved"
    result = _settled(client, cid, "pair")
    assert (result["outcome"], result["reason"]) == ("over_budget", "input_over_budget")
    assert registry.reason_class(result["reason"]) == "unfinished"
    assert not runtime.seen and state(client, cid) == before


def test_two_gap_members_use_one_source_snapshot_and_their_own_physical_rows(client, make_case, monkeypatch):
    from test_folder_evidence import archive
    from test_proven_destinations import B as peer, imported
    from test_trace_proof_grades import ledger

    cid = make_case("SYN separate member clocks")
    members = []
    for name, stamp in (("a.csv", "20260102113422"), ("b.csv", "2026-06-01 11:34:22")):
        content = ledger(-100, ("2026-05-01 09:00:00", peer, "进", "100.03"))
        content += f"{stamp},,合成甲,{peer},合成乙,出,12.00,CNY,0.00,转账\n".encode()
        members.append((name, content))
    source = imported(client, cid, archive(members), "gaps.zip")["result"]["source_id"]
    assert db.q_raw("""select member_path,source_row from import_records where case_id=?
                        and disposition='unresolved' order by member_path""", [cid]) == [
        {"member_path": name, "source_row": 4} for name, _ in members]
    seen = _count_snapshots(monkeypatch)
    assert pending_clock.outside_window(cid, date(2026, 4, 28), date(2026, 5, 4))
    assert seen == [(cid, source)]
    assert not pending_clock.outside_window(cid, date(2026, 5, 1), date(2026, 6, 1))
    monkeypatch.setattr(pending_clock, "MAX_MEMBERS", 1)
    assert pending_clock.over_budget(cid)
    assert not pending_clock.outside_window(cid, date(2026, 4, 28), date(2026, 5, 4))


@pytest.mark.parametrize("stamp,excludable", [("2041-01-01", True), (date(2041, 1, 1), False)])
def test_excel_must_supply_the_literal_day_in_the_original_cell(client, make_case, stamp, excludable):
    from io import BytesIO
    from openpyxl import Workbook
    from test_mirror_second_review import HEAD

    cid = make_case("SYN Excel clock")
    source = Workbook()
    sheet = source.active
    sheet.append(HEAD)
    sheet.append(row("2040-10-01 09:00:00", Z, A, "贷", 2, 100))
    gap = row("", A, B, "借", 43, 957, "SN-GAP", "SYN missing owner")
    gap[0], gap[1] = stamp, ""
    sheet.append(gap)
    output = BytesIO()
    source.save(output)
    journal = register(client, cid, ("gaps.xlsx", output.getvalue()))
    assert journal["rows"][3]["disposition"] == "unresolved"
    assert pending_clock.outside_window(cid, date(2041, 3, 1), date(2041, 3, 3)) is excludable


@pytest.mark.parametrize("tail, expected", [(["", ""], True), (["", "SYN extra"], False),
                                            (["", "=1"], False), ([None, ""], False)])
def test_xlsx_missing_trailing_headings_require_explicitly_empty_slots(client, make_case, tail, expected):
    from io import BytesIO
    from openpyxl import Workbook
    from test_mirror_second_review import HEAD

    cid = make_case("SYN clock with unlabelled trailing slots")
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEAD)
    sheet.append([*row("2040-10-01 09:00:00", Z, A, "贷", 2, 100), "SYN-X", "SYN-Y"])
    gap = row("2041-01-01 09:00:00", A, B, "借", 43, 957, "SN-GAP", "SYN missing owner")
    gap[1] = ""
    sheet.append([*gap, *tail])
    output = BytesIO()
    workbook.save(output)
    journal = register(client, cid, ("SYN-gaps.xlsx", output.getvalue()))
    assert journal["rows"][3]["disposition"] == "unresolved"
    assert pending_clock.outside_window(cid, date(2041, 3, 1), date(2041, 3, 3)) is expected


def test_as_shipped_a_pending_group_asks_no_model_and_keeps_the_rules_own_reason(
        client, make_case, local, monkeypatch):
    # The shipped domain asks nothing: its only check is the rules' own closure (ruling of 2026-12-17).
    monkeypatch.setattr(pair_group, "MODEL_PATH", False)
    cid, anchor, _, _ = _books(client, make_case)
    runtime = _runtime(local, monkeypatch)
    opened = review(client, cid, anchor)
    check = opened["review"]["model_check"]
    assert check["domain"] == "pair" and check["state"] == "unresolved"
    assert runtime.seen == [] and queue.for_app(client.app).state(cid)["pending"] == []
    [row] = db.q_raw("select outcome,reason,counts_json from model_attempts where case_id=? and domain='pair'", [cid])
    assert row["outcome"] == "undecided" and json.loads(row["counts_json"]) == {"no_model_path": 1}
    # The rule's own pending code when it gave one; otherwise the stand-in, which C line's codes replace.
    assert row["reason"] == (opened["mirror_groups"][0]["facts"].get("reason") or "no_model_path")
    assert registry.reason_class(row["reason"]) == "improvable"
    # Opening the card again writes nothing more.
    review(client, cid, anchor)
    assert len(db.q_raw("select 1 from model_attempts where case_id=?", [cid])) == 1
    monkeypatch.undo()
    assert pair_group.MODEL_PATH is False and card_queue.PAIR_MODEL_PATH is False
    from app.services.decisions import trace_route
    assert trace_route.MODEL_PATH is False
