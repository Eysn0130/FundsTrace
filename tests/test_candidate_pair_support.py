"""Admission of payment questions and answers during a change in source proof."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

import pytest

from app import account_identity, analysis_snapshot, db, same_side_pairs, statement_support
from benchmarks import upgrade_books as books
from test_cross_source_support import register
from test_dual_statement_proof import _check, _settled
from test_ledger_witness import _absent, _pending
from test_mirror_pending_groups import LATER, payee, payer


def _witness(case, client):
    sample = books._exports(books._statement())[0]
    source = register(client, case, sample)
    _settled(case)
    assert not any(statement_support.changed(case))
    assert not same_side_pairs.undecided_count(case)
    return source, sample


def _first(case, side, client):
    if side == "same-side":
        row, = db.q_raw("""select p.group_key from same_side_group_pairs p
            join flow_sources a on a.case_id=p.case_id and a.flow_id=p.left_id
            join flow_sources b on b.case_id=p.case_id and b.flow_id=p.right_id
            where p.case_id=? and least(a.source_row,b.source_row)=1 and greatest(a.source_row,b.source_row)=45""",
                        [case])
        ends = ("left", "right")
    else:
        row, = db.q_raw("select group_key from mirror_groups where case_id=? and verdict is null", [case])
        ends = ("payer", "payee")
    base = f"/api/v1/cases/{case}/{side}"
    route = base + "-groups/" + row["group_key"] + "/pairs"
    page = client.get(route).raise_for_status().json()
    [pair] = page["items"]
    if side == "same-side":
        assert pair["relation"] == "statement" and pair["judged"] is None
        assert sorted(pair[k]["source_row"] for k in ends) == [2, 46]
        assert all((pair[k]["amount"], pair[k]["currency"]) == ("900.00", "CNY") for k in ends)
    else:
        assert pair["gap_seconds"] == 5 * 86400 + 600
        assert all((pair[k]["amount"], pair[k]["currency"]) == ("100.00", "CNY") for k in ends)
    body = dict(group_key=row["group_key"], analysis_revision=page["analysis_revision"],
                member_ids=[pair[k]["id"] for k in ends], verdict="separate", scope="pair")
    return route, base + "-decisions", body, page


def _answers(case):
    return [db.q_raw(f"select * from {table} where case_id=? order by all", [case])
            for table in ("same_side_decisions", "same_side_decision_members", "mirror_decisions",
                          "mirror_decision_members", "same_side_group_pairs", "mirror_group_members")]


def test_restoring_an_active_original_revokes_the_question_and_its_answer(client, database, make_case, monkeypatch):
    case = int(make_case("SYN restored book"))
    source, sample = _witness(case, client)
    with _absent(case, source):
        assert any(statement_support.changed(case))
        account_identity.verify_later(case)
        _pending(case, client)
        route, post, body, _ = _first(case, "same-side", client)
        before = _answers(case)
    later = []
    with monkeypatch.context() as hold:
        hold.setattr(account_identity, "verify_later", later.append)
        assert any(statement_support.changed(case))
        assert client.get(route).status_code == 409
        assert client.post(post, json=body).status_code == 409
        assert later == [case, case]
        assert _answers(case) == before
        assert analysis_snapshot.revision(case) == body["analysis_revision"]
    account_identity.verify_later(case)
    _settled(case)
    assert analysis_snapshot.revision(case) != body["analysis_revision"]
    assert client.get(route).status_code == 404
    assert client.post(post, json=body).status_code == 409
    assert not same_side_pairs.undecided_count(case)
    _check(case, client, [sample], inspect_export=True)


@pytest.mark.parametrize("on_read", [True, False], ids=["reading", "saving"])
def test_a_reappearing_original_during_a_pair_request(client, database, make_case, monkeypatch, on_read):
    case = int(make_case("SYN return during request"))
    source, sample = _witness(case, client)
    later, changed = [], []
    with ExitStack() as missing, monkeypatch.context() as trial:
        missing.enter_context(_absent(case, source))
        account_identity.verify_later(case)
        _pending(case, client)
        route, post, body, _ = _first(case, "same-side", client)
        before = _answers(case)
        trial.setattr(account_identity, "verify_later", later.append)
        holder, name = (same_side_pairs, "pair_page") if on_read else (analysis_snapshot, "invalidate")
        original = getattr(holder, name)

        def restore(*args, **kwargs):
            result = original(*args, **kwargs)
            if not on_read:
                assert _answers(case)[0] != before[0]
            missing.close()
            changed.append(statement_support.changed(case))
            return result

        trial.setattr(holder, name, restore)
        answer = client.get(route) if on_read else client.post(post, json=body)
        assert changed and any(changed[0])
        assert answer.status_code == 409
        assert later == [case]
        assert _answers(case) == before
        assert analysis_snapshot.revision(case) == body["analysis_revision"]
        assert same_side_pairs.undecided_count(case) == 44
    account_identity.verify_later(case)
    _settled(case)
    _check(case, client, [sample])


def test_loss_of_support_cannot_admit_an_old_mirror_answer(client, database, make_case, monkeypatch):
    case = int(make_case("SYN single revision for two books"))
    source, _ = _witness(case, client)
    register(client, case, payer("2026-01-02 10:00:00"))
    register(client, case, payee(LATER))
    _settled(case)
    route, post, body, page = _first(case, "mirror", client)
    before = _answers(case)
    later = []
    with _absent(case, source), monkeypatch.context() as trial:
        trial.setattr(account_identity, "verify_later", later.append)
        assert any(statement_support.changed(case))
        assert client.get(route).status_code == 409
        assert client.post(post, json=body).status_code == 409
        assert later == [case, case]
        assert _answers(case) == before
        assert analysis_snapshot.revision(case) == body["analysis_revision"]
    assert client.get(route).raise_for_status().json() == page
    assert client.post(post, json=body).status_code == 200
    assert len(_answers(case)[2]) == len(before[2]) + 1
    assert client.post(post, json=body).status_code == 409
    assert len(_answers(case)[2]) == len(before[2]) + 1


def test_mirror_page_can_read_the_previous_revision_during_a_writer(client, database, make_case):
    from test_mirror_pair_pages import synthetic_group

    case = int(synthetic_group(database, make_case, 3))
    key = db.q_raw("select group_key from mirror_groups where case_id=? order by group_key", [case])[0]["group_key"]
    path = f"/api/v1/cases/{case}/mirror-groups/{key}/pairs"
    initial = client.get(path).raise_for_status().json()
    assert initial["total"] and initial["items"]
    with ThreadPoolExecutor(max_workers=1) as worker:
        with db.transaction():
            db.x("update flows set summary='SYN committed change' where case_id=?", [case])
            analysis_snapshot.invalidate(case, refresh_source_index=False)
            response = worker.submit(client.get, path).result(timeout=3)
            assert response.raise_for_status().json() == initial
    current = client.get(path).raise_for_status().json()
    assert current["analysis_revision"] != initial["analysis_revision"]
    assert all(item[k]["summary"] == "SYN committed change" for item in current["items"] for k in ("payer", "payee"))
