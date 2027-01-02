"""Whatever changes what a traced step was decided on, the step is decided again or the case says it waits.

Each test changes a synthetic case after tracing. Decided again, its canvas is that of a case that
holds the same records and answers and was traced only then: the same records, dots and amounts.
"""
import base64
import contextlib
from datetime import datetime
from decimal import Decimal
import io

from PIL import Image
import pytest

from app import analysis_snapshot, mirror_pairs
from app.services import imports, tracing, upgrade_reread
from test_mirror_pending_groups import decide
from test_proven_destinations import HEADER, A, B, C, D, E, closed, graph, imported, judge, rows_by, statement, trace
from test_same_side_pending import _maybe, _state, _upload
from test_table_cancellations import source, transaction
from test_upgrade_reread import revert_current, status, upgrade_amounts

DAY = "2026-06-17 "


def marked(client, cid, *accounts):
    for account in accounts:
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()


def flow(client, cid, payer, payee, own, amount="100.00"):
    """The record of a transfer in ``own``'s ledger."""
    [found] = [row["id"] for row in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
               if (row["raw_payer_account"], row["raw_payee_account"], row["amount"], row["raw_self_account"]) == (payer, payee, amount, own)]
    return found


def canvas(client, database, cid):
    """The default canvas, its dots and its amounts, by content instead of IDs. It must not wait."""
    names = {row.pop("id"): tuple(row.values()) for row in database.q_raw("""select id,payer_account,payee_account,
        cast(amount as varchar) amount,cast(trade_time as varchar) clock,self_account from flows where case_id=?""", [cid])}
    value = graph(client, cid)
    assert value["trace_stale"] is False
    return (sorted(names[int(key)] for key in value["tracked_ids"]),
            sorted((names[int(item["anchor_id"])], item["direction"], item["reason"]) for item in value["trace_pending"]),
            sorted((edge["source"], edge["target"], str(edge["total"]), edge["cnt"]) for edge in value["edges"]))


def two_books(client, make_case, name, *later):
    """B receives 100 and pays it to C, whose own ledger books it twenty minutes later: one transfer or two?
    ``later``: what C's book, then with its balances, holds after that."""
    cid = make_case(name)
    imported(client, cid, closed(B, (DAY + "09:00:00", A, "进", "100.00"), (DAY + "10:00:00", C, "出", "100.00")), "b.csv")
    imported(client, cid, (closed if later else statement)(C, (DAY + "10:20:00", B, "进", "100.00"), *later), "c.csv")
    marked(client, cid, B)
    return cid


def pair(client, cid, verdict):
    [group] = client.get(f"/api/context/{flow(client, cid, B, C, B)}", params={
        "case_id": cid, "canvas_id": 0, "review": "true"}).json()["mirror_groups"]
    decide(client, cid, group, verdict).raise_for_status()


def trace_all(client, cid):
    trace(client, cid, flow(client, cid, A, B, B))
    client.post("/api/track", json={"case_id": cid, "flow_ids": [
        int(flow(client, cid, B, C, B)), int(flow(client, cid, B, C, C))]}).raise_for_status()


@pytest.mark.parametrize("verdicts", [("same",), ("separate",), ("same", "separate")])
def test_a_same_pair_answer_decides_the_steps_it_reaches_again(client, database, make_case, verdicts):
    traced, fresh = two_books(client, make_case, "SYN traced first"), two_books(client, make_case, "SYN traced last")
    trace_all(client, traced)
    assert [item["reason"] for item in graph(client, traced)["trace_pending"]] == ["order_unknown"]
    for verdict in verdicts:
        pair(client, traced, verdict)
        pair(client, fresh, verdict)
    trace_all(client, fresh)
    assert canvas(client, database, traced) == canvas(client, database, fresh)
    assert bool(graph(client, traced)["trace_pending"]) is (verdicts[-1] == "separate")


def test_a_same_pair_answer_draws_the_automatic_step_it_allows(client, database, make_case):
    """No step was traced and none existed: the answer alone makes the one between two main accounts provable."""
    answered, fresh = two_books(client, make_case, "SYN answered"), two_books(client, make_case, "SYN marked last")
    marked(client, answered, C)
    pair(client, answered, "same")
    pair(client, fresh, "same")
    marked(client, fresh, C)
    assert canvas(client, database, answered) == canvas(client, database, fresh)
    assert flow(client, answered, A, B, B) in map(str, graph(client, answered)["tracked_ids"])


def test_the_owner_of_a_transaction_that_follows_the_case_has_every_answer_in_it_followed(client, database, make_case):
    """As the decision queue writes a model's answer: entered before the transaction, the case is current right after."""
    cid = make_case("SYN two answers at once")
    imported(client, cid, closed(B, ("2026-05-01 09:00:00", A, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "100.00"),
                                    ("2026-05-20 09:00:00", A, "进", "200.00"), ("2026-05-20 10:00:00", C, "出", "200.00")), "b.csv")
    imported(client, cid, statement(C, ("2026-05-01 10:20:00", B, "进", "100.00"), ("2026-05-20 10:20:00", B, "进", "200.00")), "c.csv")
    marked(client, cid, B)
    groups = {}
    for amount in ("100.00", "200.00"):
        assert trace(client, cid, flow(client, cid, A, B, B, amount))["decision"]["rule"] == "order_unknown"
        for group in client.get(f"/api/context/{flow(client, cid, B, C, B, amount)}", params={
                "case_id": cid, "canvas_id": 0, "review": "true"}).json()["mirror_groups"]:
            groups[group["group_key"]] = group["member_ids"]
    assert len(groups) == 2
    with tracing.following(cid), database.transaction():
        for key, members in groups.items():
            mirror_pairs.decide(cid, key, members, "same", analysis_snapshot.revision(cid))
    drawn, dots, _ = canvas(client, database, cid)
    assert (len(drawn), dots) == (4, [])


def test_answers_within_another_transaction_are_followed_together_after_it(client, database, make_case, monkeypatch):
    """As the decision queue writes a model's: the case waits, and one pass follows them all, not the whole case."""
    cid = two_books(client, make_case, "SYN queued answers")
    trace_all(client, cid)
    [group] = client.get(f"/api/context/{flow(client, cid, B, C, B)}", params={
        "case_id": cid, "canvas_id": 0, "review": "true"}).json()["mirror_groups"]
    asked = []
    with monkeypatch.context() as patched:
        patched.setattr(tracing, "refresh_later", asked.append)
        for verdict in ("same", "separate", "same"):
            with database.transaction():
                mirror_pairs.decide(cid, group["group_key"], group["member_ids"], verdict, analysis_snapshot.revision(cid))
            assert graph(client, cid)["trace_stale"] is True
        # One undone whole leaves nothing to follow.
        with pytest.raises(RuntimeError, match="synthetic"), database.transaction():
            mirror_pairs.decide(cid, group["group_key"], group["member_ids"], "separate", analysis_snapshot.revision(cid))
            raise RuntimeError("synthetic")
    assert asked == [cid] * 4
    assert client.post("/api/track/refresh", json={"case_id": cid}).json()["trace_stale"] is False
    assert canvas(client, database, cid)[1] == []


def test_an_import_stands_when_its_tracing_cannot_be_read_before_it(client, database, make_case, monkeypatch):
    cid = two_books(client, make_case, "SYN failed watching")
    trace_all(client, cid)

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic failure")
    with monkeypatch.context() as patched:
        patched.setattr(tracing, "watch", broken)
        patched.setattr(tracing, "refresh_later", lambda case_id: None)
        imported(client, cid, statement(B, (DAY + "09:30:00", D, "出", "100.00")), "rival.csv")
        assert graph(client, cid)["trace_stale"] is True
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    assert [reason for _, _, reason in canvas(client, database, cid)[1]] == ["several_exact_amounts"]


@pytest.mark.parametrize("name", ["watch", "_differ", "rederive"])
@pytest.mark.parametrize("nested", [False, True])
def test_an_answer_stands_when_its_tracing_fails(client, database, make_case, monkeypatch, name, nested):
    cid = two_books(client, make_case, "SYN failed following")
    trace_all(client, cid)
    [group] = client.get(f"/api/context/{flow(client, cid, B, C, B)}", params={
        "case_id": cid, "canvas_id": 0, "review": "true"}).json()["mirror_groups"]

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic failure")
    with monkeypatch.context() as patched:
        patched.setattr(tracing, name, broken)
        patched.setattr(tracing, "refresh_later", lambda case_id: None)
        with database.transaction() if nested else contextlib.nullcontext():
            mirror_pairs.decide(cid, group["group_key"], group["member_ids"], "same", analysis_snapshot.revision(cid))
        assert database.q_raw("select verdict from mirror_decisions where case_id=?", [cid]) == [{"verdict": "same"}]
        assert graph(client, cid)["trace_stale"] is True
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    assert canvas(client, database, cid)[1] == []


@pytest.mark.parametrize("change", ["none", "rival arrives", "rival withdrawn"])
@pytest.mark.parametrize("away", [False, True])
def test_a_restored_destination_stands_with_its_open_question_until_the_ledger_changes(client, database, make_case, change, away):
    """A package carries what a local answer drew, with the question, and no originals to prove it again. That
    holds for the question it came with: once another record competes, or no longer does, only the question is left.
    ``away``: the user took the anchor off meanwhile, and the case was decided whole before it is back."""
    cid = make_case("SYN restored destination")
    imported(client, cid, closed(A, (DAY + "09:00:00", B, "进", "100.00"), (DAY + "10:00:00", D, "出", "100.00"),
                                    (DAY + "11:00:00", E, "出", "100.00")), "a.csv")
    rival = lambda: imported(client, cid, statement(A, (DAY + "11:20:00", C, "出", "100.00")), "x.csv")["result"]["batch_id"]
    batch = rival() if change == "rival withdrawn" else None
    marked(client, cid, A)
    anchor, chosen = flow(client, cid, B, A, A), flow(client, cid, A, E, A)
    trace(client, cid, anchor)
    database.x("update trace_requests set drawn_ids=? where case_id=?", [f"[{chosen}]", cid])
    database.x("insert into tracked_flows(case_id,flow_id,canvas_id) values (?,?,0)", [cid, int(chosen)])
    before = canvas(client, database, cid)
    assert len(before[0]) == 2 and len(before[1]) == 1
    if away:
        client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [int(anchor)]}).raise_for_status()
    if change == "rival arrives":
        rival()
    elif change == "rival withdrawn":
        client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    if change == "none" or away:
        with database.transaction():
            analysis_snapshot.invalidate(cid)
        client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    if away:
        client.post("/api/track", json={"case_id": cid, "flow_ids": [int(anchor)]}).raise_for_status()
    if change == "none":
        assert canvas(client, database, cid) == before
        return
    drawn, dots, _ = canvas(client, database, cid)
    assert (len(drawn), [reason for _, _, reason in dots]) == (1, ["several_exact_amounts"])


@pytest.mark.parametrize("zones_last", [False, True])
def test_a_restored_destination_stands_beside_a_file_that_states_zones(client, database, make_case, zones_last):
    """Where some file states a time zone, every new record of the account has the step read again, however far it
    lies: the question is the one the destination came with, so it stays. Such a file of other accounts has none read."""
    cid = make_case("SYN restored beside zones")
    zoned = statement(C, (DAY + "09:00:00", D, "进", "7.00")).decode().splitlines()
    zones = lambda: imported(client, cid, f"{zoned[0]},时区\n{zoned[1]},+10:00\n".encode(), "zones.csv")  # noqa: E731
    if not zones_last:
        zones()
    imported(client, cid, closed(A, (DAY + "09:00:00", B, "进", "100.00"), (DAY + "10:00:00", D, "出", "100.00"),
                                    (DAY + "11:00:00", E, "出", "100.00"), (DAY + "12:00:00", E, "进", "3.00"),
                                    (DAY + "13:00:00", E, "出", "2.00")), "a.csv")
    marked(client, cid, A)
    anchor, chosen = flow(client, cid, B, A, A), flow(client, cid, A, E, A)
    trace(client, cid, anchor)
    database.x("update trace_requests set drawn_ids=? where case_id=?", [f"[{chosen}]", cid])
    database.x("insert into tracked_flows(case_id,flow_id,canvas_id) values (?,?,0)", [cid, int(chosen)])
    before = canvas(client, database, cid)
    assert len(before[0]) == 2 and len(before[1]) == 1
    if zones_last:
        zones()
        assert canvas(client, database, cid) == before
    imported(client, cid, statement(A, ("2027-08-19 08:00:00", E, "进", "1.00")), "far.csv")
    assert canvas(client, database, cid) == before


@pytest.mark.parametrize("withdrawn", [False, True])
def test_a_source_that_says_whose_a_number_is_changes_the_steps_of_records_already_there(
        client, database, make_case, withdrawn):
    """B pays 100 on to a card. A later ledger, of other days, states the card beside C's account: the payment
    is one to C, a main account, and the step between B and C exists. Withdrawn, it does not."""
    card = "6228480000000000917"
    book = closed(B, (DAY + "09:00:00", A, "进", "100.00"), (DAY + "10:00:00", card, "出", "100.00")
                     ).decode().replace(f"{card},,", f"{card},丙,").encode()
    head = HEADER.replace("本方账号,", "本方账号,本方卡号,")
    tied = f"{head}\n2026-01-05 10:00:00,{C},{card},丙,{E},戊,进,7.00,CNY,转账\n".encode()
    cases = []
    for name, files in (("SYN tied later", (book, tied)), ("SYN tied first", (tied, book))):
        cid = make_case(name)
        cases.append(cid)
        imported(client, cid, statement(C, ("2026-01-03 10:00:00", E, "进", "8.00")), "c.csv")
        marked(client, cid, C)
        batches = {}
        for index, content in enumerate(files):
            batches[content] = imported(client, cid, content, f"{index}.csv")["result"]["batch_id"]
            if content == book:
                marked(client, cid, B)
    later, first = cases
    assert canvas(client, database, later) == canvas(client, database, first)
    assert len(canvas(client, database, later)[0]) == 2
    if withdrawn:
        client.delete(f"/api/batches/{batches[tied]}", params={"case_id": first}).raise_for_status()
        assert canvas(client, database, first)[0] == []


@pytest.mark.usefixtures("read_from")
@pytest.mark.parametrize("withdrawn", [False, True])
def test_a_card_that_becomes_another_accounts_has_its_steps_read_in_that_ledger(client, database, make_case, withdrawn):
    """Only the card's ledger is traced: 100 in, 100 to D. A file of other days says the card is C's, whose own
    ledger pays 100 to E the same day: which of the two is no longer known. Withdrawn, the card stands alone."""
    card = "6228480000000000917"
    book = closed(C, (DAY + "09:00:00", B, "进", "100.00"), (DAY + "10:00:00", D, "出", "100.00")).replace(C.encode(), card.encode())
    account = statement(C, ("2026-06-10 09:00:00", E, "进", "3.00"), ("2026-06-10 10:00:00", E, "出", "1.00"),
                        (DAY + "11:00:00", E, "出", "100.00"), ("2026-06-25 09:00:00", E, "进", "4.00"))
    head = HEADER.replace("本方账号,", "本方账号,本方卡号,")
    tied = f"{head}\n2026-01-05 10:00:00,{C},{card},丙,{E},戊,进,7.00,CNY,转账\n".encode()
    followed, fresh = make_case("SYN card tied while traced"), make_case("SYN card as it stands")
    for cid in (followed, fresh):
        imported(client, cid, book, "card.csv")
        imported(client, cid, account, "account.csv")
    if withdrawn:
        batch = imported(client, followed, tied, "tied.csv")["result"]["batch_id"]
    marked(client, followed, C if withdrawn else card)
    trace(client, followed, flow(client, followed, B, card, card))
    before = canvas(client, database, followed)
    if withdrawn:
        client.delete(f"/api/batches/{batch}", params={"case_id": followed}).raise_for_status()
        # The user marked C, and the card is not C's any more.
        marked(client, fresh, C)
    else:
        imported(client, followed, tied, "tied.csv")
        imported(client, fresh, tied, "tied.csv")
        marked(client, fresh, C)
    trace(client, fresh, flow(client, fresh, B, card, card))
    assert canvas(client, database, followed) == canvas(client, database, fresh) != before


def test_a_same_side_answer_settles_the_case_for_its_steps(client, database, make_case):
    cid = make_case("SYN same side")
    _upload(client, cid, "s.csv", _maybe(2))
    [first, second] = [row["id"] for row in database.q_raw("select id from flows where case_id=? order by id", [cid])]
    payer, payee = (database.q_raw("select payer_account,payee_account from flows where id=?", [first])[0][key]
                    for key in ("payer_account", "payee_account"))
    marked(client, cid, payee)
    trace(client, cid, first)
    _, _, _, pending = _state(client, cid)
    assert len(pending) == 1
    value = client.post("/api/track", json={"case_id": cid, "flow_ids": [first, second]})
    value.raise_for_status()
    [group] = graph(client, cid)["same_side_pending"]
    for verdict in ("same", "open"):
        client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
            "group_key": group["group_key"], "member_ids": [str(first), str(second)], "verdict": verdict, "scope": "pair",
            "analysis_revision": graph(client, cid)["analysis_revision"]}).raise_for_status()
        assert graph(client, cid)["trace_stale"] is False


def test_a_same_pair_answer_past_the_limit_waits_for_the_background(client, database, make_case, monkeypatch):
    traced = two_books(client, make_case, "SYN over the limit")
    trace_all(client, traced)
    asked = []
    with monkeypatch.context() as patched:
        patched.setattr(tracing, "BATCH_STEP_LIMIT", 0)
        patched.setattr(tracing, "refresh_later", asked.append)
        pair(client, traced, "same")
        assert (graph(client, traced)["trace_stale"], set(asked)) == (True, {traced})
    client.post("/api/track/refresh", json={"case_id": traced}).raise_for_status()
    assert canvas(client, database, traced)[1] == []


def test_withdrawing_one_of_two_exports_of_a_ledger_keeps_what_the_other_states(client, database, make_case):
    book = [(DAY + "09:00:00", B, "进", "100.00"), (DAY + "10:00:00", D, "出", "100.00")]
    both, one = make_case("SYN two exports"), make_case("SYN one export")
    batch = imported(client, both, closed(A, *book), "first.csv")["result"]["batch_id"]
    imported(client, both, closed(A, *book, (DAY + "12:00:00", E, "出", "5.00")), "second.csv")
    imported(client, one, closed(A, *book, (DAY + "12:00:00", E, "出", "5.00")), "second.csv")
    for cid in (both, one):
        marked(client, cid, A)
        trace(client, cid, flow(client, cid, B, A, A))
    client.delete(f"/api/batches/{batch}", params={"case_id": both}).raise_for_status()
    assert canvas(client, database, both) == canvas(client, database, one)


def timed(clock, *rows):
    """A's ledger, its times written as ``clock`` does."""
    return statement(A, *((datetime.strptime(when, "%Y-%m-%d %H:%M:%S").strftime(clock), *rest) for when, *rest in rows))


SECOND, MINUTE = "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"


@pytest.mark.parametrize("first, second", [(SECOND, MINUTE), (MINUTE, SECOND)])
@pytest.mark.parametrize("withdrawn", [None, 0, 1])
def test_records_that_stay_are_read_by_the_sources_that_stay(client, database, make_case, first, second, withdrawn):
    """Two exports state the same records, one to the second and one to the minute. A payment out in the same
    minute as the receipt is after it only by the seconds: the export that states them comes or goes."""
    rows = [(DAY + "10:00:00", B, "进", "100.00"), ("2026-06-12 08:00:00", C, "进", "1.00")]
    exports = [timed(first, *rows), timed(second, *rows)]
    paid = statement(A, (DAY + "10:00:30", D, "出", "100.00"), ("2026-06-20 08:00:20", C, "进", "2.00"))
    followed, fresh = make_case("SYN sources change"), make_case("SYN sources that stay")
    imported(client, followed, paid, "paid.csv")
    batches = [imported(client, followed, exports[0], "0.csv")["result"]["batch_id"]]
    marked(client, followed, A)
    trace(client, followed, flow(client, followed, B, A, A))
    batches.append(imported(client, followed, exports[1], "1.csv")["result"]["batch_id"])
    if withdrawn is not None:
        client.delete(f"/api/batches/{batches[withdrawn]}", params={"case_id": followed}).raise_for_status()
    imported(client, fresh, paid, "paid.csv")
    for index, content in enumerate(exports):
        if index != withdrawn:
            imported(client, fresh, content, f"{index}.csv")
    marked(client, fresh, A)
    trace(client, fresh, flow(client, fresh, B, A, A))
    assert canvas(client, database, followed) == canvas(client, database, fresh)


@pytest.mark.parametrize("direction, own", [("target", B), ("target", C), ("source", C), ("source", B)])
def test_a_step_traced_from_either_ledger_of_one_transfer_is_followed_past_the_other_record(
        client, database, make_case, direction, own):
    """B pays C 100 and both ledgers book it. A step from either record ends at the next payment, not at the other
    record of its own: what comes days away in that window reaches it."""
    later = [(DAY + "12:00:00", D, "出", "100.00")] if direction == "target" else []
    cid = two_books(client, make_case, "SYN either record", *later)
    marked(client, cid, C)
    pair(client, cid, "same")
    if direction == "target":
        rival = statement(C, ("2026-06-20 10:00:30", E, "出", "100.00"))
    else:
        rival = statement(B, ("2026-06-14 10:00:30", E, "进", "100.00"))
    trace(client, cid, flow(client, cid, B, C, own), direction)
    before = canvas(client, database, cid)
    assert before[1] == []
    imported(client, cid, rival, "rival.csv")
    followed = canvas(client, database, cid)
    assert len(followed[0]) < len(before[0])
    with database.transaction():
        analysis_snapshot.invalidate(cid)
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    assert followed == canvas(client, database, cid)
    assert [reason for _, _, reason in followed[1]] == ["several_exact_amounts"]


def bilateral(*rows):
    """A table that names no own account."""
    return ("交易时间,付款账号,收款账号,交易金额\n" + "".join(",".join(row) + "\n" for row in rows)).encode()


@pytest.mark.parametrize("change", ["arrives", "withdrawn"])
@pytest.mark.parametrize("kind", ["target", "source", "ledger"])
def test_records_with_no_own_column_are_an_accounts_ledger_only_while_it_has_none(client, database, make_case, kind, change):
    """B's own ledger decides its steps where the case has one: a bilateral record ends no window of them. The first
    own records of B, or the withdrawal of the last, change what its whole ledger is (``ledger``)."""
    cid = make_case("SYN no own column")
    if kind == "ledger":
        imported(client, cid, bilateral(("2026-06-14 09:00:00", A, B, "100.00"), ("2026-06-14 10:00:00", B, C, "100.00"),
                                        ("2026-06-16 12:00:00", D, B, "7.00")), "two.csv")
        other = statement(B, ("2026-06-25 10:00:00", E, "进", "3.00"), ("2026-06-26 10:00:00", E, "出", "2.00"))
    else:
        imported(client, cid, closed(B, ("2026-06-14 09:00:00", A, "进", "100.00"), ("2026-06-14 10:00:00", C, "出", "100.00")), "b.csv")
        imported(client, cid, bilateral(("2026-06-16 12:00:00", D, B, "7.00") if kind == "target" else
                                        ("2026-06-10 12:00:00", B, D, "7.00")), "two.csv")
        other = statement(B, ("2026-06-20 10:00:00", E, "出", "100.00") if kind == "target" else
                          ("2026-06-05 10:00:00", E, "进", "100.00"))
    marked(client, cid, B)
    if change == "withdrawn":
        batch = imported(client, cid, other, "other.csv")["result"]["batch_id"]
    payer, payee = (B, C) if kind == "source" else (A, B)
    [anchor] = [row["id"] for row in database.q_raw(
        "select id from flows where case_id=? and payer_account=? and payee_account=?", [cid, payer, payee])]
    trace(client, cid, anchor, "source" if kind == "source" else "target")
    before = canvas(client, database, cid)
    if change == "arrives":
        imported(client, cid, other, "other.csv")
    else:
        client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    followed = canvas(client, database, cid)
    with database.transaction():
        analysis_snapshot.invalidate(cid)
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    assert followed == canvas(client, database, cid) != before


def test_a_cancellation_another_batch_proves_changes_the_steps_while_it_is_there(client, database, make_case, monkeypatch):
    """Two equal payments follow the receipt. The package that comes later proves the first was cancelled, so one is
    left; withdrawn, there are two again."""
    row = lambda clock, serial, **changes: transaction(**{
        "交易时间": f"2026-01-01 {clock}", "交易流水号": serial, "交易金额": "3.21", "交易余额": "0.00", **changes})
    # The book is empty before the receipt: the one payment that stays is proved to come from it.
    text, package = source([
        row("08:00:00", "SYN-OUT0", 交易金额="1.00", 交易对手账卡号="SYN-EARLIER"),
        row("09:00:00", "SYN-IN1", 收付标志="进", 交易余额="3.21", 交易对手账卡号="SYN-PAYER"),
        row("10:01:00", "SYN-REVOKE1"),
        row("10:02:00", "SYN-REVOKE1", 交易金额="-3.21", 交易余额="3.21", 摘要说明="冲正"),
        row("11:00:00", "SYN-OUT1", 交易对手账卡号="SYN-OTHER")])
    parse, cid = imports._parse, make_case("SYN cancellation comes and goes")
    with monkeypatch.context() as pinned:
        # A former reading of the table, which did not read the cancellation.
        pinned.setattr(imports, "_parse", lambda *args, **kwargs: parse(*args, **{
            **kwargs, "table_profile": "funds-trace-table-v27", "_auto_event_profile": False}))
        imported(client, cid, text, "former.csv")
    marked(client, cid, "SYN-OWN")
    trace(client, cid, flow(client, cid, "SYN-PAYER", "SYN-OWN", "SYN-OWN", "3.21"))
    before = canvas(client, database, cid)
    assert (len(before[0]), [reason for _, _, reason in before[1]]) == (1, ["several_exact_amounts"])
    batch = imported(client, cid, package, "proof.zip")["result"]["batch_id"]
    drawn, dots, _ = canvas(client, database, cid)
    # One payment is left. The cancelled one and its reversal stand between it and the receipt in the file, and the
    # chain does not yet read past them: no balance proves the payment, so it is asked about, not drawn.
    assert (len(drawn), [reason for _, _, reason in dots]) == (1, ["equal_sum_alone"])
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert canvas(client, database, cid) == before


@pytest.mark.parametrize("change", ["rival arrives", "rival withdrawn", "answer", "rival arrives and the case is decided whole"])
def test_an_anchor_put_back_on_the_canvas_is_decided_on_the_ledger_as_it_is(client, database, make_case, change):
    """The user takes the anchor off, the ledger changes, and the user puts it back."""
    followed, fresh = make_case("SYN anchor away"), make_case("SYN anchor traced last")
    batches = {}
    for cid in (followed, fresh):
        if change == "answer":
            imported(client, cid, closed(B, (DAY + "09:00:00", A, "进", "100.00"), (DAY + "10:00:00", C, "出", "100.00")), "b.csv")
            imported(client, cid, statement(C, (DAY + "10:20:00", B, "进", "100.00")), "c.csv")
        else:
            imported(client, cid, closed(B, (DAY + "09:00:00", A, "进", "100.00"), (DAY + "10:00:00", D, "出", "100.00")), "b.csv")
        if change == "rival withdrawn":
            batches[cid] = imported(client, cid, statement(B, (DAY + "09:30:00", E, "出", "100.00")), "rival.csv")["result"]["batch_id"]
        marked(client, cid, B)

    def alter(cid):
        if change == "answer":
            pair(client, cid, "same")
        elif change == "rival withdrawn":
            client.delete(f"/api/batches/{batches[cid]}", params={"case_id": cid}).raise_for_status()
        else:
            imported(client, cid, statement(B, (DAY + "09:30:00", E, "出", "100.00")), "rival.csv")
    anchor = int(flow(client, followed, A, B, B))
    trace(client, followed, anchor)
    before = canvas(client, database, followed)
    client.request("DELETE", "/api/track", json={"case_id": followed, "flow_ids": [anchor]}).raise_for_status()
    alter(followed)
    if change.endswith("whole"):
        with database.transaction():
            analysis_snapshot.invalidate(followed)
        client.post("/api/track/refresh", json={"case_id": followed}).raise_for_status()
    if change == "rival withdrawn":
        # As undo does it: the answer names what is on the canvas, the destination it draws now included.
        response = client.put("/api/track/state", json={"case_id": followed, "canvas_id": 0, "expected_ids": [], "desired_ids": [anchor]})
        assert response.json()["tracked_ids"] == graph(client, followed)["tracked_ids"]
    else:
        client.post("/api/track", json={"case_id": followed, "flow_ids": [anchor]}).raise_for_status()
    alter(fresh)
    trace(client, fresh, flow(client, fresh, A, B, B))
    assert canvas(client, database, followed) == canvas(client, database, fresh) != before


# ---- a new reading of an original (upgrade re-read; a replaced registration shares its carry-over) ----

def two_ledgers(client, make_case, name, *, last="50.00"):
    """A: 100 in, 100 to D or 100 to E. C: 70 in, 70 to D, then ``last`` to E."""
    cid = make_case(name)
    imported(client, cid, closed(A, (DAY + "09:00:00", B, "进", "100.00"), (DAY + "10:00:00", D, "出", "100.00"),
                                    (DAY + "11:00:00", E, "出", "100.00")), "a.csv")
    imported(client, cid, closed(C, (DAY + "09:00:00", B, "进", "70.00"), (DAY + "10:00:00", D, "出", "70.00"),
                                    (DAY + "11:00:00", E, "出", last)), "c.csv")
    marked(client, cid, A, C)
    return cid


def traced_ledgers(client, make_case, name, **reading):
    cid = two_ledgers(client, make_case, name, **reading)
    anchor = flow(client, cid, B, A, A)
    trace(client, cid, anchor)
    trace(client, cid, flow(client, cid, B, C, C, "70.00"))
    judge(client, cid, anchor, flow(client, cid, A, E, A))
    return cid


def reread(client, cid, monkeypatch, readings):
    upgrade_amounts(monkeypatch, readings)
    monkeypatch.setattr(tracing, "refresh_later", lambda case_id: None)
    upgrade_reread.run_pending()
    assert status(client, cid)["state"] == "current"
    # Nothing decided on the old reading passes for current, and no file leaves with it.
    assert graph(client, cid)["trace_stale"] is True
    assert client.get("/api/export/tracked.xlsx", params={"case_id": cid}).status_code == 409
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()


def test_a_new_reading_keeps_the_steps_and_judgments_whose_records_are_unchanged(client, database, make_case, monkeypatch):
    cid = traced_ledgers(client, make_case, "SYN re-read")
    before = canvas(client, database, cid)
    assert before[1] == []
    reread(client, cid, monkeypatch, {("amount", Decimal("50.00")): Decimal("70.00")})
    fresh = traced_ledgers(client, make_case, "SYN read so from the start", last="70.00")
    after = canvas(client, database, cid)
    assert after == canvas(client, database, fresh)
    # The changed ledger now offers two equal payments: a dot, and the one drawn before is off the canvas.
    assert [item[2] for item in after[1]] == ["several_exact_amounts"]
    detail = trace(client, cid, flow(client, cid, B, A, A))
    assert detail["decision"] == {"status": "judged", "rule": "user_judgment"}
    # The revert brings the former reading's tracing back.
    revert_current(client, cid).raise_for_status()
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    assert canvas(client, database, cid) == before


def test_a_judgment_whose_record_reads_otherwise_shows_its_dot(client, database, make_case, monkeypatch):
    cid = make_case("SYN re-read choice")
    imported(client, cid, closed(A, (DAY + "09:00:00", B, "进", "100.00"), (DAY + "10:00:00", D, "出", "100.00"),
                                    (DAY + "11:00:00", E, "出", "60.00")), "a.csv")
    marked(client, cid, A)
    anchor = flow(client, cid, B, A, A)
    trace(client, cid, anchor)
    imported(client, cid, statement(A, (DAY + "10:30:00", E, "出", "100.00")), "late.csv")
    judge(client, cid, anchor, flow(client, cid, A, E, A, "60.00"))
    assert graph(client, cid)["trace_pending"] == []
    reread(client, cid, monkeypatch, {("amount", Decimal("60.00")): Decimal("65.00")})
    [dot] = graph(client, cid)["trace_pending"]
    assert (dot["anchor_id"], dot["reason"]) == (flow(client, cid, B, A, A), "judgment_record_gone")


def test_a_record_the_user_removed_stays_off_after_a_new_reading(client, database, make_case, monkeypatch):
    """The automatic step between two main accounts, less the destination the user took off."""
    cid = make_case("SYN re-read removal")
    imported(client, cid, closed(A, (DAY + "09:00:00", B, "进", "100.00"), (DAY + "10:00:00", C, "出", "100.00"),
                                    (DAY + "11:00:00", E, "出", "50.00")), "a.csv")
    marked(client, cid, A, C)
    chosen = int(flow(client, cid, A, C, A))
    assert chosen in graph(client, cid)["tracked_ids"]
    client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [chosen]}).raise_for_status()
    before = canvas(client, database, cid)
    reread(client, cid, monkeypatch, {("amount", Decimal("50.00")): Decimal("55.00")})
    assert canvas(client, database, cid) == before


# ---- a write no one followed ----

def refusals(client, cid):
    """Every export of the default canvas: its status, and the kind of refusal the page reads."""
    picture = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(picture, "PNG")
    image = {"image": "data:image/png;base64," + base64.b64encode(picture.getvalue()).decode(), "case_id": cid, "canvas_id": 0}
    value = graph(client, cid)
    answers = [client.get("/api/export/tracked.xlsx", params={"case_id": cid}),
               client.post("/api/export/graph.png", json=image), client.post("/api/export/graph.pdf", json=image),
               client.post("/api/export/graph.html", json={
                   "case_id": cid, "canvas_id": 0, "case_name": "SYN", "nodes": value["nodes"], "edges": value["edges"], "w": 800, "h": 600})]
    return [(answer.status_code, answer.headers.get("X-FundsTrace-Canvas-Error")) for answer in answers]


def test_a_write_that_no_one_followed_leaves_the_case_waiting_and_unexported(client, database, make_case):
    """As when the program stops between a write and its tracing."""
    cid, other = traced_ledgers(client, make_case, "SYN stopped between"), traced_ledgers(client, make_case, "SYN other case")
    assert refusals(client, cid) == [(200, None)] * 4
    before = canvas(client, database, cid)
    with database.transaction():
        analysis_snapshot.invalidate(cid)
    assert graph(client, cid)["trace_stale"] is True
    assert refusals(client, cid) == [(409, "revision")] * 4
    assert refusals(client, other) == [(200, None)] * 4
    # A canvas that holds no traced step rests on nothing that waits.
    plain = client.post("/api/canvases/from-flows", json={"case_id": cid, "name": "SYN plain", "snapshot": {},
                                                          "flow_ids": [int(flow(client, cid, C, D, C, "70.00"))]}).json()["canvas_id"]
    assert client.get("/api/export/tracked.xlsx", params={"case_id": cid, "canvas_id": plain}).status_code == 200
    tracing.refresh_all()
    assert refusals(client, cid) == [(200, None)] * 4
    assert canvas(client, database, cid) == before


def test_a_canvas_saved_as_another_is_decided_again_too(client, database, make_case):
    cid = make_case("SYN saved as")
    imported(client, cid, closed(A, (DAY + "09:00:00", B, "进", "100.00"), (DAY + "10:00:00", D, "出", "100.00")), "a.csv")
    marked(client, cid, A)
    anchor = flow(client, cid, B, A, A)
    trace(client, cid, anchor)
    copy = client.post("/api/canvases/clone", json={"case_id": cid, "from_canvas": 0, "name": "SYN copy", "snapshot": {}}).json()["canvas_id"]
    imported(client, cid, statement(A, (DAY + "11:00:00", E, "出", "100.00")), "e.csv")
    default = graph(client, cid)
    copied = client.get("/api/graph", params={"case_id": cid, "canvas_id": copy}).json()
    assert (copied["tracked_ids"], copied["trace_pending"]) == (default["tracked_ids"], default["trace_pending"])
    assert [int(key) for key in copied["tracked_ids"]] == [int(anchor)]
