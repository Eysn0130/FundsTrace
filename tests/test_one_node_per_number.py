"""One number has one node, whichever kind of table, side or column writes it and in whichever order files come.

B pays 500 to A's card and both keep a ledger. Each ledger comes as an ordinary table or in the bank's 28
columns, A's prints the card, the account or both, and the account register comes first, last or never. The
500 stands in both ledgers and counts once wherever the case says whose card it is. All values are synthetic.
"""
from itertools import product

import pytest

from test_card_ledger_direction import _csv
from test_cross_source_support import register
from test_folder_evidence import accepted, account, table, transaction
from test_ledger_mirror_pairs import track_all

A, B, CARD, SHOP = "6222000000000018", "6222000000000026", "6222000000000107", "6222000000000034"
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
    accepted(client, cid, [("accounts.csv", table("account", [account(number=number, card=card) for number, card in links]))])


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


@pytest.mark.parametrize("number", ["6222000000000018", "10086"])
@pytest.mark.parametrize("banks", [("合成银行", ""), ("", "合成银行"), ("合成银行", "合成银行股份有限公司某支行")])
@pytest.mark.parametrize("folder", [False, True])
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
    stats = client.get("/api/stats", params={"case_id": cid}).json()
    assert (stats["flows"], stats["amount_totals"]) == (2, [{"currency": "CNY", "amount": "130.00"}])
    track_all(client, cid)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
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
