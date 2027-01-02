"""A currency that a file does not state is an assumption: it tells no two rows apart (ruling of 2026-12-29). Rows that
another file states in a foreign currency count once in that currency where they are proven the same, and are asked about
otherwise, one question for the two files. Each case is an account of its own in the same archives. Synthetic files only."""
from datetime import timedelta
from itertools import permutations

import pytest

from app import account_identity, analysis_snapshot, assumed_currency, db, mirror_pairs, mirror_unequal, same_side_pairs, source_ledger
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
    # An answer about any pair runs the two-book rules again on the same rows: nothing may change by it.
    with db.case_transaction(case):
        assert not mirror_pairs.rebuild(case)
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


def mirrored(own, other, found, currency, says, *, seconds=0, start=200_000):
    """The other party's book of the same payments."""
    held, there = start, []
    for row in found:
        held += row["amount"]
        there.append({**row, "at": row["at"] + timedelta(seconds=seconds), "side": "贷", "balance": held, "peer": other})
    return written(own, there, currency, says)


def two_books(case):
    """({currency: payments}, open questions between two books, their rows in every currency shown)."""
    from app import funds_projection
    totals = db.q_raw(f"""{funds_projection.cte(f"select * from {db.case_flows(case)} where case_id={int(case)}", unique=True)}
        select currency,count(*) n from selected_facts group by all""")
    return {row["currency"]: row["n"] for row in totals}, db.q_raw(
        "select count(*) n from mirror_groups where case_id=? and verdict is null", [case])[0]["n"]


@pytest.mark.parametrize("says", [("number", "balance"), ("balance",), ("number",), ()], ids=" ".join)
def test_the_other_partys_book_without_a_currency_is_read_in_the_one_stated(client, make_case, says):
    """As if both had written USD: joined where that is proven, asked otherwise, never two payments in silence."""
    payer, payee, found, results = account(0), account(1), rows(8), []
    for currency in ("USD", NONE):
        case = int(make_case(f"two parties {currency}"))
        paid = [{**row, "peer": payee} for row in found]
        brought(client, case, {payer: written(payer, paid, "USD", says)}, {payee: mirrored(payee, payer, found, currency, says, seconds=2)})
        results.append(two_books(case))
    stated, silent = results
    assert silent == stated and silent[0].keys() == {"USD"}
    assert silent[0]["USD"] == 8 or silent[1]
    assert not source_ledger.open_questions(case)


@pytest.mark.parametrize("said", ["转账 含手续费5.00元", "转账"], ids=["a fee printed", "none printed"])
def test_a_payment_less_a_fee_is_asked_beside_a_book_without_a_currency(client, make_case, said):
    case, payer, payee, [row] = int(make_case("fee")), account(0), account(1), rows(1)
    brought(client, case, {payer: written(payer, [{**row, "amount": row["amount"] + 5, "peer": payee, "said": said}], "USD")},
            {payee: mirrored(payee, payer, [row], NONE, (), seconds=2)})
    assert two_books(case) == ({"USD": 2}, 1)


def test_a_payment_between_books_answered_two_counts_in_the_assumed_currency_again(client, make_case):
    case, payer, payee, found = int(make_case("answered")), account(0), account(1), rows(1)
    jobs = brought(client, case, {payer: written(payer, [{**found[0], "peer": payee}], "USD")},
                   {payee: mirrored(payee, payer, found, NONE, (), seconds=3 * 3600)})
    assert two_books(case) == ({"USD": 2}, 1)
    [silent] = db.q_raw("select flow_id from lent_currencies where case_id=?", [case])
    [source] = client.get(f"/api/v1/cases/{case}/flows/{silent['flow_id']}/sources").raise_for_status().json()["items"]
    assert source["observation_currency"] == "USD" and "对方账本中可能的同一笔写明 USD" in source["record_details"]["currency_note"]

    def decide(verdict):
        [group] = db.q_raw("select distinct group_key from mirror_groups where case_id=?", [case]) or [{"group_key": key}]
        members = [str(row["id"]) for row in db.q_raw("select id from flows where case_id=? order by id", [case])]
        answer = client.post(f"/api/v1/cases/{case}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": members, "verdict": verdict, "analysis_revision": analysis_snapshot.revision(case)})
        assert answer.status_code == 200, answer.text
        settle()
        return two_books(case)

    [key] = [row["group_key"] for row in db.q_raw("select group_key from mirror_groups where case_id=?", [case])]
    assert decide("separate") == ({"USD": 1, "CNY": 1}, 0)
    assert decide("open") == ({"USD": 2}, 1)
    assert decide("same") == ({"USD": 1}, 0)
    withdraw(client, case, jobs, True)
    assert two_books(case) == ({"CNY": 1}, 0) and not db.q_raw("select 1 from lent_currencies where case_id=?", [case])


def test_a_book_in_cny_keeps_the_rows_it_states_and_the_silent_file_asks_for_the_rest(client, make_case):
    """The silent book lists payments of a USD book, of a CNY book, and of nobody the case knows."""
    case, says = int(make_case("mixed")), ("number", "balance")
    dollars, yuan, silent = account(0), account(1), account(2)
    one, two, alone = rows(3), rows(3, first=1122, start=4), rows(2, first=1133, start=9)
    there = [{**row, "peer": dollars} for row in one] + [{**row, "peer": yuan} for row in two] + alone
    held = 300_000
    for row in there:
        held += row["amount"]
        row.update(side="贷", balance=held)
    brought(client, case, {dollars: written(dollars, [{**row, "peer": silent} for row in one], "USD", says)},
            {yuan: written(yuan, [{**row, "peer": silent} for row in two], "CNY", says)}, {silent: written(silent, there, NONE, says)})
    totals, asked = two_books(case)
    assert (totals, asked) == ({"USD": 3, "CNY": 5}, 0)
    questions = source_ledger.open_questions(case)
    assert {str(row["id"]) for row in db.q_raw("select id from flows where case_id=? and amount in (select unnest(?::decimal(18,2)[]))",
                                              [case, [row["amount"] for row in alone]])} == {item["flow_id"] for item in questions}
    assert source_ledger.question_counts(questions) == {"CNY": 1}


def test_one_proven_row_makes_the_file_ask_for_the_others(client, make_case):
    case, own, found = int(make_case("first row")), account(0), rows(14)
    brought(client, case, {own: written(own, found[:1], "USD", ("number",))}, {own: written(own, found, NONE, ("number",))})
    assert counted(case)[own] == ({"USD": 1, "CNY": 13}, 0, 0)
    asked = source_ledger.open_questions(case)
    assert len(asked) == 13 and source_ledger.question_counts(asked) == {"CNY": 1}


def test_an_answer_that_two_rows_are_one_payment_is_such_a_proof(client, make_case):
    case, own, found = int(make_case("answer")), account(0), rows(4)
    brought(client, case, {own: written(own, found[:1], "USD")}, {own: written(own, found, NONE)})
    [pair] = db.q_raw("select group_key,left_id,right_id from same_side_group_pairs where case_id=? and judged is null", [case])
    assert not source_ledger.open_questions(case)
    for verdict, questions in (("same", 3), ("open", 0)):
        same_side_pairs.decide(case, pair["group_key"], [pair["left_id"], pair["right_id"]], verdict, analysis_snapshot.revision(case))
        settle()
        assert len(source_ledger.open_questions(case)) == questions


def test_one_answer_settles_the_currency_of_a_files_rows_and_can_be_taken_back(client, make_case, tmp_path):
    """The rows only the silent file lists: counted in the currency said, or as counted, until the answer is taken back."""
    case, own, says = int(make_case("told")), account(0), ("balance",)
    found = rows(6)
    jobs = brought(client, case, {own: written(own, found[:2], "USD", says)}, {own: written(own, found, NONE, says)})
    listing = f"/api/v1/cases/{case}/currency-questions"

    def listed():
        return client.get(listing).raise_for_status().json()

    def say(value, item, row=None):
        return client.post(f"/api/v1/cases/{case}/imports/{item['source_id']}/answers", json={"answers": [
            {"member_path": item["member_path"], "source_row": row or item["source_row"], "field": "currency", "value": value}]})

    [item] = listed()["items"]
    assert (item["rows"], item["proven"], item["value"], listed()["currencies"]) == (4, "USD", None, ["USD"])
    assert counted(case)[own][0] == {"USD": 2, "CNY": 4}
    revision = analysis_snapshot.revision(case)
    assert say("dollars", item).status_code == 422 and say("CNY", item).status_code == 422
    assert say("USD", item, 2).status_code == 409, "a row that is proven asks nothing"
    for value, totals in (("USD", {"USD": 6}), ("as_counted", {"USD": 2, "CNY": 4}), ("USD", {"USD": 6})):
        assert say(value, item).status_code == 200
        assert two_books(case) == (totals, 0) and not source_ledger.open_questions(case)
        [told] = listed()["items"]
        assert told["value"] == value and analysis_snapshot.revision(case) != revision
    told_row = db.q_raw("select flow_id from lent_currencies where case_id=? and told limit 1", [case])[0]["flow_id"]
    [source] = client.get(f"/api/v1/cases/{case}/flows/{told_row}/sources").raise_for_status().json()["items"]
    assert "按你的答复计为 USD" in source["record_details"]["currency_note"]
    # The answer is the case's: derived anew it stands, in a package and beside a file that states the currency too.
    package = client.get(f"/api/cases/{case}/export").raise_for_status().content
    restored = client.post("/api/cases/import", files={"file": ("case.fundcase", package)}).raise_for_status().json()
    copy = int(restored.get("case_id") or restored.get("id"))
    settle()
    assert two_books(copy) == ({"USD": 6}, 0)
    jobs += brought(client, case, {own: written(own, found[2:4], "USD", says)})
    assert two_books(case)[0] == {"USD": 6}
    assert say(None, item).status_code == 200
    assert two_books(case)[0] == {"USD": 4, "CNY": 2} and [row["value"] for row in listed()["items"]] == [None]


@pytest.mark.parametrize("says", [("number", "balance"), ("balance",), ()], ids=" ".join)
def test_the_answer_reaches_the_other_partys_book(client, make_case, says):
    """The payer's silent file told to be in USD counts, in either book, as one that prints USD."""
    payer, payee, found, results = account(0), account(1), rows(7), []
    paid = [{**row, "peer": payee} for row in found]
    for currency in ("USD", NONE):
        case = int(make_case(f"told, two parties {currency}"))
        brought(client, case, {payer: written(payer, paid[:1], "USD", ("number", "balance"))},
                {payer: written(payer, paid, currency, ("number", "balance"))},
                {payee: mirrored(payee, payer, found[1:], NONE, says, seconds=3)})
        if currency is NONE:
            [item] = client.get(f"/api/v1/cases/{case}/currency-questions").json()["items"]
            client.post(f"/api/v1/cases/{case}/imports/{item['source_id']}/answers", json={"answers": [
                {"member_path": item["member_path"], "source_row": item["source_row"], "field": "currency", "value": "USD"}]}).raise_for_status()
        shown = db.q_raw(f"""select currency,count(*) n from {db.case_flows(case)} where case_id=? and self_account=? group by 1""", [case, payee])
        results.append((two_books(case), {row["currency"]: row["n"] for row in shown}))
    assert results[0] == results[1] and results[1][1] == {"USD": 6}


def test_a_file_of_two_accounts_takes_an_answer_for_each(client, make_case):
    case, one, two, says = int(make_case("told, two accounts")), account(0), account(1), ("balance",)
    first, second = rows(4), rows(5, first=1300)
    both = written(one, first, NONE, says) + written(two, second, NONE, says).split("\n", 1)[1]
    brought(client, case, {one: written(one, first[:1], "USD", says), two: written(two, second[:1], "USD", says)}, {one: both})
    listing = f"/api/v1/cases/{case}/currency-questions"
    items = client.get(listing).raise_for_status().json()["items"]
    assert [(item["account"], item["rows"], item["proven"]) for item in items] == [(one, 3, "USD"), (two, 4, "USD")]
    assert source_ledger.question_counts(source_ledger.open_questions(case)) == {"CNY": 2}
    assert client.get(f"/api/v1/cases/{case}/stats").json()["currency_files"] == {"waiting": 2, "answered": 0}
    client.post(f"/api/v1/cases/{case}/imports/{items[1]['source_id']}/answers", json={"answers": [
        {"member_path": items[1]["member_path"], "source_row": items[1]["source_row"], "field": "currency", "value": "USD"}]}).raise_for_status()
    assert {own: found[0] for own, found in counted(case).items()} == {one: {"USD": 1, "CNY": 3}, two: {"USD": 1, "CNY": 4}}
    assert two_books(case) == ({"USD": 6, "CNY": 3}, 0)
    assert [(item["account"], item["value"]) for item in client.get(listing).json()["items"]] == [(one, None), (two, "USD")]


def test_the_answer_stands_when_the_file_that_raised_the_question_is_withdrawn(client, make_case):
    case, own, says = int(make_case("told, then withdrawn")), account(0), ("balance",)
    found = rows(5)
    jobs = brought(client, case, {own: written(own, found[:1], "USD", says)}, {own: written(own, found, NONE, says)})
    [item] = client.get(f"/api/v1/cases/{case}/currency-questions").json()["items"]
    client.post(f"/api/v1/cases/{case}/imports/{item['source_id']}/answers", json={"answers": [
        {"member_path": item["member_path"], "source_row": item["source_row"], "field": "currency", "value": "USD"}]}).raise_for_status()
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["currency_files"] == {"waiting": 0, "answered": 1}
    withdraw(client, case, jobs, True)
    assert two_books(case) == ({"USD": 5}, 0) and not source_ledger.open_questions(case)


def test_a_file_asks_for_its_rows_that_another_silent_book_lists_too(client, make_case):
    """The two books are one payment each way; neither states a currency, so the refuted file still asks."""
    case, says = int(make_case("two silent books")), ("number", "balance")
    payer, payee, found = account(0), account(1), rows(7)
    paid = [{**row, "peer": payee} for row in found]
    brought(client, case, {payer: written(payer, paid[:1], "USD", says)}, {payer: written(payer, paid, NONE, says)},
            {payee: mirrored(payee, payer, found[1:], NONE, says)})
    assert two_books(case)[0] == {"USD": 1, "CNY": 6}
    assert len(source_ledger.open_questions(case)) == 6


def test_the_next_start_keeps_the_question_and_the_currency_lent(client, make_case):
    """The first start after an import reads the number cells again and derives the groups of one side anew."""
    asked, lent, says = int(make_case("asked")), int(make_case("lent")), ("balance",)
    payer, payee, found = account(0), account(1), rows(3)
    brought(client, asked, {payer: written(payer, found[:1], "USD", says)}, {payer: written(payer, found, NONE, says)})
    brought(client, lent, {payer: written(payer, [{**found[0], "peer": payee}], "USD")},
            {payee: mirrored(payee, payer, found[:1], NONE, (), seconds=3 * 3600)})

    def state():
        return len(source_ledger.open_questions(asked)), two_books(asked), two_books(lent)

    before = state()
    assert before == (2, ({"USD": 1, "CNY": 2}, 0), ({"USD": 2}, 1))
    db.x("update same_side_state set numbers_version=''")
    same_side_pairs.ensure()
    settle()
    assert state() == before


def test_the_two_book_rules_run_again_find_the_same(client, make_case):
    """The silent file's rows to others ask for their currency, and its balances prove those the other party's book lists."""
    case, says = int(make_case("again")), ("balance",)
    payer, payee, found = account(0), account(1), rows(9)
    paid = [{**row, "peer": payee} if turn in (3, 5, 7) else row for turn, row in enumerate(found)]
    brought(client, case, {payer: written(payer, paid[:1], "USD", says)}, {payer: written(payer, paid, NONE, says)},
            {payee: mirrored(payee, payer, [found[turn] for turn in (3, 5, 7)], "USD", says, seconds=3)})
    assert two_books(case) == ({"USD": 4, "CNY": 5}, 0)
    assert len(source_ledger.open_questions(case)) == 5


@pytest.mark.parametrize("says", [("number", "balance"), ("balance",), ()], ids=" ".join)
def test_a_silent_copy_of_the_payers_file_leaves_the_payees_book_its_currency(client, make_case, says):
    """The copy repeats rows printed in USD: it states no CNY for the other party's silent book."""
    payer, payee, found, results = account(0), account(1), rows(5), []
    paid = [{**row, "peer": payee} for row in found]
    for copy in (False, True):
        case = int(make_case(f"copy {copy}"))
        brought(client, case, {payer: written(payer, paid, "USD", says)}, *([{payer: written(payer, paid, NONE, says)}] if copy else []),
                {payee: mirrored(payee, payer, found, NONE, says, seconds=3)})
        results.append(db.q_raw(f"select currency,count(*) n from {db.case_flows(case)} where case_id=? and self_account=? group by 1", [case, payee]))
        assert two_books(case)[0].keys() == {"USD"}
    assert results == [[{"currency": "USD", "n": 5}]] * 2


@pytest.mark.parametrize("says", [("balance",), ("number",)], ids=" ".join)
def test_the_answer_reaches_rows_compared_with_another_payment_of_the_amount(client, make_case, says):
    """Payments of one amount: those the stated file lists beside a different one follow the answer as well."""
    case, own, held, found = int(make_case("told, equal amounts")), account(0), 900_000, rows(11)
    for turn, row in enumerate(found):
        held -= 500
        row.update(amount=500, balance=held, at=DAY + timedelta(hours=5 * turn))
    brought(client, case, {own: written(own, found[3:7], "USD", says)}, {own: written(own, found, NONE, says)})
    before, asked = two_books(case), len(source_ledger.open_questions(case))
    assert before == ({"USD": 4, "CNY": 7}, 0) and asked == 7
    [item] = client.get(f"/api/v1/cases/{case}/currency-questions").json()["items"]
    for value, expected, left in (("USD", ({"USD": 11}, 0), 0), (None, before, asked)):
        client.post(f"/api/v1/cases/{case}/imports/{item['source_id']}/answers", json={"answers": [
            {"member_path": item["member_path"], "source_row": item["source_row"], "field": "currency", "value": value}]}).raise_for_status()
        assert two_books(case) == expected and len(source_ledger.open_questions(case)) == left


def test_only_the_notes_of_the_files_concerned_are_read(client, make_case):
    """The notes of a large case are several GB. A note that no query may touch is made one that none can read."""
    case, says = int(make_case("notes")), ("number", "balance")
    payer, payee, found = account(0), account(1), rows(6)
    paid = [{**row, "peer": payee} for row in found]
    jobs = brought(client, case, {payer: written(payer, paid[:2], "USD", says)}, {payer: written(payer, paid[:4], NONE, says)},
                   {payee: mirrored(payee, payer, paid[1:], NONE, says)}, {account(2): written(account(2), rows(5, first=7300), NONE, says)})
    before = assumed_currency.state(case)
    db.x("update import_records set details_json='{' where case_id=? and source_id=?", [case, jobs[3]["import_id"]])
    with db.case_transaction(case):
        found, _ = same_side_pairs._in_assumed_currency(case)
        assert len(found.once) == 2
        assumed_currency.take_back(case)
        lent = assumed_currency.lend(case)
        assert lent and all(flow_id in lent for flow_id in (row["flow_id"] for row in before if row["lent"]))
        assumed_currency._silent_books(case, lent)
        rows_of = {row["id"]: row for row in db.q_raw("select id from flows where case_id=? and self_account=?", [case, payer])}

        class Classes:
            of = staticmethod(lambda flow_id: [flow_id])
        mirror_unequal._figures(case, rows_of, Classes)
    assert assumed_currency.answers(case) == {}
