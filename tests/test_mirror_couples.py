"""What two books have between them that nobody settled: one question of the couple, answered in one step, and nothing folded before that."""
from collections import Counter
from datetime import datetime, timedelta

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
    # Without balances: else the rule for a named account joins these by itself (test_mirror_named, test_mirror_named_sets).
    "one-side-known": lambda: (lambda one, two: ([[*row[:7], "", *row[8:]] for row in one], two))(*_books(theirs=A, names=("", ""), amounts=[40, 95, 170] * 2)),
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
    # The number and the sum are of what one answer writes.
    assert rows == 15 and couple["questions"] == 7 and couple["uneven"] == 1 and couple["payments"] == 6 and couple["sums"][0]["amount"] == "345.00"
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
    # Below the limits a name or one bank number still speaks for the two, and so do two pairs within a minute; one does not.
    ({"days": 2}, 4), ({"days": 2, "names": ("", ""), "serials": ("7390T41", "7390T41")}, 4), ({"days": 2, "names": ("", "")}, 4),
    ({"amounts": [50] * 6, "names": ("", "")}, 12), ({"days": 1, "names": ("", ""), "later": "09"}, 0),
    # Another person's name beside a number, the other side naming nobody here.
    ({"names": ("欧阳戊己", NAMES[A])}, 0),
], ids=["two-days", "one-bank-number", "two-days-no-name", "one-amount", "one-day-nine-seconds", "another-name"])
def test_what_makes_a_couple(client, make_case, change, rows):
    cid = _case(client, make_case, *_books(**change))
    assert _rules(cid) == [] and _asked(cid)[0] == rows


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


def _strangers(*gaps, ours=X, theirs=Y, names=("", ""), clock="10:00:00"):
    """Two books with nothing between them but, for each gap in seconds, one payment and one receipt of an amount of its own."""
    one, two = _books(days=0)
    for n, gap in enumerate(gaps):
        at = datetime.fromisoformat(f"2041-03-{5 + 3 * n:02d} {clock}")
        rows = (_row(A, B, -1, str(at), f"{SPACED[n]}.00", "", f"SYN-U{n}", account=ours), _row(B, A, 1, str(at + timedelta(seconds=gap)), f"{SPACED[n]}.00", "", f"SYN-V{n}", account=theirs))
        for book_, row, name in zip((one, two), rows, names):
            row[NAME] = name
            book_[-1:-1] = [row]
    return one, two


@pytest.mark.parametrize("gaps,more,rows", [
    ((0,), {}, 2), ((3,), {}, 2), ((3,), {"ours": "", "theirs": ""}, 2),
    # Single pairs further apart, most of which only happen to look alike, wait in the list of the case.
    ((4,), {}, 2), ((59,), {}, 2), ((61,), {}, 0), ((-2,), {}, 2),
    # Two within a minute are a relation, and what is further off is asked with them.
    ((40, 50), {}, 4), ((40, 50, 500), {}, 6), ((40, 500), {}, 2), ((3,), {"names": ("欧阳戊己", "")}, 0),
], ids=["same-second", "three-seconds", "nobody-named", "four-seconds", "a-minute", "over-a-minute", "receipt-first", "two", "two-and-one-further-off", "one-near", "somebody-else"])
def test_books_with_nothing_but_an_amount_and_a_time_in_common(client, make_case, gaps, more, rows):
    cid = _case(client, make_case, *_strangers(*gaps, **more))
    assert _rules(cid) == [] and _asked(cid)[0] == rows
    # Whether one or several: nothing but amounts and times speaks for them, and the question leans to neither answer.
    assert {(group["score_same"], group["facts"].get("only_amount_and_time")) for group in _open(cid)} <= {(50, True)}
    assert len(mirror_couples.look_alikes(cid)) == (len(gaps) - (61 in gaps) - (500 in gaps) if rows == 2 and gaps[0] > 3 else 0)


def test_a_second_payment_that_fits_as_well_makes_no_single_pair(client, make_case):
    one, two = _strangers(2)
    one[-1:-1] = [_row(A, B, -1, "2041-03-05 10:00:01", "40.00", "", "SYN-U9", account="6217000000009990009")]
    one[-2][NAME] = ""
    cid = _case(client, make_case, one, two)
    assert _rules(cid) == [] and _asked(cid)[0] == 0


def _with_more(*extra):
    """Six payments and receipts of two books, three seconds apart, and more payments of their amounts: (which, seconds later)."""
    one, two = _books(amounts=SPACED)
    for n, (which, later) in enumerate(extra):
        at = datetime(2041, 3, 3 + which, 10) + timedelta(seconds=later)
        one[-1:-1] = [_row(A, B, -1, str(at), f"{SPACED[which]}.00", "", f"SYN-MORE{n}", account=X)]
    return one, two


def test_a_row_further_off_is_named_beside_a_clear_pair_and_not_drawn_into_it(client, make_case):
    # Sixteen seconds after the receipt at the nearest, the pair being three apart.
    cid = _case(client, make_case, *_with_more((0, 19), (1, 60)))
    rows, couple = _asked(cid)
    assert rows == 12 and (couple["payments"], couple["uneven"], couple["beside"]) == (6, 0, 2)
    assert sorted(len(group["facts"].get("beside", ())) for group in _open(cid)) == [0, 0, 0, 0, 1, 1]
    spare = {flow_id for group in _open(cid) for flow_id in group["facts"].get("beside", ())}
    for verdict in ("same", "separate"):
        _answer(client, cid, verdict).raise_for_status()
        # No answer is written for a row the question did not hold. Told two, the receipts may be the rows' beside them.
        assert _asked(cid)[0] == (0 if verdict == "same" else 6)
        said = {row["flow_id"] for row in db.q_raw("select flow_id from mirror_decision_members where case_id=?", [cid])}
        assert len(spare) == 2 and not spare & said
        _answer(client, cid, "open", group=_answered(cid, "separate")[0] if verdict == "separate" else mirror_pairs.fact_groups(cid, sorted(said))[0]).raise_for_status()
    assert _asked(cid) == (rows, couple)


def test_where_two_payments_stand_near_the_receipt_none_is_picked(client, make_case):
    # Twelve seconds after the receipt: not ten further off than the three of the pair.
    cid = _case(client, make_case, *_with_more((0, 15)))
    rows, couple = _asked(cid)
    assert rows == 13 and (couple["uneven"], couple["beside"]) == (1, 0)
    [uneven] = [group for group in _open(cid) if len(group["member_ids"]) == 3]
    _answer(client, cid, "same").raise_for_status()
    said = {str(row["flow_id"]) for row in db.q_raw("select flow_id from mirror_decision_members where case_id=?", [cid])}
    assert len(said) == 10 and not said & set(uneven["member_ids"])
    assert [group["group_key"] for group in _open(cid)] == [uneven["group_key"]]


def test_a_number_that_meets_a_third_book_refuses_the_suggestion_and_not_the_question(client, make_case):
    one, two = _books(names=("", ""))
    third = [_row(C, OTHER, 1, "2041-03-01 07:00:00", "50.00", "50.00", "SYN-C0")]
    for n in range(4):
        paid, got = _row(A, B, -1, f"2041-03-{3 + n:02d} 16:00:00", f"{800 + 80 * n}.00", "", f"SYN-Q{n}", account=X), _row(C, A, 1, f"2041-03-{3 + n:02d} 16:00:04", f"{800 + 80 * n}.00", "", f"SYN-S{n}", account=Y)
        paid[NAME] = got[NAME] = ""
        one[-1:-1] = [paid]
        third.append(got)
    cid = _case(client, make_case, one, two, third)
    groups = _open(cid)
    couples = {couple["id"]: couple for couple in mirror_couples.summary(cid, groups).values()}
    assert _rules(cid) == [] and sorted((couple["payments"], couple["leaning"]) for couple in couples.values()) == [(4, False), (6, False)]


def _look_alikes(third=30, *, day=False):
    """Three books: one payment of the first looks like a receipt of the second, another like one of the third, and on demand two rows without a clock."""
    one, two = _strangers(20)
    three = _second_book(C, NAMES[C])
    pairs = [(one, A, X, three, C, Y, "2041-03-08 10:00:00", third, "95.00")]
    for payer, own, writes, payee, other, written, at, gap, amount in pairs:
        payer[-1:-1] = [_row(own, B, -1, at, amount, "", "SYN-U7", account=writes)]
        payee[-1:-1] = [_row(other, A, 1, str(datetime.fromisoformat(at) + timedelta(seconds=gap)), amount, "", "SYN-V7", account=written)]
        payer[-2][NAME] = payee[-2][NAME] = ""
    if day:
        for rows, own, sign, number in ((two, B, -1, "SYN-U8"), (three, C, 1, "SYN-V8")):
            rows[-1:-1] = [_row(own, A, sign, "2041-03-12", "170.00", "", number, account="")]
            rows[-2][NAME] = ""
    return one, two, three


def _page(client, cid, **params):
    response = client.get(f"/api/v1/cases/{cid}/mirror-look-alikes", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _none_of_them(client, cid, page, verdict="separate"):
    group = next(group for group in _open(cid) + _answered(cid, "separate") if group["group_key"] == page["items"][0]["group_key"])
    return client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": verdict, "scope": "look_alikes",
        "shown": page["shown"], "analysis_revision": analysis_snapshot.revision(cid)})


def test_the_list_of_the_case_is_answered_and_taken_back_in_one_step(client, make_case):
    cid = _case(client, make_case, *_look_alikes(day=True))
    page = _page(client, cid)
    assert _rules(cid) == [] and (page["questions"], page["sums"]) == (3, [{"currency": "CNY", "amount": "305.00"}])
    assert [item["payer"]["amount"] for item in page["items"]] == ["40.00", "95.00", "170.00"] and page["items"][1]["payee"]["account"] == C
    assert [item["payer"]["amount"] for item in _page(client, cid, offset=1, limit=1)["items"]] == ["95.00"]
    # Each stays a question of its own, and no couple asks about them.
    assert len(_open(cid)) == 3 and mirror_couples.summary(cid, _open(cid)) == {}
    assert _none_of_them(client, cid, page, "same").status_code == 422
    _none_of_them(client, cid, page).raise_for_status()
    assert _open(cid) == [] and _rules(cid) == [] and _page(client, cid)["questions"] == 0
    [group, *others] = _answered(cid, "separate")
    assert len(others) == 2 and mirror_couples.summary(cid, [group]) == {group["group_key"]: {"answered": 3, "whole_case": True}}
    _none_of_them(client, cid, page, "open").raise_for_status()
    assert _page(client, cid)["shown"] == page["shown"] and _answered(cid, "separate") == []


@pytest.mark.parametrize("change", ["an answer", "a file"])
def test_an_answer_about_a_list_that_changed_is_refused(client, make_case, change):
    books = _look_alikes()
    cid = _case(client, make_case, *(books if change == "an answer" else books[:2]))
    page = _page(client, cid)
    if change == "an answer":
        _answer(client, cid, "same", "group", next(group for group in _open(cid) if group["group_key"] == page["items"][1]["group_key"])).raise_for_status()
    else:
        register(client, cid, book("three.csv", books[2], head=HEAD))
    now = _page(client, cid)
    assert (page["questions"], now["questions"]) == ((2, 1) if change == "an answer" else (1, 2))
    # The revision is the present one: what the user saw decides.
    refused = _none_of_them(client, cid, page)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "mirror_look_alikes_changed"
    assert f"{now['questions']} 对" in refused.json()["error"]["message"] and "¥" + now["sums"][0]["amount"] in refused.json()["error"]["message"]
    assert _page(client, cid)["shown"] == now["shown"]


def test_the_pairs_of_the_list_count_as_open_and_survive_a_new_calculation_and_a_package(client, make_case, monkeypatch):
    from app import confirmed_totals
    from app.services.decisions import pair_group
    from test_mirror_pending_groups import export_import
    cid = _case(client, make_case, *_look_alikes())
    page, certain = _page(client, cid), confirmed_totals.Reading(cid)
    ids = [int(item[side]["id"]) for item in page["items"] for side in ("payer", "payee")]
    assert certain.state == "settled" and all(confirmed_totals.is_open(certain, one) for one in ids)
    monkeypatch.setattr(pair_group, "MODEL_PATH", "synthetic")
    assert pair_group.feed(cid) == []
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _page(client, cid)["shown"] == page["shown"]
    _, before = export_import(client, cid)
    assert (_page(client, before)["questions"], _page(client, before)["sums"]) == (2, page["sums"])
    _none_of_them(client, cid, page).raise_for_status()
    certain = confirmed_totals.Reading(cid)
    assert not any(confirmed_totals.is_open(certain, one) for one in ids)
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _page(client, cid)["questions"] == 0
    _, after = export_import(client, cid)
    assert _page(client, after)["questions"] == 0
    # Also there one step takes all of it back.
    _answer(client, after, "open", "look_alikes", _answered(after, "separate")[0]).raise_for_status()
    assert _page(client, after)["questions"] == 2


def _beside_the_books(paid, got, amount="77.00"):
    """The books of six days, and on a day of its own payments and receipts of one more amount, by their clocks."""
    one, two = _books()
    one[-1:-1] = [_row(A, B, -1, f"2041-03-20 {clock}", amount, "", f"SYN-EP{n}", account=X) for n, clock in enumerate(paid)]
    two[-1:-1] = [_row(B, A, 1, f"2041-03-20 {clock}", amount, "", f"SYN-ER{n}", account=Y) for n, clock in enumerate(got)]
    return one, two


def _of(cid, amount="77.00"):
    return [group for group in _open(cid) if group["facts"]["amount"] == amount]


def test_as_many_payments_as_receipts_are_in_the_answer_in_the_order_of_time(client, make_case):
    """Each receipt stands near two payments, so no pair is suggested for either; between these two books the order of time gives one for each."""
    cid = _case(client, make_case, *_beside_the_books(("10:00:00", "10:03:00"), ("10:01:30", "10:04:30")))
    [even], (rows, couple) = _of(cid), _asked(cid)
    assert len(even["member_ids"]) == 4 and even["facts"]["pair_count"] == 0
    assert rows == 16 and (couple["payments"], couple["uneven"], couple["unpaired"]) == (8, 0, 0) and couple["sums"][0]["amount"] == "499.00"
    _answer(client, cid, "same").raise_for_status()
    assert len(_rules(cid)) == 8 and _open(cid) == []
    clocks = {frozenset(str(row[side])[11:] for side in ("one", "two")) for row in db.q_raw("""select f.trade_time one,p.trade_time two from mirror_pairs m
        join flows f on f.id=m.flow_id join flows p on p.id=m.peer_id where m.case_id=? and f.amount=77 and m.flow_id<>m.peer_id""", [cid])}
    assert clocks == {frozenset(("10:00:00", "10:01:30")), frozenset(("10:03:00", "10:04:30"))}


def test_a_pair_told_apart_keeps_an_even_question_out_of_the_answer(client, make_case):
    cid = _case(client, make_case, *_beside_the_books(("10:00:00", "10:03:00"), ("10:01:30", "10:04:30")))
    [even] = _of(cid)
    first = [min(even[side], key=lambda one: db.q_raw("select trade_time t from flows where id=?", [int(one)])[0]["t"]) for side in ("payer_ids", "payee_ids")]
    _answer(client, cid, "separate", "pair", {**even, "member_ids": first}).raise_for_status()
    _, couple = _asked(cid)
    assert (couple["payments"], couple["uneven"], couple["unpaired"]) == (6, 0, 1)
    _answer(client, cid, "same").raise_for_status()
    assert len(_rules(cid)) == 6 and len(_of(cid)) == 1


def test_a_payment_whose_receipt_has_a_nearer_one_is_named_as_left_over_and_asked_after_two(client, make_case):
    cid = _case(client, make_case, *_beside_the_books(("10:00:00", "10:05:00"), ("10:00:40",)))
    [near], (_, couple) = _of(cid), _asked(cid)
    [late] = db.q_raw("select id from flows where case_id=? and trade_time='2041-03-20 10:05:00'", [cid])
    assert len(near["member_ids"]) == 2 and near["facts"]["beside"] == [late["id"]] and (couple["payments"], couple["beside"]) == (7, 1)
    _answer(client, cid, "separate").raise_for_status()
    [again] = _of(cid)
    assert str(late["id"]) in again["member_ids"] and db.q_raw("select 1 from mirror_decision_members where case_id=? and flow_id=?", [cid, late["id"]]) == []


def test_a_question_refused_for_a_disputed_card_is_in_neither_the_number_nor_the_answer(client, make_case, monkeypatch):
    cid = _case(client, make_case, *_books())
    disputed = mirror_couples.stated(next(iter(mirror_couples.questions(cid, {_open(cid)[0]["group_key"]}).values()))[0])
    monkeypatch.setattr(mirror_pairs, "refused_cards", lambda case_id, pairs: set(disputed) & set(pairs))
    _, couple = _asked(cid)
    assert (couple["questions"], couple["payments"], couple["disputed"]) == (6, 5, 1)
    _answer(client, cid, "same").raise_for_status()
    assert len(_rules(cid)) == 5 and len(_open(cid)) == 1
