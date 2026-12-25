"""Whose card an unknown card is, by every payment that names it (mirror_card_history). Every number is synthetic.

In each scene A pays card C, which nothing explains, and B's book has receipts from A."""
from datetime import datetime, timedelta

import pytest

from app import account_keys, analysis_snapshot, db, mirror_pairs
from test_cross_source_support import register
from test_mirror_pending_groups import export_import

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,币种,交易流水号"
SHOP = "7999999999990909"
START = datetime(2041, 3, 1, 9)


def _account(scene, at):
    return f"70000000{scene:04d}{at:04d}"


def _card(scene, at=0):
    return next(card for last in range(10) if account_keys.luhn(card := f"62220000{scene:04d}{at:03d}{last}"))


class Scene:
    """The books of one scene, each running from February to June."""

    def __init__(self, number):
        self.number, self.rows = number, []
        self.a, self.b, self.d, self.card = _account(number, 1), _account(number, 2), _account(number, 3), _card(number)
        self.book(self.a)
        self.book(self.b)

    def row(self, clock, own, other, flag, amount, name="", self_name=""):
        self.rows.append([clock.isoformat(" "), own, self_name, other, name, flag, f"{amount}.00", "CNY"])

    def book(self, own, start=datetime(2041, 2, 1), end=datetime(2041, 6, 1)):
        for clock in (start, end):
            self.row(clock, own, SHOP, "进", 1)

    def pay(self, day, amount, *, card=None, to=None, name="", got_name=""):
        """A pays the card; the book ``to`` (B unless told, nobody for "") has the receipt two seconds later."""
        clock = START + timedelta(days=day)
        self.row(clock, self.a, card or self.card, "出", amount, name)
        if to != "":
            self.row(clock + timedelta(seconds=2), to or self.b, self.a, "进", amount, "", got_name)


def _clean(scene):
    for n in range(8):
        scene.pay(5 * n, 311 + 17 * n)


def _few(scene):
    for n in range(3):
        scene.pay(5 * n, 311 + 17 * n)


def _mostly_not(scene):
    for n in range(40):
        scene.pay(n, 311 + 17 * n, to=None if n < 6 else "")


def _one_missing(scene):
    _clean(scene)
    scene.pay(41, 999, to="")


def _outside(scene):
    """Two payments before the statement of B begins."""
    _clean(scene)
    for n in (40, 45):
        scene.row(START - timedelta(days=n), scene.a, scene.card, "出", 500 + n)


def _one_amount(scene):
    for n in range(9):
        scene.pay(5 * n, 500)


def _two_books(scene):
    """Two people paid the same at once, one of them by a number A's book does not hold."""
    scene.book(scene.d)
    for n in range(8):
        scene.pay(5 * n, 311 + 17 * n)
        scene.row(START + timedelta(days=5 * n, seconds=3), scene.d, scene.a, "进", 311 + 17 * n)


def _two_books_but_once(scene):
    """As before, but one month the second was paid otherwise: too little to tell the two."""
    _two_books(scene)
    scene.pay(43, 777)


def _shared(scene):
    """One card of two accounts: some payments reach the one book, some the other."""
    scene.book(scene.d)
    for n in range(12):
        scene.pay(5 * n, 311 + 17 * n, to=scene.b if n % 2 else scene.d)


def _once_elsewhere(scene):
    _clean(scene)
    scene.book(scene.d)
    scene.pay(42, 888, to=scene.d)


def _batch(scene):
    """Each payment is one of two of the amount at the moment: which receipt is whose nobody can say."""
    _clean(scene)
    for n in range(8):
        scene.row(START + timedelta(days=5 * n, seconds=1), scene.a, _card(scene.number, 7), "出", 311 + 17 * n)


def _busy(scene):
    """B takes these round amounts all day long."""
    for n in range(5):
        scene.pay(5 * n, 100 * (n + 1))
        for at in range(-12, 13):
            if at:
                scene.row(START + timedelta(days=5 * n, minutes=4 * at), scene.b, SHOP, "进", 100 * (n + 1))


def _another_name(scene):
    for n in range(8):
        scene.pay(5 * n, 311 + 17 * n, name="张三丰", got_name="李小龙")


def _replaced(scene):
    """The card was replaced by a new one."""
    for n in range(16):
        scene.pay(3 * n, 311 + 17 * n, card=_card(scene.number, n // 8))


SCENES = {
    # (pairs folded, payments that wait, whether they ask about the card)
    _clean: (8, 0, False), _few: (0, 3, False), _mostly_not: (0, 6, False), _one_missing: (0, 8, True), _outside: (8, 0, False),
    _one_amount: (0, 9, False), _two_books: (0, 8, False), _two_books_but_once: (0, 9, False), _shared: (0, 12, False),
    _once_elsewhere: (0, 9, False), _batch: (0, 16, False), _busy: (0, 5, False), _another_name: (0, 0, False), _replaced: (16, 0, False),
}


def _file(name, scenes):
    rows = [row for scene in scenes for row in scene.rows]
    return name, "\n".join([HEAD, *(",".join([*row, f"SYN{at:06d}"]) for at, row in enumerate(sorted(rows, key=lambda row: (row[1], row[0])))), ""]).encode()


def _state(cid, scene):
    """(pairs folded, payments of A that wait, whether any asks about the card)."""
    folds = db.q_raw("""select count(*) n from mirror_pairs p join flows f on f.id=p.kept_id
        where p.case_id=? and p.flow_id<>p.kept_id and f.payer_account=? and p.rule in ('card','decided_same')""", [cid, scene.a])[0]["n"]
    waits = db.q_raw("""select count(distinct f.id) n,coalesce(bool_or(contains(g.facts_json,'card_question')),false) asks from mirror_groups g
        join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key join flows f on f.id=m.flow_id
        where g.case_id=? and g.verdict is null and f.self_account=? and f.payer_account=?""", [cid, scene.a, scene.a])[0]
    return folds, waits["n"], waits["asks"]


def test_a_card_is_the_books_where_every_payment_of_enough_amounts_shows_it(client, make_case):
    cid, scenes = make_case("SYN card history"), []
    for number, build in enumerate(SCENES, 1):
        scenes.append(scene := Scene(number))
        build(scene)
    register(client, cid, _file("流水.csv", scenes), timeout=200)
    assert {build.__name__: _state(cid, scene) for build, scene in zip(SCENES, scenes)} == {
        build.__name__: after for build, after in SCENES.items()}


def test_one_answer_settles_the_card_and_a_restored_case_reads_it_alike(client, make_case):
    cid, scene = make_case("SYN card question"), Scene(1)
    _one_missing(scene)
    register(client, cid, _file("流水.csv", [scene]), timeout=200)
    assert _state(cid, scene) == (0, 8, True)
    [group] = db.q_raw("select group_key from mirror_groups where case_id=? order by group_key limit 1", [cid])
    ids = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_group_members where case_id=? and group_key=?", [cid, group["group_key"]])]
    mirror_pairs.decide(cid, group["group_key"], ids, "same", analysis_snapshot.revision(cid))
    assert _state(cid, scene) == (8, 0, False)
    _, restored = export_import(client, cid)
    assert _state(restored, scene) == (8, 0, False)


@pytest.mark.parametrize("late_first", [False, True])
def test_a_later_file_that_contradicts_it_reopens_the_pairs_in_any_order(client, make_case, late_first):
    cid, scene, other = make_case("SYN card history withdrawn"), Scene(1), Scene(1)
    _clean(scene)
    # One more payment to the card, which another book received.
    other.rows = []
    other.book(other.d)
    other.pay(42, 888, to=other.d)
    files = [_file("甲.csv", [scene]), _file("乙.csv", [other])]
    for file in reversed(files) if late_first else files:
        before = _state(cid, scene)
        register(client, cid, file, timeout=200)
    assert _state(cid, scene) == (0, 9, False)
    assert before == ((0, 1, False) if late_first else (8, 0, False))
