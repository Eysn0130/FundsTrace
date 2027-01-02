"""Require all cited original cells to appear in the same live role read."""
from hashlib import sha256
import json

import pytest

from app.services.decisions import evidence, evidence_trace, investigate, shown_text, trace_counterparty as role


def _question(flag):
    own, note = "0000000000000101", "转账给 0000000000000202"
    row = evidence_trace.CounterpartyRow(
        "合成流水.csv", 3, 18, ("合成来源", 7),
        [[1, "本方账号", own], [2, "摘要", note], [3, "收付标志", flag], [4, "备注", "合成备注"]],
        2, 4, len(note), own, "out", "20.01", "CNY", "2026-05-01 10:00:00")
    dossier = evidence_trace.counterparty_dossier(row)
    return role.Prepared(row=row, dossier=dossier, spec=evidence_trace.counterparty_spec(row, dossier),
                         scope={"case_id": 1, "anchor_id": "8", "analysis_revision": "初版",
                                "record_id": "9", "candidate": [2, 4, len(note)]},
                         digest=dossier.digest, role_places=((*row.place, 1), (*row.place, 3)), own_codes=("C1",))


def _verdict(question, *extra):
    proposal = {"answer": "YES", "confidence": 0.98, "basis": ["C2", *extra],
                "excluded": [{"rival": "own:self", "why": "account_differs", "refs": ["C1", "C2"]}]}
    spec = investigate.Submission(tuple(evidence_trace.COUNTERPARTY_OPTIONS), question.spec)
    accepted, reason, _ = investigate.read_submission(proposal, spec)
    assert reason is None
    return investigate.read_verdict(accepted, question.spec)


@pytest.mark.parametrize("flag", ["付", "支出", shown_text.MARK])
def test_only_shown_cells_can_support_the_role(monkeypatch, flag):
    question = _question(flag)
    monkeypatch.setattr(role, "prepare", lambda *_: question)
    tool = role._role_cells(question, lambda: True)
    finding = tool.run(question.scope, {})
    shown = json.loads(finding.text)
    assert (shown["表头行"], shown["原行"]) == (3, 18)
    assert shown["列号、表头、原值"][-1][2] == (shown_text.MARK if flag == "付" else flag)
    reads = [("original_role_cells", sha256(finding.text.encode()).hexdigest(), finding.cited)]
    assert question.dossier.refs["C4"] == ("合成来源", 7, 4)
    assert question.cites_original(_verdict(question), reads)
    assert not question.cites_original(_verdict(question), [("case_db_query", *reads[0][1:])])
    assert question.cites_original(_verdict(question, "C3"), reads) == (flag == "支出")
    assert not question.cites_original(_verdict(question, "C4"), reads)
    # A literal marker is indistinguishable from suppressed text to the
    # reviewer. Only the explicitly delivered direction can support C3.
    columns = (1, 2, 3) if flag == "支出" else (1, 2)
    assert finding.cited == tuple(("合成来源", 7, col) for col in columns)
    assert finding.numbers["cells"] == len(columns)


def test_role_read_loses_authority_during_recheck(monkeypatch):
    question = _question("支出")
    live = iter((True, False))
    monkeypatch.setattr(role, "prepare", lambda *_: question)
    with pytest.raises(evidence.Unavailable, match="stale"):
        role._role_cells(question, lambda: next(live)).run(question.scope, {})


def test_disjoint_reads_do_not_form_one_proof(monkeypatch):
    question = _question("支出")
    monkeypatch.setattr(role, "prepare", lambda *_: question)
    view = role._role_cells(question, lambda: True).run(question.scope, {})
    name = "original_role_cells"
    digest = sha256(view.text.encode()).hexdigest()
    verdict = _verdict(question, "C3")
    assert question.cites_original(verdict, [(name, digest, view.cited)])
    assert not question.cites_original(verdict, [(name, digest, view.cited[:2]), (name, digest, view.cited[2:])])
    stale = verdict._replace(basis=("C2", "C99"))
    assert not question.cites_original(stale, [(name, digest, view.cited)])
