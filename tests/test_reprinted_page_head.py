"""A page that begins, under its own repeated header, with the last rows of the page before. Where the running balance
proves that the account moved once they count once; where it does not both count, one question for the page (coordinator rulings of
2026-12-29). Synthetic files only."""
from datetime import timedelta

import pytest

from app import account_identity, confirmed_totals, db
from app.services import import_posting_overlap as overlap, import_reprints, upgrade_reread
from test_mirror_pending_groups import export_import
from test_near_times import DAY, account, brought, payment
from test_unproved_copies import HEAD, answer, lines, questions

PEERS = "6000990000000000{:03}"


def statement(index, count=8, at=DAY):
    """Payments and receipts one after another, each with a party, an amount and a second of its own."""
    rows, held = [], 90_000 + 700 * index
    for turn in range(count):
        amount = 700 + 13 * turn + 200 * index
        held += amount if turn % 3 == 2 else -amount
        rows.append(payment(at + timedelta(days=turn, hours=turn % 7, seconds=11 * turn), amount, held, "", PEERS.format(turn + 100), "贷" if turn % 3 == 2 else "借"))
    return rows


def dated(rows):
    return [{**row, "at": row["at"].date()} for row in rows]


def moved(rows, by):
    return [{**row, "balance": row["balance"] + by} for row in rows]


def returned(row, **after):
    return {**row, "side": "贷", "balance": row["balance"] + row["amount"], "at": row["at"] + timedelta(**after)}


def forms(index=0):
    """``{name: (pages, what the balance column says, payments counted, questions, rows one answer decides)}``."""
    rows = statement(index)
    pages = [rows[:5], rows[3:]]
    paid = statement(index, 5)  # The fifth is a payment.
    here, later = ([*paid, returned(paid[-1], **after)] for after in ({}, {"seconds": 9}))
    on = moved(statement(index, 9)[6:], paid[-1]["balance"] + paid[-1]["amount"] - statement(index, 9)[5]["balance"])
    thrice = dated([*paid, returned(paid[-1]), paid[-1]])
    then = moved(statement(index, 8)[5:], 0)
    return {
        "two rows": (pages, "moving", 8, 0, None),
        "one row": ([rows[:5], rows[4:]], "moving", 8, 0, None),
        "newest first": ([rows[::-1][:5], rows[::-1][3:]], "moving", 8, 0, None),
        "one row, newest first": ([rows[::-1][:5], rows[::-1][4:]], "moving", 8, 0, None),
        "three pages": ([rows[:3], rows[2:6], rows[5:]], "moving", 8, 0, None),
        "a page all of whose rows stand on the next": ([rows[:3], rows[:]], "moving", 8, 0, None),
        "a page of one row": ([rows[:1], rows[:]], "moving", 8, 0, None),
        "the last page has nothing else": ([rows, rows[6:]], "moving", 8, 0, None),
        # The amount came back within the tail: paid and returned once more the account would show the same balances.
        "money back seconds later": ([later, [*later[-2:], *on]], "moving", 11, 2, 2),
        "money back in one second": ([here, [*here[-2:], *on]], "moving", 11, 2, 2),
        # Paid, returned and paid again on one day: the page may print all three again, or the last alone with a return and a payment
        # made after it. The balances run on either way.
        "paid, returned, paid again": ([thrice, [*thrice[-3:], *dated(then)]], "moving", 13, 5, None),
        "of these the last alone": ([thrice, [thrice[-1], *dated(then)]], "moving", 10, 1, None),
        "the same without another page": ([[*thrice, *dated(then)]], "moving", 10, 1, None),  # The two alike on its own page are asked.
        # A second payment leaves another balance.
        "paid again": ([rows[:5], [*moved(rows[4:5], -rows[4]["amount"]), *moved(rows[5:], -rows[4]["amount"])]], "moving", 9, 0, None),
        "days": ([dated(page) for page in pages], "moving", 8, 0, None),
        "paid again the same day": ([dated(rows[:5]), dated([*moved(rows[4:5], -rows[4]["amount"]), *moved(rows[5:], -rows[4]["amount"])])], "moving", 9, 0, None),
        # Without a balance that moves nothing tells: one question for the page.
        "no balance": (pages, "none", 10, 2, 2), "a balance that stands still": (pages, "still", 10, 2, 2), "a balance of zero": (pages, "zero", 10, 2, 2),
        "days without a balance": ([dated(page) for page in pages], "none", 10, 2, 2),
        "one row without a balance": ([rows[:5], rows[4:]], "none", 9, 1, None),
        "one row and nothing else": ([rows[:1], rows[:1]], "moving", 2, 1, None),
        # A question for each page.
        "three pages without a balance": ([rows[:3], rows[1:6], rows[4:]], "none", 12, 4, 2),
        # Rows of a page before that are not its last ones are none of a page printed on.
        "not the last rows": ([rows, rows[4:6]], "moving", 10, 2, None),
    }


def printed(own, pages, balance="moving", between=""):
    return ("\n" + between).join(HEAD + lines(own, page, balance) for page in pages)


def state(case, owns):
    count = {row["own"]: row["n"] for row in db.q_raw("""select f.self_account own,count(distinct coalesce(m.kept_id,f.id)) n from flows f
        left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id where f.case_id=? group by 1""", [case])}
    asked = [own for own, _ in questions(case)]
    return {name: (count[own], asked.count(own)) for name, own in owns.items()}


def test_the_head_of_a_page_that_repeats_the_end_of_the_page_before(client, make_case):
    case, owns = make_case("pages"), {name: account(index) for index, name in enumerate(forms())}
    brought(client, case, {owns[name]: printed(owns[name], *forms(index)[name][:2]) for index, name in enumerate(owns)})
    before = state(case, owns)
    assert before == {name: form[2:4] for name, form in forms().items()}
    # What a page may print again is open, not confirmed.
    for name, (*_, count, asked, _) in forms().items():
        every = confirmed_totals.questions(case).ends.get(owns[name], (set(),))[0]
        # Count possible reductions, not just the rows on page two.
        # The linked decisions below can also join two same-day debits.
        open_count = 4 if name == "paid, returned, paid again" else asked
        assert confirmed_totals.questions(case).open_part(every, account=True).get("CNY", (0,))[0] == open_count, name
    for name, (*_, count, asked, covered) in forms().items():
        if name not in ("days without a balance", "no balance", "money back in one second", "one row without a balance", "three pages without a balance"):
            continue
        own, decided = owns[name], covered or 1
        told = (200, covered, None if covered is None else True)
        assert answer(client, case, "same", own, own) == told, name
        assert state(case, owns) == {**before, name: (count - decided, asked - decided)}, name
        assert answer(client, case, "open", own, own) == told and state(case, owns) == before, name
    own = owns["days without a balance"]
    assert answer(client, case, "separate", own, own, 1) == (200, 2, True) and state(case, owns) == {**before, "days without a balance": (10, 0)}
    # What was told and what was answered goes with an exported case.
    _, restored = export_import(client, case)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and state(restored, owns) == {**before, "days without a balance": (10, 0)}
    assert answer(client, restored, "open", own, own) == (200, 2, True) and state(restored, owns) == before


def test_columns_that_count_rows_or_pages_and_a_cell_nobody_read(client, make_case):
    """A counter or a page number tells no two rows apart. Another cell that differs does, unless the balance says that the account
    moved once: that is asked."""
    case, owns, texts = make_case("columns"), {}, {}
    for index, (name, heading, says, balance, *_) in enumerate(columns := [
            ("a counter that starts again", "序号", lambda page, turn: turn + 1, "moving", 8, 0), ("a page number", "页码", lambda page, _: page + 1, "none", 10, 2),
            ("another cell", "备用栏", lambda page, turn: f"乙{page}{turn}", "moving", 10, 2), ("another cell, no balance", "备用栏", lambda page, turn: f"乙{page}{turn}", "none", 10, 0)]):
        owns[name] = own = account(index)
        rows = statement(index)
        texts[own] = "\n".join(line + "," + (heading if not turn else str(says(page, turn - 1)))
                               for page, listed in enumerate((rows[:5], rows[3:])) for turn, line in enumerate((HEAD + lines(own, listed, balance)).split("\n")))
    brought(client, case, texts)
    assert state(case, owns) == {name: tuple(form) for name, *_, count, asked in columns for form in [(count, asked)]}


def test_two_accounts_of_one_table_and_lines_between_the_pages(client, make_case):
    """Each account runs on by its own balance; what stands between the pages is no payment. Another export of the statement joins it."""
    case, owns = make_case("two accounts"), {"one": account(1), "other": account(2)}
    rows = [(own, row) for pair in zip(*(statement(index) for index in (1, 2))) for own, row in zip(owns.values(), pair)]
    text = ",,,,,\n第2页,,,,,,\n".join("".join([HEAD, *(lines(own, [row]) for own, row in page)]) + "\n" for page in (rows[:9], rows[6:]))
    brought(client, case, {"table": text})
    assert state(case, owns) == {"one": (8, 0), "other": (8, 0)}
    brought(client, case, {own: HEAD + lines(own, statement(index)) for index, own in zip((1, 2), owns.values())})
    assert state(case, owns) == {"one": (8, 0), "other": (8, 0)}


def test_a_line_nobody_read_between_the_pages_may_be_a_payment(client, make_case):
    """It may have brought the balance back, so the rows count and are asked."""
    case, owns, texts = make_case("unread"), {}, {}
    for index, start in enumerate((4, 3)):
        owns[start] = own = account(index)
        rows = statement(index)
        texts[own] = printed(own, (rows[:5], rows[start:]), between=f"{rows[4]['at']},{own},{PEERS.format(9)},贷,看不清,,\n")
    brought(client, case, texts)
    assert state(case, owns) == {4: (9, 1), 3: (10, 2)}


def test_the_most_rows_that_stand_at_both_ends():
    assert [import_reprints._overlap(*map(list, pair)) for pair in (("abcab", "abd"), ("aaa", "aa"), ("ab", "ba"), ("abc", "xbc"), ("a", "a"), ("ab", "babab"))] == [2, 2, 1, 0, 1, 1]


@pytest.mark.parametrize("pages,row,before", [(2, 0, (10, 2)), (3, 1, (12, 6))], ids=["two pages", "the first and the third page of three"])
def test_an_answer_given_before_the_update_stays_and_is_to_be_confirmed(client, make_case, monkeypatch, pages, row, before):
    """The earlier version asked about every row; the user called one of the two reprinted rows a payment of its own."""
    case, own = make_case("answered"), account(1)
    rows = statement(0)
    pages = ([rows[:5], rows[3:]] if pages == 2 else [rows[:5], rows[3:5], rows[3:]]), "moving"
    with monkeypatch.context() as earlier:
        earlier.setattr(import_reprints, "page_heads", lambda *_: ({}, {}))
        earlier.setattr(overlap, "POSTING_IDENTITY_VERSION", 20)
        earlier.setattr(overlap, "POSTING_IDENTITY_READING", f"posting-identity-v20+{overlap.SOURCE_REFERENCE_POLICY}")
        brought(client, case, {own: printed(own, *pages)})
    assert state(case, {"it": own}) == {"it": before}
    assert answer(client, case, "separate", own, own, row)[0] == 200 and state(case, {"it": own}) == {"it": (before[0], before[1] - 1)}
    db.x("update case_rereads set generation=1 where case_id=?", [case])
    assert upgrade_reread.run_pending()["reread"] == 1
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    # The other row is told by the balance; the answered one counts as answered, says why it is doubted, and can be taken back.
    assert state(case, {"it": own}) == {"it": (9, 0)}
    status = upgrade_reread.status(case)
    assert status["summary"]["verdicts_to_confirm"] == 1 and "其中 1 笔原有认定需重新确认" in status["message"]
    said = [row["reason"] for row in db.q_raw("""select r.details_json->>'reason' reason from import_records r join import_source_operations o
        on o.case_id=r.case_id and o.source_id=r.source_id and o.active where r.case_id=? and r.disposition='imported'""", [case])]
    assert sum(overlap.PAGE_ANSWER_REASON in (reason or "") for reason in said) == 1
    assert answer(client, case, "open", own, own)[0] == 200 and state(case, {"it": own}) == {"it": (9, 1)}


@pytest.mark.parametrize("after,expected", [(95, 5), (105, 4)])
def test_a_same_second_refund_can_require_both_prints(client, make_case, after, expected):
    case, own = make_case("Synthetic page over a refund"), account(100)
    at = DAY + timedelta(hours=1)
    debit = payment(at, 10, 90)
    pages = [[payment(DAY, 100, 100, side="贷"), debit],
             [debit, payment(at, 10, 100, side="贷"), payment(at + timedelta(minutes=1), 5, after, side="贷")]]
    brought(client, case, {own: printed(own, pages)})
    assert state(case, {0: own})[0][0] == expected


@pytest.mark.parametrize("reverse", [False, True])
def test_no_closing_balance(client, make_case, reverse):
    case, own = make_case("Synthetic incomplete page"), account(100)
    at = DAY + timedelta(hours=1)
    debit = payment(at, 10, 90)
    pages = [[payment(DAY, 100, 100, side="贷"), debit],
             [debit, payment(at, 10, 100, side="贷")]]
    if reverse:
        pages = [page[::-1] for page in pages[::-1]]
    brought(client, case, {own: printed(own, pages)})
    assert state(case, {0: own})[0] == (4, 1)


def test_confirmed_amount_survives_every_permitted_reprint_answer(client, make_case):
    """The date does not identify the debit. Only the user may settle these linked questions."""
    from decimal import Decimal
    from test_cross_source_support import cold_reopen

    name = "paid, returned, paid again"
    case, owner = make_case("Synthetic pending book"), account(0)
    pages, balance, _, _, _ = forms()[name]
    brought(client, case, {owner: printed(owner, pages, balance)})

    def sources(cid):
        rows = db.q_raw("""select i.source_row, s.flow_id, f.amount, f.balance, f.payer_account=f.self_account as paying
            from import_records i join flow_sources s on i.case_id=s.case_id and i.source_id=s.source_id and i.record_no=s.source_row
            join flows f on s.case_id=f.case_id and s.flow_id=f.id where i.case_id=? order by i.source_row""", [cid])
        assert len(rows) == 13
        repeated = [r for r in rows if r["source_row"] in {6, 7, 8, 10, 11, 12}]
        assert [(r["amount"], r["paying"]) for r in repeated] == [
            (Decimal("752.00"), direction) for direction in [True, False, True] * 2]
        return {r["source_row"]: r["flow_id"] for r in rows}

    def check(n, gross, opened):
        result = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        certainty = result["certainty"]
        assert certainty["state"] == "settled"
        assert result["flows"] == n and result["amount_totals"] == [
            {"currency": "CNY", "amount": gross}]
        # Seven unaffected postings total 5,212. One receipt and at least
        # one debit remain in every permitted grouping of the six prints.
        assert certainty["confirmed"]["cnt"] == 9
        assert certainty["confirmed"]["amount_totals"] == [{"currency": "CNY", "count": 9, "amount": "6716.00"}]
        assert certainty["open"]["cnt"] == n - 9
        assert certainty["open"]["amount_totals"] == (
            [{"currency": "CNY", "count": n - 9, "amount": opened}] if n != 9 else [])

    ids = sources(case)
    check(13, "9724.00", "3008.00")
    for first, second, expected in ((6, 8, (12, "8972.00", "2256.00")), (6, 10, (9, "6716.00", "0.00"))):
        [group] = db.q_raw("""select group_key from same_side_group_pairs where case_id=? and judged is null
            and left_id in (?,?) and right_id in (?,?)""", [case, ids[first], ids[second], ids[first], ids[second]])
        revision = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["analysis_revision"]
        client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
            "analysis_revision": revision, "group_key": group["group_key"], "verdict": "same",
            "member_ids": [str(ids[first]), str(ids[second])]}).raise_for_status()
        assert account_identity.wait_idle(120)
        check(*expected)
        assert sources(case) == ids
    cold_reopen(db)
    check(9, "6716.00", "0.00")
    assert sources(case) == ids
