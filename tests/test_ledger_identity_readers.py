"""What the canvas, the totals and the lookups make of the ledgers a case reads as one (E line).

One ledger exported twice, under its account number and under its card number, is one node and each
of its postings one payment. Until a case is read, and where the read fails, every reader counts each
record as written. All data is synthetic.
"""
import pytest

from app import account_identity, db
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, _book, _busy


def _canvas(client, cid):
    ids = [int(row["id"]) for row in db.q_raw("select id from flows where case_id=? order by id", [cid])]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    return {"nodes": sorted(node["account"] for node in graph["nodes"]),
            "edges": sorted((edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]),
            # Payments whose other party nobody names, or whose prints contradict: subtotals of the own account.
            "alone": sorted((node["account"], line["direction"], line["cnt"], line["total"])
                            for node in graph["nodes"] for line in node.get("terminal_subtotals") or ()),
            "undrawn": graph["undrawn"]["count"], "unread": graph["ledgers_unread"],
            "marks": {node["account"]: node["possible_repeats"] for node in graph["nodes"]
                      if node["possible_repeats"] != {"accounts": [], "legs": 0}}}


def _totals(client, cid):
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    return stats["funds"]["count"], stats["funds"]["observation_count"], stats["amount_totals"]


def _exported(client, cid):
    """The tracked workbook's postings: time, serial, ends, amount and currency, one row a posting."""
    import io
    from openpyxl import load_workbook
    _canvas(client, cid)
    book = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content),
                         read_only=True)
    head, *rows = book["追踪流水"].values
    columns = [head.index(name) for name in ("交易时间", "交易流水号", "付款账号", "收款账号", "交易金额", "币种")]
    return sorted(tuple(row[index] for index in columns) for row in rows)


def _two_exports(client, cid, rows=None, *, serial=True):
    rows = rows or _busy()
    return (register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, rows, serial=serial)),
            register(client, cid, _book("card.csv", "本方卡号", CARD, rows, serial=serial)))


def test_two_exports_of_one_ledger_are_one_node_and_each_posting_one_payment(client, make_case):
    cid, once = make_case("readers one"), make_case("readers once")
    register(client, once, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    _two_exports(client, cid)
    canvas, alone = _canvas(client, cid), _canvas(client, once)
    assert CARD not in canvas["nodes"] and canvas == alone
    count, observations, totals = _totals(client, cid)
    assert (count, totals) == _totals(client, once)[::2] and observations == 120
    [node] = [node for node in client.get("/api/graph", params={"case_id": cid}).json()["nodes"]
              if node["account"] == ACCOUNT]
    assert any(CARD in sentence for sentence in node["identity_basis"])


@pytest.mark.parametrize("state", ["waiting", "memory", "failed"])
def test_until_a_case_is_read_every_reader_counts_as_written(client, make_case, state):
    """Waiting for its read, or after a read that ran out of memory or failed: the import stands, the
    canvas and the totals read as with the identities switched off, and the case says why."""
    off, cid = make_case("readers off"), make_case(f"readers {state}")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("FUND_LEDGER_IDENTITY", "off")
        _two_exports(client, off)
        expected = _canvas(client, off), _totals(client, off)

    def broken(case_id, *_):
        raise MemoryError("synthetic") if state == "memory" else RuntimeError("synthetic")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(account_identity, "_read" if state == "waiting" else "_joined",
                      (lambda case_id: None) if state == "waiting" else broken)
        _two_exports(client, cid)
        assert account_identity.wait_idle(120)
        canvas = _canvas(client, cid)
        assert canvas.pop("unread") == ("pending" if state == "waiting" else state) and expected[0].pop("unread") is None
        assert (canvas, _totals(client, cid)) == expected and CARD in canvas["nodes"]
        assert not db.q_raw("select 1 from standing_ledger_identities where case_id=?", [cid])
    # The next start reads it again, one that ran short of memory where clearly more can be allowed (test_compare_again).
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(db, "headroom_offer", lambda: 10**15)
        account_identity.ensure_all()
        assert account_identity.wait_idle(120)
    canvas = _canvas(client, cid)
    assert CARD not in canvas["nodes"] and canvas["unread"] is None


def test_a_cold_open_reads_the_ledgers_as_before(client, database, make_case):
    cid = make_case("readers cold")
    _two_exports(client, cid)
    before = _canvas(client, cid), _totals(client, cid)
    cold_reopen(database)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    assert (_canvas(client, cid), _totals(client, cid)) == before and CARD not in before[0]["nodes"]


@pytest.mark.parametrize("kept", [0, 1])
def test_a_withdrawn_export_leaves_the_other_as_written_and_comes_back_joined(client, make_case, kept):
    cid, alone = make_case(f"readers withdrawal {kept}"), make_case(f"readers alone {kept}")
    books = _book("acc.csv", "本方账号", ACCOUNT, _busy()), _book("card.csv", "本方卡号", CARD, _busy())
    register(client, alone, books[kept])
    sources = [register(client, cid, book) for book in books]
    joined = _canvas(client, cid), _totals(client, cid)
    assert withdraw(client, cid, sources[1 - kept]) == 200
    # The withdrawal leaves the read to the worker: it returns without waiting for a graph read.
    assert account_identity.wait_idle(120)
    assert (_canvas(client, cid), _totals(client, cid)) == (_canvas(client, alone), _totals(client, alone))
    assert (CARD, ACCOUNT)[kept] not in _canvas(client, cid)["nodes"]
    assert not db.q_raw("select 1 from ledger_identities where case_id=? union all "
                        "select 1 from same_side_folds where case_id=?", [cid, cid])
    register(client, cid, books[1 - kept])
    assert (_canvas(client, cid), _totals(client, cid)) == joined


def test_a_package_round_trip_reads_the_ledgers_alike(client, make_case):
    cid = make_case("readers package")
    _two_exports(client, cid)
    before = _canvas(client, cid), _totals(client, cid)
    restored = client.post("/api/cases/import", files={
        "file": ("ledgers.fundcase", client.get(f"/api/cases/{cid}/export").content)})
    assert restored.status_code == 200, restored.text
    new = restored.json()["case_id"]
    assert (_canvas(client, new), _totals(client, new)) == before and CARD not in before[0]["nodes"]


@pytest.mark.parametrize("full_first", [False, True])
def test_a_posting_one_export_writes_in_full_is_shown_as_that_export_writes_it(client, make_case, full_first):
    """The account export leaves the serial and the counterparty off four rows that the card export
    writes in full. Whichever comes first, the canvas shows those postings with their counterparty, as a
    case holding only the full export does, and the lookup of an edge still lists both records."""
    cid, alone = make_case(f"readers fullest {full_first}"), make_case(f"readers full only {full_first}")
    rows = _busy(240)
    less = [(stamp, "", side, amount, balance, "") if 10 <= number < 14 else row
            for number, row in enumerate(rows) for stamp, _, side, amount, balance, _ in [row]]
    books = _book("acc.csv", "本方账号", ACCOUNT, less), _book("card.csv", "本方卡号", CARD, rows)
    register(client, alone, _book("acc.csv", "本方账号", ACCOUNT, rows))
    for book in books[::-1] if full_first else books:
        register(client, cid, book)
    assert (_canvas(client, cid), _totals(client, cid)[::2]) == (_canvas(client, alone), _totals(client, alone)[::2])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert all(len(edge["ids"]) == 2 * edge["cnt"] for edge in graph["edges"])
    assert sum(edge["cnt"] for edge in graph["edges"]) == 240


def test_exports_that_coincide_without_being_joined_are_marked_on_both_nodes(client, make_case):
    """Ten rows alike without serials are too few for the rule: two nodes, every record counted where it is written,
    and each node says which other number may be the same ledger and how many records coincide."""
    cid = make_case("readers short")
    _two_exports(client, cid, _busy(10), serial=False)
    canvas = _canvas(client, cid)
    assert {ACCOUNT, CARD} <= set(canvas["nodes"]) and _totals(client, cid)[0]["upper"] == 20
    assert canvas["marks"] == {ACCOUNT: {"accounts": [{"account": CARD, "records": 10}], "legs": 0},
                               CARD: {"accounts": [{"account": ACCOUNT, "records": 10}], "legs": 0}}
    nodes = {node["account"]: node for node in client.get("/api/graph", params={"case_id": cid}).json()["nodes"]}
    assert any("10 笔逐笔相同" in sentence and CARD in sentence for sentence in nodes[ACCOUNT]["identity_basis"])


def test_a_leg_printed_twice_under_each_number_leaves_nothing_open(client, make_case):
    """The last row of the ledger is printed twice under each number, with two counterparties: its number and the
    balance after it are one (posting-identity-v14), so it counts once and no node is marked."""
    from test_ledger_identity import THIRD
    cid = make_case("readers held")
    rows = _busy(140)
    stamp, _, *rest = rows[139]
    rows = rows[:139] + [(stamp, THIRD, *rest)] + rows[139:]
    _, account = _book("acc.csv", "本方账号", ACCOUNT, rows)
    _, card = _book("card.csv", "本方账号", CARD, rows)
    register(client, cid, ("both.csv", account + card.split(b"\n", 1)[1]))
    canvas = _canvas(client, cid)
    # One table writes both numbers in its account column: the ledger is named by the lower.
    assert ACCOUNT not in canvas["nodes"] and canvas["marks"] == {}
    assert _totals(client, cid)[0]["upper"] == 140
    review = client.get("/api/graph/possible-repeats", params={"case_id": cid, "account": CARD}).json()
    assert review["total"] == 0


def test_a_posting_that_names_another_number_of_its_ledger_names_no_counterparty(client, make_case):
    """The card export writes one row whose counterparty is the account: joined, the ledger did not
    pay itself. No edge runs from the node to itself."""
    from datetime import timedelta
    from decimal import Decimal
    cid = make_case("readers own number")
    rows = _busy()
    stamp, _, _, _, balance, _ = rows[-1]
    own = rows + [(stamp + timedelta(hours=1), ACCOUNT, "借", Decimal("12.00"), balance - 12, "SYN-L-OWN")]
    _two_exports(client, cid, own)
    canvas = _canvas(client, cid)
    assert CARD not in canvas["nodes"] and all(source != target for source, target, *_ in canvas["edges"])
    assert not db.q_raw("select 1 from effective_flows where case_id=? and payer_account=payee_account "
                        "and payer_account<>''", [cid])
    assert _totals(client, cid)[0]["upper"] == 61



def test_the_other_numbers_of_a_joined_ledger_are_its_own_to_the_counterparty_check(client, make_case):
    """A row of the account export whose other ledger writes the card as its counterpart names the
    record's own book: the card is that ledger's number, and a check that looks the card up finds it."""
    from types import SimpleNamespace
    from app.services.decisions import counterparty_numbers as numbers
    cid = make_case("readers counterparty numbers")
    _two_exports(client, cid)
    [row] = db.q_raw("select min(id) id from effective_flows where case_id=? and raw_self_account=?", [cid, ACCOUNT])
    record = SimpleNamespace(id=str(row["id"]))
    assert {ACCOUNT, CARD} <= numbers.own_numbers(cid, record)
    assert numbers.names_us(cid, record, SimpleNamespace(counterpart=CARD)) == "us"
    assert numbers.ledger_key(cid, CARD) == ACCOUNT


def test_a_ledger_joined_through_a_users_answer_is_ours_to_ask_and_find_but_neither_for_nor_against(
        client, make_case):
    """A ledger whose numbers include a card alias only a user's answer states: the card is no external
    number to ask about and leads to the book, but a counterpart that writes it neither supports nor
    contradicts a claim (advisor, 2026-12-17)."""
    from types import SimpleNamespace
    from app.services.decisions import counterparty_numbers as numbers
    cid = make_case("readers answered alias")
    _two_exports(client, cid)
    db.x("insert into mirror_card_aliases(case_id,card,account,decision_id) values (?,?,?,'SYN-ANSWER')",
         [cid, CARD, ACCOUNT])
    [row] = db.q_raw("select min(id) id from effective_flows where case_id=? and raw_self_account=?", [cid, ACCOUNT])
    record = SimpleNamespace(id=str(row["id"]))
    assert CARD in numbers.own_numbers(cid, record)
    assert CARD not in numbers.own_numbers(cid, record, originals_only=True)
    assert numbers.ledger_key(cid, CARD) == ACCOUNT
    assert numbers.names_us(cid, record, SimpleNamespace(counterpart=CARD)) == "blank"
    assert numbers.names_us(cid, record, SimpleNamespace(counterpart=ACCOUNT)) == "us"
    # A card export's record that an answer reads on an account no original writes: that account is ours
    # only through the answer.
    elsewhere = "6222999900001111"
    db.x("insert into mirror_card_aliases(case_id,card,account,decision_id) values (?,?,?,'SYN-ANSWER-2')",
         [cid, CARD, elsewhere])
    db.x("delete from mirror_card_aliases where case_id=? and decision_id='SYN-ANSWER'", [cid])
    [row] = db.q_raw("select min(id) id from effective_flows where case_id=? and raw_self_account=?", [cid, CARD])
    carded = SimpleNamespace(id=str(row["id"]))
    assert numbers.names_us(cid, carded, SimpleNamespace(counterpart=elsewhere)) == "blank"

def test_a_pair_a_check_sets_apart_stays_two_nodes_marked(client, make_case, monkeypatch):
    """A check a joined pair must also pass: the two stay apart, every record counts where it is
    written, and both nodes say how many records coincide."""
    monkeypatch.setattr(account_identity, "SET_APART", (lambda left, right: "set_apart_synthetic",))
    cid = make_case("readers set apart")
    _two_exports(client, cid)
    canvas = _canvas(client, cid)
    assert {ACCOUNT, CARD} <= set(canvas["nodes"]) and _totals(client, cid)[0]["upper"] == 120
    assert canvas["marks"][ACCOUNT] == {"accounts": [{"account": CARD, "records": 60}], "legs": 0}
    assert db.q_raw("select verdict from ledger_identity_pairs where case_id=?", [cid]) == [
        {"verdict": "set_apart_synthetic"}]


def test_the_export_counts_as_the_canvas(client, make_case):
    """The workbook export of a case holding both exports lists each posting once, as for one export."""
    cid, alone = make_case("readers export"), make_case("readers export alone")
    register(client, alone, _book("acc.csv", "本方账号", ACCOUNT, _busy()))
    _two_exports(client, cid)
    assert _exported(client, cid) == _exported(client, alone)


def test_the_records_behind_a_mark_are_listed_in_pairs(client, make_case):
    """Read only: the records two nodes state alike, a pair a leg, and the held repeats of a ledger."""
    cid = make_case("readers repeats")
    # Without numbers, fewer balances than prove one account (ruling of 2026-12-24): two nodes.
    _two_exports(client, cid, _busy(10), serial=False)
    _canvas(client, cid)
    listed = client.get("/api/graph/possible-repeats", params={"case_id": cid, "account": ACCOUNT, "other": CARD,
                                                              "limit": 4}).json()
    assert listed["total"] == 10 and len(listed["pairs"]) == 4
    mine, theirs = listed["pairs"][0]
    rows = {row["id"]: row for row in db.q_raw("select id,self_account,amount,balance,trade_time from flows "
                                               "where id in (?,?)", [int(mine[0]), int(theirs[0])])}
    one, other = rows[int(mine[0])], rows[int(theirs[0])]
    assert (one["self_account"], other["self_account"]) == (ACCOUNT, CARD)
    assert (one["amount"], one["balance"], one["trade_time"]) == (other["amount"], other["balance"], other["trade_time"])
    assert client.get("/api/graph/possible-repeats", params={"case_id": cid, "account": ACCOUNT}).json()["total"] == 0


def test_identities_stored_but_not_taken_up_stand_for_no_reader(client, make_case):
    """The identities are stored in one transaction and stand only once a second has derived the case
    under them. Stored and waiting, or marked unread by a write in between, they count for nothing,
    and the case is read again."""
    cid = make_case("readers between")
    _two_exports(client, cid)
    joined = _canvas(client, cid), _totals(client, cid)
    with db.transaction():
        db.x("update ledger_identity_state set policy=? where case_id=?",
             [account_identity.POLICY + account_identity._TAKING_UP, cid])
    canvas = _canvas(client, cid)
    assert CARD in canvas["nodes"] and canvas["unread"] == "pending"
    with db.transaction():
        account_identity.read_later(cid)
    assert account_identity.wait_idle(120)
    assert (_canvas(client, cid), _totals(client, cid)) == joined
    assert db.q_raw("select policy from ledger_identity_state where case_id=?", [cid]) == [
        {"policy": account_identity.POLICY}]


def test_running_out_of_memory_while_taking_up_the_identities_leaves_the_case_as_written(client, make_case,
                                                                                         monkeypatch):
    """The second transaction fails: it rolls back whole, the stored identities stand for no reader,
    every derived table is the one the write left, and the case says the memory ran short."""
    from app import event_resolution
    off, cid = make_case("readers short off"), make_case("readers short memory")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("FUND_LEDGER_IDENTITY", "off")
        _two_exports(client, off)
        expected = _canvas(client, off), _totals(client, off)
    rebuild = event_resolution.rebuild

    def short(case_id, **how):
        if how.get("ledgers_read"):
            rebuild(case_id, **how)
            raise db.duckdb.OutOfMemoryException("synthetic")
        return rebuild(case_id, **how)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(event_resolution, "rebuild", short)
        _two_exports(client, cid)
        assert account_identity.wait_idle(120)
    canvas = _canvas(client, cid)
    assert canvas.pop("unread") == "memory" and expected[0].pop("unread") is None
    assert (canvas, _totals(client, cid)) == expected
    assert db.q_raw("select count(*) n from same_side_folds where case_id=?", [cid]) == [{"n": 0}]
    # Nothing stood through the write (the first export alone joins nothing): read and taken up in one
    # transaction, the identities rolled back with the rest.
    assert db.q_raw("select count(*) n from ledger_identities where case_id=?", [cid]) == [{"n": 0}]


def test_a_restored_package_is_reported_done_once_its_ledgers_are_joined(client, make_case):
    """The restore job settles after the identities are read: done means the canvas is joined."""
    import time
    cid = make_case("readers job")
    _two_exports(client, cid)
    started = client.post("/api/cases/import-jobs", files={
        "file": ("ledgers.fundcase", client.get(f"/api/cases/{cid}/export").content)}).json()
    for _ in range(1200):
        job = client.get(f"/api/cases/import-jobs/{started['job_id']}").json()
        if job["stage"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert job["stage"] == "done", job
    new = int(job["case_id"])
    assert account_identity.unread(new) is None
    assert db.q_raw("select count(*) n from same_side_folds where case_id=? and flow_id<>kept_id", [new]) == [{"n": 60}]


def _elsewhere(rows=None):
    """A ledger of another holder that names none of the case's numbers."""
    from test_ledger_identity import THIRD
    return _book("third.csv", "本方账号", THIRD, [
        (stamp, f"62179999000{number:05d}", side, amount, balance, f"SYN-T-{number:03d}")
        for number, (stamp, _, side, amount, balance, _) in enumerate(rows or _busy(12))], holder="王五")


@pytest.mark.parametrize("touches", [False, True])
def test_a_write_that_touches_no_joined_number_leaves_the_identities_standing(client, make_case, monkeypatch,
                                                                              touches):
    """A write whose records name no number joined or counted as one leg leaves those standing until
    its read, which finds them unchanged and derives nothing again. One that names a joined number,
    here a further export of the ledger, counts each record as written until its read."""
    cid = make_case(f"readers touches {touches}")
    _two_exports(client, cid)
    joined = _canvas(client, cid)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        register(client, cid, _book("acc2.csv", "本方账号", ACCOUNT, _busy(70)[60:]) if touches else _elsewhere())
        assert account_identity.wait_idle(120)
        canvas = _canvas(client, cid)
        assert canvas["unread"] == "pending" and (CARD in canvas["nodes"]) == touches
        assert bool(db.q_raw("select 1 from standing_ledger_identities where case_id=?", [cid])) != touches
    taken = []
    take_up = account_identity._take_up
    monkeypatch.setattr(account_identity, "_take_up", lambda case_id, *former: (taken.append(case_id), take_up(case_id, *former)))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    canvas = _canvas(client, cid)
    assert canvas["unread"] is None and CARD not in canvas["nodes"] and taken == ([cid] if touches else [])
    if not touches:
        assert set(joined["nodes"]) < set(canvas["nodes"])


def test_a_failed_read_after_an_untouched_write_leaves_the_identities_standing(client, make_case, monkeypatch):
    """The read after a write that touched no joined number fails: the identities read before stand
    on, and the case says why the records since are not joined."""
    cid = make_case("readers untouched short")
    _two_exports(client, cid)

    tried = []

    def short(case_id, *_):
        tried.append(case_id)
        raise db.duckdb.OutOfMemoryException("synthetic")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(account_identity, "_joined", short)
        register(client, cid, _elsewhere())
        assert account_identity.wait_idle(120)
        canvas = _canvas(client, cid)
        assert canvas["unread"] == "memory" and CARD not in canvas["nodes"]
        # A start that can allow no more memory leaves it to the next write or the user (test_compare_again).
        patch.setattr(db, "headroom_offer", lambda: 1)
        account_identity.ensure_all()
        assert account_identity.wait_idle(120) and account_identity.unread(cid) == "memory"
        assert tried == [cid]
    with db.transaction():
        account_identity.read_later(cid)
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
    assert _canvas(client, cid)["nodes"] == canvas["nodes"]


def test_identities_read_anew_after_an_untouched_write_stand_with_what_is_derived_under_them(client, make_case):
    """Identities stood through the write; its read finds new ones (a second ledger exported twice) and
    taking them up runs short. Rolled back together: the first ledger stays joined and counted once,
    the second ledger's two exports count as written, and the case says why."""
    from app import event_resolution
    from test_ledger_identity import THIRD
    other_card = "6222000099990002"
    rows = [(stamp, f"62179999000{number:05d}", side, amount, balance, f"SYN-T-{number:03d}")
            for number, (stamp, _, side, amount, balance, _) in enumerate(_busy())]
    off, cid = make_case("readers anew off"), make_case("readers anew")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("FUND_LEDGER_IDENTITY", "off")
        _two_exports(client, off)
        register(client, off, _book("third.csv", "本方账号", THIRD, rows, holder="王五"))
        register(client, off, _book("third-card.csv", "本方卡号", other_card, rows, holder="王五"))
        alone = _totals(client, off)
    _two_exports(client, cid)
    register(client, cid, _book("third.csv", "本方账号", THIRD, rows, holder="王五"))
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
    rebuild = event_resolution.rebuild

    def short(case_id, **how):
        if how.get("ledgers_read"):
            rebuild(case_id, **how)
            raise db.duckdb.OutOfMemoryException("synthetic")
        return rebuild(case_id, **how)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(event_resolution, "rebuild", short)
        register(client, cid, _book("third-card.csv", "本方卡号", other_card, rows, holder="王五"))
        assert account_identity.wait_idle(120)
    canvas = _canvas(client, cid)
    assert canvas["unread"] == "memory"
    assert client.get("/api/graph/ledgers-unread", params={"case_id": cid}).json() == {
        "ledgers_unread": "memory", "analysis_revision": client.get(
            "/api/graph", params={"case_id": cid}).json()["analysis_revision"]}
    assert CARD not in canvas["nodes"] and {THIRD, other_card} <= set(canvas["nodes"])
    assert db.q_raw("select member from standing_ledger_identities where case_id=?", [cid]) == [{"member": CARD}]
    assert db.q_raw("select count(*) n from same_side_folds where case_id=? and flow_id<>kept_id", [cid]) == [{"n": 60}]
    count, observations, totals = _totals(client, cid)
    assert observations == alone[1] and count["upper"] == alone[0]["upper"] - 60


def test_a_card_an_answer_ties_to_an_account_reads_the_ledgers_again(client, make_case, monkeypatch):
    """An answer that ties a card to an account changes the number the card's records are read as:
    the identities read before stand no longer, what was derived under them is derived again with each
    record as written, and the case is read anew under the new reading."""
    from app import mirror_pairs
    tied = "6230000000000999"
    cid = make_case("readers alias")
    _two_exports(client, cid)
    # A worker that has begun its read may still wait for the database: it would read the case for real below.
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
    judged = mirror_pairs._judged_cards

    def answered(case_id):
        if db.q_raw("select 1 from mirror_card_aliases where case_id=?", [case_id]):
            return False
        judged(case_id)
        db.x("insert into mirror_card_aliases(case_id,card,account,decision_id) values (?,?,?,?)",
             [case_id, CARD, tied, "synthetic"])
        return True
    monkeypatch.setattr(mirror_pairs, "_judged_cards", answered)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        with db.transaction():
            assert mirror_pairs.rebuild(cid)
        assert account_identity.wait_idle(120)
        assert account_identity.unread(cid) == "pending"
        assert not db.q_raw("select 1 from standing_ledger_identities where case_id=?", [cid])
        assert db.q_raw("select count(*) n from same_side_folds where case_id=? and flow_id<>kept_id",
                        [cid]) == [{"n": 0}]
        assert tied in _canvas(client, cid)["nodes"]
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
    canvas = _canvas(client, cid)
    assert tied not in canvas["nodes"] and CARD not in canvas["nodes"]
    assert db.q_raw("select count(*) n from same_side_folds where case_id=? and flow_id<>kept_id",
                    [cid]) == [{"n": 60}]


def test_taking_up_the_identities_derives_the_events_of_their_sources_only(client, make_case, monkeypatch):
    """Taking up identities derives again the events of the sources whose records read otherwise,
    not every event of the case: a whole-case rebuild in that transaction is what a large case on a
    machine short of memory cannot afford."""
    from app import event_resolution
    cid = make_case("readers delta")
    register(client, cid, _elsewhere())
    assert account_identity.wait_idle(120)
    full, incremental = [], []
    monkeypatch.setattr(event_resolution, "_full_rebuild",
                        lambda case_id, _inner=event_resolution._full_rebuild, **how: (full.append(case_id),
                                                                                         _inner(case_id, **how))[1])
    monkeypatch.setattr(event_resolution, "_incremental",
                        lambda case_id, sources, _inner=event_resolution._incremental: (
                            incremental.append(sorted(sources)), _inner(case_id, sources))[1])
    taken = []
    take_up = account_identity._take_up
    monkeypatch.setattr(account_identity, "_take_up",
                        lambda case_id, *former: (taken.append(len(incremental)), take_up(case_id, *former)))
    acc, card = _two_exports(client, cid)
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None and taken
    sources = {row["source_id"] for row in db.q_raw("select source_id from import_sources where case_id=?", [cid])}
    assert len(sources) == 3
    [during] = incremental[taken[-1]:]
    assert len(during) == 2 and set(during) < sources


def test_two_exports_each_with_a_typed_entity_are_one_node(client, make_case):
    """Exports whose own endpoints name an account in one and only its card in the other are
    joined on the keys the canvas reads: one node, each posting one payment."""
    from test_folder_evidence import accepted, account, table, transaction
    bank, number, card = "Synthetic bank", "SYN-TYPED-ACC-0001", "SYN-TYPED-CARD-0001"

    def members(request, own, declared):
        rows = [transaction(**own, 交易时间=f"{stamp:%Y-%m-%d %H:%M:%S}", 交易金额=f"{amount:.2f}",
                            交易余额=f"{balance:.2f}", 收付标志="进" if side == "贷" else "出",
                            交易对手账卡号=counter, 交易流水号=serial)
                for stamp, counter, side, amount, balance, serial in _busy()]
        return [(f"root/{request}/{bank}交易明细信息.csv", table("transaction", rows)),
                ("manifest.csv", table("task", [{"请求单号": request, "银行名称": bank}])),
                (f"root/{request}/{bank}账户信息.csv", table("account", [declared]))]
    cid = make_case("readers typed")
    accepted(client, cid, members("SYN-R1", {"交易账号": number, "交易卡号": ""},
                                  account(number=number, card="", bank=bank)), zipped=True)
    accepted(client, cid, members("SYN-R2", {"交易账号": "", "交易卡号": card},
                                  account(number="", card=card, bank=bank)), zipped=True)
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
    own = {row["self_account"] for row in db.q_raw("select self_account from ledger_key_flows where case_id=?", [cid])}
    # A number written whole is its own key, whichever column states it (maintainer rule, 2026-12-03).
    assert own == {number, card}
    canvas = _canvas(client, cid)
    assert len(own & set(canvas["nodes"])) == 1 and sum(edge[2] for edge in canvas["edges"]) == 60
    assert db.q_raw("select count(*) n from same_side_folds where case_id=? and flow_id<>kept_id", [cid]) == [{"n": 60}]


def test_taking_up_by_sources_derives_what_a_whole_case_rebuild_derives(client, make_case):
    """The events and folds the take-up derives from the sources it touches are, row for row, those
    a whole-case rebuild under the same identities derives."""
    from app import event_resolution
    cid = make_case("readers delta whole")
    register(client, cid, _elsewhere())
    _two_exports(client, cid)
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
    tables = {"resolved_events": "event_id", "event_members": "event_id,flow_id",
              "event_observation_cache": "source_id,record_no", "same_side_folds": "flow_id",
              "mirror_pairs": "flow_id", "ledger_leg_folds": "flow_id"}

    def rows():
        return {table: db.q_raw(f"select * exclude(case_id) from {table} where case_id=? order by {order}", [cid])
                for table, order in tables.items()}
    taken = rows()
    assert taken["same_side_folds"]
    with db.transaction():
        event_resolution.rebuild(cid, ledgers_read=True, force_full=True)
    assert rows() == taken and account_identity.unread(cid) is None


def test_the_account_cards_sheet_lists_the_numbers_joined_to_an_account(client, make_case):
    """The workbook's account sheet lists, for an account, the number its other export writes once the
    identities stand; while the case is being checked that column is empty."""
    import io
    from openpyxl import load_workbook

    def sheet(cid):
        _canvas(client, cid)
        book = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content),
                             read_only=True)
        if "账户卡号" not in book.sheetnames:
            return {}
        head, *rows = book["账户卡号"].values
        assert head[-1] == "认定合并的其他号码"
        return {row[0]: row[-1] for row in rows}
    cid = make_case("readers sheet")
    _two_exports(client, cid)
    assert sheet(cid) == {ACCOUNT: CARD}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        register(client, cid, _elsewhere())
        assert account_identity.wait_idle(120) and account_identity.unread(cid) == "pending"
        assert ACCOUNT not in sheet(cid) or sheet(cid)[ACCOUNT] is None


def test_an_answer_about_a_ledger_read_from_two_exports_settles(client, make_case):
    """Li Si's two exports are one ledger. Zhang San pays a card of hers no export owns, and the user
    answers that the payment is a receipt on her account. Her name has one own account only while the two
    exports are read as one: were the card made that account's on that ground, the reading would be
    undone, the ground with it, and the case read again without end."""
    from datetime import timedelta
    from decimal import Decimal
    from test_card_account_alias import _answer
    from test_ledger_mirror_pairs import track_all
    elsewhere, payer = "6222000099998888", "6217000000000777"
    cid = make_case("readers answer about two exports")
    rows = _busy()
    stamp, _, _, _, balance, _ = rows[-1]
    paid = stamp + timedelta(hours=1)
    _two_exports(client, cid, rows + [(paid, payer, "贷", Decimal("333.33"), balance + Decimal("333.33"), "SYN-PAY-333")])
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
    register(client, cid, ("zhang.csv", (head + f"{paid - timedelta(seconds=30):%Y-%m-%d %H:%M:%S},{payer},张三,"
                                         f"{elsewhere},李四,借,333.33,900.00,SYN-PAY-333\n").encode()))
    assert account_identity.wait_idle(120)
    track_all(client, cid)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    reads, read = [], account_identity._compared

    def counted(case_id):
        reads.append(case_id)
        if len(reads) > 4:
            raise RuntimeError("read without end")
        return read(case_id)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(account_identity, "_compared", counted)
        response = _answer(client, cid, "same", group)
        assert response.status_code == 200, response.text
        assert account_identity.wait_idle(120)
    assert len(reads) <= 1 and account_identity.unread(cid) is None
    assert db.q_raw("select member from standing_ledger_identities where case_id=?", [cid]) == [{"member": CARD}]
    assert not db.q_raw("select 1 from mirror_card_aliases where case_id=?", [cid])
    # The answer itself stands: the payment and its receipt are one transfer.
    assert client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"] == []
    assert _totals(client, cid)[0]["upper"] == 61
