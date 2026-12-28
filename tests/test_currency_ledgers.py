"""A bank writes the ledger of one currency as the account's number, the currency's code and a digit.

Such a number is the account where the registers say so; its ledgers stay apart by currency. A character no reader
sees is no part of a number either. All values are synthetic.
"""
import pytest

from test_folder_evidence import accepted, account, table, transaction
from test_one_node_per_number import _facts, _plain

STEM, PEER, SHOP = "600000000011", "6222000000000026", "6222000000000034"
CARDS = "6222000000000107", "6222000000000206"
CNY, USD = STEM + "CNY0", STEM + "USD0"
OWN = [("2026-01-05 10:00:00", "进", "1000.00", "1000.00", SHOP, "丁"), ("2026-01-06 10:00:00", "出", "500.00", "500.00", PEER, "乙"),
       ("2026-01-07 10:00:00", "进", "5.00", "505.00", SHOP, "丁")]
DOLLARS = [("2026-01-05 10:30:00", "进", "70.00", "70.00", SHOP, "丁"), ("2026-01-06 10:30:00", "出", "20.00", "50.00", PEER, "乙"),
           ("2026-01-07 10:30:00", "进", "5.00", "55.00", SHOP, "丁")]


def _bank(client, cid, number, rows, currency="CNY", name="t.csv"):
    accepted(client, cid, [(name, table("transaction", [transaction(**{
        "交易账号": "" if number in CARDS else number, "交易卡号": number if number in CARDS else "", "交易时间": r[0], "收付标志": r[1], "交易金额": r[2], "交易余额": r[3], "交易对手账卡号": r[4],
        "对手户名": r[5], "对手开户银行": "", "交易币种": currency, "交易流水号": f"SYN-{number[-4:]}{k:06d}"}) for k, r in enumerate(rows)]))])


def _registers(client, cid, numbers=(STEM,), children=(), holder="甲"):
    members = [("accounts.csv", table("account", [account(number=number, card="", **{"账户开户名称": holder}) for number in numbers]))] if numbers else []
    if children:
        members.append(("sub.csv", table("subaccount", [
            {"银行名称": "Synthetic bank", "开户账号": parent, "子账户账号": child, "币种": child[-4:-1]} for parent, child in children])))
    accepted(client, cid, members)


def _keys(database, cid):
    return {tuple(row.values()) for row in database.q_raw(
        """select distinct raw_self_account,coalesce(e.account_number,f.self_account),f.currency from effective_flows f
           left join resolution_entities e on e.case_id=f.case_id and e.entity_id=f.self_account where f.case_id=?""", [cid])}


@pytest.mark.parametrize("numbers,children", [((STEM,), ()), ((), ((STEM, CNY), (STEM, USD))), ((STEM,), ((STEM, CNY),))])
@pytest.mark.parametrize("form", ["bank", "plain"])
@pytest.mark.parametrize("registers_first", [True, False])
def test_the_ledgers_of_two_currencies_are_one_account_and_stay_two_ledgers(
        client, database, make_case, numbers, children, form, registers_first):
    cid = make_case(f"SYN currency ledgers {numbers} {children} {form} {registers_first}")
    if registers_first:
        _registers(client, cid, numbers, children)
    _bank(client, cid, CNY, OWN)
    _bank(client, cid, USD, DOLLARS, "USD")
    received = [("2026-01-05 09:00:00", "进", "10.00", "10.00", SHOP, "丁"), ("2026-01-06 10:00:02", "进", "500.00", "510.00", STEM, "甲"),
                ("2026-01-07 10:00:00", "进", "5.00", "515.00", SHOP, "丁")]
    (_plain if form == "plain" else lambda client, cid, name, rows, number: _bank(client, cid, number, rows, name=name))(client, cid, "p.csv", received, PEER)
    if not registers_first:
        _registers(client, cid, numbers, children)
    assert _keys(database, cid) == {(CNY, STEM, "CNY"), (USD, STEM, "USD"), (PEER, PEER, "CNY")}
    # The payment the other ledger names by the account's number alone is the one CNY0 books.
    assert {node["account"] for node in client.get("/api/graph", params={"case_id": cid}).json()["nodes"]} <= {STEM, PEER, SHOP}
    [pair] = database.q_raw("select flow_id,kept_id from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])
    assert {row["amount"] for row in database.q_raw("select amount from flows where id in (?,?)", [pair["flow_id"], pair["kept_id"]])} == {500}
    balances = {row["currency"]: row["n"] for row in database.q_raw(
        "select currency,count(*) n from effective_flows where case_id=? and self_account=? group by 1", [cid, STEM])}
    assert balances == {"CNY": 3, "USD": 3}


@pytest.mark.parametrize("numbers,children,own", [
    ((STEM,), (), [(STEM + "CNY0", "CNY"), (STEM + "CNY1", "CNY")]),              # two balances of one currency
    ((STEM,), ((STEM, STEM + "CNY0"), (STEM, STEM + "CNY1")), [(STEM + "CNY0", "CNY"), (STEM + "CNY1", "CNY")]),
    ((STEM,), (), [(STEM, "CNY"), (CNY, "CNY")]),                                 # the account keeps a ledger itself
    ((), (), [(CNY, "CNY")]),                                                     # nothing holds the number before the code
    ((STEM,), (("600000000022", CNY),), [(CNY, "CNY")]),                          # registered to another account
    ((STEM,), (), [(STEM + "ABC0", "CNY")]),                                      # no currency
])
def test_a_number_is_left_alone_where_two_ledgers_would_meet_or_nothing_says_whose_it_is(client, database, make_case, numbers, children, own):
    cid = make_case(f"SYN left alone {children} {own}")
    if numbers or children:
        _registers(client, cid, numbers, children)
    for number, currency in own:
        _bank(client, cid, number, OWN, currency, name=number + ".csv")
    assert _keys(database, cid) == {(number, number, currency) for number, currency in own}


def test_a_card_of_two_currency_ledgers_runs_no_two_balances_into_one(client, database, make_case):
    """One card is registered beside both ledgers, and a table of the card alone has yuan rows, as CNY0 has."""
    cid, card = make_case("SYN card of two currency ledgers"), "6222000000000107"
    accepted(client, cid, [("accounts.csv", table("account", [account(number=n, card=c) for n, c in ((STEM, ""), (CNY, card), (USD, card))]))])
    _bank(client, cid, CNY, OWN)
    accepted(client, cid, [("card.csv", table("transaction", [transaction(**{
        "交易账号": "", "交易卡号": card, "交易时间": "2026-01-05 12:00:00", "交易金额": "5.00", "交易余额": "305.00", "收付标志": "进", "交易对手账卡号": SHOP})]))])
    assert _keys(database, cid) == {(CNY, CNY, "CNY"), (card, card, "CNY")}


def test_a_ledger_without_records_does_not_hide_that_its_card_keeps_one(client, database, make_case):
    cid, card, other = make_case("SYN card of a silent ledger"), "6222000000000107", STEM + "CNY1"
    accepted(client, cid, [("accounts.csv", table("account", [account(number=n, card=c) for n, c in ((STEM, ""), (CNY, card))]))])
    _bank(client, cid, other, OWN)
    accepted(client, cid, [("card.csv", table("transaction", [transaction(**{
        "交易账号": "", "交易卡号": card, "交易时间": "2026-01-05 12:00:00", "交易金额": "5.00", "交易余额": "305.00", "收付标志": "进", "交易对手账卡号": SHOP})]))])
    keys = _keys(database, cid)
    assert (other, other, "CNY") in keys and len({node for _, node, _ in keys}) == 2



def _carded(client, cid, *links):
    accepted(client, cid, [("accounts.csv", table("account", [account(number=n, card=c, **{"账户开户名称": "甲"}) for n, c in links]))])


def _card_book(client, cid, card, balance):
    accepted(client, cid, [(card + ".csv", table("transaction", [transaction(**{
        "交易账号": "", "交易卡号": card, "交易时间": "2026-01-05 12:00:00", "交易金额": "5.00", "交易余额": balance, "收付标志": "进",
        "交易对手账卡号": SHOP, "交易流水号": "SYN-" + card[-4:]})]))])


@pytest.mark.parametrize("links,books", [
    (((STEM, ""), (CNY, CARDS[0])), (STEM, CARDS[0])),
    (((STEM, ""), (CNY, CARDS[0]), (STEM + "CNY1", CARDS[1])), CARDS),
    (((STEM, CARDS[1]), (CNY, CARDS[0])), CARDS),
    (((STEM, ""), (CNY, CARDS[0]), (USD, CARDS[0])), (STEM, CARDS[0]))])
def test_two_ledgers_of_one_currency_stay_two_where_only_a_card_is_printed(client, database, make_case, links, books):
    cid = make_case(f"SYN only cards printed {links} {books}")
    _carded(client, cid, *links)
    for number in books:
        _bank(client, cid, number, OWN) if number == STEM else _card_book(client, cid, number, "3" + number[-3:] + ".00")
    assert len({node for _, node, _ in _keys(database, cid)}) == 2


def test_a_card_of_both_currencies_is_the_account_where_no_two_ledgers_meet(client, database, make_case):
    cid = make_case("SYN one card of both currencies")
    _carded(client, cid, (STEM, ""), (CNY, CARDS[0]), (USD, CARDS[0]))
    _card_book(client, cid, CARDS[0], "305.00")
    _bank(client, cid, USD, DOLLARS, "USD")
    assert _keys(database, cid) == {(CARDS[0], STEM, "CNY"), (USD, STEM, "USD")}


@pytest.mark.parametrize("links", [((STEM, CARDS[0]), (CNY, CARDS[0])), ((STEM, CARDS[0]), (CNY, CARDS[0]), (USD, CARDS[0]))])
def test_a_card_registered_with_the_account_and_its_ledgers_is_the_accounts(client, database, make_case, links):
    """B pays the card 500, which the account's own ledger books."""
    cid = make_case(f"SYN card of account and ledgers {links}")
    _carded(client, cid, *links)
    _bank(client, cid, STEM, [("2026-01-05 11:00:00", "进", "1000.00", "1000.00", SHOP, "丁"), ("2026-01-06 10:00:02", "进", "500.00", "1500.00", PEER, "乙"),
                              ("2026-01-07 11:00:00", "进", "5.00", "1505.00", SHOP, "丁")])
    _bank(client, cid, PEER, [("2026-01-05 10:00:00", "进", "5000.00", "5000.00", SHOP, "丁"), ("2026-01-06 10:00:00", "出", "500.00", "4500.00", CARDS[0], "甲"),
                              ("2026-01-07 10:00:00", "进", "5.00", "4505.00", SHOP, "丁")], name="b.csv")
    flows, total, pages, _ = _facts(client, database, cid)
    assert (flows, total, set(pages)) == (5, "6510.00", {STEM, PEER, SHOP})


@pytest.mark.parametrize("cards", ["", "whole", "split"])
def test_a_second_ledger_named_only_as_a_counterparty_is_not_the_first(client, database, make_case, cards):
    """B pays 500 to CNY1 and 500 to CNY0, or to their cards; only CNY0's ledger is in the case, and it books its own 500 once."""
    cid = make_case(f"SYN second ledger only named {cards}")
    first, second = CARDS if cards else (CNY, STEM + "CNY1")
    if cards:
        _carded(client, cid, (STEM, ""), (CNY, first), (STEM + "CNY1", second))
        second = f"{second[:4]} {second[4:8]} {second[8:12]} {second[12:]}" if cards == "split" else second
    else:
        _registers(client, cid)
    _bank(client, cid, PEER, [("2026-01-05 10:00:00", "进", "5000.00", "5000.00", SHOP, "丁"),
                              ("2026-01-06 10:00:00", "出", "500.00", "4500.00", second, "甲"),
                              ("2026-01-06 10:00:30", "出", "500.00", "4000.00", first, "甲"),
                              ("2026-01-07 10:00:00", "进", "5.00", "4005.00", SHOP, "丁")])
    _bank(client, cid, first, [("2026-01-05 11:00:00", "进", "1000.00", "1000.00", SHOP, "丁"),
                             ("2026-01-06 10:00:31", "进", "500.00", "1500.00", PEER, "乙"),
                             ("2026-01-07 11:00:00", "进", "5.00", "1505.00", SHOP, "丁")], name="o.csv")
    flows, total, _, _ = _facts(client, database, cid)
    assert (flows, total) == (6, "7010.00") and (first, STEM, "CNY") in _keys(database, cid)


def test_the_register_may_write_the_account_by_its_card(client, database, make_case):
    cid, card = make_case("SYN parent by its card"), "6222000000000107"
    accepted(client, cid, [("accounts.csv", table("account", [account(number=STEM, card=card)])),
                           ("sub.csv", table("subaccount", [{"银行名称": "Synthetic bank", "开户账号": card, "子账户账号": CNY, "币种": "CNY"}]))])
    _bank(client, cid, CNY, OWN)
    assert database.q_raw("select entity_id,kind from resolution_entities where case_id=? and account_number=?", [cid, STEM]) == [
        {"entity_id": STEM, "kind": "account"}]
    assert _keys(database, cid) == {(CNY, STEM, "CNY")}


def test_another_holder_keeps_the_number_apart(client, database, make_case):
    cid = make_case("SYN currency ledger of another holder")
    _registers(client, cid, (STEM,), holder="甲")
    _registers(client, cid, (CNY,), holder="戊")
    _bank(client, cid, CNY, OWN)
    assert _keys(database, cid) == {(CNY, CNY, "CNY")}


def test_money_moved_between_two_currencies_stays_inside_the_account(client, database, make_case):
    cid = make_case("SYN between currencies")
    _registers(client, cid)
    _bank(client, cid, CNY, [OWN[0], ("2026-01-06 10:00:00", "出", "70.00", "930.00", USD, "甲")])
    _bank(client, cid, USD, [("2026-01-06 10:00:00", "进", "10.00", "10.00", CNY, "甲")], "USD")
    assert _keys(database, cid) == {(CNY, STEM, "CNY"), (USD, STEM, "USD")}
    moved = database.q_raw("""select currency,own_transfer,payer_account,payee_account from effective_flows
        where case_id=? and trade_time>='2026-01-06' order by currency""", [cid])
    assert [(row["currency"], row["own_transfer"]) for row in moved] == [("CNY", "out"), ("USD", "in")]
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert all(edge["source"] != edge["target"] for edge in graph["edges"])


@pytest.mark.parametrize("mark", ["\u200b", "\ufeff", "\u200e", "\u00a0", "\u3000", "\t"], ids=ascii)
@pytest.mark.parametrize("form", ["bank", "plain"])
def test_a_character_no_reader_sees_is_no_part_of_a_number(client, database, make_case, mark, form):
    """The payer's table hides one inside its own number and the payee's; the payment still counts once."""
    payee, payer = SHOP[:-2] + "42", PEER
    cid = make_case(f"SYN hidden character {ascii(mark)} {form}")
    hidden = lambda number: number[:4] + mark + number[4:]
    rows = [("2026-01-05 10:00:00", "进", "1000.00", "1000.00", SHOP, "丁"), ("2026-01-06 10:00:00", "出", "500.00", "500.00", hidden(payee), "甲"),
            ("2026-01-07 10:00:00", "进", "5.00", "505.00", SHOP, "丁")]
    (_bank(client, cid, hidden(payer), rows) if form == "bank" else _plain(client, cid, "b.csv", rows, hidden(payer), serial="SYNB"))
    _plain(client, cid, "a.csv", [("2026-01-05 11:00:00", "进", "50.00", "50.00", SHOP, "丁"), ("2026-01-06 10:00:02", "进", "500.00", "550.00", payer, "乙"),
                                  ("2026-01-07 11:00:00", "进", "5.00", "555.00", SHOP, "丁")], payee)
    flows, total, pages, _ = _facts(client, database, cid)
    assert (flows, total, set(pages)) == (5, "1560.00", {payer, payee, SHOP})
    # The original cell stays as written.
    assert hidden(payer) in {row["self_account"] for row in database.q_raw("select self_account from flows where case_id=?", [cid])}


def test_the_account_keeps_the_bank_its_register_states_whatever_a_payer_writes_beside_it(client, database, make_case):
    """B writes another text beside the account's number; the ledgers' own rows, which write no bank, still have theirs."""
    cid = make_case("SYN bank of the account")
    _registers(client, cid, (STEM,), ((STEM, CNY),))
    _bank(client, cid, CNY, OWN)
    accepted(client, cid, [("b.csv", table("transaction", [transaction(**{
        "交易账号": PEER, "交易卡号": "", "交易时间": "2026-01-06 09:00:00", "收付标志": "出", "交易金额": "5.00", "交易余额": "5.00",
        "交易对手账卡号": STEM, "对手户名": "甲", "对手开户银行": "合成银行某支行", "交易流水号": "SYN-B1"})]))])
    banks = {row["bank"] for row in database.q_raw(
        """select case when self_account=payer_account then payer_bank else payee_bank end bank
           from effective_flows where case_id=? and raw_self_account=?""", [cid, CNY])}
    assert banks == {"Synthetic bank"}
    assert database.q_raw("select payee_bank from effective_flows where case_id=? and raw_self_account=?", [cid, PEER]) == [{"payee_bank": "合成银行某支行"}]
