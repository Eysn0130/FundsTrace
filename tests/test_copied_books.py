"""One book under a card number and an account number, and a second book that trades with it. Once the books are compared
the case is counted once, in whatever order they came. Until then, and where the comparison broke off, each copy counts:
every total and every file says so, the assistant gives no figure and the 2+1 asks nothing. Invented rows only."""
import io
import json

from openpyxl import load_workbook
from PIL import Image
import pytest

from app import account_identity, analysis_snapshot, confirmed_totals, db
from app.services import case_database, case_database_review
from app.services.decisions import evidence, queue as decision_queue, registry
from test_agent_file_rows import export
from test_canvas_query import binding, call, desktop, register as grant, send  # noqa: F401
from test_cross_source_support import cold_reopen, register, withdraw
from test_decisions_feed import Pairs, names
from test_decisions_queue import Runtime, make_queue  # noqa: F401
from test_graph_image_export import image_url, synthetic_image
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, _book, _busy
from test_ledger_mirror_pairs import track_all

OTHER = COUNTERS[0]
STATES = {"pending": "后台正在核对流水，现在不能查账。请稍后再问一次。",
          "memory": "内存不足，本案流水未能核对完成。请关闭占用内存的其他应用，重新打开 FundsTrace 后再试。",
          "failed": "本案流水未能核对完成，请重新打开 FundsTrace 后再试。"}
NOTE = "各份流水的比对没有完成，笔数和金额尚未确认"


def _files():
    rows, balance, mine = _busy(), 50000, []
    for stamp, counter, side, amount, _, number in rows:
        if counter == OTHER:
            balance += amount if side == "借" else -amount
            mine.append((stamp, ACCOUNT, "贷" if side == "借" else "借", amount, balance, "O-" + number))
    return {"acc": _book("acc.csv", "本方账号", ACCOUNT, rows), "card": _book("card.csv", "本方卡号", CARD, rows),
            "other": _book("other.csv", "本方账号", OTHER, mine, holder="张三")}


FILES = _files()


def _compared():
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)


def _state(client, cid):
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    groups = db.q_raw("select count(*) n from mirror_groups where case_id=?", [cid])[0]["n"]
    return stats["flows"], stats["amount_totals"], groups, account_identity.unread(cid)


def _brought(client, make_case, *names):
    cid = make_case("-".join(names))
    for name in names:
        register(client, cid, FILES[name])
    assert account_identity.wait_idle(120)
    return cid


def _stop(monkeypatch, cid, why, bring=None):
    """The comparison has not run since the last write (``bring`` registers a file now), or it broke off."""
    monkeypatch.setattr(account_identity, "_read", lambda case_id: None)
    if bring:
        bring()
    else:
        with db.transaction():
            account_identity.read_again(cid)
    assert account_identity.wait_idle(60)
    if why != "pending":
        account_identity._failed(cid, MemoryError() if why == "memory" else RuntimeError("synthetic"))
    assert account_identity.unread(cid) == why


@pytest.fixture
def copied(client, make_case):
    return _brought(client, make_case, "acc", "other")


def test_however_the_copies_come_the_case_is_counted_once(client, database, make_case, monkeypatch):
    truth = _state(client, _brought(client, make_case, "acc", "other"))
    assert truth[0] == 62 and truth[3] is None
    cid = _brought(client, make_case, "card", "other")
    source = register(client, cid, FILES["acc"])
    assert account_identity.wait_idle(120) and _state(client, cid) == truth
    assert withdraw(client, cid, source) == 200 and account_identity.wait_idle(120)
    # Stopped before the books were compared: the doubled total is never without its state.
    with monkeypatch.context() as patch:
        _stop(patch, cid, "pending", lambda: register(client, cid, FILES["acc"]))
    found = _state(client, cid)
    assert found[0] > 62 and found[3] == "pending"
    cold_reopen(database)
    assert _state(client, cid) == found
    _compared()
    assert _state(client, cid) == truth
    with db.transaction():  # an update of the program
        db.x("update ledger_identity_state set policy='former' where case_id=?", [cid])
    assert account_identity.unread(cid) == "pending"
    _compared()
    assert _state(client, cid) == truth


PAYMENTS = "select count(distinct coalesce(p.kept_flow_no,l.flow_no)) n from ledger_rows l left join pairs_known p on p.flow_no=l.flow_no"


@pytest.mark.parametrize("why", ["pending", "failed"])
def test_the_assistant_gives_no_figure_until_the_books_are_compared(client, desktop, copied, monkeypatch, why):  # noqa: F811
    before = str(case_database.query(case_database.snapshot(copied), PAYMENTS))
    case_database.release(copied)
    with monkeypatch.context() as patch:
        _stop(patch, copied, why, lambda: register(client, copied, FILES["card"]))
        with pytest.raises(case_database.SnapshotError) as refused:
            case_database.snapshot(copied)
        assert str(refused.value) == STATES[why]
        # A background review ends; it does not wait for the comparison in a loop.
        with pytest.raises(evidence.Unavailable) as left:
            case_database_review._snapshot(copied)
        assert left.value.args[0] == "stale"
        owner = binding(client, {"case_id": copied, "analysis_revision": analysis_snapshot.revision(copied)})
        if why == "pending":
            send(desktop, {"method": "tools/list", **owner}, 503)  # Main asks again, and then says so.
        else:
            key = grant(desktop, owner)
            assert STATES[why] in call(desktop, key, "summary", account=ACCOUNT)
            assert STATES[why] in call(desktop, key, "query", sql=PAYMENTS)
            said = call(desktop, key, "answer", text="共 120 笔")
            assert STATES[why] + "这一问还没有查账。" in said
            assert not any(word in said for word in ("120", "稍后再问", "流水太多"))
            assert "rows" not in json.dumps(export(desktop, key, conditions={}), ensure_ascii=False)
            send(desktop, {"method": "revoke", "grant": key})
            _stop(patch, copied, "memory")
            with pytest.raises(case_database.SnapshotError) as refused:
                case_database.snapshot(copied)
            assert str(refused.value) == STATES["memory"]
    _compared()
    assert str(case_database.query(case_database.snapshot(copied), PAYMENTS)) == before
    case_database.release(copied)


def test_a_snapshot_taken_before_is_not_read_while_the_books_are_compared_again(copied, monkeypatch):
    case_database.snapshot(copied)
    revision = analysis_snapshot.revision(copied)
    with monkeypatch.context() as patch:
        _stop(patch, copied, "pending")
        assert analysis_snapshot.revision(copied) == revision
        with pytest.raises(case_database.SnapshotError):
            case_database.snapshot(copied)
    case_database.release(copied)


@pytest.mark.parametrize("mode", ["off", "shadow"])
def test_without_the_comparison_nothing_waits_for_it(copied, monkeypatch, mode):
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", mode)
    with db.transaction():
        db.x("delete from ledger_identity_state where case_id=?", [copied])
    assert account_identity.unread(copied) is None and confirmed_totals.notice(copied) == ""
    case_database.snapshot(copied)
    case_database.release(copied)


def _asked(monkeypatch, make_queue, positions=2):  # noqa: F811
    domain = Pairs(monkeypatch, names(positions))
    domain.queue = make_queue(Runtime())
    decision_queue._queues.add(domain.queue)
    return domain


def test_the_2_plus_1_waits_for_the_comparison_and_is_fed_once_it_ended(client, copied, make_queue, monkeypatch):  # noqa: F811
    domain = _asked(monkeypatch, make_queue)
    status = lambda: client.get(f"/api/v1/cases/{copied}/decisions/status").raise_for_status().json()
    assert "ledgers_unread" not in status()
    with monkeypatch.context() as patch:
        _stop(patch, copied, "pending")
        domain.queue.feed(copied)
        assert domain.queue.wait_idle(20) and domain.lists == 0
        assert domain.queue.submit(domain.item(copied, "group:0"), front=True) is False
        assert status()["ledgers_unread"] == "pending"
    # The comparison changes nothing here, and the questions are asked all the same, once.
    _compared()
    assert domain.queue.wait_idle(20)
    assert sorted(domain.answered) == names(2) and "ledgers_unread" not in status()
    lists = domain.lists
    _compared()
    assert domain.queue.wait_idle(20) and domain.lists == lists


def test_a_running_question_ends_stale_when_the_books_wait_again(copied, make_queue, monkeypatch):  # noqa: F811
    from dataclasses import replace
    from app.services.decisions import gates
    from app.services.desktop_model_trial import Choice
    domain, wrote = _asked(monkeypatch, make_queue), []
    with monkeypatch.context() as patch:
        def answer(provider, shown):
            _stop(patch, copied, "pending")
            first = {"d1-2b": Choice("R1", 0.9), "d3-nano": Choice("R1", 0.9)}
            return decision_queue.Decision(gates.first_agreement(first, threshold=0.75, abstain={"DEFER"}), first, {}, "e" * 64)
        item = replace(domain.item(copied, "group:0"), answer=answer, adopt=lambda *_: wrote.append(1))
        assert domain.queue.submit(item) and domain.queue.wait_idle(20)
        assert not wrote and registry.latest(copied, "pair", ["group:0"])["group:0"][0] == "stale"
    _compared()
    assert domain.queue.wait_idle(20) and sorted(domain.answered) == names(2)


def test_a_comparison_that_broke_off_leaves_the_2_plus_1_off_and_says_why(client, copied, make_queue, monkeypatch):  # noqa: F811
    domain = _asked(monkeypatch, make_queue)
    with monkeypatch.context() as patch:
        _stop(patch, copied, "failed")
        domain.queue.source_changed(copied)
        assert domain.queue.wait_idle(20) and domain.lists == 0 and not domain.answered
        status = client.get(f"/api/v1/cases/{copied}/decisions/status").json()
        assert status["ledgers_unread"] == "failed" and status["busy"] is False


def test_every_file_made_meanwhile_carries_the_note(client, copied, monkeypatch):
    ids = track_all(client, copied)
    assert account_identity.wait_idle(60)
    revision = analysis_snapshot.revision(copied)
    day = {"start": "2026-01-01T00:00:00", "end": "2026-02-01T00:00:00"}

    def made():
        image = {"image": image_url(synthetic_image()), "description": "FundsTrace", "case_id": copied, "canvas_id": 0,
                 "expected_revision": analysis_snapshot.revision(copied)}
        png = lambda **chosen: Image.open(io.BytesIO(client.post("/api/export/graph.png", json={**image, **chosen}).raise_for_status().content)).info["Description"]
        book = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": copied}).raise_for_status().content))
        principal = {"case_id": str(copied), "account": OTHER, "currency": "CNY", **day, "source_flow_id": ids[0], "target_flow_ids": [ids[-1]], "conditions": {}}
        return {"picture": png(flow_ids=[int(one) for one in ids]), "picture of no rows": png(flow_ids=[]),
                "workbook": "\n".join(str(cell) for sheet in book for row in sheet.iter_rows(values_only=True) for cell in row if cell),
                "report": client.post("/api/analysis/report", json={"case_id": copied, "params": {}}).raise_for_status().text,
                "paths": client.post("/api/analysis/paths", json={"case_id": copied, "src": ACCOUNT, "dst": OTHER}).raise_for_status().text,
                "canvas paths": client.post("/api/canvas/investigation/paths", json={
                    "case_id": copied, "canvas_id": 0, "start_account": ACCOUNT, "end_account": OTHER}).raise_for_status().text,
                "principal": client.post("/api/analysis/principal", json=principal).raise_for_status().text,
                "principal file": client.post("/api/analysis/principal/export", json={**principal, "expected_revision": revision}).raise_for_status().text}

    assert not [name for name, text in made().items() if NOTE in text]
    _stop(monkeypatch, copied, "pending")
    assert analysis_snapshot.revision(copied) == revision
    assert not [name for name, text in made().items() if NOTE not in text]
