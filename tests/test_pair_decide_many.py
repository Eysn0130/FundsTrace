"""Several proved decisions are written with one calculation, and read as if each had been given alone. Synthetic numbers."""
import pytest

from app import analysis_snapshot, db, foreground, mirror_pairs
from test_mirror_cards import A, B, D, _book, _case

N, N2 = "6222000099990003", "6222000088880009"
# (number paid, book that receives, clock, amount)
MOVES = [(N, B, "2041-03-01 10:00:00", "300.00"), (N, B, "2041-03-03 12:00:00", "520.00"),
         (N2, D, "2041-03-05 10:00:00", "410.00"), (N2, D, "2041-03-07 12:00:00", "630.00")]


@pytest.fixture
def case(client, make_case):
    books = {A: [(clock, "出", number, amount) for number, _, clock, amount in MOVES]}
    for _, book, clock, amount in MOVES:
        books.setdefault(book, []).append((clock[:-1] + "2", "进", A, amount))
    names = iter(("SYN one by one", "SYN together"))
    return lambda: _case(client, lambda _name: make_case(next(names)), *(_book(book, "", *rows) for book, rows in books.items()))


def _pairs(cid, number):
    return [(row["payer"], row["payee"]) for row in db.q_raw("""select p.id payer,r.id payee from ledger_key_flows p join ledger_key_flows r
        on r.case_id=p.case_id and r.amount=p.amount and r.raw_self_account=? where p.case_id=? and p.raw_self_account=?
        and p.amount in (select unnest(?::decimal(18,2)[])) order by p.trade_time""",
        [{N: B, N2: D}[number], cid, A, [amount for paid, _, _, amount in MOVES if paid == number]])]


def _proof(cid, number):
    return {"revision": mirror_pairs._model_revision(cid), "claim": mirror_pairs.NUMBER_CLAIM, "scope_digest": number * 4,
            "ground": [list(pair) for pair in _pairs(cid, number)]}


def _state(cid):
    """What the case says of its pairs, by content."""
    say = {row["id"]: f"{row['raw_self_account']} {row['trade_time']} {row['amount']}" for row in db.q_raw("select * from ledger_key_flows where case_id=?", [cid])}
    return (sorted((say[row["flow_id"]], say[row["kept_id"]], say[row["peer_id"]], row["rule"]) for row in db.q_raw(
                "select * from mirror_pairs where case_id=?", [cid])),
            sorted((say[row["flow_id"]], row["side"], str(row["verdict"])) for row in db.q_raw("""select m.flow_id,m.side,g.verdict
                from mirror_group_members m join mirror_groups g using (case_id,group_key) where m.case_id=?""", [cid])),
            sorted((row["verdict"], row["actor"]) for row in db.q_raw("select verdict,actor from mirror_decisions where case_id=?", [cid])))


def _same(cid):
    return {row["flow_id"] for row in db.q_raw("select flow_id from mirror_pairs where case_id=? and rule='decided_same'", [cid])}


def _together(cid, *numbers, **options):
    return mirror_pairs.decide_pairs(cid, [lambda number=number: (_pairs(cid, number), _proof(cid, number)) for number in numbers],
                                     analysis_snapshot.revision(cid), **options)


def test_together_they_say_what_they_say_one_by_one(case, monkeypatch):
    alone, together = case(), case()
    for number in (N, N2):
        for pair in _pairs(alone, number):
            [group] = mirror_pairs._groups_of(alone, [pair]).values()
            mirror_pairs.decide(alone, group, list(pair), "same", analysis_snapshot.revision(alone), scope="pair", actor="model",
                                model_proof=_proof(alone, number))
    calls, rebuild = [], mirror_pairs.rebuild
    monkeypatch.setattr(mirror_pairs, "rebuild", lambda cid: calls.append(cid) or rebuild(cid))
    result = _together(together, N, N2)
    assert calls == [together] and [len(ids) for ids in result["written"]] == [2, 2]
    assert result["analysis_revision"] == analysis_snapshot.revision(together)
    assert _state(together) == _state(alone) and len(_same(together)) == 8
    # Each is taken back alone, with one calculation, and leaves the other.
    pair = _pairs(together, N)[0]
    [group] = [item["group_key"] for item in mirror_pairs.fact_groups(together, pair) if set(map(int, item["member_ids"])) == set(pair)]
    calls.clear()
    mirror_pairs.decide(together, group, list(pair), "separate", analysis_snapshot.revision(together))
    assert calls == [together] and _same(together) == {row for pair in _pairs(together, N2) for row in pair}


@pytest.mark.parametrize("fault", ["holds no longer", "one pair unasked", "stale proof", "a record of the first"])
def test_one_that_does_not_hold_is_left_open_whole(case, fault):
    cid = case()
    first, second = _pairs(cid, N), _pairs(cid, N2)
    other = {"holds no longer": lambda: None,
             "one pair unasked": lambda: ([second[0], (second[1][0], first[0][1])], _proof(cid, N2)),
             "stale proof": lambda: (second, {**_proof(cid, N2), "revision": "0" * 64}),
             "a record of the first": lambda: ([*second, first[0]], _proof(cid, N2))}[fault]
    result = mirror_pairs.decide_pairs(cid, [lambda: (first, _proof(cid, N)), other], analysis_snapshot.revision(cid))
    assert len(result["written"][0]) == 2 and result["written"][1] is None
    assert _same(cid) == {row for pair in first for row in pair}
    assert mirror_pairs._groups_of(cid, second).keys() == set(second)
    # Where none holds nothing is calculated.
    revision = analysis_snapshot.revision(cid)
    assert mirror_pairs.decide_pairs(cid, [lambda: None], revision) == {"written": [None], "analysis_revision": revision}


def test_a_waiting_person_goes_first(case, monkeypatch):
    cid = case()
    before, revision = _state(cid), analysis_snapshot.revision(cid)
    monkeypatch.setattr(foreground, "kept_waiting", lambda _seconds: True)
    with pytest.raises(foreground.GaveWay):
        _together(cid, N, N2)
    assert _state(cid) == before and analysis_snapshot.revision(cid) == revision
    # After giving way again and again it runs to its end.
    assert all(_together(cid, N, N2, to_the_end=True)["written"])


def test_its_receipts_are_recorded_with_it_or_not_at_all(case):
    cid = case()
    before, revision = _state(cid), analysis_snapshot.revision(cid)
    check, seen = (lambda: (_pairs(cid, N), _proof(cid, N))), []

    def fails(result):
        seen.append((result["written"], len(_same(cid))))
        raise ValueError("SYN no receipt")
    with pytest.raises(ValueError):
        mirror_pairs.decide_pairs(cid, [check, lambda: None], revision, receipts=fails)
    [(written, folded)] = seen
    assert len(written[0]) == 2 and written[1] is None and folded == 4
    assert _state(cid) == before and analysis_snapshot.revision(cid) == revision
    kept = []
    assert mirror_pairs.decide_pairs(cid, [check], revision, receipts=kept.append) == kept[0]


def test_a_person_who_came_in_the_last_moment_goes_first_too(case):
    """The user's write begins to wait while the receipts are written, too late to interrupt a statement."""
    import threading
    import time
    cid = case()
    revision, [first, _] = analysis_snapshot.revision(cid), _pairs(cid, N)
    [group], done = mirror_pairs._groups_of(cid, [first]).values(), []

    def person():
        with foreground.request("POST", f"/api/v1/cases/{cid}/mirror-decisions"):
            done.append(mirror_pairs.decide(cid, group, list(first), "separate", revision, scope="pair"))
    thread = threading.Thread(target=person)

    def receipts(_result):
        thread.start()
        while not foreground.kept_waiting(0.2):
            time.sleep(0.02)
    with pytest.raises(foreground.GaveWay):
        mirror_pairs.decide_pairs(cid, [lambda: (_pairs(cid, N), _proof(cid, N))], revision, receipts=receipts)
    thread.join(60)
    assert done and _same(cid) == set()
    assert [row["actor"] for row in db.q_raw("select actor from mirror_decisions where case_id=?", [cid])] == ["user"]
