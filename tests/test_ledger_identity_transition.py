"""A change in the ledger reading retires the old proof, including its downstream uses."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from threading import Event

from openpyxl import load_workbook

from app import account_identity, db
from app.services import imports
from test_cross_source_support import cold_reopen, register
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, _book, _busy
from test_ledger_mirror_pairs import payee_ledger, payer_ledger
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


def test_an_old_join_cannot_keep_its_destination_after_the_books_split(client, database, make_case, monkeypatch):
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


def test_only_the_mirror_depending_on_the_join_expires_before_refresh(client, database, make_case, monkeypatch):
    cid = make_case()
    for key in (ACCOUNT, THIRD):
        register(client, cid, _book(key + ".csv", "本方账号", key, _busy(6), holder="乙"))
    # A later payment is in THIRD's ledger. C's receipt names ACCOUNT.
    # They match only while the two numbers are proved one ledger.
    for own in (B, C):
        data = main_book(own, "2026-01-05").replace(B.encode(), (THIRD if own == B else ACCOUNT).encode())
        if own == B:
            head, *lines = data.decode().splitlines()
            balances = ["20071.00", "19971.00", "19972.00"]
            data = ("\n".join([head, *(line.rsplit(",", 1)[0] + "," + value
                                      for line, value in zip(lines, balances, strict=True))]) + "\n").encode()
        register(client, cid, (own + ".csv", data))
    # A second payment has its own two-ledger proof and still counts once.
    register(client, cid, payer_ledger("2026-01-06 10:00:00", numbered=True))
    register(client, cid, payee_ledger("2026-01-06 10:00:03", numbered=True))
    assert account_identity.wait_idle(30)
    old = _stats(client, cid, 12, "760.00")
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
            assert _stats(client, cid, 19, "1287.00") != old
        finally:
            release.set()
        startup.result(timeout=30)
    assert account_identity.wait_idle(30)
    _stats(client, cid, 19, "1287.00")
