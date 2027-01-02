"""A record that names no other account waits with the opposite record that names its account (v49).

A pays B 43 at 10:00:00. One ledger writes the other's account; the other leaves the cell empty. Counted apart in
silence, the transfer would be two with nothing to say so.
"""
import random

import pytest

from app import db, mirror_pairs
from test_cross_source_support import register
from test_folder_evidence import accepted, account, table
from test_mirror_mutual import A, B, C, NAMES, OTHER, _rules
from app.services.decisions import pair_group
from test_mirror_pending_groups import decide
from test_product_card_queue import _settled, local
from test_trace_review import review
from test_mirror_recheck_fixes import track_all
from test_mirror_same_number import AFTER, AT, BEFORE, GOT, NUMBER, PAID, SPENT, _case, _row


def _blank(row, name="", **change):
    row = [*row[:3], "", name, *row[5:]]
    for index, value in change.items():
        row[int(index[1:])] = value
    return row


def _groups(cid):
    return [sorted(int(value) for value in group["members"].split(",")) for group in db.q_raw(
        """select string_agg(flow_id::varchar,',' order by flow_id) members from mirror_group_members where case_id=?
           group by group_key order by 1""", [cid])]


def _flows(cid):
    return [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=43 order by id", [cid])]


LATER = {"_0": "2041-03-15 10:01:30", "_9": "SYN-Z105"}
# Of one number and one second the two are one transfer (test_mirror_blank_end); a second apart they wait.
SECOND_LATER = {"_0": "2041-03-15 10:00:01"}


def _waiting(nodes):
    """Where the canvas can mark each record of an open question that has no edge."""
    return {flow_id: (node["account"], line["label"]) for node in nodes for line in node.get("terminal_subtotals", ())
            for flow_id in line.get("pair_members", ())}


@pytest.mark.parametrize("ours,theirs", [
    ([BEFORE, _blank(PAID, _0="2041-03-15 09:59:59"), AFTER], [GOT, SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, **SECOND_LATER), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, **LATER), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, NAMES[A], **SECOND_LATER), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, "合成别人"), SPENT]),  # One serial, whatever name.
])
@pytest.mark.parametrize("answer", [None, "same", "separate"])
def test_the_two_records_wait_together_until_answered(client, make_case, ours, theirs, answer):
    cid = _case(client, make_case, ours, theirs)
    pair = _flows(cid)
    assert _rules(cid) == [] and _groups(cid) == [pair]
    graph = track_all(client, cid)
    [group] = graph["mirror_pending"]
    assert sorted(map(int, group["member_ids"])) == pair
    # The one that names nobody is on its account's subtotal line; one that writes a name has an edge from that name.
    [blank] = [row for row in (ours[1], theirs[0]) if row[3] == ""]
    waiting = _waiting(graph["nodes"])
    assert set(waiting) <= set(map(str, pair)) and list(waiting.values()) == (
        [] if blank[4] else [(blank[1], "无对手方支出" if blank is ours[1] else "无对手方收入")])
    [edge] = [edge for edge in graph["edges"] if (edge["source"], edge["target"]) == (A, B)]
    assert (edge["cnt"], edge["total"]) == (1, "43.00")
    flows = lambda: client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]
    before = flows()
    if answer:
        assert decide(client, cid, group, answer).status_code == 200
        graph = track_all(client, cid)
        assert not graph["mirror_pending"] and flows() == before - (answer == "same")
        # The record that names both accounts keeps the money on its line.
        [edge] = [edge for edge in graph["edges"] if (edge["source"], edge["target"]) == (A, B)]
        assert (edge["cnt"], edge["total"]) == (1, "43.00")


@pytest.mark.parametrize("ours,theirs", [
    ([BEFORE, PAID, AFTER], [_blank(GOT, _0="2041-03-16 10:02:01"), SPENT]),  # The next day (test_mirror_same_day).
    ([BEFORE, PAID, AFTER], [_blank(GOT, _6="43.01"), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(GOT, _8="USD"), SPENT]),
    ([BEFORE, PAID, AFTER], [_blank(PAID, _1=B, _2=NAMES[B]), SPENT]),  # Both pay.
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT, **LATER), SPENT]),  # Nothing names either, and two numbers.
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT, _0="2041-03-15 10:02:01"), SPENT]),
    ([BEFORE, _blank(PAID), AFTER], [_blank(GOT, _6="43.01"), SPENT]),
    ([BEFORE, _blank(PAID), AFTER], [_blank(PAID, _1=B, _2=NAMES[B]), SPENT]),  # Both pay, by one number.
])
def test_records_that_do_not_meet_ask_nothing(client, make_case, ours, theirs):
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == [] and _groups(cid) == []


def test_a_receipt_from_another_name_waits_beside_a_payment_to_its_very_account(client, make_case):
    """A's row writes B's account. That B's row writes another person's name leaves it open, not silent (v96)."""
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT, "合成别人", **LATER), SPENT])
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)]


@pytest.mark.parametrize("answer", [None, "same", "separate"])
def test_two_that_name_nobody_wait_by_one_bank_number(client, make_case, answer):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT, **SECOND_LATER), SPENT])
    pair = _flows(cid)
    assert _rules(cid) == [] and _groups(cid) == [pair]
    flows = lambda: client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]
    line = lambda graph: [(edge["cnt"], edge["total"]) for edge in graph["edges"] if (edge["source"], edge["target"]) == (A, B)]
    before, graph = flows(), track_all(client, cid)
    [group] = graph["mirror_pending"]
    assert sorted(map(int, group["member_ids"])) == pair
    # Nothing says who paid whom until the two are judged one: each record is on its own account's subtotal line.
    assert line(graph) == []
    assert _waiting(graph["nodes"]) == {str(pair[0]): (A, "无对手方支出"), str(pair[1]): (B, "无对手方收入")}
    if answer:
        assert decide(client, cid, group, answer).status_code == 200
        graph = track_all(client, cid)
        assert not graph["mirror_pending"] and flows() == before - (answer == "same")
        assert line(graph) == ([(1, "43.00")] if answer == "same" else [])


THIRD = "6222000000000009993"


def _names(row, account, **cells):
    return tuple({3: account, 4: "合成清算" if account == THIRD else NAMES[account],
                  **{int(at[1:]): value for at, value in cells.items()}}.get(at, value) for at, value in enumerate(row))


@pytest.mark.parametrize("ours,theirs,groups", [
    ([BEFORE, PAID, AFTER], [_names(GOT, THIRD), SPENT], 1),  # The receipt names the clearing account.
    ([BEFORE, _names(PAID, THIRD), AFTER], [_names(GOT, THIRD), SPENT], 1),
    ([BEFORE, PAID, AFTER], [_names(GOT, THIRD, _9="SYN-Z105"), SPENT], 1),  # Two numbers: each bank may give its own (v59).
    ([_names(BEFORE, THIRD, _9=PAID[9]), PAID, AFTER], [_names(GOT, THIRD), SPENT], 1),  # The number once more, on a receipt.
    # A counter code that comes back on the same side is no number of one payment. Where second and amount agree with it
    # and nothing else in the case has all three, the two are asked about all the same (v56): never both in silence.
    ([BEFORE, PAID, (*AFTER[:9], PAID[9], *AFTER[10:])], [_names(GOT, THIRD), SPENT], 1),
    # A second later the number of the receipt still is one nothing here explains, so it may be the payer's own (v59).
    ([BEFORE, PAID, (*AFTER[:9], PAID[9], *AFTER[10:])], [_names(GOT, THIRD, _0=SECOND_LATER["_0"]), SPENT], 1),
])
def test_two_that_name_a_third_account_wait_by_a_number_each_book_writes_once(client, make_case, ours, theirs, groups):
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)] * groups
    assert len(track_all(client, cid)["mirror_pending"]) == groups


@pytest.mark.parametrize("ours,theirs,stated", [
    (PAID[9], PAID[9], "same_number"),
    ("网银转账", "网银转账", "no_number"),  # A word that a bank writes on every row is no number.
    ("00005", "00005", "no_number"),  # Nor is a row counter.
    ("", "", "no_number"),
    (PAID[9], "", "one_number"),
    (PAID[9], "00005", "one_number"),
])
def test_the_question_says_whether_two_that_name_nobody_share_a_number(client, make_case, ours, theirs, stated):
    cid = _case(client, make_case, [BEFORE, _blank(PAID, _9=ours), AFTER], [_blank(GOT, _9=theirs, **SECOND_LATER), SPENT])
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)]
    [group] = track_all(client, cid)["mirror_pending"]
    assert group["facts"]["unnamed"] == stated


@pytest.mark.parametrize("payee,payer,groups", [
    (NAMES[B], NAMES[A], 1),  # Each writes the other's holder, and each bank a number of its own.
    (NAMES[B], "", 1), ("", NAMES[A], 1),  # One of them alone is asked about as well (v96); before, both counted in silence.
    (NAMES[B], "合成别人", 0), ("合成别人", "合成别人", 0),
])
def test_two_that_write_only_each_others_names_wait_together(client, make_case, payee, payer, groups):
    cid = _case(client, make_case, [BEFORE, _blank(PAID, payee), AFTER], [_blank(GOT, payer, _9="SYN-Z105"), SPENT])
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)] * groups
    pending = track_all(client, cid)["mirror_pending"]
    assert [group["facts"]["unnamed"] for group in pending] == ["different_numbers"] * groups


@pytest.mark.parametrize("number,waits", [("", False), (PAID[9], True)], ids=["nothing-links-them", "one-bank-number"])
def test_two_that_name_nobody_and_write_no_time_of_day_wait_only_by_one_number(client, make_case, number, waits):
    """One amount on one day is no reason to ask. Where both rows write the same bank number, that number links the two
    books, and the pair waits (v96). Until then it counted twice in silence."""
    cid = _case(client, make_case, [BEFORE, _blank(PAID, _0="2041-03-15", _9=number), AFTER],
                [_blank(GOT, _0="2041-03-15", _9=number), SPENT])
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)] * waits


def test_a_word_in_the_number_cell_never_joins_records_that_name_a_third_account(client, make_case):
    cid = _case(client, make_case, [BEFORE, _names(PAID, THIRD, _9="网银转账"), AFTER], [_names(GOT, THIRD, _9="网银转账"), SPENT])
    assert _rules(cid) == [] and _groups(cid) == []


def test_one_number_in_three_books_that_name_nobody_pairs_none(client, make_case):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT), SPENT], [_blank(_row(C, A, 1, balance="43.00"))])
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)]
    [facts] = db.q_raw("select facts_json from mirror_groups where case_id=?", [cid])
    assert '"pair_count": 0' in facts["facts_json"]


def test_one_that_two_ledgers_name_waits_with_both_and_is_paired_with_none(client, make_case):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [GOT, SPENT], [_row(C, A, 1, balance="43.00", number="SYN-Z205")])
    assert _groups(cid) == [_flows(cid)]
    [facts] = db.q_raw("select facts_json from mirror_groups where case_id=?", [cid])
    assert '"pair_count": 0' in facts["facts_json"]


def test_one_whose_counterpart_is_settled_asks_nothing(client, make_case):
    # B's receipt folds with A's own payment; the unnamed one a minute later is another.
    cid = _case(client, make_case, [BEFORE, PAID, _blank(PAID, _0="2041-03-15 10:01:00", _7="914.00", _9="SYN-Z007"), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "907.00", "SYN-Z006")],
                [GOT, SPENT])
    assert _rules(cid) == ["serial"] and _groups(cid) == []


@pytest.mark.parametrize("anchor", [0, 1])
def test_the_background_check_asks_about_the_pair_and_folds_nothing_unproved(client, make_case, local, monkeypatch, anchor):
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT, **SECOND_LATER), SPENT])
    [position] = pair_group.feed(cid)
    runtime = local()
    card = review(client, cid, _flows(cid)[anchor])
    assert card["review"]["model_check"]["position"] == position
    # No proof reads a record that names nobody, so no model is asked: the user's dot stays.
    assert _settled(client, cid, "pair")["reason"] == "pair_shape_unsupported" and not runtime.seen
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)]


def test_a_pair_that_writes_nothing_to_compare_asks_no_model(client, make_case, local, monkeypatch):
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    cid = _case(client, make_case, [BEFORE, _blank(PAID, _9=""), AFTER], [_blank(GOT, _9=""), SPENT])
    assert _groups(cid) == [_flows(cid)]
    runtime = local()
    review(client, cid, _flows(cid)[0])
    assert _settled(client, cid, "pair")["reason"] == "pair_nothing_written" and not runtime.seen
    # Opened again, the card says the same.
    again = review(client, cid, _flows(cid)[0])["review"]["model_check"]
    assert (again["state"], again["reason"], again["reason_class"]) == ("unresolved", "pair_nothing_written", "undecidable")
    assert _rules(cid) == [] and _groups(cid) == [_flows(cid)]


def test_a_payment_judged_one_of_two_copies_keeps_its_money_on_the_line_that_names_both(client, make_case):
    from test_same_side_mirror_b2 import PAYEE, PAYER
    from test_same_side_pending import _decide
    cid = make_case("Synthetic copies that name nobody")
    register(client, cid, (PAYER[0], PAYER[1].replace(b",SYN-B-0002,", b",,")))
    register(client, cid, PAYEE)
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    graph = track_all(client, cid)
    [group] = graph["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    graph = track_all(client, cid)
    assert not graph["mirror_pending"]
    assert [(edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]] == [
        ("SYN-A-0001", "SYN-B-0002", 1, "100.00")]


def test_two_copies_judged_one_ask_once_about_the_receipt_that_names_nobody(client, make_case):
    from test_same_side_mirror_b2 import PAYEE, PAYER
    from test_same_side_pending import _decide
    cid = make_case("Synthetic copies and a receipt that name nobody")
    register(client, cid, (PAYER[0], PAYER[1].replace(b",SYN-B-0002,", b",,")))
    register(client, cid, (PAYEE[0], PAYEE[1].replace(b",SYN-A-0001,", b",,")))
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    [group] = db.q_raw("""select count(*) members,json_extract_string(any_value(g.facts_json),'$.unnamed') unnamed
        from mirror_group_members m join mirror_groups g using(case_id,group_key) where case_id=? group by group_key""", [cid])
    assert group["members"] == 2
    [pending] = track_all(client, cid)["mirror_pending"]
    assert decide(client, cid, pending, "same").status_code == 200
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["count"]["upper"] == 1


@pytest.mark.parametrize("numbered", [2, 3])
@pytest.mark.parametrize("named", [True, False])
def test_the_number_of_a_payment_may_stand_on_either_of_its_prints(client, make_case, numbered, named):
    """Two prints of one payment, judged one; only one of them writes the bank's number. Both books name a clearing
    account, or nobody."""
    from test_same_side_mirror_b2 import PAYEE, PAYER
    from test_same_side_pending import _decide
    peer = b",SYN-Z-0009," if named else b",,"
    head, *rows = PAYER[1].decode().splitlines()
    rows = [f"{row},{'SYN-XFER-77' if number == numbered else ''}" for number, row in enumerate(rows, 2)]
    payer = "\n".join([head + ",交易流水号", *rows, ""]).encode().replace(b",SYN-B-0002,", peer)
    head, row = PAYEE[1].decode().splitlines()
    payee = f"{head},交易流水号\n{row},SYN-XFER-77\n".encode().replace(b",SYN-A-0001,", peer)
    cid = make_case("Synthetic number on one print")
    register(client, cid, (PAYER[0], payer))
    register(client, cid, (PAYEE[0], payee))
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    [group] = db.q_raw("""select count(*) members,json_extract_string(any_value(g.facts_json),'$.unnamed') unnamed
        from mirror_group_members m join mirror_groups g using(case_id,group_key) where case_id=? group by group_key""", [cid])
    assert (group["members"], group["unnamed"]) == (2, None if named else "same_number")


@pytest.mark.parametrize("numbers,asked", [(("", "SYN-XFER-77"), "same_number"), (("SYN-XFER-77", ""), "same_number"),
                                           (("", "SYN-1"), None), (("SYN-1", ""), None)])
def test_what_either_print_writes_counts_for_the_payment(client, make_case, numbers, asked):
    """Nobody is named. The receipt's number on one print ties the pair, though the other print writes none; a different
    number on one print keeps it apart, though the other print writes none."""
    from test_same_side_mirror_b2 import PAYEE, PAYER
    from test_same_side_pending import _decide
    head, *rows = PAYER[1].decode().splitlines()
    payer = "\n".join([head + ",交易流水号", *(f"{row},{number}" for row, number in zip(rows, numbers, strict=True)), ""])
    head, row = PAYEE[1].decode().splitlines()
    cid = make_case("Synthetic prints that differ")
    register(client, cid, (PAYER[0], payer.replace(",SYN-B-0002,", ",,").encode()))
    register(client, cid, (PAYEE[0], f"{head},交易流水号\n{row},SYN-XFER-77\n".replace(",SYN-A-0001,", ",,").encode()))
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    found = db.q_raw("select json_extract_string(facts_json,'$.unnamed') unnamed from mirror_groups where case_id=?", [cid])
    assert [group["unnamed"] for group in found] == ([asked] if asked else [])


@pytest.mark.parametrize("written", ["不详", "-", ""])
def test_a_placeholder_never_becomes_a_card_of_the_account(client, make_case, written):
    # A second apart: at one second the shared number would settle the pair, and nobody would be asked.
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [_blank(GOT, NAMES[A], _3=written, **SECOND_LATER), SPENT])
    [group] = track_all(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert db.q_raw("select * from mirror_card_aliases where case_id=?", [cid]) == []


def test_only_ledgers_whose_record_still_waits_are_counted(client, make_case):
    # Two ledgers name A at that time; B's record folds with A's own payment, and C's alone is left to answer the other.
    cid = _case(client, make_case, [BEFORE, PAID, _blank(PAID, _0="2041-03-15 10:01:00", _7="914.00", _9="SYN-Z007"), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "907.00", "SYN-Z006")],
                [GOT, SPENT], [_row(C, A, 1, balance="43.00", number="SYN-Z205")])
    assert _rules(cid) == ["serial"]
    [group] = db.q_raw("select facts_json from mirror_groups where case_id=?", [cid])
    assert '"pair_count": 1' in group["facts_json"] and "ambiguous_accounts" not in group["facts_json"]


# ---- A card of one of a holder's accounts, and a record that names nobody ----

ONE, TWO, THREE, SHOPPER, CARD, SHOP = ("6222000000000018", "6222000000000026", "6222000000000059", "6222000000000034",
                                        "6230000000000101", "6222000000000042")
T0, T1, T2 = "2026-03-10 10:00:00", "2026-03-10 10:00:30", "2026-03-10 10:00:40"
NEXT, FAR = "2026-03-11 11:00:00", "2026-10-01 10:00:00"
WHOSE = {ONE: "1", TWO: "2", THREE: "3", SHOPPER: "s", CARD: "card"}


def _card_groups(client, make_case, books, turned=False):
    """(case, the 43 of each waiting group by the ledgers that book them). The register gives CARD to ONE of 甲. Each
    book: (account, card on its rows, holder, [(time, other, its name, way)]); ``turned`` turns every way round."""
    cid = make_case("SYN card of several accounts")
    accepted(client, cid, [("accounts.csv", table("account", [account(number=ONE, card=CARD, **{"账户开户名称": "甲"})]))])
    for own, card, holder, *rows in books:
        lines = ["交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,收付标志,交易金额,币种",
                 f"2026-03-01 09:00:00,{own},{card},{holder},{SHOP},丁,进,900.00,CNY"]
        for at, other, name, way in rows:
            way = {"进": "出", "出": "进"}[way] if turned else way
            lines.append(f"{at},{own},{card},{holder},{other},{name},{way},43.00,CNY")
        register(client, cid, (f"{WHOSE[own]}.csv", "\n".join([*lines, ""]).encode()))
    assert _rules(cid) == []
    whose = {row["id"]: WHOSE[row["self_account"]] for row in db.q_raw(
        "select id,self_account from flows where case_id=? and amount=43", [cid])}
    return cid, sorted(sorted(whose[flow_id] for flow_id in group) for group in _groups(cid))


def _pays(at, name="丙"):
    return at, SHOPPER if name else "", name, "出"


def _paid(name):
    return SHOPPER, "", "丙", (T1, CARD, name, "进")


SHARED = (ONE, CARD, "甲")


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("books,groups", [
    # The card stands on the rows of ONE and TWO. Read as ONE, the payment may be of either.
    ([(*SHARED, _pays(T0, "")), (TWO, CARD, "甲"), _paid("甲")], [["1", "s"]]),
    ([(*SHARED, _pays(T0, "")), (TWO, CARD, "甲", _pays(T2)), _paid("甲")], [["1", "2", "s"]]),
    ([(*SHARED, _pays(T0, "")), (TWO, CARD, "甲", _pays(FAR)), _paid("甲")], [["1", "s"]]),
    ([(*SHARED, _pays(NEXT)), (TWO, CARD, "甲", _pays(FAR)), _paid("甲")], [["1", "s"]]),
    ([(*SHARED, _pays(NEXT)), (TWO, CARD, "甲", _pays(NEXT)), _paid("甲")], [["1", "2", "s"]]),
    # ONE books nothing of it, two others may.
    ([SHARED, (TWO, CARD, "甲", _pays(NEXT)), (THREE, CARD, "甲", _pays(FAR)), _paid("甲")], [["2", "s"]]),
    ([SHARED, (TWO, CARD, "甲", _pays(NEXT)), (THREE, CARD, "甲", _pays(NEXT)), _paid("甲")], [["2", "3", "s"]]),
    # Another name keeps the card a node of its own: it may be ONE's still, or an account of that name.
    ([(ONE, "", "甲", _pays(T0, "")), (TWO, "", "乙", _pays(T2)), _paid("乙")], [["1", "2", "s"]]),
    ([(ONE, "", "甲", _pays(T0, "")), (TWO, "", "乙", _pays(FAR)), _paid("乙")], [["1", "s"]]),
    ([(ONE, "", "甲", _pays(T0, "")), (TWO, CARD, "乙", _pays(FAR)), _paid("乙")], [["1", "s"]]),
    ([(ONE, "", "甲", _pays(NEXT)), (TWO, CARD, "乙", _pays(NEXT)), _paid("乙")], [["1", "2", "s"]]),
    ([(ONE, "", "甲"), (TWO, "", "乙", _pays(NEXT)), (THREE, "", "乙", _pays(NEXT)), _paid("乙")], [["2", "3", "s"]]),
    # The record that names nobody is of another account that prints the card.
    ([SHARED, (TWO, CARD, "甲", _pays(T0, "")), _paid("甲")], [["2", "s"]]),
    ([(*SHARED, _pays(T2)), (TWO, CARD, "甲", _pays(T0, "")), _paid("甲")], [["1", "2", "s"]]),
    ([(*SHARED, _pays(T0, "")), (TWO, CARD, "甲", _pays(T0, "")), _paid("甲")], [["1", "2", "s"]]),
    ([(TWO, CARD, "乙", _pays(T0, "")), _paid("乙")], [["2", "s"]]),
    ([(TWO, CARD, "", _pays(T0, "")), _paid("乙")], [["2", "s"]]),
    # The card heads a ledger of its own, which books nothing of it.
    ([(ONE, "", "甲", _pays(T0, "")), (CARD, "", "乙"), _paid("乙")], [["1", "s"]]),
    # The two ways of one ledger are two postings.
    ([(ONE, "", "甲", _pays(T0, ""), (T1, CARD, "乙", "进"))], []),
])
def test_a_payment_to_a_card_waits_with_every_account_it_may_be_of(client, make_case, books, groups, turned):
    cid, found = _card_groups(client, make_case, books, turned)
    assert found == groups
    assert len(track_all(client, cid)["mirror_pending"]) == len(groups)


def test_a_card_kept_apart_waits_with_the_record_that_names_nobody(client, make_case):
    """The answer to such a pair holds, though the card stays a node of its own."""
    cid, found = _card_groups(client, make_case, [(ONE, "", "甲", _pays(T0, "")), _paid("乙")])
    assert found == [["1", "s"]]
    [group] = track_all(client, cid)["mirror_pending"]
    flows = lambda: client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]
    assert flows() == 4
    for answer, count in (("same", 3), ("separate", 4), ("same", 3)):
        assert decide(client, cid, group, answer).status_code == 200
        assert flows() == count and track_all(client, cid)["mirror_pending"] == []


@pytest.mark.parametrize("scope", ["all", "visible"])
def test_a_time_window_marks_only_the_records_it_counts(client, make_case, scope):
    cid = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT, **{"_0": GOT[0][:-2] + "50"}), SPENT])
    payer, payee = map(str, _flows(cid))
    track_all(client, cid)

    def waiting(**window):
        body = {"case_id": cid, "include_undated": False, **window}
        if scope == "visible":
            body.update(scope="visible", visible_accounts=[A, B], visible_edges=[])
        drawn = client.post("/api/graph/view", json=body)
        assert drawn.status_code == 200, drawn.text
        whole = client.post("/api/canvas/investigation/time", json=body)
        assert whole.status_code == 200, whole.text
        assert _waiting(whole.json()["nodes"]) == _waiting(drawn.json()["nodes"])
        return _waiting(whole.json()["nodes"])
    day = PAID[0][:10]
    assert set(waiting(start=f"{day} 00:00:00", end=f"{day} 23:59:59")) == {payer, payee}
    assert set(waiting(start=f"{day} 00:00:00", end=PAID[0])) == {payer}


def _meets(one, other, window):
    """Whether a payment and a receipt that write no account may be one, each pair looked at by itself."""
    (own, _, moments, names, holders, numbers), (book, _, others, written, holder, noted) = one, other
    return (own != book and any(left[:3] == right[:3] and abs(left[3] - right[3]) <= window for left in moments for right in others)
            and all(name == held for name in names for held in holder) and all(name == held for name in written for held in holders)
            and bool(numbers & noted or not numbers or not noted or names and written))


def test_the_pairs_listed_join_the_records_that_all_pairs_join():
    """Equal rows are looked at once: the questions are those that every pair, compared with every other, would give."""
    draw = random.Random(20261226)
    for size in [3, 5, 8, 14] * 400 + [260] * 4:
        books, payments, large = ["甲", "乙", "丙"], {}, size > 100
        for payment in range(size):
            own = draw.choice(books[:2] if large else books)
            payments[payment] = (own, own == "甲" if large else draw.random() < 0.5,
                                 {(draw.choice([1, 1, 2]), "CNY", False, draw.choice([0, 0, 3, 11, 13, 25]))
                                  for _ in range(draw.choice([1, 1, 1, 2]))},
                                 set(draw.sample(books, draw.choice([0, 0, 1]))), {own},
                                 set(draw.sample(["N1", "N2", "N3"], draw.choice([0, 0, 1, 1, 2]))))
        true = {(one, other) for one in payments for other in payments
                if payments[one][1] and not payments[other][1] and _meets(payments[one], payments[other], 10)}
        apart = {frozenset(pair) for pair in draw.sample(sorted(true), min(len(true), draw.choice([0, 0, 1, 2])))}
        listed = set(mirror_pairs._joining(payments, 10, apart))
        assert listed <= true and {pair for pair in true if frozenset(pair) in apart} <= listed

        def questions(pairs):
            joined = mirror_pairs._Union(payments)
            for one, other in pairs:
                if frozenset((one, other)) not in apart:
                    joined.union(one, other)
            found = {}
            for payment in payments:
                found.setdefault(joined.find(payment), set()).add(payment)
            return {frozenset(members) for members in found.values()}

        assert questions(listed) == questions(true)


@pytest.mark.parametrize("payers,payees,told", [(3, 3, 2), (64, 64, 3), (65, 64, 3), (40, 110, 3), (300, 300, 32)])
def test_pairs_told_apart_do_not_split_the_question_of_the_others(payers, payees, told):
    payments = {n: ("甲" if n < payers else "乙", n < payers, {(1, "CNY", False, 0)}, set(), {""}, set())
                for n in range(payers + payees)}
    apart = {frozenset((payer, payers + payee)) for payer in range(told) for payee in range(told)}
    listed = set(mirror_pairs._joining(payments, 10, apart))
    joined = mirror_pairs._Union(payments)
    for pair in listed:
        if frozenset(pair) not in apart:
            joined.union(*pair)
    assert len({joined.find(payment) for payment in payments}) == 1
    assert apart <= set(map(frozenset, listed)) and len(listed) < payers + payees + len(apart)


@pytest.mark.parametrize("holders,asked", [(("合成甲", ""), True), (("", "合成甲"), True), (("合成甲", "合成甲"), True),
                                           (("合成别人", "合成别人"), False)])
def test_a_print_that_leaves_its_holder_out_contradicts_no_name(client, make_case, holders, asked):
    """Two prints of one payment, judged one. The receipt writes the payer's name and no account."""
    from test_same_side_mirror_b2 import PAYEE, PAYER
    from test_same_side_pending import _decide
    head, *rows = PAYER[1].decode().splitlines()
    payer = "\n".join([head + ",本方户名", *(f"{row},{holder}" for row, holder in zip(rows, holders, strict=True)), ""])
    head, row = PAYEE[1].decode().splitlines()
    cid = make_case("Synthetic print without a holder")
    register(client, cid, (PAYER[0], payer.replace(",SYN-B-0002,", ",,").encode()))
    register(client, cid, (PAYEE[0], f"{head},对方户名\n{row},合成甲\n".replace(",SYN-A-0001,", ",,").encode()))
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    assert [len(members) for members in _groups(cid)] == ([2] if asked else [])


@pytest.mark.parametrize("named,numbered", [(False, False), (True, True)])
def test_many_equal_rows_in_one_second_make_one_question(client, make_case, monkeypatch, named, numbered):
    """400 equal payments and 400 equal receipts: each meets each, and only as many pairs are listed as join them."""
    listed, meetings = [], mirror_pairs._meetings
    monkeypatch.setattr(mirror_pairs, "_meetings", lambda *args: listed.append(meetings(*args)) or listed[-1])
    ours, theirs = ([_blank(_row(own, other, sign, balance=f"{start + sign * 43 * (n + 1)}.00",
                                 number=f"SYN-{sign}-{1000 + n}" if numbered else ""), NAMES[other] if named else "")
                     for n in range(400)] for own, other, sign, start in ((A, B, -1, 10**6), (B, A, 1, 0)))
    cid = _case(client, make_case, ours, theirs)
    assert db.q_raw("select count(*) n from mirror_group_members where case_id=? group by group_key", [cid]) == [{"n": 800}]
    assert len(listed[-1]) < 800
