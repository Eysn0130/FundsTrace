"""The other party a sentence names in its own column: what may be asked, what the check proves, and the write-back."""
import json

import pytest

from app import analysis_snapshot, db
from app.services.decisions import claims, party_mentions, trace_named_party as named, trace_route
from test_proven_destinations import A, B, C, graph, trace
from test_trace_answer import _answer
from test_trace_route import _reopen
from test_trace_settled_routes import _case, _drawn, _ends, _step, _withdraw, local  # noqa: F401
from test_trace_written_party import NAME, OTHER, OWN, _written

SAID = f"应{NAME}要求货款付其本户"


def _cut(value):
    return [(item.kind, value[item.start:item.end]) for item in party_mentions.mentions(value)]


@pytest.mark.parametrize("value,found", [
    (SAID, [("company", NAME)]), ("李仿练已收讫运费", [("person", "李仿练")]), ("孙试样（个人），订单H78969194", [("person", "孙试样")]),
    (f"按合同D69912528付{NAME}货款", [("company", NAME)]), (f"{NAME}转交{OTHER}货款", [("company", NAME), ("company", OTHER)]),
    ("赵验测转交孙设练运费", [("person", "赵验测"), ("person", "孙设练")]), (f"{NAME} {C} 货款", [("company", NAME), ("number", C)]),
    ("付货款", []), ("订单H78969194", []), ("", [])])
def test_every_name_a_sentence_writes_is_cut_out_whole(value, found):
    assert _cut(value) == found


@pytest.mark.parametrize("value", [f"代{NAME}收取运费", f"货款已向{NAME}报备", f"{NAME}欠的货款先行垫上", f"经{NAME}转交", "货款，赵练样在场见证",
                                   f"{NAME}退货后货款改付别家", f"原订{NAME}的货款取消，另付他方"])
def test_a_go_between_is_never_asked_about(value):
    found = party_mentions.mentions(value)
    assert found and any(party_mentions.between(value, item) for item in found)


def _question(cid, anchor):
    return named.prepare(cid, int(anchor), analysis_snapshot.revision(cid))


def _publish(cid, anchor, question):
    with db.transaction():
        return named.publish(cid, 0, int(anchor), analysis_snapshot.revision(cid), question.digest, "no_exact_amount")


@pytest.mark.parametrize("value,text", [(SAID, NAME), ("李仿练已收讫运费", "李仿练"), (f"结给{NAME} {C} 的货款", NAME)])
def test_a_yes_settles_the_step_says_what_is_judged_and_can_be_taken_back(client, make_case, value, text):
    cid, ids, job = _case(client, make_case, _written(value))
    anchor = ids[B, A, "100.03"]
    out, drawn = _ends(ids, anchor)
    before = db.q_raw("select * exclude(id) from effective_flows where case_id=? order by id", [cid])
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    asked, revision = _question(cid, anchor), analysis_snapshot.revision(cid)
    assert asked.reason is None and json.loads(asked.dossier.text)["标出的内容"] == text
    # Nothing but a yes on the very same originals is written.
    for digest, choice in ((asked.digest, "NO"), (asked.digest, "DEFER"), ("0" * 64, "YES")):
        assert not claims.checked(named.verify(cid, int(anchor), revision, digest, choice)).supported
    checked = claims.checked(named.verify(cid, int(anchor), revision, asked.digest, "YES"))
    assert checked.supported and claims.assessed(checked) and {fact.kind for fact in checked.facts} == {
        "trace_step_amounts", "trace_name_in_cell", "trace_name_not_own", "trace_no_go_between"}
    pending = _step(client, cid, anchor)["proof"]
    assert _publish(cid, anchor, asked)
    for cold in (False, True):
        if cold:
            _reopen()
        step = _step(client, cid, anchor)
        assert step["status"] == "proven" and step["answer"] == {"open": False, "mark": f"judged:{','.join(out)}", "row_ids": out}
        assert f"列写着：{value}。据此判断对方是{text}，金额仍只按余额核算。" in step["proof"]["sentence"]
        assert [step["proof"][key] for key in ("lower", "upper", "allocations")] == [pending[key] for key in ("lower", "upper", "allocations")]
        assert _drawn(client, cid) == drawn and not graph(client, cid)["trace_pending"]
    assert db.q_raw("select * exclude(id) from effective_flows where case_id=? order by id", [cid]) == before
    _answer(client, cid, anchor, "open")
    assert graph(client, cid)["trace_pending"] and _step(client, cid, anchor)["status"] == "pending"
    # The same judgment is not written over the user.
    assert not _publish(cid, anchor, _question(cid, anchor))
    _withdraw(client, cid, job)
    assert not graph(client, cid)["tracked_ids"]


@pytest.mark.parametrize("value", [f"应{OWN}要求货款付其本户", f"代{NAME}收取运费", f"{NAME}与{OTHER}均已收讫", "货款已付清"])
def test_what_is_the_account_itself_or_not_one_party_is_not_asked(client, make_case, value):
    cid, ids, _ = _case(client, make_case, _written(value))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor, x=1)
    asked = _question(cid, anchor)
    assert asked.reason in {"named_party_not_single", "named_party_unavailable"} and asked.dossier is None


@pytest.mark.parametrize("heading", ["对方代理人", "原收款单位", "对方编号"])
def test_a_column_of_somebody_else_is_not_asked_about(client, make_case, heading):
    cid, ids, _ = _case(client, make_case, _written(SAID, heading))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor, x=1)
    assert _question(cid, anchor).dossier is None


def test_a_number_that_names_a_ledger_of_the_case_reopens_the_step(client, make_case):
    from test_proven_destinations import E, imported, statement
    cid, ids, _ = _case(client, make_case, _written(f"结给{NAME} {C} 的货款"))
    anchor = ids[B, A, "100.03"]
    trace(client, cid, anchor, x=1)
    assert _publish(cid, anchor, _question(cid, anchor))
    imported(client, cid, statement(C, ("2026-05-20 11:00:00", E, "进", "7.00")), "other.csv")
    assert _step(client, cid, anchor)["status"] == "pending" and graph(client, cid)["trace_pending"]
    assert _question(cid, anchor).reason == "named_party_not_single"
