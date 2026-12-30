"""One number has one node, whichever kind of table, side or column writes it and in whichever order files come.

B pays 500 to A's card and both keep a ledger. Each ledger comes as an ordinary table or in the bank's 28
columns, A's prints the card, the account or both, and the account register comes first, last or never. The
500 stands in both ledgers and counts once wherever the case says whose card it is. All values are synthetic.
"""
from itertools import permutations, product

import pytest

from test_card_ledger_direction import _csv
from test_cross_source_support import register
from test_folder_evidence import accepted, account, table, transaction
from test_ledger_mirror_pairs import track_all

A, B, CARD, SHOP = "6222000000000018", "6222000000000026", "6222000000000107", "6222000000000034"
OTHER = "6222000000000042"
PAYER = [("2026-01-05 10:00:00", "进", "1000.00", "1000.00", SHOP, "丁"),
         ("2026-01-06 10:00:00", "出", "500.00", "500.00", CARD, "甲"),
         ("2026-01-07 10:00:00", "进", "5.00", "505.00", SHOP, "丁")]
PAYEE = [("2026-01-05 11:00:00", "进", "50.00", "50.00", SHOP, "丁"),
         ("2026-01-06 10:00:02", "进", "500.00", "550.00", B, "乙"),
         ("2026-01-07 11:00:00", "进", "5.00", "555.00", SHOP, "丁")]


def _plain(client, cid, name, rows, number="", card="", serial=""):
    head = ["交易时间", "本方账号", "本方卡号", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "交易流水号"]
    lines = [[r[0], number, card, r[4], r[5], r[1], r[2], r[3], "CNY", f"{serial or (number or card)[-4:]}{k:08d}"] for k, r in enumerate(rows)]
    keep = [k for k in range(len(head)) if k not in (1, 2) or [number, card][k - 1]]
    register(client, cid, (name, _csv([head[k] for k in keep], [[line[k] for k in keep] for line in lines])))


def _bank(client, cid, name, rows, number="", card="", serial=""):
    accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{
        "交易账号": number, "交易卡号": card, "交易时间": r[0], "收付标志": r[1], "交易金额": r[2], "交易余额": r[3],
        "交易对手账卡号": r[4], "对手户名": r[5], "对手开户银行": "", "交易流水号": f"{serial or (number or card)[-4:]}{k:08d}"})
        for k, r in enumerate(rows)]))])


def _register(client, cid, *links):
    accepted(client, cid, [("accounts.csv", table("account", [account(number=number, card=card, **{"账户开户名称": "甲"}) for number, card in links]))])


FORMS = {"plain": _plain, "bank": _bank}
PRINTED = {"card": ("", CARD), "account": (A, ""), "both": (A, CARD)}


def _facts(client, database, cid):
    """The counted payments, the lines and every account's in and out, by the number a node stands for."""
    named = {row["entity_id"]: row["account_number"] for row in database.q_raw(
        "select entity_id,account_number from resolution_entities where case_id=?", [cid])}
    track_all(client, cid)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    stats = client.get("/api/stats", params={"case_id": cid}).json()
    pages = {}
    for node in {node["account"] for node in graph["nodes"]}:
        page = client.get(f"/api/accounts/{node}/profile", params={"case_id": cid}).json()
        pages[named.get(node, node)] = tuple(total["amount"] for side in ("in", "out") for total in page[f"{side}_totals"])
    assert len(pages) == len(graph["nodes"]), "one number stands on two nodes"
    return (stats["flows"], stats["amount_totals"][0]["amount"], pages,
            sorted((named.get(edge["source"], edge["source"]), named.get(edge["target"], edge["target"]), edge["cnt"], edge["total"])
                   for edge in graph["edges"]))


def _case(client, database, make_case, payer, payee, printed, payee_first, listed):
    cid = make_case(f"SYN {payer} {payee} {printed} {payee_first} {listed}")
    if listed == "first":
        _register(client, cid, (A, CARD))
    books = [lambda: FORMS[payer](client, cid, "b.csv", PAYER, B),
             lambda: FORMS[payee](client, cid, "a.csv", PAYEE, *PRINTED[printed])]
    for load in reversed(books) if payee_first else books:
        load()
    if listed == "last":
        _register(client, cid, (A, CARD))
    return _facts(client, database, cid)


def _expected(printed, listed):
    if printed == "account" and listed == "never":
        # Nothing says whose card it is: two numbers, two nodes, both records counted.
        return (6, "2060.00", {A: ("555.00",), B: ("1005.00", "1000.00"), CARD: ("500.00",), SHOP: ("1060.00",)},
                sorted([(B, A, 1, "500.00"), (B, CARD, 1, "500.00"), (SHOP, A, 2, "55.00"), (SHOP, B, 2, "1005.00")]))
    own = CARD if printed == "card" and listed == "never" else A
    return (5, "1560.00", {own: ("555.00",), B: ("1005.00", "500.00"), SHOP: ("1060.00",)},
            sorted([(B, own, 1, "500.00"), (SHOP, own, 2, "55.00"), (SHOP, B, 2, "1005.00")]))


def _covering(settings):
    """A few of all the combinations, in which any two settings still meet in every way."""
    every = list(product(*settings))
    pairs = lambda case: {(i, case[i], k, case[k]) for i in range(len(case)) for k in range(i)}
    missing, chosen = set().union(*map(pairs, every)), []
    while missing:
        chosen.append(max(every, key=lambda case: len(pairs(case) & missing)))
        missing -= pairs(chosen[-1])
    return chosen


@pytest.mark.parametrize("payer,payee,printed,payee_first,listed",
                         _covering([FORMS, FORMS, PRINTED, (False, True), ("never", "first", "last")]))
def test_the_payment_to_a_card_counts_once_in_any_table_and_order(client, database, make_case, payer, payee, printed, payee_first, listed):
    assert _case(client, database, make_case, payer, payee, printed, payee_first, listed) == _expected(printed, listed)


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("holder,named,apart", [
    ("甲", "乙", True), ("张三", "张三丰", True), ("合成贸易有限公司", "合成贸易", False), ("张三", "张*", False),
    ("张三", "张三（活期）", False), ("张三", "待清算款项", False), ("张三", "合成银行某支行", False), ("张三", "理财产品", False)])
def test_a_payment_to_a_registered_card_under_another_name_waits_with_a_dot(client, database, make_case, form, holder, named, apart):
    """Only the register gives A the card, and B pays the card under ``named``. Another person's name keeps it apart:
    the payment and A's receipt each count until someone answers, and never without a dot. A name cut short, masked or
    annotated, or a subject of the bank's own books, names no other person: one payment."""
    cid = make_case(f"SYN registered and named {form} {holder} {named}")
    accepted(client, cid, [("accounts.csv", table("account", [account(number=A, card=CARD, **{"账户开户名称": holder})]))])
    FORMS[form](client, cid, "b.csv", [(*row[:5], named if row[4] == CARD else row[5]) for row in PAYER], B)
    FORMS[form](client, cid, "a.csv", PAYEE, A)
    track_all(client, cid)
    graph, stats = (client.get(path, params={"case_id": cid}).json() for path in ("/api/graph", "/api/stats"))
    assert (stats["flows"], stats["amount_totals"][0]["amount"], len(graph["mirror_pending"])) == (
        (6, "2060.00", 1) if apart else (5, "1560.00", 0))
    if not apart:
        return
    # The answer is about the card: with it the register's word holds, and taken back it does not.
    [group] = graph["mirror_pending"]
    for verdict, flows in (("same", 5), ("separate", 6), ("same", 5)):
        answer = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": verdict,
            "analysis_revision": client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]})
        assert answer.status_code == 200, answer.text
        assert client.get("/api/stats", params={"case_id": cid}).json()["flows"] == flows


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("listed", ["first", "last"])
def test_one_ledger_printed_under_the_card_and_the_account_counts_once(client, database, make_case, form, listed):
    """The bank prints one ledger twice, headed by the account and by its card: the same records, once."""
    cid = make_case(f"SYN printed twice {form} {listed}")
    if listed == "first":
        _register(client, cid, (A, CARD))
    FORMS[form](client, cid, "a.csv", PAYEE, A, serial="7001")
    FORMS[form](client, cid, "card.csv", PAYEE, "", CARD, serial="7001")
    if listed == "last":
        _register(client, cid, (A, CARD))
    assert _facts(client, database, cid) == (
        3, "555.00", {A: ("555.00",), B: ("500.00",), SHOP: ("55.00",)}, [(B, A, 1, "500.00"), (SHOP, A, 2, "55.00")])


@pytest.mark.parametrize("forms", [("plain", "plain", "plain"), ("plain", "plain", "bank"), ("bank", "bank", "bank")])
@pytest.mark.parametrize("named", [True, False])
def test_the_payer_still_pairs_with_a_ledger_printed_twice(client, database, make_case, forms, named):
    """The second print repeats the first one's records, whether or not it names the counterparties."""
    cid = make_case(f"SYN payer and two prints {forms} {named}")
    payer, first, again = (FORMS[form] for form in forms)
    payer(client, cid, "b.csv", PAYER, B)
    _register(client, cid, (A, CARD))
    first(client, cid, "a.csv", PAYEE, A, serial="7001")
    again(client, cid, "card.csv", PAYEE if named else [(*row[:4], "", "") for row in PAYEE], "", CARD, serial="7001")
    assert _facts(client, database, cid) == _expected("account", "first")


@pytest.mark.parametrize("serial,other", [("无", OTHER), ("无", SHOP), ("0", SHOP), ("--", SHOP), ("SYN7001", OTHER)])
def test_two_payments_are_not_one_ledger_printed_twice(client, database, make_case, serial, other):
    """A placeholder numbers nothing, and two counterparties are two payments."""
    cid = make_case(f"SYN not printed twice {serial} {other}")
    _register(client, cid, (A, CARD))
    head = "交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,余额,币种,交易流水号"
    for name, own, counter in (("a.csv", A, SHOP), ("card.csv", CARD, other)):
        register(client, cid, (name, f"{head}\n2026-01-06 10:00:00,{own},{counter},丁,出,500.00,0.00,CNY,{serial}\n".encode()))
    flows, total, pages, _ = _facts(client, database, cid)
    assert (flows, total, pages[A]) == (2, "1000.00", ("1000.00",))


@pytest.mark.parametrize("number", ["", SHOP])
def test_two_names_are_two_counterparties_of_two_payments(client, database, make_case, number):
    cid = make_case(f"SYN two names {number}")
    _register(client, cid, (A, CARD))
    for name, own, counter, called in (("a.csv", (A, ""), number, "丁"), ("card.csv", ("", CARD), "", "戊")):
        _plain(client, cid, name, [("2026-01-06 10:00:00", "出", "500.00", "0.00", counter, called)], *own, serial="7001")
    assert _facts(client, database, cid)[:2] == (2, "1000.00")


@pytest.mark.parametrize("order", permutations(range(3)))
def test_the_print_that_names_the_payer_stands_for_an_unnumbered_print(client, database, make_case, order):
    cid = make_case(f"SYN asked and named {order}")
    _register(client, cid, (A, CARD))
    _plain(client, cid, "b.csv", PAYER, B)
    head = ["交易时间", "本方账号", "收付标志", "交易金额", "余额", "币种"]
    unnumbered = _csv(head, [[row[0], A, row[1], row[2], row[3], "CNY"] for row in PAYEE])
    steps = [lambda: _plain(client, cid, "a.csv", [(*row[:4], "", "") for row in PAYEE], A, serial="7001"),
             lambda: register(client, cid, ("again.csv", unnumbered)),
             lambda: _plain(client, cid, "card.csv", PAYEE, "", CARD, serial="7001")]
    for place in order:
        steps[place]()
    # One moment to the second, one balance after it: the print without the number is the numbered row's own.
    # The three pairs are on record as judged one, others may be as counted once; none is left to ask about.
    judged = {row["judged"]: row["n"] for row in database.q_raw("select judged,count(*) n from same_side_group_pairs where case_id=? group by 1", [cid])}
    assert judged["same"] == 3 and judged.keys() <= {"same", "counted"}
    pairs = database.q_raw("""select a.trade_time, a.amount, b.trade_time other_time, b.amount other_amount,
            a.currency, b.currency other_currency, a.id one_id, b.id other_id
        from same_side_group_pairs p join flows a on p.case_id=a.case_id and p.left_id=a.id
        join flows b on p.case_id=b.case_id and p.right_id=b.id where p.case_id=?""", [cid])
    assert len({frozenset((p["one_id"], p["other_id"])) for p in pairs}) == len(pairs)
    assert all((p["trade_time"], p["amount"], p["currency"]) ==
               (p["other_time"], p["other_amount"], p["other_currency"]) for p in pairs)
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["undecided_groups"] == []
    assert _facts(client, database, cid)[:2] == (5, "1560.00")
    # Without the numbered print the other two state what they state alone.
    [source] = database.q_raw("select source_id from import_sources where case_id=? and filename='a.csv'", [cid])
    [batch] = database.q_raw("select batch_id from import_source_operations where case_id=? and source_id=?", [cid, source["source_id"]])
    client.delete(f"/api/v1/cases/{cid}/sources/{source['source_id']}/operation",
                  params={"expected_batch_id": str(batch["batch_id"])}).raise_for_status()
    alone = make_case(f"SYN asked and named {order} alone")
    _register(client, alone, (A, CARD))
    _plain(client, alone, "b.csv", PAYER, B)
    steps = [None, lambda: register(client, alone, ("again.csv", unnumbered)),
             lambda: _plain(client, alone, "card.csv", PAYEE, "", CARD, serial="7001")]
    for place in order:
        if place:
            steps[place]()
    assert _facts(client, database, cid)[:2] == _facts(client, database, alone)[:2]


def test_an_unnumbered_print_and_the_card_print_count_the_payment_once(client, database, make_case):
    """The account's file twice, once without the number, is one payment by its moment and balance; the card's print adds nothing."""
    cid = make_case("SYN unnumbered and printed")
    head = ["交易时间", "本方账号", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种"]
    row = ["2026-01-06 10:00:02", A, B, "乙", "进", "500.00", "550.00", "CNY"]
    _register(client, cid, (A, CARD))
    register(client, cid, ("a.csv", _csv([*head, "交易流水号"], [[*row, "SYN7001"]])))
    register(client, cid, ("again.csv", _csv(head, [row])))
    assert _facts(client, database, cid)[:2] == (1, "500.00")
    register(client, cid, ("card.csv", _csv([*head, "交易流水号"], [[row[0], CARD, *row[2:], "SYN7001"]])))
    assert _facts(client, database, cid)[:2] == (1, "500.00")
    assert not database.q_raw("select 1 from same_side_group_pairs where case_id=? and judged is null", [cid])


@pytest.mark.parametrize("separator", [" ", "-"])
@pytest.mark.parametrize("which", ["all", "card"])
def test_a_number_written_in_groups_is_the_same_card(client, database, make_case, separator, which):
    def grouped(number):
        return separator.join(number[place:place + 4] for place in range(0, 16, 4))

    cid = make_case(f"SYN grouped {separator!r} {which}")
    account_as = grouped if which == "all" else str
    _plain(client, cid, "b.csv", [(*row[:4], grouped(CARD) if row[4] == CARD else row[4], row[5]) for row in PAYER], account_as(B))
    _plain(client, cid, "a.csv", [(*row[:4], account_as(B) if row[4] == B else row[4], row[5]) for row in PAYEE],
           account_as(A), grouped(CARD))
    assert _facts(client, database, cid)[:2] == (5, "1560.00")


@pytest.mark.parametrize("third,holder", [("6222 0000 0000 0107", "甲"), (CARD, "甲某")])
def test_another_grouping_or_holder_of_the_card_changes_nothing(client, database, make_case, third, holder):
    cid, written = make_case(f"SYN another grouping {third}"), "622200-0000000107"
    _plain(client, cid, "b.csv", [(*row[:4], written if row[4] == CARD else row[4], row[5]) for row in PAYER], B)
    _plain(client, cid, "a.csv", PAYEE, A, written)
    assert _facts(client, database, cid)[:2] == (5, "1560.00")
    _plain(client, cid, "c.csv", [("2026-03-01 10:00:00", "出", "9.00", "9.00", third, holder)], OTHER)
    assert _facts(client, database, cid)[:2] == (6, "1569.00")


@pytest.mark.parametrize("dashed", ["counterparty", "own card", "account"])
def test_a_bank_table_reads_a_number_in_groups_whole(client, database, make_case, dashed):
    cid = make_case(f"SYN bank table groups {dashed}")
    written = "6222-0000-0000-0018" if dashed == "account" else "6222-0000-0000-0107"
    if dashed == "own card":
        _bank(client, cid, "a.csv", PAYEE, A, written)
        _plain(client, cid, "b.csv", PAYER, B)
    else:
        _plain(client, cid, "a.csv", PAYEE, A, CARD)
        _bank(client, cid, "b.csv", [(*row[:4], written if row[4] == CARD else row[4], row[5]) for row in PAYER], B)
    assert _facts(client, database, cid)[:2] == (5, "1560.00")


@pytest.mark.parametrize("payer,payee", [("plain", "bank"), ("bank", "plain")])
@pytest.mark.parametrize("number,own", [("6222-0000-0000-0018", 0), ("622200-0000000018", 0), ("6222-0000-0000-0107", 1)])
def test_a_number_no_table_writes_plain_is_one_node(client, database, make_case, payer, payee, number, own):
    cid = make_case(f"SYN only in groups {payer} {number}")
    FORMS[payer](client, cid, "b.csv", [(*row[:4], number if row[4] == CARD else row[4], row[5]) for row in PAYER], B)
    FORMS[payee](client, cid, "a.csv", PAYEE, *(("", number) if own else (number, "")))
    assert _facts(client, database, cid)[:2] == (5, "1560.00")


@pytest.mark.parametrize("listed", [False, True])
@pytest.mark.parametrize("circle", [False, True])
def test_a_card_beside_another_card_still_leads_to_the_account(client, database, make_case, listed, circle):
    """D is written beside the card and the card beside the account: both are the account's. Numbers that
    name each other in a circle say nothing."""
    cid, second = make_case(f"SYN chain {listed} {circle}"), "6222000000000305"
    row = [("2026-03-01 10:00:00", "进", "8.00", "8.00", SHOP, "丁")]
    _plain(client, cid, "b.csv", PAYER, B)
    _plain(client, cid, "a.csv", PAYEE, A)
    _register(client, cid, (A, CARD)) if listed else _plain(client, cid, "c.csv", row, A, CARD)
    _plain(client, cid, "d.csv", row, CARD, A if circle else second)
    flows, total, pages, _ = _facts(client, database, cid)
    if circle and not listed:
        assert (flows, total) == (8, "2076.00") and CARD in pages
    else:
        assert (flows, total) == ((6, "1568.00") if listed else (7, "1576.00")) and CARD not in pages


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("printed", ["card", "both"])
def test_a_subaccount_table_takes_no_card_from_the_main_account(client, database, make_case, form, printed):
    cid = make_case(f"SYN main and child {form} {printed}")
    _plain(client, cid, "b.csv", PAYER, B)
    FORMS[form](client, cid, "a.csv", PAYEE, *PRINTED[printed])
    if printed == "card":
        _register(client, cid, (A, CARD))
    accepted(client, cid, [("sub.csv", table("subaccount", [
        {"银行名称": "Synthetic bank", "开户账号": A, "子账户账号": "622200000000001801"}]))])
    assert _facts(client, database, cid) == _expected("both", "last")


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("children", [["622200000000001801"], [A], [A, "622200000000001801"], [CARD]])
@pytest.mark.parametrize("listed", ["first", "last"])
def test_a_main_account_written_by_its_card_is_the_account_of_that_card(client, database, make_case, form, children, listed):
    """The register holds the number as the card of one account and never as an account."""
    cid = make_case(f"SYN main card {form} {children} {listed}")
    if listed == "first":
        _register(client, cid, (A, CARD))
    accepted(client, cid, [("sub.csv", table("subaccount", [
        {"银行名称": "Synthetic bank", "开户账号": CARD, "子账户账号": child} for child in children]))])
    _plain(client, cid, "b.csv", PAYER, B)
    FORMS[form](client, cid, "a.csv", PAYEE, A)
    if listed == "last":
        _register(client, cid, (A, CARD))
    assert _facts(client, database, cid) == _expected("both", "last")
    assert not database.q_raw("select 1 from resolution_entities where case_id=? and account_number=?", [cid, CARD])


def test_the_main_account_written_by_card_and_by_number_is_one(client, database, make_case):
    cid, child = make_case("SYN main account twice"), "622200000000001801"
    _register(client, cid, (A, CARD))
    for number, main in enumerate((A, CARD)):
        accepted(client, cid, [(f"sub{number}.csv", table("subaccount", [{"银行名称": "Synthetic bank", "开户账号": main, "子账户账号": child}]))])
    [row] = database.q_raw("""select json_extract_string(details_json,'$.parent_entity_id') parent from resolution_entities
        where case_id=? and account_number=?""", [cid, child])
    assert row["parent"] == A


def test_the_bank_beside_a_card_takes_none_from_its_account(client, database, make_case):
    cid = make_case("SYN bank beside a card")
    _register(client, cid, (A, CARD))
    accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{
        "交易账号": B, "交易卡号": "", "交易时间": "2026-01-06 10:00:00", "收付标志": "出", "交易金额": "5.00", "交易余额": "5.00",
        "交易对手账卡号": CARD, "对手户名": "甲", "对手开户银行": "合成银行某支行", "交易流水号": "SYN-1"})]))])
    accepted(client, cid, [("sub.csv", table("subaccount", [
        {"银行名称": "Synthetic bank branch", "开户账号": CARD, "子账户账号": child} for child in ("", "622200000000001801")]))])
    assert database.q_raw("select bank from resolution_entities where case_id=? and entity_id=?", [cid, A]) == [{"bank": "Synthetic bank"}]


def test_the_bank_of_an_own_ledger_printed_by_card_is_not_the_counterpartys_to_say(client, database, make_case):
    """The own ledger states its bank, whichever number it prints; what another ledger writes beside it takes that away no more."""
    cid = make_case("SYN bank of a card's ledger")
    accepted(client, cid, [("accounts.csv", table("account", [{**account(number=A, card=CARD), "银行名称": ""}]))], scope_bank="")
    _bank(client, cid, "a.csv", PAYEE, "", CARD)
    accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{
        "交易账号": B, "交易卡号": "", "交易时间": "2026-01-06 10:00:00", "收付标志": "出", "交易金额": "500.00", "交易余额": "5.00",
        "交易对手账卡号": A, "对手户名": "甲", "对手开户银行": "合成另一银行", "交易流水号": "SYN-1"})]))])
    assert database.q_raw("select bank from resolution_entities where case_id=? and entity_id=?", [cid, A]) == [{"bank": "Synthetic bank"}]


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("listed", ["first", "last"])
def test_a_payment_to_ones_own_card_stays_inside_the_account(client, database, make_case, form, listed):
    cid = make_case(f"SYN own card {form} {listed}")
    if listed == "first":
        _register(client, cid, (A, CARD))
    FORMS[form](client, cid, "a.csv", PAYER, A)
    if listed == "last":
        _register(client, cid, (A, CARD))
    flows, total, pages, lines = _facts(client, database, cid)
    assert (flows, total, pages[SHOP], pages[A][-1]) == (3, "1505.00", ("1005.00",), "500.00")
    assert CARD not in pages and (SHOP, A, 2, "1005.00") in lines and len(lines) <= 2


@pytest.mark.parametrize("number,folder", [("6222000000000018", False), ("6222000000000018", True), ("10086", False)])
@pytest.mark.parametrize("banks", [("合成银行", ""), ("", "合成银行"), ("合成银行", "合成银行股份有限公司某支行")])
def test_the_own_bank_left_out_or_written_another_way_parts_no_account(client, make_case, number, banks, folder):
    from test_mirror_directory_carrier import _folder

    head = ("交易时间,本方账号,本方户名,本方开户行,对方账号,对方户名,借贷标志,交易金额,交易币种,摘要,交易流水号,"
            "参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号")
    proof = "SYN-BANK,CLR,PAY,R1"
    cid = make_case(f"SYN own bank {number} {banks} {folder}")
    files = [(name, ("\n".join([head, *lines]) + "\n").encode()) for name, lines in (
        ("a.csv", [f"2026-01-05 10:00:00,{number},甲,{banks[0]},{B},乙,借,100.00,CNY,货款,S1,{proof}",
                   f"2026-01-08 10:00:00,{number},甲,{banks[1]},{B},乙,借,30.00,CNY,转账,S2,,,,"]),
        ("b.csv", [f"2026-01-05 10:00:05,{B},乙,,{number},甲,贷,100.00,CNY,收款,S3,{proof}"]))]
    if folder:
        _folder(client, cid, *files)
    else:
        for file in files:
            register(client, cid, file)
    track_all(client, cid)
    stats = client.get("/api/stats", params={"case_id": cid}).json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    if number == "10086":  # no whole number: nothing makes it one account across files, and the pair asks with a dot
        assert (stats["flows"], stats["amount_totals"]) == (3, [{"currency": "CNY", "amount": "230.00"}])
        assert [(len(group["member_ids"]), group["facts"]["amount"]) for group in graph["mirror_pending"]] == [(2, "100.00")]
        return
    assert (stats["flows"], stats["amount_totals"]) == (2, [{"currency": "CNY", "amount": "130.00"}])
    assert sorted(node["account"] for node in graph["nodes"]) == sorted([number, B])


@pytest.mark.parametrize("form", FORMS)
def test_a_short_number_two_banks_give_to_two_holders_is_no_one_account(client, make_case, form):
    cid = make_case(f"SYN two holders {form}")
    accepted(client, cid, [("accounts.csv", table("account", [
        account(number="10086", card="", bank="合成银行", **{"账户开户名称": "甲"}),
        account(number="10086", card="", bank="样例银行", **{"账户开户名称": "乙"})]))], scope_bank=None)
    FORMS[form](client, cid, "b.csv", [[*PAYER[0][:4], "10086", "甲"]], B)
    held = {item["entity_id"] for item in client.get(f"/api/v1/cases/{cid}/resolution").json()["entities"]
            if item["account_number"] == "10086" and item["bank"]}
    [row] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert len(held) == 2 and row["payer_account"] not in held


@pytest.mark.parametrize("folders", [(True, True), (True, False), (False, True)])
def test_two_holders_keep_a_short_number_apart_however_it_is_imported(client, make_case, folders):
    from test_mirror_directory_carrier import _folder

    cid = make_case(f"SYN short number of two {folders}")
    for folder, name, bank, amount in zip(folders, "甲乙", ("合成银行", "样例银行"), ("100.00", "30.00")):
        file = (f"{amount}.csv", ("交易时间,本方账号,本方户名,本方开户行,对方账号,对方户名,借贷标志,交易金额,交易币种\n"
                                  f"2026-01-05 10:00:00,10086,{name},{bank},{SHOP},丁,贷,{amount},CNY\n").encode())
        _folder(client, cid, file) if folder else register(client, cid, file)
    track_all(client, cid)
    assert sorted(edge["total"] for edge in client.get("/api/graph", params={"case_id": cid}).json()["edges"]) == ["100.00", "30.00"]


@pytest.mark.parametrize("number", ["10086", "SYN-A-01", "6222000X0002", "622200YYYY0002"])
@pytest.mark.parametrize("listed", [False, True])
@pytest.mark.parametrize("first", ["folder", "table"])
def test_a_short_or_masked_number_keeps_a_node_in_each_source(client, make_case, number, listed, first):
    """Such a number is no complete one: a folder's ledger and another file's stay two nodes, whatever stands beside
    it (maintainer rule, 2026-12-25). Every record counts."""
    from test_mirror_directory_carrier import _folder

    cid = make_case(f"SYN incomplete {number} {listed} {first}")
    files = [(f"{amount}.csv", ("交易时间,本方账号,本方户名,本方开户行,对方账号,对方户名,借贷标志,交易金额,交易币种\n"
                                f"2026-01-0{day} 10:00:00,{number},甲,合成银行,{SHOP},丁,贷,{amount},CNY\n").encode())
             for day, amount in ((5, "100.00"), (7, "30.00"))]
    steps = [lambda: _folder(client, cid, files[0]), lambda: register(client, cid, files[1])]
    for step in steps if first == "folder" else reversed(steps):
        step()
    if listed:
        accepted(client, cid, [("accounts.csv", table("account", [
            account(number=number, card="", bank="合成银行", **{"账户开户名称": "甲"})]))], scope_bank=None)
    track_all(client, cid)
    assert sorted(edge["total"] for edge in client.get("/api/graph", params={"case_id": cid}).json()["edges"]) == ["100.00", "30.00"]


def _split(client, cid, name, rows, number, card, own=("本方账号", "本方卡号")):
    """A table whose money stands in an income and an expense column."""
    head = ["交易时间", *own, "对方账号", "对方户名", "收入金额", "支出金额", "余额", "币种"]
    register(client, cid, (name, _csv(head, [[r[0], number, card, r[4], r[5], *((r[2], "") if r[1] == "进" else ("", r[2])),
                                              r[3], "CNY"] for r in rows])))


@pytest.mark.parametrize("payer", FORMS)
@pytest.mark.parametrize("first", ["payer", "payee"])
def test_a_table_with_split_amounts_states_its_card_too(client, database, make_case, payer, first):
    cid = make_case(f"SYN split amounts {payer} {first}")
    steps = [lambda: FORMS[payer](client, cid, "b.csv", PAYER, B), lambda: _split(client, cid, "a.csv", PAYEE, A, CARD)]
    for step in steps if first == "payer" else reversed(steps):
        step()
    assert _facts(client, database, cid)[:2] == (5, "1560.00")


def test_a_restored_case_still_knows_the_card_of_split_amounts(client, database, make_case):
    cid = make_case("SYN split amounts restored")
    _plain(client, cid, "b.csv", PAYER, B)
    _split(client, cid, "a.csv", PAYEE, A, CARD)
    package = client.get(f"/api/cases/{cid}/export").content
    assert client.delete(f"/api/cases/{cid}").status_code == 200
    assert client.post("/api/cases/import", files={"file": ("s.fundcase", package)}).status_code == 200
    cid = database.q_raw("select max(id) id from cases")[0]["id"]
    assert not database.q_raw("select 1 from import_identity_cells where case_id=?", [cid])
    assert _facts(client, database, cid)[:2] == (5, "1560.00")


def test_a_withdrawn_split_table_states_no_card(client, database, make_case):
    from test_cross_source_support import withdraw

    cid = make_case("SYN split amounts withdrawn")
    _plain(client, cid, "b.csv", PAYER, B)
    _plain(client, cid, "a.csv", PAYEE, A)
    assert _facts(client, database, cid)[:2] == (6, "2060.00")
    head = ["交易时间", "本方账号", "本方卡号", "对方账号", "对方户名", "收入金额", "支出金额", "余额", "币种"]
    batch = register(client, cid, ("c.csv", _csv(head, [["2026-03-01 10:00:00", A, CARD, SHOP, "丁", "8.00", "", "8.00", "CNY"]])))
    assert _facts(client, database, cid)[:2] == (6, "1568.00")
    withdraw(client, cid, batch)
    assert _facts(client, database, cid)[:2] == (6, "2060.00")


@pytest.mark.parametrize("own", [("查询账号", "本方卡号"), ("本方账号", "查询卡号")])
@pytest.mark.parametrize("split", [True, False])
def test_a_card_of_a_query_column_is_nobodys(client, database, make_case, own, split):
    """Only an own account and an own card of the first tier say whose card it is (identity_complement, B1)."""
    cid = make_case(f"SYN query columns {own} {split}")
    _plain(client, cid, "b.csv", PAYER, B)
    _plain(client, cid, "m.csv", PAYEE, OTHER, CARD)
    row = ("2026-03-01 10:00:00", "进", "9.00", "9.00", SHOP, "丁")
    if split:
        _split(client, cid, "q.csv", [row], A, CARD, own)
    else:
        register(client, cid, ("q.csv", _csv(["交易时间", *own, "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种"],
                                             [[row[0], A, CARD, SHOP, "丁", "进", "9.00", "9.00", "CNY"]])))
    assert _facts(client, database, cid)[:2] == (6, "1569.00")


def test_split_amounts_state_the_card_beside_a_masked_counterparty_too(client, database, make_case):
    """A masked counterparty has the tables read by another profile, without typed evidence anywhere in the case."""
    cid = make_case("SYN split amounts, masked")
    masked = "6222********9999"
    _plain(client, cid, "b.csv", [*PAYER, ("2026-01-08 10:00:00", "出", "1.00", "504.00", masked, "戊")], B)
    _split(client, cid, "a.csv", [*PAYEE, ("2026-01-08 11:00:00", "出", "1.00", "554.00", masked, "己")], A, CARD)
    assert _facts(client, database, cid)[:2] == (7, "1562.00")


@pytest.mark.parametrize("value", ['{"account":"6222000000000018","card":"--"}', '{"account":"6222000000000018"}', "6222000000000107",
                                   '{"account":"6222000000000018","card":"6222000000000018"}', "[]", ""])
def test_a_package_states_an_own_card_whole(value):
    from app import source_ledger

    source_ledger.validate_own_card(source_ledger.own_card(A, CARD))
    with pytest.raises(ValueError):
        source_ledger.validate_own_card(value)


@pytest.mark.parametrize("blank", ["--", "无", "N/A", "长" * 400])
def test_a_card_cell_that_names_none_leaves_the_case_its_package(client, database, make_case, blank):
    cid = make_case("SYN card cell without a card")
    _plain(client, cid, "b.csv", PAYER, B)
    head = ["交易时间", "本方账号", "本方卡号", "对方账号", "对方户名", "收入金额", "支出金额", "余额", "币种"]
    register(client, cid, ("a.csv", _csv(head, [[row[0], A, card, row[4], row[5], row[2], "", row[3], "CNY"]
                                                for row, card in zip(PAYEE, (CARD, "", blank))])))
    assert (facts := _facts(client, database, cid))[:2] == (5, "1560.00")
    assert not database.q_raw("select 1 from flow_source_cards where case_id=? and own_card<>?", [cid, CARD])
    package = client.get(f"/api/cases/{cid}/export").content
    restored = client.post("/api/cases/import", files={"file": ("case.fundcase", package)})
    assert restored.status_code == 200, restored.text
    [latest] = database.q_raw("select max(id) id from cases")
    assert latest["id"] != cid and _facts(client, database, latest["id"]) == facts


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("plain", FORMS)
@pytest.mark.parametrize("written", ["6222-0000-0000-001-8", "62-22000000000018", "62-22-000000-000018"])
def test_a_number_split_anywhere_is_the_number_in_every_kind_of_table(client, database, make_case, order, plain, written):
    """Eight digits or more that agree are one account, whatever names stand beside them (maintainer rule, 2026-12-03)."""
    cid = make_case(f"SYN split anywhere {order} {plain} {written}")
    for load in [lambda: _bank(client, cid, "b.csv", [(*row[:4], written if row[4] == CARD else row[4], "丙某") for row in PAYER], B),
                 lambda: FORMS[plain](client, cid, "a.csv", PAYEE, A)][::order]:
        load()
    _, _, pages, lines = _facts(client, database, cid)
    assert set(pages) == {A, B, SHOP} and {line[:2] for line in lines} == {(SHOP, A), (SHOP, B), (B, A)}


def test_a_record_keeps_the_bank_it_writes_and_takes_the_accounts_only_where_it_writes_none(client, database, make_case):
    cid = make_case("SYN bank as written")
    _register(client, cid, (A, CARD))
    accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{
        "交易账号": B, "交易卡号": "", "交易时间": f"2026-01-06 1{number}:00:00", "收付标志": "出", "交易金额": "5.00", "交易余额": "5.00",
        "交易对手账卡号": CARD, "对手户名": "甲", "对手开户银行": bank, "交易流水号": f"SYN-{number}"}) for number, bank in enumerate(("合成另一银行", "", "无"))]))])
    assert [row["payee_bank"] for row in database.q_raw(
        "select payee_bank from effective_flows where case_id=? order by trade_time", [cid])] == ["合成另一银行", "Synthetic bank", "Synthetic bank"]


@pytest.mark.parametrize("claims,written,missing", [
    ({CARD: {A, OTHER}}, CARD, False), ({CARD: {OTHER}}, CARD, True), ({}, CARD, True), ({}, A, False)])
def test_a_ledger_that_writes_the_others_card_lacks_no_record_of_it(claims, written, missing):
    """A's ledger books a receipt from B; B's writes A's card, which two accounts claim, so it is no one's node."""
    from collections import defaultdict
    from datetime import datetime, timedelta

    from app import balance_chain
    at, key = datetime(2026, 1, 6, 10), (B, "CNY")
    intervals = balance_chain._Movements(lambda: defaultdict(list))
    intervals.cards = claims
    intervals.words = {row: _words(("乙", "甲")) for row in (1, 2, 3)}
    intervals[key, "own"][timedelta()] = [(at, (B, written, "500.00"), 1)]
    intervals[key, "unqualified"][timedelta()] = [(at, (B, A, "500.00"), 2)]
    rows = [{"trade_time": at, "trade_time_utc": None}]
    assert balance_chain._missing_movements(key, at, at, rows, intervals, ()) is missing
    # One record of its own answers one of the other book, not two.
    intervals[key, "unqualified"][timedelta()].append((at, (B, A, "500.00"), 3))
    assert balance_chain._missing_movements(key, at, at, rows, intervals, ()) is True


def _words(names, printed=()):
    from app import balance_chain
    return balance_chain._Words(names, (frozenset(), frozenset(printed)))


@pytest.mark.parametrize("ledger,own,movement,own_says,says,missing", [
    # The card is an account with a ledger, too: what it paid A is not what A paid it, from either ledger.
    (A, (CARD, A), (A, CARD), _words(("甲", "甲")), _words(("甲", "甲")), True),
    (CARD, (A, CARD), (CARD, A), _words(("甲", "甲")), _words(("甲", "甲")), True),
    # B's ledger names the card's other holder, A's holder or nobody.
    (B, (B, CARD), (B, A), _words(("乙", "戊")), _words(("乙", "甲")), True),
    (B, (B, CARD), (B, A), _words(("乙", "甲")), _words(("乙", "甲")), False),
    (B, (B, CARD), (B, A), _words(("乙", "")), _words(("乙", "甲")), True),
    (B, (B, CARD), (B, A), _words(("乙", "-")), _words(("乙", "甲")), True),
    # Where a name is missing, A's row prints the card itself; another name still parts them.
    (B, (B, CARD), (B, A), _words(("乙", "")), _words(("乙", ""), [CARD]), False),
    (B, (B, CARD), (B, A), _words(("乙", ""), [CARD]), _words(("乙", "")), True),
    (B, (B, CARD), (B, A), _words(("乙", "戊")), _words(("乙", "甲"), [CARD]), True)])
def test_a_record_answers_for_no_movement_the_other_way_or_of_another_holder(ledger, own, movement, own_says, says, missing):
    from collections import defaultdict
    from datetime import datetime, timedelta

    from app import balance_chain
    at, key = datetime(2026, 1, 6, 10), (ledger, "CNY")
    intervals = balance_chain._Movements(lambda: defaultdict(list))
    intervals.cards, intervals.words = {CARD: {A, OTHER}}, {1: own_says, 2: says}
    intervals[key, "own"][timedelta()] = [(at, (*own, "500.00"), 1)]
    intervals[key, "unqualified"][timedelta()] = [(at, (*movement, "500.00"), 2)]
    assert balance_chain._missing_movements(key, at, at, [{"trade_time": at, "trade_time_utc": None}], intervals, ()) is missing


@pytest.mark.parametrize("cell,named,printed,facts", [
    # The payee's name cell filled with "-": the ledger's holder 甲 is not 戊, whom B paid.
    ("-", "戊", "", (8, "7610.00")),
    # B names nobody, but A's receipt names B's account, and no other book of the card has it: one transfer (money
    # contract, v50), whether or not A's row prints the card.
    (None, "", "", (7, "7310.00")), (None, "", CARD, (6, "6810.00"))])
def test_a_card_of_two_accounts_stands_for_one_only_where_the_records_say_so(client, database, make_case, cell, named, printed, facts):
    """B pays 500 to A and 300 to a card registered to A and to another account; A's ledger receives both sums."""
    cid = make_case(f"SYN card of two accounts {cell} {named} {printed}")
    _register(client, cid, (A, CARD), (OTHER, CARD))
    receipts = [("2026-01-05 08:00:00", "1000.00", "1000.00", SHOP, "丁"), ("2026-01-06 10:00:20", "500.00", "1500.00", B, "乙"),
                ("2026-01-06 10:00:50", "300.00", "1800.00", B, "乙"), ("2026-01-07 12:00:00", "5.00", "1805.00", SHOP, "丁")]
    if cell is None:
        _plain(client, cid, "a.csv", [(at, "进", amount, balance, payer, name) for at, amount, balance, payer, name in receipts], A, printed)
    else:
        head = ["交易时间", "付款账号", "付款人名称", "收款账号", "收款人名称", "交易金额", "余额", "币种", "交易流水号", "本方账号", "本方户名"]
        register(client, cid, ("a.csv", _csv(head, [[at, payer, name, A, cell, amount, balance, "CNY", f"SYN-A{k:06d}", A, "甲"]
                                                    for k, (at, amount, balance, payer, name) in enumerate(receipts)])))
        assert {row["self_name"] for row in database.q_raw("select self_name from flows where case_id=?", [cid])} == {"甲"}
    _plain(client, cid, "b.csv", [
        ("2026-01-05 08:00:00", "进", "5000.00", "5000.00", SHOP, "丁"), ("2026-01-06 10:00:00", "出", "500.00", "4500.00", A, "甲"),
        ("2026-01-06 10:00:40", "出", "300.00", "4200.00", CARD, named), ("2026-01-07 12:00:00", "进", "5.00", "4205.00", SHOP, "丁")], B)
    stats = client.get("/api/stats", params={"case_id": cid}).json()
    assert (stats["flows"], stats["amount_totals"][0]["amount"]) == facts


@pytest.mark.parametrize("beside,facts", [("_1", (10, "7136.00")), ("_2", (11, "7636.00"))])
def test_a_card_written_with_a_mark_is_not_another_card_so_written(client, database, make_case, beside, facts):
    """Two ledgers print one card; B pays it 300, naming nobody. A's row of 300 prints that card, or another one."""
    cid = make_case(f"SYN marked card {beside}")
    _plain(client, cid, "early.csv", [("2026-01-03 08:00:00", "进", "950.00", "950.00", SHOP, "丁")], A, CARD + "_1", serial="AF")
    _plain(client, cid, "other.csv", [("2026-01-05 08:00:00", "进", "70.00", "70.00", SHOP, "丁"),
                                      ("2026-01-07 12:00:00", "进", "5.00", "75.00", SHOP, "丁")], OTHER, CARD + "_1")
    _plain(client, cid, "a.csv", [
        ("2026-01-05 08:00:00", "进", "1.00", "951.00", SHOP, "丁"), ("2026-01-06 10:00:20", "进", "500.00", "1451.00", B, "乙"),
        ("2026-01-06 10:00:50", "进", "300.00", "1751.00", B, "乙"), ("2026-01-07 12:00:00", "进", "5.00", "1756.00", SHOP, "丁")],
        A, CARD + beside, serial="AX")
    _plain(client, cid, "b.csv", [
        ("2026-01-05 08:00:00", "进", "5000.00", "5000.00", SHOP, "丁"), ("2026-01-06 10:00:00", "出", "500.00", "4500.00", A, "甲"),
        ("2026-01-06 10:00:40", "出", "300.00", "4200.00", CARD + "_1", ""), ("2026-01-07 12:00:00", "进", "5.00", "4205.00", SHOP, "丁")], B)
    stats = client.get("/api/stats", params={"case_id": cid}).json()
    assert (stats["flows"], stats["amount_totals"][0]["amount"]) == facts
