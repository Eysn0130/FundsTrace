"""A balance that stays the same while money moves is no balance (ruling of 2026-12-30): beside another file's balance it
reads like an empty cell. Synthetic files only."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity, db
from app.services import import_posting_overlap as overlap, import_reprints, upgrade_reread
from test_mirror_pending_groups import export_import
from test_near_times import account, bring_in, brought, counted, zipped

HEAD = "本方账号,本方户名,交易时间,支出金额,收入金额,账户余额,对方户名,对方账号,摘要,交易流水号"
SECOND, ROWS, COMPANY = "%Y-%m-%d %H:%M:%S", 6, "财付通支付科技有限公司"
# What the second file writes otherwise, and whether an empty balance column leaves the couple one payment, two, or asked.
ONE, TWO, ASKED = (ROWS, 0), (2 * ROWS, 0), (2 * ROWS, ROWS)
FORMS = {"nothing": ({}, ONE), "no party": ({"who": ("", "")}, ONE), "one number": ({"numbers": (1, 1)}, ONE),
         "a number in one": ({"numbers": (0, 1)}, ASKED), "a number in the other": ({"numbers": (1, 0)}, ASKED),
         "two numbers": ({"numbers": (1, 2)}, TWO), "another summary": ({"text": "工资"}, ASKED),
         "another party": ({"who": ("虚构丙", "")}, ASKED), "a payment company": ({"who": (COMPANY, "")}, ASKED),
         "the minute alone": ({"form": "%Y-%m-%d %H:%M"}, ASKED), "the day alone": ({"form": "%Y-%m-%d"}, ASKED),
         "forty seconds later": ({"later": 40}, ASKED)}


def _text(own, index, form, second, held):
    left, lines = Decimal(50000 + 50 * index), [HEAD]
    for place in range(ROWS):
        amount, into = Decimal(f"{100 + 7 * place + 100 * index}.13"), place % 3 == 2
        left += amount if into else -amount
        at = datetime(2025, 3, 1, 9, 30, 5) + timedelta(minutes=17 * index, days=place, seconds=form.get("later", 0) if second else 0)
        who = (form.get("who") if second else None) or (f"虚构乙{index}之{place}", f"60009900000{index:04d}{place:02d}")
        if second and form.get("who") == ("", ""):
            who = "", ""
        number = ("", f"2025{index:04d}77{place:03d}09135", f"2025{index:04d}44{place:03d}05821")[form.get("numbers", (0, 0))[second]]
        lines.append(",".join([own, "虚构甲", at.strftime(form.get("form", SECOND) if second else SECOND), *(("", str(amount)) if into else (str(amount), "")),
                               str(left) if held == "moves" else held, *who, form.get("text", "转账") if second else "转账", number]))
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("way", ["still later", "still first", "one archive"])
def test_a_balance_that_never_moves_reads_like_an_empty_cell(client, database, make_case, way):
    cells = [(name, held) for name in FORMS for held in ("", "5000.00", "0.00")]
    owns, files = {cell: account(index) for index, cell in enumerate(cells)}, ({}, {})
    for index, (cell, own) in enumerate(owns.items()):
        files[0][own], files[1][own] = (_text(own, index, FORMS[cell[0]][0], second, held) for second, held in enumerate(("moves", cell[1])))
    case, expected = make_case(way), {cell: FORMS[cell[0]][1] for cell in cells}
    if way == "one archive":
        bring_in(client, case, "all.zip", zipped(**{f"{own}-{turn}.csv": text for turn, texts in enumerate(files) for own, text in texts.items()}))
        account_identity.ensure_all()
        assert account_identity.wait_idle(120)
    else:
        brought(client, case, *files[::1 if way == "still later" else -1])

    def state(held):
        found = counted(held)
        return {cell: found[own] for cell, own in owns.items()}

    assert state(case) == expected
    _, reopened = export_import(client, case)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and state(reopened) == expected
    with db._lock:
        db._con.close()
        db._con = None
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and state(case) == expected


def _lines(own, *rows):
    """``(day, amount, balance)``; an amount below zero is paid."""
    return "\n".join([HEAD, *(",".join([own, "虚构甲", f"2025-03-{day:02d} 10:{int(own[-2:]) % 60:02d}:0{day}", *(("", amount) if amount[0] != "-" else (amount[1:], "")),
                                        held, f"虚构乙{own[-2:]}{day}", f"6000990000000{own[-2:]}{day:02d}", "转账", ""]) for day, amount, held in rows)]) + "\n"


FULL = [(1, "-100.13", "4899.87"), (2, "-70.02", "4829.85"), (3, "-60.05", "4769.80"), (4, "30.01", "4799.81")]
BESIDE = {
    # One row says nothing of the column: two balances are two payments, as before.
    "one row": ([FULL[0]], [(1, "-100.13", "5000.00")], (2, 0)),
    # The amount came back, and the balance with it.
    "it moves and returns": ([(1, "-100.13", "4899.87"), (2, "100.13", "5000.00"), (3, "-100.13", "4899.87")],
                             [(1, "-100.13", "4899.87"), (2, "100.13", "5000.00"), (3, "-100.13", "4899.87")], (3, 0)),
    # The row between two equal balances has none: it may have brought the balance back.
    "a row between without one": ([(1, "-100.13", "7000.00"), (2, "50.00", ""), (3, "-50.00", "7000.00")],
                                  [(1, "-100.13", "5000.00"), (2, "50.00", ""), (3, "-50.00", "5000.00")], (5, 0)),
    # Only receipts are listed, and the account is emptied after each: the balance is true, and equal in both.
    "receipts of an emptied account": ([(1, "100.13", "100.13"), (2, "-100.13", "0.00"), (3, "100.13", "100.13")],
                                       [(1, "100.13", "100.13"), (3, "100.13", "100.13")], (3, 0)),
    "the last balance of the day on its last row": ([*FULL], [(1, "-100.13", "4899.87"), (2, "-70.02", ""), (3, "-60.05", ""), (4, "30.01", "4799.81")], (4, 0)),
}


@pytest.mark.parametrize("order", [1, -1])
def test_a_balance_that_may_be_one_still_tells(client, make_case, order):
    case, owns = make_case("near"), {name: account(index) for index, name in enumerate(BESIDE)}
    brought(client, case, *({owns[name]: _lines(owns[name], *form[at]) for name, form in BESIDE.items()} for at in (0, 1)[::order]))
    assert counted(case) == {owns[name]: form[2] for name, form in BESIDE.items()}


@pytest.mark.parametrize("turns", [(0, 1, 2), (1, 0, 2), (1, 2, 0), (2, 1, 0)], ids=str)
def test_a_row_a_still_file_adds_alone_is_known_by_the_rest_of_its_file(client, make_case, turns):
    """The file adds one payment to a book it otherwise repeats; a third file states that payment with its balance."""
    case, own = make_case("third"), account(1)
    files = _lines(own, *FULL[:3]), _lines(own, *((day, amount, "5000.00") for day, amount, _ in FULL)), _lines(own, *FULL[2:])
    brought(client, case, *({own: files[at]} for at in turns))
    assert counted(case) == {own: (4, 0)}


@pytest.mark.parametrize("order", [1, -1])
def test_a_case_of_the_former_version_is_read_again(client, make_case, monkeypatch, order):
    """Every payment counted twice without a word; the update counts it once by itself."""
    case, own = make_case("former"), account(1)
    with monkeypatch.context() as earlier:
        earlier.setattr(import_reprints, "_stand_still", lambda rows: set())
        earlier.setattr(overlap, "POSTING_IDENTITY_VERSION", 20)
        earlier.setattr(overlap, "POSTING_IDENTITY_READING", f"posting-identity-v20+{overlap.SOURCE_REFERENCE_POLICY}")
        brought(client, case, *({own: _text(own, 1, {}, second, held)} for second, held in ((0, "moves"), (1, "5000.00"))[::order]))
        assert counted(case) == {own: (2 * ROWS, 0)}
    db.x("update case_rereads set generation=1 where case_id=?", [case])
    assert upgrade_reread.run_pending()["reread"] == 1
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and counted(case) == {own: ONE}


@pytest.mark.parametrize("nobody", [True, False], ids=["names nobody", "names the shop"])
@pytest.mark.parametrize("turns", [(0, 1, 2), (1, 0, 2), (0, 2, 1), (2, 1, 0)], ids=str)
def test_three_files_of_which_one_writes_no_moving_balance_and_one_none(client, make_case, turns, nobody):
    """The first names the payment company of two payments, the second writes one balance on every row, the third none."""
    case, owns = make_case("three"), {held: account(index) for index, held in enumerate(("0.00", "5000.00"))}

    def text(own, index, turn, held):
        lines = _text(own, index, {}, 0, held).splitlines()
        for place in (1, 4):
            cells = lines[1 + place].split(",")
            if turn == 0 or turn == 1 and nobody:
                cells[6:8] = (COMPANY, "") if turn == 0 else ("", "")
            lines[1 + place] = ",".join(cells)
        return "\n".join(lines) + "\n"

    brought(client, case, *({own: text(own, index, turn, ("moves", held, "")[turn]) for index, (held, own) in enumerate(owns.items())} for turn in turns))
    found = counted(case)
    # Without a balance that tells, the company's payment and the shop's may be two: whatever counts beside the first is asked.
    assert found.keys() == set(owns.values()) and all(ROWS <= count <= ROWS + asked for count, asked in found.values()), found


EXCERPTS = {
    # An account whose money passes through: its receipts alone show one balance, and it is true. Another file has other ones.
    "receipts of an account the money passes through": ([(1, "100.00", "100.00"), (3, "100.00", "100.00")], [(1, "100.00", "200.00"), (4, "100.00", "200.00")], 4, 1),
    "with a third receipt": ([(1, "100.00", "100.00"), (3, "100.00", "100.00"), (5, "100.00", "100.00")], [(1, "100.00", "200.00"), (4, "100.00", "200.00")], 5, 1),
    "payments that empty the account": ([(1, "-100.00", "0.00"), (3, "-100.00", "0.00")], [(1, "-100.00", "60.00"), (4, "-100.00", "70.00")], 4, 1),
    # The two files share one day alone: one equal payment on it is no agreement.
    "one shared day": ([(1, "100.00", "100.00"), (3, "100.00", "100.00")], [(3, "100.00", "200.00"), (4, "100.00", "200.00")], 4, 1),
    "the same payments": ([(1, "-100.00", "0.00"), (3, "-100.00", "0.00")], [(1, "-100.00", "300.00"), (3, "-100.00", "200.00")], 2, 0),
}


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("together", [False, True], ids=["two imports", "one archive"])
def test_an_excerpt_that_shows_one_balance_keeps_its_own_payments(client, make_case, order, together):
    """Review of 2027-01-02: a receipt of 100.00 was dropped without a question."""
    case, owns = make_case("excerpt"), {name: account(index) for index, name in enumerate(EXCERPTS)}
    files = [{owns[name]: _lines(owns[name], *form[at]) for name, form in EXCERPTS.items()} for at in (0, 1)[::order]]
    if together:
        bring_in(client, case, "all.zip", zipped(**{f"{own}-{turn}.csv": text for turn, texts in enumerate(files) for own, text in texts.items()}))
        account_identity.ensure_all()
        assert account_identity.wait_idle(120)
    else:
        brought(client, case, *files)
    assert counted(case) == {owns[name]: form[2:] for name, form in EXCERPTS.items()}
