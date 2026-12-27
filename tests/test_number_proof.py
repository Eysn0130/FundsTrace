"""A number no book bears is another number of one book only where the payments leave no other reading. Synthetic numbers."""
import pytest

from app import db, number_proof
from test_mirror_cards import A, B, CA, CB, D, SHOP, _book, _case, _holders

E, F = "7000000000000404", "7000000000000505"
N = "6222000099990003"
# (writing book, clock, amount) of the payments that write N; each has its receipt in B two seconds later.
PAYMENTS = [(A, "2041-03-01 10:00:00", "300.00"), (E, "2041-03-02 11:00:00", "410.00"), (A, "2041-03-03 12:00:00", "520.00"),
            (E, "2041-03-04 13:00:00", "630.00")]


def _members(payments=PAYMENTS, *, into=B, extra=(), writes=N):
    """The books of A and E that write N, and the receipts in ``into``; ``extra``: {book: more moves}."""
    moves = {A: [], E: [], into: []}
    for book, clock, amount in payments:
        moves.setdefault(book, []).append((clock, "出", writes, amount))
        moves[into].append((clock[:-1] + "2", "进", book, amount))
    for book, more in dict(extra).items():
        moves.setdefault(book, []).extend(more)
    return [_book(book, "", *sorted(rows)) for book, rows in moves.items()]


def _answer(cid, number=N, book=B):
    return number_proof.prove(cid, number, book)


def _near(client, make_case, members, book=B, number=N):
    return _answer(_case(client, make_case, *members), number, book)


def test_the_payments_of_two_books_on_several_days_prove_the_number(client, make_case):
    cid = _case(client, make_case, *_members())
    answer = _answer(cid)
    assert (answer.proved, answer.reason, len(answer.payments)) == (True, number_proof.RULE, len(PAYMENTS))
    rows = {row["id"]: row for row in db.q_raw("select id,self_account,amount,payee_account from flows where case_id=?", [cid])}
    for payment, receipt in answer.payments:
        assert rows[payment]["payee_account"] == N and rows[receipt]["self_account"] == B and rows[payment]["amount"] == rows[receipt]["amount"]


def test_the_number_may_be_paid_from(client, make_case):
    """The rows that write it may be receipts: the other book then holds the payments."""
    moves = {A: [], E: [], B: []}
    for book, clock, amount in PAYMENTS:
        moves[book].append((clock[:-1] + "2", "进", N, amount))
        moves[B].append((clock, "出", book, amount))
    cid = _case(client, make_case, *(_book(book, "", *rows) for book, rows in moves.items()))
    answer = _answer(cid)
    owns = {row["id"]: row["self_account"] for row in db.q_raw("select id,self_account from flows where case_id=?", [cid])}
    assert answer.proved and {owns[payment] for payment, _ in answer.payments} == {B}


def test_a_row_without_a_counterpart_says_nothing_against(client, make_case):
    members = _members(extra={A: [("2041-03-09 10:00:00", "出", N, "777.00")]})
    assert _near(client, make_case, members).proved


@pytest.mark.parametrize("payments,reason", [
    # One book alone writes the number, however often.
    ([(A, clock, amount) for _, clock, amount in PAYMENTS], "few_books"),
    # Two days.
    ([(book, clock.replace("-03-03", "-03-01").replace("-03-04", "-03-02"), amount) for book, clock, amount in PAYMENTS], "few_days"),
    # Two amounts.
    ([(book, clock, "300.00" if at % 2 else "400.00") for at, (book, clock, _) in enumerate(PAYMENTS)], "few_amounts"),
])
def test_too_little_leaves_it_open(client, make_case, payments, reason):
    assert _near(client, make_case, _members(payments)) == (False, reason, (), ())


@pytest.mark.parametrize("extra", [
    {A: [("2041-03-09 10:00:00", "出", N, "777.00")], D: [("2041-03-09 10:00:02", "进", A, "777.00")]},
    {D: [("2041-03-01 10:00:05", "进", A, "300.00")]},
])
def test_a_second_book_with_one_fitting_receipt_leaves_it_open(client, make_case, extra):
    """A number money is collected under: another book answers for one payment, alone or beside the first."""
    cid = _case(client, make_case, *_members(extra=extra))
    assert {_answer(cid, book=book).reason for book in (B, D)} == {"another_book"}


def test_a_payment_with_two_receipts_is_not_counted(client, make_case):
    members = _members(PAYMENTS[:3], extra={B: [("2041-03-03 12:00:07", "进", A, "520.00")]})
    assert _near(client, make_case, members).reason == "few_days"


@pytest.mark.parametrize("extra", [
    # A second payment names B outright, a number the case does not know, or nobody.
    {A: [("2041-03-03 12:00:01", "出", B, "520.00")]}, {A: [("2041-03-03 12:00:01", "出", "6222000099990015", "520.00")]},
    {A: [("2041-03-03 12:00:01", "出", "", "520.00")]},
    # A second receipt names nobody.
    {B: [("2041-03-03 12:00:07", "进", "", "520.00")]},
])
def test_a_payment_another_row_may_belong_to_is_not_counted(client, make_case, extra):
    assert _near(client, make_case, _members(PAYMENTS[:3], extra=extra)) == (False, "few_days", (), ())


def test_a_second_payment_to_somebody_else_takes_nothing_away(client, make_case):
    extra = {A: [("2041-03-03 12:00:01", "出", D, "520.00")], D: [("2041-03-20 09:00:00", "进", SHOP, "5.00")]}
    assert _near(client, make_case, _members(PAYMENTS[:3], extra=extra)).proved


def test_a_receipt_that_names_nobody_proves_nothing(client, make_case):
    members = [_book(A, "", *((c, "出", N, a) for b, c, a in PAYMENTS if b == A)), _book(E, "", *((c, "出", N, a) for b, c, a in PAYMENTS if b == E)),
               _book(B, "", *((c[:-1] + "2", "进", "", a) for _, c, a in PAYMENTS))]
    assert _near(client, make_case, members).reason == "no_receipt"


@pytest.mark.parametrize("more", [
    # The account table gives the number to somebody else; to an account with no book here.
    [_holders((D, N, "合成丁"))], [_holders((F, N, "合成戊"))],
    # A book prints it as its own card; it is a book's own number.
    [_book(D, N, ("2041-03-20 09:00:00", "进", SHOP, "5.00"))], [_book(N, "", ("2041-03-20 09:00:00", "进", SHOP, "5.00"))],
])
def test_a_number_the_case_knows_is_never_given_to_another_book(client, make_case, more):
    assert _near(client, make_case, [*_members(), *more]).reason == "number_known"


def test_two_people_are_not_one_holder(client, make_case):
    members = _members()
    named = [_book(B, "", *((c[:-1] + "2", "进", b, a) for b, c, a in PAYMENTS)), _holders((B, "", "合成乙"), (A, CA, "合成甲"))]
    paid = _book(A, "", *((c, "出", N, a, {"对手户名": "张三丰"}) for b, c, a in PAYMENTS if b == A))
    rest = [member for member in members if A[-3:] not in member[0] and B[-3:] not in member[0]]
    assert _near(client, make_case, [paid, *rest, *named]).reason == "contradicted"


@pytest.mark.parametrize("number", ["", "6222****0007", "0000000000000000", "1234567"])
def test_a_number_that_identifies_nobody_is_refused(client, make_case, number):
    assert _near(client, make_case, _members(), number=number).reason == "number_unusable"


def test_a_book_the_case_has_not_is_refused(client, make_case):
    assert _near(client, make_case, _members(), book=F).reason == "book_unknown"


def test_the_survey_lists_every_book_that_may_be_meant(client, make_case):
    cid = _case(client, make_case, *_members(extra={D: [("2041-03-01 10:00:05", "进", A, "300.00")]}))
    found = number_proof.Case(cid).survey()
    assert set(found) == {N} and set(found[N]) == {B, D}
    assert found[N][B] == {"pairs": 4, "free": 3, "days": 4, "amounts": 4, "writing_books": 2}


def test_proving_stores_nothing(client, make_case):
    cid = _case(client, make_case, *_members())
    tables = [row["table_name"] for row in db.q_raw("select table_name from duckdb_tables() where not temporary")]
    state = lambda: {name: db.q_raw(f'select count(*) n from "{name}"')[0]["n"] for name in tables}
    before = state()
    _answer(cid)
    assert state() == before


def test_a_payment_by_day_alone_beside_each_leaves_no_pair_free(client, make_case):
    extra = {}
    for book, clock, amount in PAYMENTS:
        extra.setdefault(book, []).append((clock[:10], "出", "", amount))
    assert _near(client, make_case, _members(extra=extra)) == (False, "no_free_pair", (), ())


@pytest.mark.parametrize("account", ["110000000000303", "110000000000777"], ids=["a book here", "no book here"])
def test_a_number_written_with_another_account_is_known(client, make_case, account):
    """The payment writes the number as a card and an account beside it."""
    from test_counterparty_copies import CARD_HEAD, carried, load
    paid, book, rest = "110000000000101", "110000000000202", ("2041-02-01 10:00:00", "110000000000909", "", "1.00", "收")
    cid = int(make_case("SYN"))
    for own, row in ((paid, ("2041-03-01 10:00:00", account, N, "300.00", "支")), (book, ("2041-03-01 10:00:02", paid, "", "300.00", "收")),
                     ("110000000000303", ("2041-04-01 10:00:00", "110000000000909", "", "1.00", "收"))):
        load(client, cid, carried("csv", [(CARD_HEAD, [[clock, own, to, card, "", money, way, "CNY", f"S{own[-3:]}{at}", ""]
                                                       for at, (clock, to, card, money, way) in enumerate((rest, row))])])[0])
    assert _answer(cid, book=book).reason in {"number_known", "no_receipt"}
