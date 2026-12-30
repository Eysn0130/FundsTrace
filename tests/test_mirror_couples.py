"""What two books have between them that nobody settled: one question of the couple, answered in one step, and nothing folded before that."""
from collections import Counter

import pytest

from app import analysis_snapshot, db, mirror_couples, mirror_pairs
from test_cross_source_support import register
from test_mirror_mutual import A, B, C, HEAD, NAMES, OTHER, _rules
from test_mirror_same_number import _case, _row
from test_mirror_second_review import book

# What A's rows write for B, and B's rows for A.
X, Y = "6217000000007770001", "6217000000008880002"
NAME = 4
# Further apart than an amount and the same with a fee.
SPACED = [40, 95, 170, 260, 370, 490]


def _books(days=6, *, ours=X, theirs=Y, later="03", names=(NAMES[B], NAMES[A]), amounts=None, twice=False, serials=("SYN-P", "SYN-R")):
    one = [_row(A, OTHER, 1, "2041-03-01 09:00:00", "9000.00", "9000.00", "SYN-A0")]
    two = [_row(B, OTHER, 1, "2041-03-01 08:00:00", "100.00", "100.00", "SYN-B0")]
    left, right = 9000, 100
    for n in range(days):
        for hour in ("10", "14") if twice else ("10",):
            amount = amounts[n] if amounts else 40 + 7 * n
            left, right = left - amount, right + amount
            for rows, own, peer, sign, number, name, balance, second, serial in ((one, A, B, -1, ours, names[0], left, "00", serials[0]),
                                                                                (two, B, A, 1, theirs, names[1], right, later, serials[1])):
                row = _row(own, peer, sign, f"2041-03-{3 + n:02d} {hour}:00:{second}", f"{amount}.00", f"{balance}.00", f"{serial}{n:03d}{hour}", account=number)
                row[NAME] = name
                rows.append(row)
    one.append(_row(A, OTHER, -1, "2041-03-28 09:00:00", "7.00", f"{left - 7}.00", "SYN-A9"))
    two.append(_row(B, OTHER, -1, "2041-03-28 11:00:00", "3.00", f"{right - 3}.00", "SYN-B9"))
    return one, two


def _open(cid):
    ids = [row["flow_id"] for row in db.q_raw("select m.flow_id from mirror_group_members m join mirror_groups g using(case_id,group_key) where case_id=? and g.verdict is null", [cid])]
    return [group for group in mirror_pairs.groups_for_rows(cid, ids) if group["verdict"] is None]


def _asked(cid):
    """(rows that wait, what is asked of the couple, None where a question stands by itself)."""
    groups = _open(cid)
    found = {str(one) for one in mirror_couples.summary(cid, groups).values()}
    assert len(found) <= 1
    return sum(len(group["member_ids"]) for group in groups), next(iter(mirror_couples.summary(cid, groups).values()), None)


def _answer(client, cid, verdict, scope="couple", group=None):
    group = group or _open(cid)[0]
    return client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": verdict, "scope": scope,
        "analysis_revision": analysis_snapshot.revision(cid)})


def _answered(cid, verdict):
    rows = db.q_raw("select f.id from mirror_groups g join mirror_group_members m using(case_id,group_key) join flows f on f.id=m.flow_id where case_id=? and g.verdict=?", [cid, verdict])
    return [group for group in mirror_pairs.groups_for_rows(cid, [row["id"] for row in rows]) if group["verdict"] == verdict]


def _second_book(account, holder):
    rows = [_row(OTHER, C, 1, "2041-03-01 07:00:00", "900.00", "900.00", "SYN-D0"), _row(OTHER, C, -1, "2041-03-29 07:00:00", "9.00", "891.00", "SYN-D1")]
    for row in rows:
        row[1], row[2] = account, holder
    return rows


def _silent(rows, number):
    for row in rows:
        if row[3] == number:
            row[3] = ""
    return rows


FORMS = {
    "names": lambda: _books(), "no-names": lambda: _books(names=("", "")),
    "marked-name": lambda: _books(names=(NAMES[B] + "（个人）", NAMES[A])),
    "one-sum-twice-a-day": lambda: _books(twice=True),
    # The amounts come back: else the rule for a named account joins these by itself (test_mirror_named).
    "one-side-known": lambda: _books(theirs=A, names=("", ""), amounts=[40, 95, 170] * 2),
    "one-side-known-another-name": lambda: _books(theirs=A, names=("欧阳戊己", NAMES[A]), amounts=[40, 95, 170] * 2),
    "receiver-names-nobody": lambda: (lambda one, two: (one, _silent(two, Y)))(*_books(names=("", ""))),
    "payer-names-nobody": lambda: (lambda one, two: (_silent(one, X), two))(*_books(names=("", ""))),
    "money-sent-on": lambda: _books(later="00"),
}


@pytest.mark.parametrize("form", FORMS)
def test_one_answer_covers_every_payment_of_two_books(client, make_case, form):
    cid, count = _case(client, make_case, *FORMS[form]()), 12 if form == "one-sum-twice-a-day" else 6
    rows, couple = _asked(cid)
    assert _rules(cid) == [] and rows == 2 * count and couple["payments"] == count and couple["uneven"] == 0
    assert couple["sums"] == [{"currency": "CNY", "amount": {"one-side-known": "610.00", "one-side-known-another-name": "610.00", "one-sum-twice-a-day": "690.00"}.get(form, "345.00")}]
    _answer(client, cid, "separate").raise_for_status()
    assert _rules(cid) == [] and _asked(cid) == (0, None)
    [group, *others] = _answered(cid, "separate")
    assert len(others) + 1 == couple["questions"] and mirror_couples.summary(cid, [group]) == {group["group_key"]: {"answered": couple["questions"]}}
    _answer(client, cid, "open", group=group).raise_for_status()
    assert _asked(cid) == (rows, couple)
    _answer(client, cid, "same").raise_for_status()
    assert len(_rules(cid)) == count and _asked(cid) == (0, None)
    pair = db.q_raw("select flow_id,peer_id from mirror_pairs where case_id=? and flow_id<>peer_id order by 1 limit 1", [cid])[0]
    [group] = mirror_pairs.fact_groups(cid, [pair["flow_id"]])
    _answer(client, cid, "open", group=group).raise_for_status()
    assert _rules(cid) == [] and _asked(cid) == (rows, couple)


def test_one_of_them_is_taken_back_alone_and_the_rest_after_it(client, make_case):
    cid = _case(client, make_case, *_books())
    _answer(client, cid, "separate").raise_for_status()
    first, second, *_ = _answered(cid, "separate")
    _answer(client, cid, "open", "group", first).raise_for_status()
    assert _asked(cid) == (2, None) and len(_answered(cid, "separate")) == 5
    _answer(client, cid, "open", group=second).raise_for_status()
    assert _asked(cid)[0] == 12


def test_a_payment_without_its_counterpart_stays_as_it_is_and_an_uneven_question_stays_open(client, make_case):
    one, two = _books()
    one[-1:-1] = [_row(A, B, -1, "2041-03-20 10:00:00", "77.00", "", "SYN-LONE", account=X)]
    # Two payments a minute apart, and one receipt.
    one[-1:-1] = [_row(A, B, -1, f"2041-03-21 10:0{n}:00", "88.00", "", f"SYN-TW{n}", account=X) for n in range(2)]
    two[-1:-1] = [_row(B, A, 1, "2041-03-21 10:00:30", "88.00", "", "SYN-TWR", account=Y)]
    cid = _case(client, make_case, one, two)
    rows, couple = _asked(cid)
    assert rows == 15 and couple["questions"] == 7 and couple["uneven"] == 1
    _answer(client, cid, "same").raise_for_status()
    assert len(_rules(cid)) == 6
    [left] = _open(cid)
    assert left["facts"]["amount"] == "88.00" and len(left["member_ids"]) == 3
    # Nothing but that one is left: no answer about the couple settles it.
    assert _answer(client, cid, "same").json()["error"]["code"] == "mirror_pair_scope_required"


def test_an_answer_says_nothing_of_what_a_later_file_brings(client, make_case):
    cid = _case(client, make_case, *_books(names=("", "")))
    _answer(client, cid, "separate").raise_for_status()
    register(client, cid, book("d.csv", [_row(A, B, -1, f"2041-04-0{n} 10:00:00", f"{60 + 20 * n}.00", "", f"SYN-L{n}", account=X) for n in (1, 2, 3)], head=HEAD))
    register(client, cid, book("e.csv", [_row(B, A, 1, f"2041-04-0{n} 10:00:03", f"{60 + 20 * n}.00", "", f"SYN-M{n}", account=Y) for n in (1, 2, 3)], head=HEAD))
    assert _asked(cid)[0] == 6 and len(_answered(cid, "separate")) == 6


@pytest.mark.parametrize("minutes,here", [(8, True), (13, False)])
def test_of_books_with_a_relation_what_fits_within_ten_minutes_waits(client, make_case, monkeypatch, minutes, here):
    real, census = mirror_couples.read, Counter()
    monkeypatch.setattr(mirror_couples, "read", lambda *given, **more: (census.clear(), real(*given, **{**more, "census": census}))[1])
    one, two = _books()
    one[-1:-1] = [_row(A, B, -1, "2041-03-20 10:00:00", "77.00", "", "SYN-FAR", account=X)]
    two[-1:-1] = [_row(B, OTHER, 1, f"2041-03-20 10:{minutes:02d}:00", "77.00", "", "SYN-FAR2", account="")]
    two[-2][NAME] = ""
    cid = _case(client, make_case, one, two)
    # Further off it is the rule for a row that names nobody that asks (mirror_pairs._meetings).
    assert census["asked, further off"] == (2 if here else 0) and _asked(cid)[0] == 14


@pytest.mark.parametrize("change,rows", [
    # Below the limits a name or one bank number still speaks for the two; an amount and a time alone do not.
    ({"days": 2}, 4), ({"days": 2, "names": ("", ""), "serials": ("7390T41", "7390T41")}, 4), ({"days": 2, "names": ("", "")}, 0),
    ({"amounts": [50] * 6, "names": ("", "")}, 0),
    # Another person's name beside a number, the other side naming nobody here.
    ({"names": ("欧阳戊己", NAMES[A])}, 0),
], ids=["two-days", "one-bank-number", "two-days-no-name", "one-amount", "another-name"])
def test_what_makes_a_couple(client, make_case, change, rows):
    cid = _case(client, make_case, *_books(**change))
    assert _rules(cid) == [] and _asked(cid)[0] == rows


def test_a_number_that_meets_two_books_makes_no_couple(client, make_case):
    one, two = _books(names=("", ""))
    third = [_row(C, OTHER, 1, "2041-03-01 07:00:00", "50.00", "50.00", "SYN-C0")]
    for n in range(4):
        paid, got = _row(A, B, -1, f"2041-03-{3 + n:02d} 16:00:00", f"{300 + 30 * n}.00", "", f"SYN-Q{n}", account=X), _row(C, A, 1, f"2041-03-{3 + n:02d} 16:00:04", f"{300 + 30 * n}.00", "", f"SYN-S{n}", account=Y)
        paid[NAME] = got[NAME] = ""
        one.append(paid)
        third.append(got)
    cid = _case(client, make_case, one, two, third)
    assert _rules(cid) == [] and _asked(cid) == (0, None)


def test_a_payment_to_somebody_else_is_not_asked_about(client, make_case):
    one, two = _books()
    one[-1:-1] = [_row(A, C, -1, "2041-03-20 10:00:00", "77.00", "", "SYN-T1")]
    two[-1:-1] = [_row(B, OTHER, 1, "2041-03-20 10:00:10", "77.00", "", "SYN-T2", account="")]
    two[-2][NAME] = ""
    cid = _case(client, make_case, one, two, _second_book(C, NAMES[C]))
    assert _asked(cid)[0] == 12


def test_the_accounts_of_one_holder_with_a_third_book_are_told_apart(client, make_case):
    one, two = _books(names=(NAMES[A], NAMES[A]))
    for row in two:
        row[2] = NAMES[A]
    cid = _case(client, make_case, one, two, _second_book("6222000000005550001", NAMES[A]))
    rows, couple = _asked(cid)
    assert rows == 12 and couple["uneven"] == 0
    _answer(client, cid, "same").raise_for_status()
    assert len(_rules(cid)) == 6


def test_an_answer_to_a_group_that_changed_is_refused(client, make_case):
    cid = _case(client, make_case, *_books())
    group = _open(cid)[0]
    refused = _answer(client, cid, "same", group={**group, "member_ids": [*group["member_ids"], "999999"]})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "mirror_group_changed" and _asked(cid)[0] == 12
    assert _answer(client, cid, "open").json()["error"]["code"] == "mirror_pair_not_judged"


def test_a_payment_the_books_write_in_unlike_amounts_is_not_in_the_answer(client, make_case):
    one, two = _books()
    # A little less came in than went out, and each names the other in full (mirror_unequal, "short").
    one[-1:-1] = [_row(A, B, -1, "2041-03-20 10:00:00", "640.00", "", "SYN-SH1")]
    two[-1:-1] = [_row(B, A, 1, "2041-03-20 10:00:20", "638.00", "", "SYN-SH2")]
    # That rule reads accounts written in digits only.
    digits = {A: "6217000000001110001", B: "6217000000001110002"}
    cid = _case(client, make_case, *([[digits.get(cell, cell) for cell in row] for row in rows] for rows in (one, two)))
    unlike = [group for group in _open(cid) if (group["facts"].get("lead") or {}).get("payer")]
    rows, couple = _asked(cid)
    assert len(unlike) == 1 and rows == 14 and couple["questions"] == couple["payments"] == 6
    _answer(client, cid, "same").raise_for_status()
    assert len(_rules(cid)) == 6 and [group["group_key"] for group in _open(cid)] == [unlike[0]["group_key"]]
