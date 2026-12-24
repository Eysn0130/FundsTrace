"""A closed allocation can leave exactly one original counterparty to check."""
import json

import pytest

from app import analysis_snapshot, db
from app.services.decisions import claims, counterparty_numbers as numbers, evidence_pair, evidence_trace, investigate
from app.services.decisions import trace_counterparty as role, trace_route
from test_proven_destinations import A, B, C, D, E, imported, rows_by, statement, trace
from test_trace_proof_grades import ledger
from test_trace_review import review


pytestmark = pytest.mark.usefixtures("role_question")


@pytest.fixture
def role_question(monkeypatch):
    """The question by itself. The shipped domain asks none, and draws a debit whose original names no one."""
    monkeypatch.setattr(trace_route, "MODEL_PATH", True)
    monkeypatch.setattr(trace_route, "_open_peer", lambda *_args, **_kwargs: trace_route.UNVERIFIED)


def _book(client, make_case, note="转账给 " + C, *, opening=-100, missing=C, extra_gap=False, remarks=None):
    # The fixture books 1.00 before the anchor. -100 / 900 cents therefore give 0.00 / 10.00.
    raw = ledger(opening, ("2026-05-01 09:00:00", B, "进", "100.03"),
                 ("2026-05-01 10:00:00", C, "出", "20.01"),
                 ("2026-05-01 11:00:00", D, "出", "30.02"))
    lines = [line.split(",") for line in raw.decode().splitlines()]
    for line in lines[2:]:
        if line[3] == missing or extra_gap and line[3] == D:
            line[3], line[-1] = "", note
    if remarks is not None:
        for n, line in enumerate(lines):
            line.append("备注" if n == 0 else remarks if n == 3 else "")
    cid = make_case(f"SYN original role {opening}")
    raw = "".join(",".join(line) + "\n" for line in lines).encode()
    job = imported(client, cid, raw, "book.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    return cid, ids["" if missing == B else B, A, "100.03"], job["result"]


def test_an_answered_alias_can_veto_but_cannot_corroborate(client, make_case):
    cid, anchor, _ = _book(client, make_case)
    # A user answer connects C to A, without an original card-account binding.
    imported(client, cid, statement(E, ("2026-05-02 10:00:00", C, "进", "20.01")), "peer.csv")
    other = rows_by(client, cid)[C, E, "20.01"]
    db.x("insert into mirror_card_aliases values (?,?,?,?)", [cid, C, A, "syn"])
    own, mirror = evidence_pair.load(cid, [anchor, other], neighbours=False).records
    assert C in numbers.own_numbers(cid, own)
    assert numbers.names_us(cid, own, mirror) == "blank"


def test_bound_chain_and_typed_aliases_cannot_be_asked_as_external(client, make_case):
    cid, anchor, _ = _book(client, make_case)
    [own] = evidence_pair.load(cid, [anchor], neighbours=False).records
    db.x("insert into resolution_subject_aliases values (?,?,?)", [cid, C, A])
    db.x("insert into mirror_card_aliases values (?,?,?,?)", [cid, D, C, "syn"])
    assert {A, C, D} <= numbers.own_numbers(cid, own)


def test_role_has_an_original_cell_and_exact_allocation_but_never_writes(client, make_case):
    cid, anchor, result = _book(client, make_case)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    proof = step["proof"]
    assert proof["lower"] == proof["upper"] == "50.03"
    assert [(p["lower"], p["upper"]) for p in proof["allocations"]] == [("20.01", "20.01"), ("30.02", "30.02")]
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    assert not prepared.reason, prepared.reason
    row = prepared.row
    assert (row.header_row, row.line, row.candidate, row.start, row.end) == (1, 4, 10, 4, 20)
    assert row.cells[9] == [10, "摘要", "转账给 " + C]
    assert (row.own_number, row.way, row.amount, row.currency) == (A, "out", "20.01", "CNY")
    assert prepared.scope["record_id"] == rows_by(client, cid)[A, "", "20.01"]
    assert prepared.scope["candidate"] == [10, 4, 20]
    assert prepared.spec.requires["YES"] == ("C10",)
    assert prepared.dossier.refs["C10"] == (result["source_id"], row.place[1], 10)
    assert json.loads(prepared.dossier.text)["标出的号码"] == C
    spec = investigate.Submission(tuple(evidence_trace.COUNTERPARTY_OPTIONS), prepared.spec)
    submission = {"answer": "YES", "confidence": 1, "basis": ["C10"],
                  "excluded": [{"rival": "own:self", "why": "account_differs", "refs": ["C2", "C10"]}]}
    assert investigate.read_submission(submission, spec)[1] is None
    assert investigate.read_submission({**submission, "basis": ["C4"]}, spec)[1] == "contradiction"
    assert evidence_trace.COUNTERPARTY_TOOLS["counterpart_cells"].run(prepared.scope, {}).cited == (
        prepared.dossier.refs["C10"],)
    checked = claims.checked(role.verify(cid, int(anchor), revision, prepared.digest, "YES"))
    assert checked.supported and checked.claim == "TRACE-COUNTERPARTY"
    assert checked.scope_digest == prepared.digest
    assert [item.rival for item in checked.exclusions if item.excluded] == ["own:self"]
    assert {prepared.dossier.refs[c] for c in ("C2", "C6", "C10")} <= set(checked.exclusions[0].fact.places)
    assert prepared.dossier.refs["C10"] in {place for fact in checked.facts for place in fact.places}
    assert C not in repr(checked) and C not in repr(prepared.scope)
    for choice in ("NO", "DEFER", "ALL"):
        rejected = claims.checked(role.verify(cid, anchor, revision, prepared.digest, choice))
        assert not rejected.supported and not rejected.exclusions
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    assert not db.q_raw("select 1 from model_attempts where case_id=?", [cid])
    assert trace(client, cid, anchor)["picked_ids"] == []


def test_mixed_opening_does_not_ask_and_known_endpoints_stay_with_rules(client, make_case):
    cid, anchor, _ = _book(client, make_case, opening=900)
    assert trace(client, cid, anchor)["picked_ids"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert (step["proof"]["lower"], step["proof"]["upper"]) == ("40.03", "50.03")
    prepared = role.prepare(cid, anchor, analysis_snapshot.revision(cid))
    assert prepared.reason == "share_not_unique" and prepared.row is None
    cid, anchor, _ = _book(client, make_case, missing=None)
    prepared = role.prepare(cid, anchor, analysis_snapshot.revision(cid))
    assert prepared.reason == "rule_destination" and prepared.dossier is None
    ids = rows_by(client, cid)
    assert trace(client, cid, anchor)["picked_ids"] == [ids[A, C, "20.01"], ids[A, D, "30.02"]]


@pytest.mark.parametrize("note,reason", [
    ("转账给 " + A, "number_missing"),
    ("转账给 0" + A, "own_number_unproved"),
    ("收款方账号：" + C + "　" + E, "number_not_unique"),
    ("转账给 " + C + " 或 " + E, "number_not_unique"),
    ("转账给 " + C + " " + E, "number_not_unique"),
    ("转账给 6222 0000 3000 0003 6222 0000 5000 0005", "number_not_unique"),
    ("转账给 ****" + C[4:], "number_missing"),
    ("转账给 " + C + " 经办甲", "third_party"),
    ("代付 " + C, "third_party"),
    ("付款方账号 " + C, "opposite_role"),
    ("订单号 " + C, "not_account"),
])
def test_ineligible_numbers_are_not_questions(client, make_case, note, reason):
    cid, anchor, _ = _book(client, make_case, note)
    revision = analysis_snapshot.revision(cid)
    refused = role.prepare(cid, anchor, revision)
    assert refused.reason == reason and refused.dossier is None and refused.scope is None
    assert not role.verify(cid, anchor, revision, "0" * 64, "YES").supported


def test_two_gaps_are_not_one_question(client, make_case):
    cid, anchor, _ = _book(client, make_case, extra_gap=True)
    assert role.prepare(cid, anchor, analysis_snapshot.revision(cid)).reason == "role_not_unique"


def test_one_number_without_a_role_is_only_a_proposal(client, make_case):
    cid, anchor, _ = _book(client, make_case, C)
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    assert not prepared.reason and prepared.proposal_only
    checked = role.verify(cid, anchor, revision, prepared.digest, "YES")
    assert checked.status == "insufficient" and not checked.path


def test_a_single_grouped_card_keeps_its_exact_span_after_reopening(client, make_case):
    from test_trace_route import _reopen

    spelling = "6222 0000 3000 0003"
    cid, anchor, _ = _book(client, make_case, "收款方账号：" + spelling)
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    assert not prepared.reason and prepared.scope["candidate"] == [10, 6, 25]
    assert json.loads(prepared.dossier.text)["标出的号码"] == spelling
    _reopen()
    assert role.verify(cid, anchor, revision, prepared.digest, "YES").supported


def test_a_missing_payer_uses_the_original_credit_and_its_own_direction(client, make_case):
    cid, anchor, _ = _book(client, make_case, "付款方账号：" + B, missing=B)
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    assert not prepared.reason and prepared.scope["record_id"] == anchor
    assert (prepared.row.way, prepared.row.line, prepared.row.amount) == ("in", 3, "100.03")
    assert claims.checked(role.verify(cid, anchor, revision, prepared.digest, "YES")).supported


def test_scope_is_reopened_even_after_a_success(client, make_case):
    cid, anchor, result = _book(client, make_case)
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    assert prepared.digest
    prepared.row.cells[9][2] = "经办 " + E
    prepared.scope["candidate"] = [2, 0, 16]
    assert role.verify(cid, anchor, revision, prepared.digest, "YES").supported
    assert role.verify(cid, anchor, revision, prepared.dossier.digest, "YES").reason == "evidence_changed"
    other = make_case("SYN different case")
    assert not role.verify(other, anchor, revision, prepared.digest, "YES").supported
    assert not db.q_raw("select 1 from analysis_state where case_id=?", [other])
    source = result["source_id"]
    path = db.DATA_DIR / "uploads" / (source + ".csv")
    data = path.read_bytes()
    path.write_bytes(data.replace(b"30.02", b"30.01"))
    assert not role.verify(cid, anchor, revision, prepared.digest, "YES").supported
    path.write_bytes(data)
    assert role.prepare(cid, anchor, revision).digest == prepared.digest
    client.delete(f"/api/v1/cases/{cid}/sources/{source}/operation",
                  params={"expected_batch_id": result["batch_id"]}).raise_for_status()
    assert role.verify(cid, anchor, revision, prepared.digest, "YES").reason == "stale"
    assert not role.prepare(cid, anchor, analysis_snapshot.revision(cid)).digest


@pytest.mark.parametrize("case,reason", [
    ("reused", "number_reused"), ("different", "counter_ledger_conflict"),
    ("absent", "counter_ledger_conflict"), ("other", "competing_ledger"),
    ("inside", "window_unavailable"), ("mirrors", "counter_ledger_conflict"), ("blank", "competing_ledger"),
    ("padded", "competing_ledger"), ("adjacent", "competing_ledger"), ("cents", "competing_ledger"),
])
def test_ledger_contradictions_and_competition(client, make_case, case, reason):
    cid, anchor, _ = _book(client, make_case)
    # Except "inside", the other statements predate the anchor. They can still contradict this role.
    raw = statement(E if case in {"other", "inside", "blank", "padded", "adjacent", "cents"} else C,
                    ("2026-05-01 10:00:00" if case == "inside" else "2026-04-30 13:00:00",
                     B if case == "different" else A, "进", "2.01" if case == "absent" else "20.01"))
    if case == "reused":
        raw = raw.replace("丙".encode(), "合成异名".encode())
    if case == "mirrors":
        raw += raw.splitlines(keepends=True)[1].replace(b"13:00", b"14:00")
    if case in {"adjacent", "cents"}:
        raw = raw.replace(A.encode(), (A + (" 20.01元" if case == "adjacent" else " 2001分")).encode())
    if case == "padded":
        raw = raw.replace(A.encode(), ("0" + A).encode())
    if case == "blank":
        raw = raw.replace(A.encode(), b"")
    result = imported(client, cid, raw, "another.csv")["result"]
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    if case in {"padded", "adjacent", "cents"}:
        gap = rows_by(client, cid)[A, "", "20.01"]
        [record] = evidence_pair.load(cid, [gap], neighbours=False).records
        assert evidence_trace.same_amount(cid, record, "本行", {}, "10days").numbers["other_ledgers"] == 1
        verdict = role.verify(cid, anchor, revision, prepared.digest, "YES")
        assert (prepared.reason, verdict.supported, verdict.exclusions) == (reason, False, ())
        client.delete(f"/api/v1/cases/{cid}/sources/{result['source_id']}/operation",
                      params={"expected_batch_id": result["batch_id"]}).raise_for_status()
        assert role.prepare(cid, anchor, analysis_snapshot.revision(cid)).digest
    assert prepared.reason == reason and not prepared.digest


def test_shadow_and_disputed_cards_never_prove_an_identity(client, make_case):
    cid, anchor, _ = _book(client, make_case)
    revision = analysis_snapshot.revision(cid)
    before = role.prepare(cid, anchor, revision)
    assert before.digest
    [own] = evidence_pair.load(cid, [anchor], neighbours=False).records
    # An identity no reader takes up (the case waits to be read again) is no binding, only a doubt.
    db.x("delete from ledger_identity_state where case_id=?", [cid])
    db.x("insert into ledger_identities values (?,?,?,?)", [cid, C, A, "syn"])
    assert C not in numbers.own_numbers(cid, own)
    assert role.verify(cid, anchor, revision, before.digest, "YES").reason == "number_ambiguous"
    db.x("delete from ledger_identities where case_id=?", [cid])
    for account in (A, E):
        db.x("insert into mirror_card_aliases values (?,?,?,?)", [cid, C, account, account])
    assert role.prepare(cid, anchor, revision).reason == "number_ambiguous"


@pytest.mark.parametrize("currency,reason", [(b"CNY", "window_unproved"), (b"USD", "number_missing")])
def test_an_original_card_binding_on_another_row_and_its_withdrawal(client, make_case, currency, reason):
    cid, anchor, _ = _book(client, make_case)
    # CNY with no balance blocks the proof first. The same binding still applies in a separate USD book.
    raw = statement(A, ("2026-03-01 10:00:00", B, "进", "3.00")).replace(b"CNY", currency)
    raw = "".join(line + "," + (C if i else "本方卡号") + "\n" for i, line in enumerate(raw.decode().splitlines()))
    result = imported(client, cid, raw.encode(), "alias.csv")["result"]
    [own] = evidence_pair.load(cid, [anchor], neighbours=False).records
    assert C in numbers.own_numbers(cid, own, originals_only=True)
    revision = analysis_snapshot.revision(cid)
    assert role.prepare(cid, anchor, revision).reason == reason
    client.delete(f"/api/v1/cases/{cid}/sources/{result['source_id']}/operation",
                  params={"expected_batch_id": result["batch_id"]}).raise_for_status()
    assert C not in numbers.own_numbers(cid, own)
    assert role.prepare(cid, anchor, analysis_snapshot.revision(cid)).digest


def test_mirror_is_checked_from_the_original_and_does_not_replace_it(client, make_case):
    cid, anchor, _ = _book(client, make_case)
    raw = statement(C, ("2026-04-30 13:00:00", A, "进", "20.01"))
    result = imported(client, cid, raw, "peer.csv")["result"]
    revision = analysis_snapshot.revision(cid)
    with db.read_snapshot():
        prepared = role.prepare(cid, anchor, revision)
        assert not prepared.reason, prepared.reason
        checked = role.verify(cid, anchor, revision, prepared.digest, "YES")
    assert checked.supported
    assert result["source_id"] in {place[0] for fact in checked.facts for place in fact.places}
    path = db.DATA_DIR / "uploads" / (result["source_id"] + ".csv")
    path.write_bytes(raw.replace(A.encode(), B.encode()))
    assert not role.verify(cid, anchor, revision, prepared.digest, "YES").supported


@pytest.mark.parametrize("separator", ["  ", "　", " - ", "＇"])
def test_another_written_payee_stays_in_the_competition(client, make_case, separator):
    rival = separator.join(E[i:i+4] for i in range(0, len(E), 4))
    memo = "收款账号：" + rival
    [found] = numbers.runs(memo)
    assert memo[found[0]:found[1]] == rival and found[3] == E
    cid, anchor, _ = _book(client, make_case, "转账给 " + C + "，" + memo)
    revision = analysis_snapshot.revision(cid)
    assert role.prepare(cid, anchor, revision).reason == "number_not_unique"
    assert not role.verify(cid, anchor, revision, "0" * 64, "YES").supported


@pytest.mark.parametrize("tail", ["", " 20.01元", "　２０．０１元"])
def test_payee_beside_amount_in_another_cell_is_still_a_rival(client, make_case, tail):
    cid, anchor, _ = _book(client, make_case, remarks="收款账号：" + E + tail)
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    verdict = role.verify(cid, anchor, revision, prepared.digest, "YES")
    assert (prepared.reason, verdict.supported, verdict.exclusions) == ("number_not_unique", False, ())
    assert not trace(client, cid, anchor, x=1)["picked_ids"]
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"


def test_amount_neighbour_is_found_in_registered_text_by_the_lookup_tool(client, make_case):
    cid, anchor, _ = _book(client, make_case, "收款账号：" + C + " 20.01元")
    [gap] = evidence_pair.load(cid, [rows_by(client, cid)[A, "", "20.01"]], neighbours=False).records
    [number] = numbers.external_numbers(cid, gap)
    assert (number.column, number.start, number.end) == (10, 5, 5 + len(C))
    assert evidence_trace.number_places(cid, C).numbers["as_text"] == 1
    rejected = role.prepare(cid, anchor, analysis_snapshot.revision(cid))
    assert rejected.proposal_only


@pytest.mark.parametrize("peer,amount,tool,target", [
    (B, "20.01", "same_amount_rivals", {"window": "10days"}),
    (C, "2.01", "number_places", {}),
])
def test_role_proof_depends_on_the_other_originals_returned_by_tools(client, make_case, peer, amount, tool, target):
    cid, anchor, _ = _book(client, make_case)
    raw = statement(E, ("2026-04-30 13:00:00", peer, "进", amount))
    source = imported(client, cid, raw, "peer.csv")["result"]["source_id"]
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    assert not prepared.reason
    finding = evidence_trace.COUNTERPARTY_TOOLS[tool].run(prepared.scope, target)
    assert source in {place[0] for place in finding.cited}
    assert role.verify(cid, anchor, revision, prepared.digest, "YES").supported
    path = db.DATA_DIR / "uploads" / (source + ".csv")
    path.write_bytes(raw.replace(peer.encode(), A.encode()))
    assert not role.verify(cid, anchor, revision, prepared.digest, "YES").supported


@pytest.mark.parametrize("where", ["memo", "ledger"])
def test_no_boundary_between_an_account_and_amount_cannot_exclude_a_rival(client, make_case, where):
    memo = "收款账号：" + E + "20.01元" if where == "memo" else None
    cid, anchor, _ = _book(client, make_case, remarks=memo)
    if where == "ledger":
        raw = statement(E, ("2026-04-30 13:00:00", A, "进", "20.01"))
        imported(client, cid, raw.replace(A.encode(), (A + "20.01元").encode()), "peer.csv")
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    verdict = role.verify(cid, anchor, revision, prepared.digest, "YES")
    assert prepared.reason == ("number_ambiguous" if where == "memo" else "competing_ledger")
    assert not verdict.supported and not verdict.exclusions and not prepared.dossier


def test_a_standalone_amount_in_a_memo_creates_no_new_account(client, make_case):
    cid, anchor, _ = _book(client, make_case, remarks="余额 1234567820.01元")
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    assert not prepared.reason and role.verify(cid, anchor, revision, prepared.digest, "YES").supported


_GROUPED_A = " ".join(A[i:i+4] for i in range(0, len(A), 4))


@pytest.mark.parametrize("memo,written", [
    pytest.param("转账给 " + E + "20.01元", None, id="transfer"),
    pytest.param(None, A + " 20元01分", id="ledger"),
    pytest.param(None, "0" + A + " 20元01分", id="padded-ledger"),
    pytest.param(None, A + " " + B, id="two-accounts"),
    pytest.param("转账给 " + E[:4] + " " + E[4:] + "20.01元", None, id="grouped-transfer"),
    pytest.param("转账给 " + _GROUPED_A + " 12320.01元", None, id="own-prefix"),
    pytest.param(None, _GROUPED_A + "20.01元", id="grouped-ledger"),
    pytest.param(None, "0" + _GROUPED_A + "20.01元", id="padded-grouped-ledger"),
    pytest.param("转账给 " + _GROUPED_A + "20元零1分", None, id="mixed-transfer"),
    pytest.param(None, _GROUPED_A + "20元零1分", id="mixed-ledger"),
    pytest.param(None, _GROUPED_A + " 20元零1分", id="mixed-separated"),
    pytest.param(None, _GROUPED_A + "20块零1分", id="compound-ledger"),
    pytest.param("转账给 " + _GROUPED_A + "20块零1分", None, id="compound-transfer"),
    pytest.param(None, _GROUPED_A + "20元01分", id="unit-ledger"),
    pytest.param(None, _GROUPED_A + "20（元）01分", id="annotated-ledger"),
    pytest.param("转账给 " + _GROUPED_A + "20（元）01分", None, id="annotated-transfer"),
])
def test_role_requires_unambiguous_number_boundaries(client, make_case, memo, written):
    cid, anchor, _ = _book(client, make_case, remarks=memo)
    if not memo:
        # The original compound and two-account fixtures named A. The
        # grouped fixtures have no holder to support or refute the payer.
        peer = written if _GROUPED_A in written else A
        raw = statement(E, ("2026-04-30 13:00:00", peer, "进", "20.01"))
        result = imported(client, cid, raw.replace(peer.encode(), written.encode()), "peer.csv")["result"]
        [row] = db.q_raw("select raw_payer_account,payer_account from effective_flows where case_id=? "
                         "and self_account=? and amount=20.01", [cid, E])
        assert row == {"raw_payer_account": written, "payer_account": written}
    revision = analysis_snapshot.revision(cid)
    prepared = role.prepare(cid, anchor, revision)
    verdict = role.verify(cid, anchor, revision, prepared.digest, "YES")
    reason = "number_ambiguous" if memo else "competing_ledger"
    assert not trace(client, cid, anchor, x=1)["picked_ids"]
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"
    assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
    assert (prepared.reason, verdict.supported, verdict.exclusions) == (reason, False, ())
    assert not prepared.dossier
    if not memo:
        if _GROUPED_A in written:
            prefix = "".join(written.split()[:-1])
            if prefix == A:
                assert result["source_id"] in {p[0] for p, group in evidence_trace.number_occurrences(cid, A)
                                               if group == "end"}
            else:
                assert not evidence_trace.number_places(cid, prefix).numbers["places"]
                assert result["source_id"] not in {p[0] for p, _ in evidence_trace.number_occurrences(cid, A)}
            assert not evidence_trace.number_places(cid, A + "20").numbers["places"]
            gap = rows_by(client, cid)[A, "", "20.01"]
            [record] = evidence_pair.load(cid, [gap], neighbours=False).records
            assert evidence_trace.same_amount(cid, record, "本行", {}, "10days").numbers["other_ledgers"] == 1
        if written == A + " " + B:
            assert not evidence_trace.number_occurrences(cid, A + B)
        client.delete(f"/api/v1/cases/{cid}/sources/{result['source_id']}/operation",
                      params={"expected_batch_id": result["batch_id"]}).raise_for_status()
        revision = analysis_snapshot.revision(cid)
        restored = role.prepare(cid, anchor, revision)
        assert restored.row.cells[9] == [10, "摘要", "转账给 " + C]
        assert role.verify(cid, anchor, revision, restored.digest, "YES").supported


def test_amount_components_never_extend_an_account_in_number_lookups(client, make_case):
    cid, _, _ = _book(client, make_case, "转给 " + C + " 20元01分")
    raw = statement(E, ("2026-04-30 13:00:00", A, "进", "20.01"))
    result = imported(client, cid, raw.replace(A.encode(), (A + " 20元01分").encode()), "peer.csv")["result"]
    occurrences = evidence_trace.number_occurrences(cid, A)
    seen = [place[0] for place, group in occurrences if group == "end"]
    assert (evidence_trace.number_places(cid, C).numbers["as_text"],
            evidence_trace.number_places(cid, C + "20").numbers["places"],
            result["source_id"] in seen) == (1, 0, True)


@pytest.mark.parametrize("suffix,amount", [("20块", "2.01"), ("20（元）01分", "20.01"), ("20（元）01分", "2.01")],
                         ids=["standalone", "annotated", "independent"])
def test_number_places_uses_the_asked_rows_aliases_for_composite_cells(client, make_case, suffix, amount):
    # A longer number is written independently in the question. Another
    # book's composite cell does not establish a second occurrence of it.
    cid, anchor, _ = _book(client, make_case, "转账给 " + A + "20")
    raw = statement(E, ("2026-04-30 13:00:00", _GROUPED_A + suffix, "进", amount))
    source = imported(client, cid, raw, "peer.csv")["result"]["source_id"]
    prepared = role.prepare(cid, anchor, analysis_snapshot.revision(cid))
    if amount == "20.01":
        assert prepared.reason == "competing_ledger"
        counts = evidence_trace.number_places(cid, A + "20", aliases={A}).numbers
        assert (counts["as_text"], counts["as_end"]) == (1, 0)
        return
    assert not prepared.reason
    # Withholding a location must not remove the source from rechecks.
    assert source in {item[0] for item in prepared.sources}
    found = evidence_trace.COUNTERPARTY_TOOLS["number_places"].run(prepared.scope, {})
    assert (found.numbers["as_text"], found.numbers["as_end"]) == (1, 0)
    assert source not in {place[0] for place in found.cited}
