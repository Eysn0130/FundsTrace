"""A change in the ledger reading retires the old proof, including its downstream uses."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO
from threading import Event

from openpyxl import load_workbook
import pytest

from app import account_identity, db
from app.services import imports
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, _book, _busy
from test_ledger_mirror_pairs import payee_ledger, payer_ledger
from test_mirror_pair_naming import name_pair
from test_mirror_recheck_fixes import modal_groups, track_all
from test_proven_destinations import A, B, C, E, graph, judged_case, main_book, rows_by, trace
from test_trace_review import review


def _reopen(database, monkeypatch, mode):
    assert account_identity.stop(30)
    cold_reopen(database)
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", mode)
    # Opening the DB precedes the two background passes in the application lifespan.
    with db._lock:
        db.con()


def _stats(client, cid, count, amount):
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    assert (stats["flows"], stats["amount_totals"]) == (count, [{"currency": "CNY", "amount": amount}])
    return stats["analysis_revision"]


def _export(client, cid, view):
    return client.get("/api/export/tracked.xlsx", params={
        "case_id": cid, "expected_revision": view["analysis_revision"], "membership_digest": view["membership_digest"]})


def _held_exports(client, cid, view):
    from test_trace_stale_export import _files

    assert view["trace_stale"] is True
    for bound in (True, False):
        files = _files(client, cid, view, bound=bound)
        assert {name: r.status_code for name, r in files.items()} == dict.fromkeys(
            ("html", "png", "pdf", "xlsx"), 409)
        assert all("content-disposition" not in r.headers for r in files.values())


def _workbook(client, cid, view, count, amount, originals):
    book = load_workbook(BytesIO(_export(client, cid, view).raise_for_status().content), read_only=True)
    try:
        assert dict(book["分析修订"].values)["分析修订"] == view["analysis_revision"]
        assert len(list(book["原始账簿观察"].values)) == originals + 1
        head, *rows = book["追踪流水"].values
        assert len(rows) == count
        assert {row[head.index("币种")] for row in rows} == {"CNY"}
        assert sum(Decimal(row[head.index("交易金额")]) for row in rows) == Decimal(amount)
    finally:
        book.close()


def test_each_cold_start_uses_only_the_selected_ledger_reading(client, database, make_case, monkeypatch):
    cid = make_case()
    ids = []
    for own in (ACCOUNT, THIRD):
        source = register(client, cid, _book(own + ".csv", "本方账号", own, _busy(6)))
        ids.extend(int(row["flow_id"]) for row in source["rows"].values())
    assert account_identity.wait_idle(30)
    client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).raise_for_status()
    joined = graph(client, cid)
    assert joined["analysis_revision"] == _stats(client, cid, 6, "427.00")
    _workbook(client, cid, joined, 6, "427.00", 12)
    previous = joined
    for mode in ("off", "shadow", "on"):
        _reopen(database, monkeypatch, mode)
        # No comparison has run yet. In particular shadow results cannot be promoted on opening.
        _stats(client, cid, 12, "854.00")
        assert _export(client, cid, joined).status_code == 409
        account_identity.ensure_all()
        assert account_identity.wait_idle(30)
        count, total = (6, "427.00") if mode == "on" else (12, "854.00")
        view = graph(client, cid)
        assert view["ledgers_unread"] is None and set(view["tracked_ids"]) == set(ids)
        assert view["analysis_revision"] == _stats(client, cid, count, total)
        assert view["analysis_revision"] != previous["analysis_revision"]
        assert sum(edge["cnt"] for edge in view["edges"]) == count
        _workbook(client, cid, view, count, total, 12)
        previous = view
    _reopen(database, monkeypatch, "on")
    account_identity.ensure_all()
    assert account_identity.wait_idle(30)
    assert _stats(client, cid, 6, "427.00") == previous["analysis_revision"]


def test_a_completed_v4_join_is_retired_even_without_aliases(client, database, make_case, monkeypatch):
    cid = make_case()
    # Simulate the old reader missing one bank-number conflict. The two
    # original columns stay registered and the disputed cells stay intact.
    with monkeypatch.context() as legacy:
        legacy.setattr(account_identity, "_transaction_serial", lambda cells, serial: False)
        for own in (ACCOUNT, THIRD):
            name, data = _book(own + ".csv", "本方账号", own, _busy(100))
            if own == THIRD:
                data = data.replace(b"SYN-L-001", b"SYN-OPPOSE")
            last = register(client, cid, (name, data))
        assert account_identity.wait_idle(30)
        before = track_all(client, cid)
        _workbook(client, cid, before, 100, "10260.00", 200)
    db.x("update ledger_identity_state set policy='ledger-identity-v4' where case_id=?", [cid])

    def split(reason):
        view = graph(client, cid)
        assert view["ledgers_unread"] == reason
        assert _export(client, cid, before).status_code == 409
        assert view["analysis_revision"] == _stats(client, cid, 200, "20520.00")
        _workbook(client, cid, view, 200, "20520.00", 200)
        return view["analysis_revision"]

    def interrupted(*args, **kwargs):
        raise MemoryError("synthetic retirement interruption")

    _reopen(database, monkeypatch, "on")
    first = split("pending")
    with monkeypatch.context() as failure:
        failure.setattr(account_identity, "_take_up", interrupted)
        account_identity.ensure_all()
        assert account_identity.wait_idle(30)
    assert split("memory") == first
    for _ in range(2):
        _reopen(database, monkeypatch, "on")
        account_identity.ensure_all()
        assert account_identity.wait_idle(30)
        assert split(None) != first
        assert db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid]) == [
            {"verdict": "number_differs"}]
    assert withdraw(client, cid, last) == 200 and account_identity.wait_idle(30)
    _stats(client, cid, 100, "10260.00")


def _joined_step(client, make_case):
    cid = make_case()
    rows = _busy(6)
    amount = Decimal("100.03")
    balance = rows[-1][4]
    rows.append((datetime(2026, 1, 3, 23, 58, 20), COUNTERS[1], "贷", amount, balance + amount, "SYN-200"))
    debit = (datetime(2026, 1, 4, 0, 0, 11), COUNTERS[3], "借", amount, balance, "SYN-201")
    for own, entries in ((ACCOUNT, rows), (THIRD, [*rows, debit])):
        register(client, cid, _book(own + ".csv", "本方账号", own, entries))
    assert account_identity.wait_idle(30)
    client.post("/api/main-accounts", json={"case_id": cid, "account": ACCOUNT}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, out = ids[COUNTERS[1], ACCOUNT, "100.03"], ids[THIRD, COUNTERS[3], "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == [out]
    # This independent posting was added by hand. A refresh must not remove it.
    manual = ids[COUNTERS[0], ACCOUNT, "42.00"]
    client.post("/api/track", json={"case_id": cid, "flow_ids": [int(manual)]}).raise_for_status()
    before = graph(client, cid)
    assert set(before["tracked_ids"]) == set(map(int, (anchor, out, manual)))
    return cid, ids, anchor, out, manual, before


def test_an_old_join_cannot_keep_its_destination_after_the_books_split(client, database, make_case, monkeypatch):
    cid, ids, anchor, out, manual, before = _joined_step(client, make_case)
    # Keep the current same-side and mirror versions. Only the old ledger policy needs a new reading.
    db.x("update ledger_identity_state set policy='ledger-identity-v3' where case_id=?", [cid])
    monkeypatch.setattr(account_identity, "SET_APART", (lambda left, right: "set_apart_synthetic",))
    _reopen(database, monkeypatch, "on")
    first = graph(client, cid)
    assert first["trace_stale"] and first["ledgers_unread"] == "pending"
    assert first["analysis_revision"] != before["analysis_revision"]
    assert _export(client, cid, before).status_code == 409
    assert set(first["tracked_ids"]) == {int(anchor), int(manual)}
    request = {"case_id": str(cid), "account": THIRD, "currency": "CNY",
               "start": "2026-01-02T00:00:00", "end": "2026-01-05T00:00:00",
               "source_flow_id": ids[COUNTERS[1], THIRD, "100.03"], "target_flow_ids": [out]}
    assert client.post("/api/analysis/principal/export", json={
        **request, "expected_revision": before["analysis_revision"]}).status_code == 409
    # Seven old copies plus the debit are independent entries in THIRD's book.
    assert client.post("/api/analysis/principal", json=request).raise_for_status().json()["ledger_count"] == 8
    # Failure in the unjoined rebuild must leave the first safe view
    # standing. Restart once more without any intervening write.
    def interrupted(*args, **kwargs):
        raise MemoryError("interrupted ledger rebuild")

    with monkeypatch.context() as failure:
        failure.setattr(account_identity, "_take_up", interrupted)
        account_identity.ensure_all()
        assert account_identity.wait_idle(30)
    failed = graph(client, cid)
    assert failed["ledgers_unread"] == "memory" and failed["trace_stale"]
    assert failed["analysis_revision"] == first["analysis_revision"] == _stats(client, cid, 15, "1154.09")
    _reopen(database, monkeypatch, "on")
    account_identity.ensure_all()
    assert account_identity.wait_idle(30)
    assert _stats(client, cid, 15, "1154.09") != before["analysis_revision"]
    result = client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status().json()
    assert not result["trace_stale"]
    for again in (False, True):
        if again:
            _reopen(database, monkeypatch, "on")
            account_identity.ensure_all()
            assert account_identity.wait_idle(30)
        view = graph(client, cid)
        assert not view["trace_stale"] and view["ledgers_unread"] is None
        assert set(view["tracked_ids"]) == {int(anchor), int(manual)}
        context = review(client, cid, anchor)
        [step] = context["review"]["trace_steps"]
        assert step["basis"] == "no_record_after"
        principal = context["review"]["principal"]["target"]
        assert principal["targets"] == [] and principal["revision"] == view["analysis_revision"]
        _workbook(client, cid, view, 2, "142.03", 2)
    assert trace(client, cid, anchor)["picked_ids"] == []


def test_manual_judgment_and_unrelated_case_survive_a_mode_change(client, database, make_case, monkeypatch):
    cid, _ = judged_case(client, make_case, "SYN judgment")
    ids = rows_by(client, cid)
    anchor, chosen = ids[B, A, "100.00"], ids[A, E, "100.00"]
    other = make_case("SYN no ledger comparison")
    register(client, other, _book("alone.csv", "本方账号", ACCOUNT, _busy(6)))
    for own in (ACCOUNT, THIRD):
        register(client, cid, _book(own + ".csv", "本方账号", own, _busy(6)))
    assert account_identity.wait_idle(30)
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    untouched = _stats(client, other, 6, "427.00")
    _reopen(database, monkeypatch, "off")
    account_identity.ensure_all()
    assert account_identity.wait_idle(30)
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    view = graph(client, cid)
    assert not view["trace_stale"] and not view["trace_pending"]
    assert set(view["tracked_ids"]) == {int(anchor), int(chosen)}
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["status"] == "judged" and step["rule"] == "user_judgment"
    _workbook(client, cid, view, 2, "200.00", 2)
    assert _stats(client, other, 6, "427.00") == untouched


@pytest.mark.parametrize("manual,sender,reported", [
    (False, THIRD, ACCOUNT), (True, THIRD, ACCOUNT), (True, THIRD, THIRD), (True, ACCOUNT, ACCOUNT),
])
def test_only_the_mirror_depending_on_the_join_expires_before_refresh(
        client, database, make_case, monkeypatch, manual, sender, reported):
    cid = make_case()
    for key in (ACCOUNT, THIRD):
        register(client, cid, _book(key + ".csv", "本方账号", key, _busy(6), holder="乙"))
    # Only a mismatch between the two original payers needs the join.
    sides = []
    dependent = sender != reported
    for own in (B, C):
        data = main_book(own, "2026-01-05").replace(B.encode(), (sender if own == B else reported).encode())
        if own == B:
            head, *lines = data.decode().splitlines()
            balances = ["20071.00", "19971.00", "19972.00"]
            data = ("\n".join([head, *(line.rsplit(",", 1)[0] + "," + value
                                      for line, value in zip(lines, balances, strict=True))]) + "\n").encode()
        source = register(client, cid, (own + ".csv", data))
        sides.append(str(source["rows"][3]["flow_id"]))
    # A second payment has its own two-ledger proof and still counts once.
    register(client, cid, payer_ledger("2026-01-06 10:00:00", numbered=True))
    register(client, cid, payee_ledger("2026-01-06 10:00:03", numbered=True))
    assert account_identity.wait_idle(30)
    if manual:
        p, q = sides
        assert p != q
        view = track_all(client, cid)
        group = next(item for item in modal_groups(client, cid, p) if set(item["member_ids"]) == {p, q})
        name_pair(client, cid, group, p, q, "same", view["analysis_revision"]).raise_for_status()
        assert account_identity.wait_idle(30)
        decision = db.q_raw("select * from mirror_decisions where case_id=?", [cid])
        assert len(decision) == 1 and decision[0]["verdict"] == "same"
        before = graph(client, cid)
    old = _stats(client, cid, 12, "760.00")
    split = (19, "1287.00") if dependent else (18, "1187.00")
    _reopen(database, monkeypatch, "off")
    waiting, release = Event(), Event()

    def first_screen():
        waiting.set()
        assert release.wait(30)

    monkeypatch.setattr(imports, "_await_first_screen", first_screen)
    with ThreadPoolExecutor(max_workers=1) as pool:
        startup = pool.submit(account_identity.ensure_all)
        try:
            assert waiting.wait(10)
            assert _stats(client, cid, *split) != old
            if manual:
                assert _export(client, cid, before).status_code == 409
                _workbook(client, cid, graph(client, cid), *split, 20)
                members = db.q_raw("select flow_id from mirror_group_members where case_id=? and flow_id in (?,?)",
                                   [cid, p, q])
                assert len(members) == (0 if dependent else 2)
                [answer] = modal_groups(client, cid, p)
                assert answer["verdict"] == "same" and bool(answer["facts"].get("dormant")) == dependent
        finally:
            release.set()
        startup.result(timeout=30)
    assert account_identity.wait_idle(30)
    _stats(client, cid, *split)
    if manual:
        _reopen(database, monkeypatch, "on")
        account_identity.ensure_all()
        assert account_identity.wait_idle(30)
        assert db.q_raw("select * from mirror_decisions where case_id=?", [cid]) == decision
        [answer] = modal_groups(client, cid, p)
        assert answer["verdict"] == "same" and not answer["facts"].get("dormant")
        _workbook(client, cid, graph(client, cid), 12, "760.00", 20)


@pytest.mark.parametrize("outcome", ["rejected", "no_pair", "failed", "confirmed"])
def test_package_drawings_wait_for_the_restored_ledger(client, database, make_case, monkeypatch, outcome):
    cid, *_ = _joined_step(client, make_case)
    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content

    def interrupted(*args, **kwargs):
        raise MemoryError("synthetic comparison failure")

    if outcome == "rejected":
        monkeypatch.setattr(account_identity, "SET_APART", (lambda left, right: "set_apart_synthetic",))
    elif outcome == "no_pair":
        monkeypatch.setattr(account_identity, "_coinciding", lambda case_id: {})
    elif outcome == "failed":
        monkeypatch.setattr(account_identity, "_compared", interrupted)
    restored = client.post("/api/cases/import", files={"file": ("step.fundcase", package)}).raise_for_status()
    case = restored.json()["case_id"]
    assert account_identity.wait_idle(30)
    ids = rows_by(client, case)
    anchor, out = ids[COUNTERS[1], ACCOUNT, "100.03"], ids[THIRD, COUNTERS[3], "100.03"]
    manual = ids[COUNTERS[0], ACCOUNT, "42.00"]
    confirmed = outcome == "confirmed"
    for stage in ("first", "refresh", "cold"):
        if stage == "cold":
            _reopen(database, monkeypatch, "on")
            account_identity.ensure_all()
            assert account_identity.wait_idle(30)
        if stage == "refresh":
            client.post("/api/track/refresh", json={"case_id": case}).raise_for_status()
        view = graph(client, case)
        assert view["ledgers_unread"] == ("memory" if outcome == "failed" else None)
        wanted = {int(anchor), int(manual)} | ({int(out)} if confirmed else set())
        assert set(view["tracked_ids"]) == wanted
        if outcome == "failed":
            _held_exports(client, case, view)
        else:
            assert view["trace_stale"] is False
            _workbook(client, case, view, len(wanted), "242.06" if confirmed else "142.03", len(wanted))
        assert db.q_raw("select unnest(drawn_ids::bigint[]) id from trace_requests where case_id=?", [case]) == (
            [{"id": int(out)}] if confirmed else [])
    assert trace(client, case, anchor)["picked_ids"] == ([out] if confirmed else [])


@pytest.mark.parametrize("state", [None, "unread:memory", "ledger-identity-v5", account_identity.POLICY + "+taking-up"])
def test_no_successful_reading_can_leave_a_stale_drawing(client, database, make_case, monkeypatch, state):
    cid, _, anchor, _, manual, old = _joined_step(client, make_case)
    # A pre-upgrade writer could save drawings without carrying the
    # identities that justified them. Keep the requests and old revision.
    if state is None:
        db.x("delete from ledger_identity_state where case_id=?", [cid])
    else:
        db.x("update ledger_identity_state set policy=? where case_id=?", [state, cid])
    monkeypatch.setattr(account_identity, "_coinciding", lambda case_id: {})
    _reopen(database, monkeypatch, "on")
    for phase in ("first", "refresh", "cold"):
        if phase == "cold":
            _reopen(database, monkeypatch, "on")
        if phase != "first":
            account_identity.ensure_all()
            assert account_identity.wait_idle(30)
            client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
        view = graph(client, cid)
        assert _export(client, cid, old).status_code == 409
        assert set(view["tracked_ids"]) == {int(anchor), int(manual)}
        assert view["analysis_revision"] == _stats(client, cid, 15, "1154.09")
        if phase == "first":
            _held_exports(client, cid, view)
        else:
            assert view["trace_stale"] is False
            _workbook(client, cid, view, 2, "142.03", 2)


def _automatic_join(client, make_case, *, redundant=None):
    cid = make_case()
    # The short identical-book rule cannot prove a pair with different
    # tail rows. The common stretch independently meets the balance bar.
    rows = _busy(100)
    payee = "6222000033339876"
    amount = Decimal("100.03")
    balance = rows[-1][4]
    credit = (datetime(2026, 1, 24, 23, 58, 20), COUNTERS[1], "贷", amount, balance + amount, "SYN-200")
    debit = (datetime(2026, 1, 25, 0, 0, 11), payee, "借", amount, balance, "SYN-201")
    for own, extra in ((ACCOUNT, credit), (THIRD, debit)):
        source = register(client, cid, _book(own + ".csv", "本方账号", own, [*rows, extra]))
        if own == ACCOUNT:
            first = source
            manual = source["rows"][2]["flow_id"]
    if redundant:
        copy = register(client, cid, _book("copy.csv", "本方账号", ACCOUNT,
                                           [credit] if redundant == "single" else [*rows, credit]))
    assert account_identity.wait_idle(30)
    for key in (ACCOUNT, payee):
        client.post("/api/main-accounts", json={"case_id": cid, "account": key}).raise_for_status()
    client.post("/api/track", json={"case_id": cid, "flow_ids": [int(manual)]}).raise_for_status()
    _workbook(client, cid, graph(client, cid), 3, "242.06", 3)
    return cid, copy if redundant == "single" else first


@pytest.mark.parametrize("redundant", ["single", "whole"])
def test_withdrawing_only_redundant_support_never_reports_a_lost_step(client, make_case, redundant):
    from test_cross_source_support import supports

    cid, batch = _automatic_join(client, make_case, redundant=redundant)
    anchor = rows_by(client, cid)[COUNTERS[1], ACCOUNT, "100.03"]
    assert supports(client, cid, anchor) == 2
    before = graph(client, cid)
    response = client.delete(f"/api/batches/{batch['batch_id']}", params={"case_id": cid}).raise_for_status().json()
    assert "trace_withdrawn" not in response
    assert account_identity.wait_idle(30) and supports(client, cid, anchor) == 1
    assert _export(client, cid, before).status_code == 409
    for _ in range(2):
        response = client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status().json()
        assert "trace_withdrawn" not in response and not response["trace_stale"]
        [step] = review(client, cid, anchor)["review"]["trace_steps"]
        assert step["status"] == "proven" and "withdrawn" not in step
        view = graph(client, cid)
        assert set(view["tracked_ids"]) == set(before["tracked_ids"])
        _workbook(client, cid, view, 3, "242.06", 3)


@pytest.mark.parametrize("rejoin", [True, False])
def test_an_automatic_step_is_reported_only_after_restored_books_settle(client, make_case, monkeypatch, rejoin):
    cid, _ = _automatic_join(client, make_case)
    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    if not rejoin:
        monkeypatch.setattr(account_identity, "_coinciding", lambda case_id: {})
    result = client.post("/api/cases/import", files={"file": ("auto.fundcase", package)}).raise_for_status().json()
    assert "trace_withdrawn" not in result and account_identity.wait_idle(30)
    case = result["case_id"]
    anchor = rows_by(client, case)[COUNTERS[1], ACCOUNT, "100.03"]
    for expected in (None if rejoin else {"steps": 1}, None):
        response = client.post("/api/track/refresh", json={"case_id": case}).raise_for_status().json()
        assert response.get("trace_withdrawn") == expected
        [step] = review(client, case, anchor)["review"]["trace_steps"]
        assert step["origin"] == "auto"
        if rejoin:
            assert "withdrawn" not in step
            _workbook(client, case, graph(client, case), 3, "242.06", 3)
        else:
            assert step["withdrawn"] == step["basis"] == "no_record_after"
            _workbook(client, case, graph(client, case), 1, "42.00", 1)


@pytest.mark.parametrize("direction", ["target", "source", "auto"])
def test_traced_step_follows_clock_support_without_losing_a_flow(client, database, make_case, monkeypatch, direction):
    from test_cross_source_support import supports
    from test_proven_destinations import statement

    cid = make_case()

    def credit(name, stamp):
        return register(client, cid, (name, statement(A, ("2026-03-02 " + stamp, B, "进", "100.00"))))

    minute = credit("minute.csv", "10:00")
    precise = credit("second.csv", "10:00:00")
    debit = register(client, cid, ("out.csv", statement(A, ("2026-03-02 10:00:20", C, "出", "100.00"))))
    incoming, outgoing = (str(source["rows"][2]["flow_id"]) for source in (minute, debit))
    assert account_identity.wait_idle(30) and supports(client, cid, incoming) == 2
    automatic = direction == "auto"
    anchor = outgoing if direction == "source" else incoming
    for key in ((A, C) if automatic else (A,)):
        client.post("/api/main-accounts", json={"case_id": cid, "account": key}).raise_for_status()
    if not automatic:
        assert trace(client, cid, anchor, direction)["decision"]["status"] == "proven"
    before = graph(client, cid)
    both = {int(incoming), int(outgoing)}
    assert set(before["tracked_ids"]) == both
    response = client.delete(f"/api/batches/{precise['batch_id']}", params={"case_id": cid}).raise_for_status().json()
    assert response.get("trace_withdrawn") == ({"steps": 1} if automatic else None)
    assert account_identity.wait_idle(30) and supports(client, cid, incoming) == 1
    assert _export(client, cid, before).status_code == 409
    for cold in (False, True):
        if cold:
            _reopen(database, monkeypatch, "on")
            account_identity.ensure_all()
            assert account_identity.wait_idle(30)
        view = graph(client, cid)
        assert set(view["tracked_ids"]) == (set() if automatic else {int(anchor)})
        assert view["analysis_revision"] == _stats(client, cid, 2, "200.00")
        [step] = review(client, cid, anchor)["review"]["trace_steps"]
        assert step["rule"] == "order_unknown"
        if automatic:
            assert step["withdrawn"] == "order_unknown"
        else:
            _workbook(client, cid, view, 1, "100.00", 1)
        assert "trace_withdrawn" not in client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status().json()
    credit("again.csv", "10:00:00")
    assert account_identity.wait_idle(30) and supports(client, cid, incoming) == 2
    restored = graph(client, cid)
    assert set(restored["tracked_ids"]) == both
    _workbook(client, cid, restored, 2, "200.00", 2)


def test_retiring_a_representative_keeps_the_original_user_pair(client, database, make_case, monkeypatch):
    cid = make_case()
    rows = _busy(6)
    payment = register(client, cid, _book("payer.csv", "本方账号", THIRD, rows))
    when, peer, _, amount, *_ = rows[1]
    name, data = _book("receipt.csv", "本方账号", peer, [
        (when + timedelta(days=5), THIRD, "贷", amount, 300, "SYN-R-001")], holder="张三")
    receipt = register(client, cid, (name, data.replace((THIRD + ",张三").encode(), (THIRD + ",李四").encode())))
    p, q = str(payment["rows"][3]["flow_id"]), str(receipt["rows"][2]["flow_id"])
    view = track_all(client, cid)
    group = next(item for item in modal_groups(client, cid, p) if set(item["member_ids"]) == {p, q})
    name_pair(client, cid, group, p, q, "same", view["analysis_revision"]).raise_for_status()
    duplicate = register(client, cid, _book("other.csv", "本方账号", ACCOUNT, rows))
    assert account_identity.wait_idle(30)
    before = track_all(client, cid)
    _workbook(client, cid, before, 6, "427.00", 13)

    def peer_of_receipt():
        return db.q_raw("select peer_id from mirror_pairs where case_id=? and flow_id=?", [cid, q])[0]["peer_id"]

    assert peer_of_receipt() == int(duplicate["rows"][3]["flow_id"])
    _reopen(database, monkeypatch, "off")
    assert _export(client, cid, before).status_code == 409
    for phase in ("first", "settled"):
        if phase == "settled":
            account_identity.ensure_all()
            assert account_identity.wait_idle(30)
        assert peer_of_receipt() == int(p)
        _stats(client, cid, 12, "854.00")
        _workbook(client, cid, graph(client, cid), 12, "854.00", 13)
        [answer] = modal_groups(client, cid, p)
        assert answer["verdict"] == "same" and set(answer["member_ids"]) == {p, q}


def test_empty_comparison_does_not_certify_old_mirrors(client, database, make_case, monkeypatch):
    from app import mirror_pairs, time_precision
    from test_mirror_second_review import gap_books

    # Create the previous reading at both sides of the 30s tolerance.
    seconds = time_precision.writes_seconds
    cases = {}
    with monkeypatch.context() as old:
        old.setattr(time_precision, "writes_seconds", lambda locator, **kw: seconds(locator))
        for early in (45, 25):
            cid = make_case(f"SYN receipt earlier by {early}s")
            a, b = gap_books("", "", "SYN-S-0001", "SYN-S-0001",
                             "2041-01-03 09:59:35" if early == 25 else "2041-01-03 10.00.00")
            clock = b"10:00:45" if early == 45 else b"10.00.00"
            register(client, cid, (a[0], a[1].replace(b"10:00:00", clock)))
            register(client, cid, b)
            assert account_identity.wait_idle(30)
            cases[early] = cid, track_all(client, cid)
            _stats(client, cid, *((5, "104.00") if early == 45 else (6, "204.00")))
            db.x("update ledger_identity_state set print='0:None' where case_id=?", [cid])

    _reopen(database, monkeypatch, "on")
    for cid, view in cases.values():
        _stats(client, cid, 6, "204.00")
        assert _export(client, cid, view).status_code == 409

    rebuild = mirror_pairs.rebuild

    def interrupted(case_id):
        if case_id == cases[45][0]:
            raise MemoryError("synthetic interrupted mirror recheck")
        return rebuild(case_id)

    with monkeypatch.context() as failure:
        failure.setattr(mirror_pairs, "rebuild", interrupted)
        account_identity.ensure_all()
        assert account_identity.wait_idle(30)
    assert graph(client, cases[45][0])["ledgers_unread"] == "memory"
    _stats(client, cases[45][0], 6, "204.00")
    _stats(client, cases[25][0], 5, "104.00")
    _reopen(database, monkeypatch, "on")
    account_identity.ensure_all()
    assert account_identity.wait_idle(30)
    for early, (cid, _) in cases.items():
        view = graph(client, cid)
        assert view["ledgers_unread"] is None and len(view["mirror_pending"]) == int(early == 45)
        expected = (6, "204.00") if early == 45 else (5, "104.00")
        _stats(client, cid, *expected)
        _workbook(client, cid, view, *expected, 6)


@pytest.mark.parametrize("direction", ["target", "source", "auto"])
def test_package_with_undrawn_step_uses_the_restored_clock(client, database, make_case, monkeypatch, direction):
    from app import time_precision
    from test_proven_destinations import statement

    cid = make_case()
    seconds = time_precision.writes_seconds
    with monkeypatch.context() as old:
        old.setattr(time_precision, "writes_seconds", lambda locator, **kw: seconds(locator))
        credit = register(client, cid, ("credit.csv", statement(A, ("2026-03-02 10.00.00", B, "进", "100.00"))))
        debit = register(client, cid, ("debit.csv", statement(A, ("2026-03-02 10:00:20", C, "出", "100.00"))))
        assert account_identity.wait_idle(30)
        for key in ((A, C) if direction == "auto" else (A,)):
            client.post("/api/main-accounts", json={"case_id": cid, "account": key}).raise_for_status()
        if direction != "auto":
            anchor = (debit if direction == "source" else credit)["rows"][2]["flow_id"]
            assert trace(client, cid, anchor, direction)["decision"]["rule"] == "order_unknown"
        assert len(graph(client, cid)["tracked_ids"]) == int(direction != "auto")
        package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    result = client.post("/api/cases/import", files={"file": ("step.fundcase", package)}).raise_for_status()
    case = result.json()["case_id"]
    assert account_identity.wait_idle(30)
    for cold in (False, True):
        if cold:
            _reopen(database, monkeypatch, "on")
            account_identity.ensure_all()
            assert account_identity.wait_idle(30)
        client.post("/api/track/refresh", json={"case_id": case}).raise_for_status()
        view = graph(client, case)
        assert not view["trace_stale"] and not view["trace_pending"]
        _workbook(client, case, view, 2, "200.00", 2)


@pytest.mark.parametrize("size,registered", [(1, 1), (2, 2), (2, 1), (1, 2)])
def test_unread_order_requires_the_complete_package_member_not_one_selected_row(
        client, database, make_case, size, registered):
    from app import event_resolution
    from test_proven_destinations import statement

    case = make_case()
    entries = [("2026-03-02 10:00:00", B, "进", "100.00"), ("2026-03-02 10:00:20", C, "出", "100.00")]
    register(client, case, ("test.csv", statement(A, *entries[:size])))
    assert account_identity.wait_idle(30)
    archive = client.get(f"/api/cases/{case}/export").raise_for_status().content
    restored = client.post("/api/cases/import", files={"file": ("test.fundcase", archive)}).raise_for_status().json()["case_id"]
    assert account_identity.wait_idle(30)
    [source] = database.q_raw("select source_id,origin from import_sources where case_id=?", [restored])
    assert source["origin"] == "package"
    assert not database.q_raw("select 1 from import_sessions where case_id=?", [restored])
    # Before v2 the package included a complete journal but no order
    # marker. Disturb its member count independently of the rows as a control.
    database.x("update import_sources set readings_json=json_merge_patch(readings_json,?) where case_id=?",
               ['{"posting_order":null}', restored])
    database.x("update import_members set row_count=? where case_id=?", [registered, restored])
    selected = database.q_raw("select id from flows where case_id=? order by id", [restored])
    assert len(selected) == size
    key = selected[0]["id"]
    meta = event_resolution._explicit_metadata(restored, [key])[str(key)]
    assert not meta["posting_order"]
    assert bool(meta.get("conflict")) == (size != 1 or registered != 1)
