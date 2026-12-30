"""Synthetic loopback conversations while an upgrade owns the database write."""
import json
import os
import threading

import pytest

from app import db
from app.services import model_runtime as mr, qwen_device, upgrade_reread
from app.services.decisions.queue import runtime_revision
from test_agent_model import channel, chat, lab, request
from test_canvas_query import books, desktop
from test_upgrade_reread import HEADER, ROWS, facts, load, status, upgrade


def test_reread_reserves_chat_and_keeps_one_atomic_revision(
        client, database, make_case, channel, monkeypatch, former_amount_sign_reading):
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "off")
    cid = make_case("SYN chat during a large upgrade")
    load(client, cid, HEADER + ROWS)
    previous = facts(db, cid)
    runtime = channel.runtime
    monkeypatch.setattr(db, "_memory_relief", runtime.hold_for_write)
    monkeypatch.setattr(db, "_reread_relief", runtime.hold_for_reread)
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 3 * 1024**3)
    monkeypatch.setattr(db, "_engine_memory", 13 * 1024**3)
    db._set_memory_limit(db.con(), 1024**3)
    upgrade(monkeypatch)
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case: 480000)
    snapshot = upgrade_reread._snapshot
    observed = []

    def during_write(*args):
        assert runtime.background_wait() == "write"
        assert db._active_headroom == (1024**3, 1)
        connection, response = request(channel, "POST", "/v1/chat/completions", chat())
        try:
            assert response.status == 200
            observed.append(json.loads(response.read())["choices"][0]["message"]["content"])
        finally:
            connection.close()
        with pytest.raises(mr.FrontBusy), runtime.front(1, kind="batch"):
            pass
        return snapshot(*args)

    monkeypatch.setattr(upgrade_reread, "_snapshot", during_write)
    upgrade_reread.run_pending()
    assert observed == ["合成回答"]
    result = status(client, cid)
    assert result["state"] == "current" and facts(db, cid) != previous
    assert runtime._rereads == runtime._holds == 0 and db._active_headroom is None
    assert upgrade_reread.revert(cid, expected_revision=result["revert_revision"])["state"] == "reverted"
    assert facts(db, cid) == previous


def test_chat_survives_nested_reread_and_failure(lab):
    runtime = lab.runtime(total_memory=16 * 1024**3)
    with runtime.front(20) as port:
        with pytest.raises(RuntimeError, match="rollback"), runtime.hold_for_reread() as reserve:
            assert reserve > 2 * 1024**3
            with runtime.hold_for_reread(), runtime.front(1) as other:
                assert other == port and runtime.background_blocked()
            assert runtime._rereads == 1
            with runtime.embed(20):
                assert runtime._processes[mr.RECHECK].alive()
            raise RuntimeError("rollback")
        assert runtime._rereads == runtime._holds == 0
        assert runtime._processes[mr.RECHECK].port == port


def test_reread_preempts_a_review_and_defers_the_next_one(lab):
    runtime = lab.runtime()
    with runtime.lease(mr.FIRST):
        with runtime.hold_for_reread():
            assert runtime.take_preempted()
            assert not runtime._processes
    entered = threading.Event()

    def review():
        with runtime.lease(mr.FIRST):
            entered.set()

    with runtime.hold_for_reread():
        worker = threading.Thread(target=review, daemon=True)
        worker.start()
        assert not entered.wait(.4)
    worker.join(30)
    assert entered.is_set() and not worker.is_alive()


def test_vulkan_capacity_tiers_have_distinct_review_measurements(lab):
    runtime = lab.runtime()
    def adapter(total, free):
        return qwen_device.select(f"Vulkan1: NVIDIA GeForce RTX 4080 ({total} MiB, {free} MiB free)")
    partial = adapter(16384, 10239)
    full = adapter(16384, 10240)
    assert full.layers == 33 and partial.layers == 24
    assert full.supports(partial) and not partial.supports(full)
    assert adapter(11263, 10600).layers == 24
    assert adapter(16384, 16385) is None and adapter(16384, 6399) is None
    args = full.parameters(mr.PARAMETERS["recheck"])
    assert args[args.index("--gpu-layers") + 1] == "33"
    assert args[args.index("--ctx-size") + 1] == "32768"
    runtime._device = partial
    previous = runtime_revision(runtime)
    first = runtime.facts()["first_parameters_sha256"]
    runtime._device = full
    assert runtime_revision(runtime) != previous
    assert runtime.facts()["first_parameters_sha256"] == first


@pytest.mark.parametrize("commit,scale", [(True, 0), (False, 0), (True, 420_001)])
def test_actual_desktop_tools_and_chat_on_the_committed_side_of_an_unfinished_write(
        books, client, desktop, channel, monkeypatch, commit, scale):
    """The hidden model service alone is insufficient. Exercise registration,
    the first cold query, original drill and authorization for the next turn
    through DesktopBoundary, with the writer stopped *inside* its transaction."""
    from app import analysis_snapshot
    from app.services import case_database
    from test_canvas_query import binding, call, located, register, send, RIVALS
    scope, _ = books
    cid = scope["case_id"]
    if scale:
        from benchmarks.large_ledger import with_supports
        with db.import_transaction(single_thread=True) as con:
            with_supports(con, cid, scale)
            analysis_snapshot.invalidate(cid, refresh_source_index=False)
        assert upgrade_reread._record_count(cid) == scale + 9
        assert db.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] == scale + 7
        scope = dict(scope, analysis_revision=analysis_snapshot.revision(cid))
    owner = binding(client, scope)
    case_database.release(cid)
    monkeypatch.setattr(db, "_reread_relief", channel.runtime.hold_for_reread)
    monkeypatch.setattr(db, "_memory_relief", channel.runtime.hold_for_write)
    ready, finish = threading.Event(), threading.Event()
    errors = []

    class Rollback(Exception):
        pass

    def writing():
        try:
            relief = upgrade_reread.large_write(cid) if scale else True
            assert relief
            with db.memory_headroom("upgrade_reread", relieve=relief), db.import_transaction(single_thread=True):
                db.x("update flows set trade_no='SYN-AFTER' where case_id=? and trade_no='SYN-Q1'", [cid])
                analysis_snapshot.invalidate(cid, refresh_source_index=False)
                ready.set()
                if not finish.wait(30):
                    raise AssertionError("the foreground waited for the writer")
                if not commit:
                    raise Rollback
        except Rollback:
            pass
        except BaseException as error:
            errors.append(error)
            ready.set()

    writer = threading.Thread(target=writing, daemon=True)
    writer.start()
    try:
        assert ready.wait(10) and not errors
        grant = register(desktop, owner)
        result = call(desktop, grant, "query", sql=RIVALS)
        assert "SYN-Q1" in result and "SYN-AFTER" not in result
        assert located(desktop, grant)
        assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
        assert send(desktop, {"method": "inference", "grant": grant})["ticket"]
        # A writer waiting for this loan cannot reserve the assistant first.
        with channel.runtime.hold_for_write() as held:
            assert not held
            connection, response = request(channel, "POST", "/v1/chat/completions", chat())
            try:
                assert response.status == 200 and "合成回答" in json.loads(response.read())["choices"][0]["message"]["content"]
            finally:
                connection.close()
        assert writer.is_alive()
    finally:
        finish.set()
        writer.join(30)
    assert not writer.is_alive() and not errors
    if commit:
        send(desktop, {"method": "verify", "grant": grant}, 409)
        call(desktop, grant, "query", 409, sql=RIVALS)
    else:
        assert "SYN-Q1" in call(desktop, grant, "query", sql=RIVALS)


def test_reprobe_steps_down_only_on_the_same_verified_adapter(lab, monkeypatch):
    full = qwen_device.select("Vulkan1: NVIDIA GeForce RTX 4080 (16384 MiB, 12800 MiB free)")
    split = qwen_device.select("Vulkan1: NVIDIA GeForce RTX 4080 (16384 MiB, 8100 MiB free)")
    assert full and split and full.identity == split.identity
    runtime = lab.runtime()
    runtime._device = full
    monkeypatch.setattr(qwen_device, "probe", lambda *_: split)
    runtime._ensure(mr.RECHECK)
    assert runtime._processes[mr.RECHECK].device == split
    second = lab.runtime()
    second._device = full
    monkeypatch.setattr(qwen_device, "probe", lambda *_:
                        qwen_device.select("Vulkan1: NVIDIA GeForce RTX 3080 (16384 MiB, 8100 MiB free)"))
    second._ensure(mr.RECHECK)
    assert second._processes[mr.RECHECK].device is None


@pytest.mark.parametrize("failing,expected", [({"health"}, [33, 24]), ({"health", "spawn"}, [33, 24, 0])])
def test_full_card_failure_keeps_the_smaller_split_on_this_adapter(lab, monkeypatch, failing, expected):
    runtime = lab.runtime()
    runtime._device = full = qwen_device.Device("Vulkan1", "SYN-card", 33)
    monkeypatch.setattr(qwen_device, "probe", lambda *_: full)
    first = runtime.facts()
    starts = []
    deadline = mr.monotonic() + 30
    start = runtime._start

    def launch(role, until):
        layers = runtime._starting_on.layers if runtime._starting_on else 0
        assert until == deadline
        starts.append(layers)
        stage = {33: "health", 24: "spawn"}.get(layers)
        if stage in failing:
            raise mr._StartFailed(stage)
        return start(role, until)

    monkeypatch.setattr(runtime, "_start", launch)
    runtime._ensure(mr.RECHECK, deadline)
    assert starts == expected
    after = runtime.facts()
    assert after["offload_layers"] == starts[-1]
    assert first["parameters_sha256"] != after["parameters_sha256"]
    assert first["first_parameters_sha256"] == after["first_parameters_sha256"]


@pytest.mark.parametrize("stage", ["owner", "props", "closed", "deadline", "yielded"])
def test_device_tier_never_retries_a_rejected_or_revoked_server(lab, monkeypatch, stage):
    runtime = lab.runtime()
    runtime._device = full = qwen_device.Device("Vulkan1", "SYN-card", 33)
    monkeypatch.setattr(qwen_device, "probe", lambda *_: full)
    starts = []

    def launch(*_):
        starts.append(runtime._starting_on)
        raise mr._StartFailed(stage)

    monkeypatch.setattr(runtime, "_start", launch)
    with pytest.raises((mr.Unavailable, mr.ProviderError)):
        runtime._ensure(mr.RECHECK)
    assert starts == [full]
    assert not runtime._processes


def test_the_second_probe_cannot_redirect_a_retry_to_another_adapter(lab, monkeypatch):
    runtime = lab.runtime()
    runtime._device = full = qwen_device.Device("Vulkan1", "SYN-card", 33)
    adapters = iter((full, qwen_device.Device("Vulkan1", "SYN-replaced", 33)))
    monkeypatch.setattr(qwen_device, "probe", lambda *_: next(adapters))
    starts = []
    start = runtime._start

    def launch(*args):
        starts.append(runtime._starting_on)
        if len(starts) == 1:
            raise mr._StartFailed("health")
        return start(*args)

    monkeypatch.setattr(runtime, "_start", launch)
    runtime._ensure(mr.RECHECK)
    assert starts == [full, None]
    assert runtime.facts()["backend"] == "cpu"


def test_large_registered_case_runs_the_real_upgrade_and_can_revert_with_live_chat(
        client, database, make_case, channel, desktop, monkeypatch, former_amount_sign_reading):
    """Exercise the actual P5 writer, not only its loan. The single retained
    original changes interpretation. All unrelated package rows must survive."""
    from app import analysis_snapshot
    from app.services import case_database
    from benchmarks.large_ledger import _accepted_identity, with_supports
    from test_canvas_query import binding, call, register, send
    from test_registered_question_scale import _timing

    # The default case runs automatically; the scale run additionally
    # crosses the real confirmation threshold with identity enabled.
    total = int(os.environ.get("FT_BENCH_REREAD_ROWS", "0"))
    assert total == 0 or 900_000 < total <= 10_000_000
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "on" if total else "off")
    cid = make_case("SYN large journal with one earlier retained upload")
    load(client, cid, HEADER + ROWS, mark_accounts=[])
    if total:
        _accepted_identity(cid)
    initial = upgrade_reread._record_count(cid)
    generated = total - initial if total else 420_001
    with _timing("reread_seed"), db.import_transaction(single_thread=True) as con:
        background = with_supports(con, cid, generated)
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
    # Count the actual journal and exercise the unchanged large-write test.
    actual = upgrade_reread._record_count(cid)
    assert actual == generated + initial and actual >= 420_001 and upgrade_reread.large_write(cid)
    assert upgrade_reread._large(cid) == bool(total)
    print("synthetic reread journal rows", actual, flush=True)

    def retained():
        return database.q_raw("""select id, amount, currency, trade_time, payer_account, payee_account
            from flows where case_id=? and batch_id<>? order by id""", [cid, background])

    def counted():
        return database.q_raw("""select id, amount, currency, trade_time, payer_account, payee_account
            from effective_flows where case_id=? and batch_id<>? order by id""", [cid, background])

    def linked():
        return database.q_raw("""select count(*) n, sum(hash(f.id,f.trade_time,f.amount,f.currency,f.payer_account,
            f.payee_account,s.source_id,s.source_row,r.record_key,r.disposition)::hugeint) h
            from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where f.case_id=? and f.batch_id=?""", [cid, background])

    def verify_background(phase):
        # Keep the previous fingerprint as a further check of stable
        # IDs. Independently verify *each* posting and journal position.
        from types import SimpleNamespace
        from benchmarks import upgrade_open
        seen = {}

        def observe(label, **counts):
            seen[label] = counts["n"]

        log = SimpleNamespace(write=observe)
        with _timing(phase):
            spec = {"batch": background, "background": generated, "tied": False}
            upgrade_open._background(cid, spec, log, with_journal=True)
            upgrade_open._range_postings(cid, background, generated, log)
        assert seen == dict.fromkeys(("background", "background_links", "background_postings"), generated)

    earlier, control = retained(), linked()
    verify_background("before_background_truth")
    assert control[0]["n"] == generated
    def amounts(rows):
        return sorted((format(r["amount"], ".2f"), r["currency"], r["payer_account"], r["payee_account"])
                      for r in rows)

    endpoints = [("100.00", "CNY", "000202", "000101"), ("30.00", "CNY", "000101", "000404")]
    # The former reading keeps the signed observation on the canvas. Only
    # the effective ledger excludes it until the new interpretation stands.
    old_ledger = counted()
    assert amounts(earlier) == sorted([*endpoints, ("-20.00", "CNY", "000101", "000303")])
    assert amounts(old_ledger) == endpoints
    runtime = channel.runtime
    monkeypatch.setattr(db, "_reread_relief", runtime.hold_for_reread)
    monkeypatch.setattr(db, "_memory_relief", runtime.hold_for_write)
    upgrade(monkeypatch)
    original, replies = upgrade_reread._snapshot, []

    def while_rebuilding(*args):
        assert runtime.background_wait() == "write"
        assert database._transaction_state.depth and db._active_headroom
        with _timing("snapshot_chat"):
            connection, answer = request(channel, "POST", "/v1/chat/completions", chat())
            try:
                assert answer.status == 200
                replies.append(json.loads(answer.read())["choices"][0]["message"]["content"])
            finally:
                connection.close()
        with _timing("snapshot"):
            return original(*args)

    monkeypatch.setattr(upgrade_reread, "_snapshot", while_rebuilding)
    with _timing("run_pending"):
        upgrade_reread.run_pending()
    if total:
        assert status(client, cid)["state"] == "deferred"
        assert retained() == earlier and counted() == old_ledger and linked() == control and not replies
        target = f"/api/v1/cases/{cid}/reread/apply"
        refused = client.post(target)
        assert refused.status_code == 409 and refused.json()["error"]["code"] == "reread_deferred"
        owner = binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})
        case_database.release(cid)
        grants, probe_errors = [], []
        sql = "select amount from ledger_rows where own_account='000101' order by amount"
        withdraw = upgrade_reread._withdraw_originals

        def during_withdrawal(*args, **kwargs):
            result = withdraw(*args, **kwargs)
            # The writer now sees neither the old rows nor their replacements.
            assert database._transaction_state.depth and not retained()

            def read_committed():
                try:
                    with _timing("foreground_grant"):
                        grant = register(desktop, owner)
                    with _timing("foreground_cold_query"):
                        lines = call(desktop, grant, "query", sql=sql).splitlines()[1:-1]
                        assert lines == ["30.00", "100.00"]
                    assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
                    grants.append(grant)
                except BaseException as error:
                    probe_errors.append(error)

            reader = threading.Thread(target=read_committed, daemon=True)
            reader.start()
            reader.join(30)
            if reader.is_alive():
                probe_errors.append(AssertionError("desktop waited for the P5 writer"))
            if probe_errors:
                raise probe_errors[0]
            return result

        monkeypatch.setattr(upgrade_reread, "_withdraw_originals", during_withdrawal)
        with _timing("confirmed_reread"):
            assert client.post(target, json={"force_large": True}).status_code == 200
            upgrade_reread.wait_idle()
        # The worker records a failure and returns; preserve its original
        # assertion for diagnosis as well as checking the final state.
        if probe_errors:
            raise probe_errors[0]
        assert len(grants) == 1, status(client, cid)["state"]
        send(desktop, {"method": "verify", "grant": grants[0]}, 409)
        call(desktop, grants[0], "query", 409, sql=sql)
        with _timing("reread_identity"):
            _accepted_identity(cid)
    result = status(client, cid)
    assert result["state"] == "current" and replies == ["合成回答"]
    assert amounts(retained()) == amounts(counted()) == sorted([*endpoints, ("20.00", "CNY", "000101", "000303")])
    assert result["summary"]["by_currency"] == [{"currency": "CNY", "added": 1, "removed": 0, "changed": 0,
                                                "added_amount": "20.00", "removed_amount": "0.00"}]
    assert linked() == control and runtime._rereads == 0
    verify_background("reread_background_truth")
    with _timing("reread_revert"):
        assert upgrade_reread.revert(cid, expected_revision=result["revert_revision"])["state"] == "reverted"
    if total:
        with _timing("revert_identity"):
            _accepted_identity(cid)
        send(desktop, {"method": "verify", "grant": grants[0]}, 409)
    assert retained() == earlier and counted() == old_ledger and linked() == control
    verify_background("reverted_background_truth")
