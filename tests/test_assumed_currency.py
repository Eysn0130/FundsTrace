"""A currency that a file does not state is an assumption: it tells no two rows apart (ruling of 2026-12-29). Rows that
another file states in a foreign currency count once in that currency where they are proven the same, and are asked about
otherwise, one question for the two files. Each case is an account of its own in the same archives. Synthetic files only."""
from datetime import timedelta
from itertools import permutations

import pytest

from app import account_identity, analysis_snapshot, db, same_side_pairs, source_ledger
from test_near_times import DAY, account, zipped
from test_unread_files import bring_in

NONE = None    # the file has no currency column


def rows(count, *, start=0, step=137, first=1100, day=None):
    held, found = 900_000, []
    for turn in range(count):
        amount = first + step * (turn + start)
        held -= amount
        at = DAY + timedelta(days=turn + start, seconds=611 * turn)
        found.append({"at": at if day is None else f"{at:%Y-%m-%d}", "amount": amount, "balance": held,
                      "number": str(815_000_000_000_000_000 + 31_000_300_007 * first + 7_919_000_033 * (turn + start) ** 2 + 104_729 * turn), "said": "货款",
                      "peer": f"60009900000004{turn % 7:02}", "side": "借"})
    return found


def written(own, found, currency, says=()):
    lines = ["交易时间,本方账号,对方账号,借贷标志,交易金额,摘要" + "".join(
        "," + heading for heading in [*({"number": "交易流水号", "balance": "余额"}[say] for say in says), *(["币种"] if currency is not NONE else [])])]
    lines += [",".join(map(str, [row["at"], own, row["peer"], row["side"], f"{row['amount']}.00", row["said"], *(row[say] for say in says),
                                 *([row.get("currency", currency)] if currency is not NONE else [])])) for row in found]
    return "\n".join(lines) + "\n"


def brought(client, case, *files):
    jobs = [bring_in(client, case, f"{turn}.zip", zipped(**{f"{own}-{turn}.csv": text for own, text in texts.items()}))
            for turn, texts in enumerate(files)]
    settle()
    return jobs


def settle():
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)


def counted(case):
    """{own number: ({currency: payments}, open pairs, questions)}, as the totals count."""
    from app import funds_projection
    totals = db.q_raw(f"""{funds_projection.cte(f"select * from flows where case_id={int(case)}", unique=True)}
        select self_account own,currency,count(*) n from selected_facts group by all""")
    found = {}
    for row in totals:
        found.setdefault(row["own"], ({}, 0, 0))[0][row["currency"]] = row["n"]
    for row in db.q_raw("""select f.self_account own,count(*) n,count(distinct p.group_key) k from same_side_group_pairs p
            join flows f on f.case_id=p.case_id and f.id=p.left_id where p.case_id=? and p.judged is null group by 1""", [case]):
        found[row["own"]] = found[row["own"]][0], row["n"], row["k"]
    return found


ONCE = {
    "nothing else": (6, (), {}), "number": (6, ("number",), {}), "balance": (6, ("balance",), {}), "both": (6, ("number", "balance"), {}),
    "date, nothing else": (6, (), {"day": True}), "date, both": (6, ("number", "balance"), {"day": True}),
    "one row, both": (1, ("number", "balance"), {}),
}


@pytest.mark.parametrize("missing", [NONE, ""])
@pytest.mark.parametrize("stated_first", [True, False])
def test_rows_proven_the_same_count_once_in_the_stated_currency(client, make_case, missing, stated_first):
    case, stated, silent, expected = int(make_case("once")), {}, {}, {}
    for index, (count, says, more) in enumerate(ONCE.values()):
        own, found = account(index), rows(count, first=1100 + 11 * index, **more)
        stated[own], silent[own] = written(own, found, "USD", says), written(own, found, missing, says)
        expected[own] = {"USD": count}, 0, 0
    files = [stated, silent] if stated_first else [silent, stated]
    brought(client, case, *files)
    assert counted(case) == expected
    # The copy shows the stated currency wherever a record is looked up, whatever file came first.
    assert {row["currency"] for row in db.q_raw("select currency from effective_visible_flows where case_id=?", [case])} == {"USD"}
    for [flow_id] in db.con().execute("select flow_id from assumed_currencies where case_id=? and settled limit 2", [case]).fetchall():
        [source] = client.get(f"/api/v1/cases/{case}/flows/{flow_id}/sources").raise_for_status().json()["items"][:1]
        assert source["observation_currency"] == "USD" and "按记作同一笔的另一份原件计为 USD" in source["record_details"]["currency_note"]


def test_what_nothing_proves_counts_twice_and_is_one_question_for_the_two_files(client, make_case):
    case, usd, silent, expected = int(make_case("asked")), {}, {}, {}

    def add(count, stated, unstated, says, told):
        own = account(len(usd))
        usd[own], silent[own] = written(own, stated, "USD", says), written(own, unstated, NONE, says)
        expected[own] = told

    two = rows(2, first=1111)
    add(2, two, two, (), ({"USD": 2, "CNY": 2}, 2, 1))
    # The other file lists payments of its own on the same days: it may be the account's book in another currency.
    mixed = rows(5, first=1122)
    add(5, mixed, [*mixed, *({**row, "at": row["at"] + timedelta(hours=2), "amount": row["amount"] + 7} for row in mixed[1:4])], (),
        ({"USD": 5, "CNY": 8}, 5, 1))
    # A text that reads otherwise, a number only one of them writes.
    other = rows(4, first=1133)
    add(4, other, [{**row, "said": "往来款"} for row in other], (), ({"USD": 4, "CNY": 4}, 4, 1))
    # Two balances after one payment are two books of the account.
    apart = rows(4, first=1144)
    add(4, apart, [{**row, "balance": row["balance"] + 31} for row in apart], ("balance",), ({"USD": 4, "CNY": 4}, 0, 0))
    # So are two numbers the bank issued.
    numbered = rows(4, first=1155)
    add(4, numbered, [{**row, "number": str(int(row["number"]) + 550_000_000_000 * (turn + 1) ** 2)} for turn, row in enumerate(numbered)],
        ("number",), ({"USD": 4, "CNY": 4}, 0, 0))
    # The rows before and after have no partner and stay as they were booked; the file asks for their currency (below).
    longer = rows(9, first=1166)
    add(9, longer[2:7], longer, ("number", "balance"), ({"USD": 5, "CNY": 4}, 0, 0))
    brought(client, case, usd, silent)
    assert counted(case) == expected


def test_two_books_that_each_state_their_currency_stay_two_and_ask_nothing(client, make_case):
    case, found, says = int(make_case("two books")), rows(6), ("number", "balance")
    one, other = account(0), account(1)
    sub_accounts = [{**row, "currency": unit} for row in rows(6, first=1177) for unit in ("USD", "CNY")]
    brought(client, case, {one: written(one, found, "USD", says)}, {one: written(one, found, "CNY", says)},
            {other: written(other, sub_accounts, "", ("balance",))})
    assert counted(case) == {own: ({"USD": 6, "CNY": 6}, 0, 0) for own in (one, other)}


@pytest.mark.parametrize("order", list(permutations(("USD", "CNY", NONE))))
def test_a_copy_without_a_currency_beside_two_that_state_two_is_asked(client, make_case, order):
    case, found, own = int(make_case("three")), rows(6), account(0)
    says = ("number", "balance")
    brought(client, case, *({own: written(own, found, currency, says)} for currency in order))
    assert counted(case) == {own: ({"USD": 6, "CNY": 6}, 6, 1)}


@pytest.mark.parametrize("stated_first", [True, False])
def test_an_answer_and_a_withdrawal_go_both_ways(client, make_case, stated_first):
    case, own, found = int(make_case("answer")), account(0), rows(1)
    files = [{own: written(own, found, currency)} for currency in ("USD", NONE)]
    jobs = brought(client, case, *(files if stated_first else files[::-1]))
    assert counted(case) == {own: ({"USD": 1, "CNY": 1}, 1, 1)}
    [pair] = db.q_raw("select group_key,left_id,right_id from same_side_group_pairs where case_id=?", [case])

    def decide(verdict):
        same_side_pairs.decide(case, pair["group_key"], [pair["left_id"], pair["right_id"]], verdict, analysis_snapshot.revision(case))
        settle()
        return counted(case)[own]

    [item] = same_side_pairs.pair_page(case, pair["group_key"])["items"]
    assert sorted((side["currency"], side.get("currency_note")) for side in (item["left"], item["right"])) == [
        ("CNY", "有原件未写币种，按人民币计"), ("USD", None)]
    assert decide("same") == ({"USD": 1}, 0, 0)
    assert decide("open") == ({"USD": 1, "CNY": 1}, 1, 1)
    assert decide("separate") == ({"USD": 1, "CNY": 1}, 0, 0)
    assert decide("open") == ({"USD": 1, "CNY": 1}, 1, 1)
    assert decide("same") == ({"USD": 1}, 0, 0)
    withdraw(client, case, jobs, stated_first)
    assert counted(case) == {own: ({"CNY": 1}, 0, 0)}


@pytest.mark.parametrize("stated_first", [True, False])
def test_withdrawing_the_file_that_states_the_currency_gives_the_assumed_one_back(client, make_case, stated_first):
    case, own, found = int(make_case("withdrawn")), account(0), rows(5)
    files = [{own: written(own, found, currency, ("balance",))} for currency in ("USD", NONE)]
    jobs = brought(client, case, *(files if stated_first else files[::-1]))
    assert counted(case) == {own: ({"USD": 5}, 0, 0)}
    withdraw(client, case, jobs, stated_first)
    assert counted(case) == {own: ({"CNY": 5}, 0, 0)}
    assert not db.q_raw("select 1 from assumed_currencies where case_id=?", [case])


def withdraw(client, case, jobs, stated_first):
    """Take back the file that states the currency."""
    job = jobs[0 if stated_first else 1]
    response = client.delete(f"/api/v1/cases/{case}/sources/{job['import_id']}/operation", params={"expected_batch_id": job["result"]["batch_id"]})
    assert response.status_code == 200, response.text
    settle()


def test_one_book_under_two_own_numbers_is_asked(client, make_case):
    case, found, card, book, says = int(make_case("two numbers")), rows(6), account(0), account(1), ("balance",)
    brought(client, case, {card: written(card, found, "USD", says)}, {book: written(book, found, NONE, says)})
    result = counted(case)
    assert {own: units for own, (units, _, _) in result.items()} == {card: {"USD": 6}, book: {"CNY": 6}}
    assert same_side_pairs.undecided_count(case) == 1 and sum(asked for _, asked, _ in result.values()) == 6


def test_the_rows_a_proven_book_lists_alone_ask_one_question_for_the_file(client, make_case):
    case, own, other, says = int(make_case("alone")), account(0), account(1), ("balance",)
    longer, mixed = rows(9), rows(5, first=1122)
    jobs = brought(client, case, {own: written(own, longer[2:7], "USD", says), other: written(other, mixed[:2], "USD")},
                   {own: written(own, longer, NONE, says), other: written(other, mixed, NONE)})
    asked = source_ledger.open_questions(case)
    alone = [row["id"] for row in db.q_raw("""select id from flows where case_id=? and self_account=? and currency='CNY'
        and amount in (select unnest(?::decimal(18,2)[])) order by id""", [case, own, [row["amount"] for row in (*longer[:2], *longer[7:])]])]
    assert counted(case)[own] == ({"USD": 5, "CNY": 4}, 0, 0)
    assert sorted(int(item["flow_id"]) for item in asked) == alone and {item["field"] for item in asked} == {"currency"}
    # Four rows, one question; the other file is not proven to be the book, so only its two pairs are asked.
    assert source_ledger.question_counts(asked) == {"CNY": 1} and same_side_pairs.undecided_count(case) == 1
    assert [item["flow_id"] for item in source_ledger.open_questions(case, alone[:1])] == [str(alone[0])]
    assert "同一原件的其他行已证明是 USD" in source_ledger.direction_question_note(case, alone[0])
    assert "1 份原件没写币种，其他行已证明是外币，其中 4 条记录仍按人民币计入，币种待判定" in source_ledger.question_export_note(case)
    withdraw(client, case, jobs, True)
    assert not source_ledger.open_questions(case)
