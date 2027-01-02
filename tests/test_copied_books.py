"""One book under a card number and an account number, and a second book that trades with it. Once the books are compared
the case is counted once, in whatever order they came. Until then, and where the comparison broke off, each copy counts:
every total and every file says so, the assistant gives no figure and the 2+1 asks nothing. Invented rows only."""
import json

import pytest

from app import account_identity, analysis_snapshot, confirmed_totals, db
from app.services import case_database, case_database_review
from app.services.decisions import evidence, queue as decision_queue, registry
from test_agent_file_rows import export
from test_canvas_query import binding, call, desktop, register as grant, send  # noqa: F401
from test_cross_source_support import cold_reopen, register, withdraw
from test_decisions_feed import Pairs, names
from test_decisions_queue import Runtime, make_queue  # noqa: F401
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, _book, _busy
from test_ledger_mirror_pairs import track_all

OTHER = COUNTERS[0]
STATES = {"pending": "后台正在核对流水，现在不能查账。请稍后再问一次。",
          "memory": "内存不足，本案流水未能核对完成。请关闭占用内存的其他应用，再到“案件与导入”页点“重新核对”。",
          "failed": "部分流水未能核对完成，相关数字尚未确认。可在“案件与导入”页点“重新核对”。"}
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
    status = lambda: client.get("/api/graph/ledgers-unread", params={"case_id": copied}).raise_for_status().json()["ledgers_unread"]
    assert status() is None
    with monkeypatch.context() as patch:
        _stop(patch, copied, "pending")
        domain.queue.feed(copied)
        assert domain.queue.wait_idle(20) and domain.lists == 0
        assert domain.queue.submit(domain.item(copied, "group:0"), front=True) is False
        assert status() == "pending"
    # The comparison changes nothing here, and the questions are asked all the same, once.
    _compared()
    assert domain.queue.wait_idle(20)
    assert sorted(domain.answered) == names(2) and status() is None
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
        assert client.get(f"/api/v1/cases/{copied}/decisions/status").json()["busy"] is False
        assert client.get("/api/graph/ledgers-unread", params={"case_id": copied}).json()["ledgers_unread"] == "failed"


def test_path_searches_and_the_playback_say_so_while_the_books_are_not_compared(client, copied, monkeypatch):
    track_all(client, copied)
    assert account_identity.wait_idle(60)
    revision = analysis_snapshot.revision(copied)

    def post(path, **body):
        return client.post(path, json={"case_id": copied, **body}).raise_for_status().json()

    def said():
        playback = post("/api/canvas/investigation/playback")
        last = {"until": playback["timeline"][-1]["time"]}
        return [post("/api/analysis/paths", src=ACCOUNT, dst=OTHER).get("notice"),
                post("/api/canvas/investigation/paths", start_account=ACCOUNT, end_account=OTHER).get("trace_status"),
                playback["ledgers_unread"], post("/api/canvas/investigation/frame", **last)["ledgers_unread"]]

    assert said() == [None] * 4
    # Broken off at the same revision: a window read before says so too.
    _stop(monkeypatch, copied, "failed")
    assert analysis_snapshot.revision(copied) == revision
    assert said() == [NOTE, NOTE, "failed", "failed"]


def test_the_analysis_page_is_told_while_the_books_are_not_compared(client, copied, monkeypatch):
    def told():
        header = client.get("/api/stats", params={"case_id": copied}).raise_for_status().json()
        run = client.post("/api/analysis/run", json={"case_id": copied, "params": {}}).raise_for_status().json()
        return header, run["source_snapshot"]

    header, run = before = told()
    assert header["flows"] == run["flows"] == 62 and "certainty" not in header and run["certainty"]["state"] == "settled"
    with monkeypatch.context() as patch:
        _stop(patch, copied, "pending", lambda: register(client, copied, FILES["card"]))
        for why, state in (("pending", "pending"), ("memory", "failed"), ("failed", "failed")):
            if why != "pending":
                _stop(patch, copied, why)
            header, run = told()
            assert header["flows"] == run["flows"] > 62
            assert header["certainty"] == run["certainty"] == {"state": state, "confirmed": None, "open": None}
    _compared()
    header, run = told()
    assert (header["flows"], header["amount_totals"]) == (before[0]["flows"], before[0]["amount_totals"])
    assert "certainty" not in header and run["certainty"] == before[1]["certainty"]
