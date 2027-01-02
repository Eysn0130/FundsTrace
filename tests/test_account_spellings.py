"""One account number written in different ways is one account (F15).

Zhang San's ledger pays Li Si 100 at a number written with spaces, hyphens, an Excel text prefix or an
Excel ``="..."`` formula; Li Si's own ledger books the receipt 30 seconds later on the plain number. The
comparison key keeps only letters and digits, so the canvas draws one Li Si node in either import order.
Both entries count until the user confirms the payment. Each row keeps its original spelling for display and source
lookup. All numbers and names are synthetic.
"""
import pytest

from app import account_keys
from test_card_account_alias import confirm_payment
from test_cross_source_support import register
from test_ledger_mirror_pairs import track_all

ZHANG, LI = "6217000000000001", "6222000033334444"
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
SPELLINGS = ["6222 0000 3333 4444", "6222-0000-3333-4444", "'6222000033334444", '="6222000033334444"',
             "６２２２ ００００ ３３３３ ４４４４"]


def _cell(value):
    return '"' + value.replace('"', '""') + '"' if '"' in value or "," in value else value


def _payer(spelling, name="李四"):
    return ("zhang.csv", (HEAD + f"2026-01-02 10:00:00,{ZHANG},张三,{_cell(spelling)},{name},借,100.00,900.00,SYN-PAY-002\n").encode())


PAYEE = ("li.csv", (HEAD + f"2026-01-02 10:00:30,{LI},李四,{ZHANG},张三,贷,100.00,600.00,SYN-PAY-002\n").encode())


def _graph(client, cid):
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    return (client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["count"]["upper"],
            sorted((edge["source"], edge["target"], edge["cnt"]) for edge in graph["edges"]),
            sorted(node["account"] for node in graph["nodes"]), len(graph["mirror_pending"]))


@pytest.mark.parametrize("payee_first", [False, True])
@pytest.mark.parametrize("spelling", SPELLINGS)
def test_a_spelled_number_and_the_plain_number_are_one_account(client, make_case, spelling, payee_first):
    """On 7efa389: two payments, two Li Si nodes and a dot (the receipt waits by name)."""
    cid = make_case(f"Synthetic spelled number {payee_first} {spelling!r}")
    for book in ((PAYEE, _payer(spelling)) if payee_first else (_payer(spelling), PAYEE)):
        register(client, cid, book)
    track_all(client, cid)
    confirm_payment(client, cid, ZHANG, LI)
    assert _graph(client, cid) == (1, [(ZHANG, LI, 1)], sorted([ZHANG, LI]), 0)


def test_each_row_keeps_its_own_spelling(client, database, make_case):
    cid = make_case("Synthetic spelled number display")
    register(client, cid, _payer("6222 0000 3333 4444"))
    register(client, cid, PAYEE)
    track_all(client, cid)
    rows = database.q_raw("""select raw_payee_account,payee_account,payee_display_account from effective_flows
        where case_id=? order by id""", [cid])
    assert [tuple(row.values()) for row in rows] == [
        ("6222 0000 3333 4444", LI, "6222 0000 3333 4444"), (LI, LI, LI)]


def test_two_spellings_without_the_plain_number_meet_on_the_key(client, make_case):
    cid = make_case("Synthetic two spellings")
    register(client, cid, _payer("6222 0000 3333 4444"))
    register(client, cid, ("zhang2.csv", (HEAD + f"2026-01-09 10:00:00,{ZHANG},张三,6222-0000-3333-4444,李四,借,7.00,893.00,SYN-PAY-009\n").encode()))
    track_all(client, cid)
    assert _graph(client, cid) == (2, [(ZHANG, LI, 2)], sorted([ZHANG, LI]), 0)


def test_a_spelling_alone_keeps_its_form(client, make_case):
    """Nothing else in the case is written as this number: no node is renamed."""
    cid = make_case("Synthetic spelling alone")
    register(client, cid, _payer("6222 0000 3333 4444"))
    track_all(client, cid)
    assert _graph(client, cid) == (1, [(ZHANG, "6222 0000 3333 4444", 1)], sorted([ZHANG, "6222 0000 3333 4444"]), 0)


def test_a_card_spelled_with_spaces_is_still_its_accounts(client, make_case):
    """F34 with F15: Li Si's ledger states her card, written with spaces, beside her account."""
    card, account = "6222000011112222", "6230000000000002"
    cid = make_case("Synthetic spelled card")
    register(client, cid, ("zhang.csv", (HEAD + f"2026-01-02 10:00:00,{ZHANG},张三,{card},李四,借,100.00,900.00,SYN-PAY-002\n").encode()))
    register(client, cid, ("li.csv", ("交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
                                      f"2026-01-02 10:00:30,{account},6222 0000 1111 2222,李四,{ZHANG},张三,贷,100.00,600.00,SYN-PAY-002\n").encode()))
    track_all(client, cid)
    confirm_payment(client, cid, ZHANG, account)
    assert _graph(client, cid) == (1, [(ZHANG, account, 1)], sorted([ZHANG, account]), 0)


def test_letters_and_digits_that_differ_stay_two_accounts(client, make_case):
    """Both count. That the two books write one bank number for them is asked about, never folded."""
    cid = make_case("Synthetic different numbers")
    register(client, cid, _payer("6222 0000 3333 4445", name="王五"))
    register(client, cid, PAYEE)
    track_all(client, cid)
    assert _graph(client, cid) == (2, [(ZHANG, "6222 0000 3333 4445", 1), (ZHANG, LI, 1)],
                                   sorted([ZHANG, LI, "6222 0000 3333 4445"]), 1)


def test_the_sources_say_the_spelling_also_while_joins_run_as_written(client, database, make_case):
    """Beside an import the reading is asked for by number and joins no record of the case (``account_keys.readings``)."""
    cid = make_case("Synthetic spelled number, its sources")
    register(client, cid, _payer("6222 0000 3333 4444"))
    register(client, cid, PAYEE)
    flows = {row["payee_account"]: row["id"] for row in database.q_raw("select id,payee_account from flows where case_id=?", [cid])}
    said = [f"写法“6222 0000 3333 4444”按字母数字比较键读作账号 {LI}（规则）"]

    def told():
        return [account_keys.readings(cid, [flows[number]]) for number in ("6222 0000 3333 4444", LI)]
    assert told() == [said, []]
    with database.import_transaction(single_thread=True):
        assert told() == [said, []]
