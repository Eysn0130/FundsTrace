"""Synthetic checks for a book listed under two own numbers in more than one export."""
from datetime import timedelta

import pytest

from app import account_identity, db, same_side_pairs
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, THIRD, START, _busy, _total
from test_ledger_identity_listed import _rows, _table


def _exports():
    entries = _busy(40)
    # Two distinct movements on the first day, one starts from the balance the other leaves.
    # On a later day a small receipt precedes a larger debit. Neither movement returns the
    # book to any earlier balance that day. Summary text is not a transaction identifier.
    for i, (_, peer, side, amount, balance, serial) in enumerate(entries):
        when = (START + timedelta(days=i)).replace(hour=0, second=0) if i < 8 else START + timedelta(days=i)
        if i in {1, 5}:
            when = entries[i - 1][0]
        entries[i] = when, peer, side, amount, balance, "" if i in {4, 5, 11, 13, 15} else serial
    results = []
    for i, fmt in enumerate(("%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S")):
        rows = _rows(entries, form=fmt)
        if i:
            for n in (4, 5, 11, 13, 15):
                rows[n][10] = "银行转账"
        results.append(_table(f"copy-{i}.csv", [(ACCOUNT, rows), (THIRD, rows)]))
    return entries, results


@pytest.mark.parametrize("first", [0, 1])
def test_two_listings_in_two_files_count_once_in_either_order(client, make_case, database, first):
    cid = make_case()
    entries, files = _exports()
    one = register(client, cid, files[first])
    two = register(client, cid, files[1 - first])

    def check(file_count):
        account_identity.ensure_all()
        assert account_identity.wait_idle(30)
        _check(client, cid, len(entries), 80 if file_count == 1 else 90, _total(entries))
        assert not same_side_pairs.undecided_count(int(cid))
        assert db.q_raw("select count(*) n from flow_sources where case_id=?", [cid]) == [
            {"n": 2 * len(entries) * file_count}]

    check(2)
    repeat = register(client, cid, files[1 - first])
    check(3)
    cold_reopen(database)
    check(3)
    assert withdraw(client, cid, repeat) == 200
    check(2)
    assert withdraw(client, cid, one) == 200
    check(1)
    assert withdraw(client, cid, two) == 200
    assert not db.q_raw("select * from flows where case_id=?", [cid])


@pytest.mark.parametrize("second,coarse,blank", [(4, "15:00", False), (0, "15:00", True), (4, "", False)])
def test_a_coarse_print_cannot_bridge_another_debit_across_a_return(client, make_case, second, coarse, blank):
    """Debit may stand both before and after a return. A nonzero second cannot settle the count."""
    from test_ledger_identity import _book

    cid = make_case()
    rows = _busy(60)
    stamp, peer, side, amount, balance, serial = rows[1]
    rows[1] = (stamp.replace(second=second), peer, side, amount, balance, serial)
    rows.insert(2, (stamp.replace(second=30), peer, "贷", amount, balance + amount, "SYN-RETURN"))
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, rows)
        if own == ACCOUNT:
            data = data.replace(f" 15:00:{second:02}".encode(), (" " + coarse if coarse else "").encode())
            if blank:
                data = data.replace(serial.encode(), b"")
        register(client, cid, (name, data))
    _check(client, cid, 62, 122, _total([*rows, rows[1]]))


def test_an_unrelated_statement_does_not_veto_a_dated_walk(client, make_case, monkeypatch):
    from test_trace_balance_statement import _register, _withdraw

    cid = make_case()
    entries, files = _exports()
    note = _register(client, cid, monkeypatch, account=ACCOUNT, currency="USD", day="2026-01-06")
    for file in files:
        register(client, cid, file)
    _check(client, cid, len(entries), 90, _total(entries))
    _withdraw(client, cid, note)
    _check(client, cid, len(entries), 90, _total(entries))


@pytest.mark.parametrize("defect", ["unread", "balance", "cycle"])
def test_a_day_without_two_complete_paths_stays_unresolved(client, make_case, defect):
    from test_relisted_rows import cells, table

    cid = make_case()
    day = "2025-01-03"
    before = cells(day, 200, 1200, 交易流水号="SYN-81903")
    debit = cells(day, -100, 1100)
    after = cells(day, -100, 1100, 摘要="代付")
    first, second = [before, debit], [before, after]
    if defect == "unread":
        second.insert(1, cells(day, 100, 1200, 交易金额="看不清"))
    elif defect == "balance":
        second[0] = cells(day, 200, 1200, 交易流水号="SYN-81903", 交易后余额="")
    else:
        first.append(cells(day, 100, 1200, 交易流水号="SYN-42023"))
        second.append(first[-1])
    for name, rows in (("a.csv", first), ("b.csv", second)):
        register(client, cid, (name, table(rows)))
    assert account_identity.wait_idle(30)
    debits = db.q_raw("""select count(distinct coalesce(m.kept_id,f.id)) n from flows f
        left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
        where f.case_id=? and f.amount=100 and f.self_account=f.payer_account""", [cid])
    assert debits == [{"n": 2}]


def test_reopening_a_same_side_answer_invalidates_an_unpublished_comparison(client, database, make_case, monkeypatch):
    cid = make_case()
    entries, files = _exports()
    # The second source omits the day's debit. There is no complete common
    # path for the remaining receipt, so each own number has a question.
    name, data = files[1]
    short = b"\n".join(row for i, row in enumerate(data.split(b"\n")) if i not in {6, 46})
    register(client, cid, files[0])
    register(client, cid, (name, short))
    assert account_identity.wait_idle(60)
    pending = db.q_raw("""select group_key,left_id,right_id from same_side_group_pairs
        where case_id=? and judged is null order by left_id""", [cid])
    assert len(pending) == 2

    def answer(pair, verdict):
        revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
        response = client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
            "group_key": pair["group_key"], "member_ids": [str(pair["left_id"]), str(pair["right_id"])],
            "verdict": verdict, "analysis_revision": revision})
        assert response.status_code == 200, response.text
        assert account_identity.wait_idle(60)

    for pair in pending:
        answer(pair, "same")
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == len(entries)
    # Stored, between the worker's two transactions. Closing that gap
    # after the user's new answer must not publish the stale joins.
    with monkeypatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        db.x("update ledger_identity_state set policy=? where case_id=?",
             [account_identity.POLICY + account_identity._TAKING_UP, cid])
        # Until activation, the consumer sees the groups of the two numbers
        # as written. Answer the current group, never reuse its former key.
        with db.transaction():
            same_side_pairs.rebuild(int(cid))
        [current] = db.q_raw("""select group_key,left_id,right_id from same_side_group_pairs
            where case_id=? and left_id in (?,?) and right_id in (?,?)""",
            [cid, *([pending[0]["left_id"], pending[0]["right_id"]] * 2)])
        answer(current, "open")
        with db.transaction():
            assert not account_identity._taking_up(cid)
    cold_reopen(database)
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == len(entries) + 2
    assert same_side_pairs.undecided_count(int(cid)) == 1


def test_a_legacy_nonrunning_balance_cannot_close_the_day(client, make_case):
    from app import event_resolution, table_amount_sign
    from test_relisted_rows import HEAD, cells, table

    cid = make_case()
    day = "2025-01-03"
    for index, text in enumerate(("货款", "转账")):
        rows = [cells(day, 200, 1200, 交易流水号="SYN-81903"), cells(day, -100, 1100, 摘要=text)]
        register(client, cid, (f"legacy-{index}.csv", table(rows, [
            "存款账户余额" if cell == "交易后余额" else cell for cell in HEAD])))
    assert account_identity.wait_idle(60)
    with db.transaction():
        db.x("update import_records set details_json=replace(details_json,'source_balance_aside','source_x') where case_id=?", [cid])
        db.x("update import_sources set readings_json=replace(readings_json,?,'amount-sign-reading-v15') where case_id=?",
             [table_amount_sign.READING, cid])
        event_resolution.rebuild(int(cid), force_full=True)
    assert account_identity.wait_idle(60)
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 3


@pytest.mark.parametrize("carrier", ["files", "zip", "zip-reversed", "workbook"])
def test_dated_walk_requires_independent_members_even_after_reupload(client, make_case, carrier):
    import io
    import zipfile
    from test_relisted_rows import HEAD, cells, load, table, workbook_bytes

    cid = make_case()
    day = "2025-01-03"
    rows = {text: [cells(day, 200, 1200, 交易流水号="SYN-81903"), cells(day, -100, 1100, 摘要=text)]
            for text in ("货款", "转账")}
    if carrier == "files":
        uploads = [(name + ".csv", table(entries)) for name, entries in rows.items()]
    elif carrier == "workbook":
        uploads = [("one.xlsx", workbook_bytes([(name, [HEAD, *entries]) for name, entries in rows.items()]))]
    else:
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            for name in sorted(rows, reverse=carrier == "zip-reversed"):
                z.writestr(name + ".csv", table(rows[name]))
        uploads = [("both.zip", stream.getvalue())]

    def count():
        assert account_identity.wait_idle(60)
        return client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]

    for upload in uploads:
        load(client, cid, upload)
    initial = count()
    _, repeat = load(client, cid, uploads[-1])
    again = count()
    assert withdraw(client, cid, repeat) == 200
    final = count()
    expected = 3 if carrier == "workbook" else 2
    assert (initial, again, final) == (expected,) * 3
