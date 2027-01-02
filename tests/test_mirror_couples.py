"""Two books that hold the same transfers, where neither names the other in a way the case can explain: both count, all of it is asked, nothing folds."""
from datetime import datetime, timedelta

import pytest

from app import analysis_snapshot, confirmed_totals, db, mirror_pairs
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


def _silent(rows, number):
    for row in rows:
        if row[3] == number:
            row[3] = ""
    return rows


def _second_book(account, holder):
    rows = [_row(OTHER, C, 1, "2041-03-01 07:00:00", "900.00", "900.00", "SYN-D0"), _row(OTHER, C, -1, "2041-03-29 07:00:00", "9.00", "891.00", "SYN-D1")]
    for row in rows:
        row[1], row[2] = account, holder
    return rows


def _open(cid):
    ids = [row["flow_id"] for row in db.q_raw("select m.flow_id from mirror_group_members m join mirror_groups g using(case_id,group_key) where case_id=? and g.verdict is null", [cid])]
    return [group for group in mirror_pairs.groups_for_rows(cid, ids) if group["verdict"] is None]


def _waiting(cid):
    return sum(len(group["member_ids"]) for group in _open(cid))


def _counted(cid):
    """Rows that count: each but the other side of a pair folded into one payment."""
    folded = db.q_raw("select count(*) n from fact_fold_members where case_id=? and flow_id<>kept_id", [cid])[0]["n"]
    return db.q_raw("select count(*) n from effective_flows where case_id=?", [cid])[0]["n"] - folded


@pytest.mark.parametrize("order", [1, -1], ids=["payer-first", "receiver-first"])
def test_six_transfers_three_seconds_apart_count_on_both_sides_and_are_asked(client, make_case, order):
    one, two = _books(names=("", ""))[::order]
    cid = make_case("SYN two books in either order")
    for name, rows in (("first.csv", one), ("second.csv", two)):
        register(client, cid, book(name, rows, head=HEAD))
    groups, certain = _open(cid), confirmed_totals.Reading(cid)
    assert _rules(cid) == [] and _counted(cid) == 16
    assert sorted((len(group["member_ids"]), group["facts"]["amount"]) for group in groups) == sorted((2, f"{40 + 7 * n}.00") for n in range(6))
    assert certain.state == "settled" and all(confirmed_totals.is_open(certain, int(one)) for group in groups for one in group["member_ids"])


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
def test_nothing_between_the_two_books_stays_silent(client, make_case, form):
    cid, count = _case(client, make_case, *FORMS[form]()), 12 if form == "one-sum-twice-a-day" else 6
    assert _rules(cid) == [] and _waiting(cid) == 2 * count and _counted(cid) == 2 * count + 4


@pytest.mark.parametrize("verdict,count", [("same", 15), ("separate", 16)])
def test_each_is_answered_and_taken_back(client, make_case, verdict, count):
    cid = _case(client, make_case, *_books())
    group = _open(cid)[0]

    def answer(said, members):
        client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": members["group_key"], "member_ids": members["member_ids"], "verdict": said,
            "analysis_revision": analysis_snapshot.revision(cid)}).raise_for_status()
    answer(verdict, group)
    assert _counted(cid) == count and _waiting(cid) == 10
    [answered] = mirror_pairs.fact_groups(cid, list(map(int, group["member_ids"])))
    answer("open", answered)
    assert _counted(cid) == 16 and _waiting(cid) == 12


def test_the_question_comes_and_goes_with_a_file(client, make_case):
    one, two = _books()
    cid = make_case("SYN second book comes and goes")
    register(client, cid, book("one.csv", one, head=HEAD))
    assert _waiting(cid) == 0
    batch = register(client, cid, book("two.csv", two, head=HEAD))["batch_id"]
    assert _waiting(cid) == 12
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert _waiting(cid) == 0 and _counted(cid) == len(one)


def test_two_payments_and_one_receipt_are_one_open_question(client, make_case):
    one, two = _books()
    one[-1:-1] = [_row(A, B, -1, "2041-03-20 10:00:00", "77.00", "", "SYN-LONE", account=X)]
    one[-1:-1] = [_row(A, B, -1, f"2041-03-21 10:0{n}:00", "88.00", "", f"SYN-TW{n}", account=X) for n in range(2)]
    two[-1:-1] = [_row(B, A, 1, "2041-03-21 10:00:30", "88.00", "", "SYN-TWR", account=Y)]
    cid = _case(client, make_case, one, two)
    assert _rules(cid) == [] and sorted(len(group["member_ids"]) for group in _open(cid)) == [2] * 6 + [3]


@pytest.mark.parametrize("minutes,rows", [(8, 14)])
def test_of_books_with_a_relation_what_fits_within_ten_minutes_waits(client, make_case, minutes, rows):
    one, two = _books()
    one[-1:-1] = [_row(A, B, -1, "2041-03-20 10:00:00", "77.00", "", "SYN-FAR", account=X)]
    two[-1:-1] = [_row(B, OTHER, 1, f"2041-03-20 10:{minutes:02d}:00", "77.00", "", "SYN-FAR2", account="")]
    two[-2][NAME] = ""
    assert _waiting(_case(client, make_case, one, two)) == rows


@pytest.mark.parametrize("change,rows", [
    # Below the limits a name or one bank number still speaks for the two, and so do two pairs within a minute; one does not.
    ({"days": 2}, 4), ({"days": 2, "names": ("", ""), "serials": ("7390T41", "7390T41")}, 4), ({"days": 2, "names": ("", "")}, 0),
    ({"days": 2, "names": ("", ""), "later": "00"}, 4), ({"amounts": [50] * 6, "names": ("", "")}, 0), ({"days": 1, "names": ("", ""), "later": "09"}, 0),
    # Another person's name beside a number, the other side naming nobody here.
    ({"names": ("欧阳戊己", NAMES[A])}, 0),
], ids=["two-days", "one-bank-number", "two-days-no-name", "two-days-same-second", "one-amount", "one-day-nine-seconds", "another-name"])
def test_what_makes_a_couple(client, make_case, change, rows):
    cid = _case(client, make_case, *_books(**change))
    assert _rules(cid) == [] and _waiting(cid) == rows


def test_a_payment_to_somebody_else_is_not_asked_about(client, make_case):
    one, two = _books()
    one[-1:-1] = [_row(A, C, -1, "2041-03-20 10:00:00", "77.00", "", "SYN-T1")]
    two[-1:-1] = [_row(B, OTHER, 1, "2041-03-20 10:00:10", "77.00", "", "SYN-T2", account="")]
    two[-2][NAME] = ""
    cid = _case(client, make_case, one, two, _second_book(C, NAMES[C]))
    assert _waiting(cid) == 12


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
    ((0,), {}, 2), ((3,), {}, 0), ((3,), {"ours": "", "theirs": ""}, 2), ((3,), {"ours": ""}, 2), ((9,), {"ours": ""}, 2), ((11,), {"theirs": ""}, 0), ((-2,), {}, 0),
    # A single pair further apart most often only happens to look alike, and is not asked about.
    ((4,), {}, 0), ((61,), {}, 0),
    # Two within a minute are a relation where neither writes a number; two numbers nobody knows meet so by chance.
    ((40, 50), {}, 0), ((40, 50), {"ours": "", "theirs": ""}, 4), ((40, 50, 500), {"ours": "", "theirs": ""}, 4), ((40, 500), {}, 0), ((3,), {"names": ("欧阳戊己", "")}, 0),
], ids=["same-second", "three-seconds", "nobody-named", "one-number", "one-number-nine-seconds", "one-number-eleven", "receipt-first", "four-seconds", "over-a-minute", "two-numbers", "two", "two-and-one-further-off", "two-too-far", "somebody-else"])
def test_books_with_nothing_but_an_amount_and_a_time_in_common(client, make_case, gaps, more, rows):
    cid = _case(client, make_case, *_strangers(*gaps, **more))
    assert _rules(cid) == [] and _waiting(cid) == rows and {group["score_same"] for group in _open(cid)} <= {50}


@pytest.mark.parametrize("gap", [4, 30, 59])
@pytest.mark.parametrize("link", [{"theirs": A}, {"ours": B}, {"names": (NAMES[B], "")}, {"names": ("", NAMES[A])}],
                         ids=["receipt-names-the-book", "payment-names-the-book", "payment-names-the-holder", "receipt-names-the-holder"])
def test_one_pair_within_a_minute_is_asked_where_anything_links_the_books(client, make_case, link, gap):
    """One transfer alone. What one row writes of the other book links the two: it is asked, never counted twice in silence."""
    cid = _case(client, make_case, *_strangers(gap, **link))
    assert _rules(cid) == [] and _waiting(cid) == 2


@pytest.mark.parametrize("gap", [4, 30, 59])
def test_one_pair_of_books_nothing_links_stays_silent(client, make_case, gap):
    cid = _case(client, make_case, *_strangers(gap))
    assert _rules(cid) == [] and _waiting(cid) == 0


def test_one_pair_that_writes_the_day_alone_stays_silent_where_nothing_links_the_books(client, make_case):
    """Two days written without a clock are no two rows at one second."""
    one, two = _strangers(0)
    for rows in (one, two):
        rows[-2][0] = rows[-2][0][:10]
    cid = _case(client, make_case, one, two)
    assert _rules(cid) == [] and _waiting(cid) == 0
