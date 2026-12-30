"""Independent arithmetic under a retained-source dispute. No changes to prior observations."""
from decimal import Decimal as D
import json

import pytest

from app import confirmed_totals, db, funds_projection
from app.services import upgrade_reread as reread
from test_mirror_unequal import ASKED, questions
from test_mirror_unequal_answers import answer


def _review(cid, ids):
    journal = db.q_raw("""select s.source_id, s.filename, f.source_row record_no, f.flow_id
                from flow_sources f join import_sources s using (case_id,source_id)
                where f.case_id=? and f.flow_id in (select unnest(?::bigint[]))""", [cid, list(ids)])
    assert {r["flow_id"] for r in journal} == set(ids)
    grouped = {}
    for row in journal:
        entry = grouped.setdefault(row["source_id"], {"source_id": row["source_id"], "filename": row["filename"],
                                                       "reason": reread.LOSES, "_affected_records": []})
        entry["_affected_records"].append(row["record_no"])
    with db.transaction():
        # This fixture specifies a complete new assessment, not a partial retry.
        prior = reread._money_reviews(reread._row(cid) or {})
        reread._set(cid, verified_sources=prior, generation=reread.REREAD_GENERATION, state="none",
                    review_json=json.dumps(list(grouped.values())))


def _selected(cid, ids):
    source = "select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))"
    args = [cid, sorted(ids)]
    _, total, _ = funds_projection.summaries(source, args, unique=True)
    split = confirmed_totals.selected(cid, source, args, total)
    return total, split


def test_a_dispute_never_subtracts_both_legs_of_an_answered_short_receipt(client, make_case):
    cid, [item] = questions(client, make_case, *ASKED["fee in its own column"][1])
    assert answer(client, cid, item, "same").status_code == 200
    ids = sorted(item["ids"], key=lambda i: db.q_raw("select amount from flows where id=? and case_id=?", [i, cid])[0]["amount"])
    received, paid = ids
    # An uncontested receipt proves the principal. The payment alone proves the full outlay.
    amounts = {received: D("1000"), paid: D("1005")}
    for held in ({paid, received}, {paid}, {received}, set()):
        _review(cid, held)
        for selected in ({paid, received}, {paid}, {received}):
            total, split = _selected(cid, selected)
            assert total["cnt"] == 1 and D(total["amount_totals"][0]["amount"]) == max(amounts[i] for i in selected)
            supported = selected - held
            expected = max((amounts[i] for i in supported), default=D(0))
            certain, pending = split["confirmed"], split["open"]
            assert (certain["cnt"], D(certain["amount_totals"][0]["amount"])) == (int(bool(supported)), expected), (held, selected, split)
            assert pending["cnt"] == 1 - int(bool(supported))
            assert sum((D(row["amount"]) for row in pending["amount_totals"]), D(0)) == max(amounts[i] for i in selected) - expected


def test_a_pending_exchange_cannot_reduce_an_already_disputed_count_twice(client, make_case):
    cid, [item] = questions(client, make_case, *ASKED["exchange, dollars to yuan"][1])
    left, right = item["ids"]
    for held in ({left, right}, {right}, {left}, set()):
        _review(cid, held)
        total, split = _selected(cid, {left, right})
        assert total["cnt"] == 2
        assert (split["confirmed"]["cnt"], split["open"]["cnt"]) == ((0, 2) if len(held) == 2 else (1, 1)), (held, split)
        for row in total["amount_totals"]:
            currency = row["currency"]
            parts = [D(r["amount"]) for name in ("confirmed", "open") for r in split[name]["amount_totals"]
                     if r["currency"] == currency]
            assert min(parts) >= 0 and sum(parts) == D(row["amount"])


def test_an_answered_exchange_has_one_count_but_both_currency_exposures(client, make_case):
    cid, [item] = questions(client, make_case, *ASKED["exchange, dollars to yuan"][1])
    assert answer(client, cid, item, "same").status_code == 200
    legs = {row["id"]: (row["currency"], row["amount"]) for row in db.q_raw(
        "select id,currency,amount from flows where case_id=? and id in (select unnest(?::bigint[]))", [cid, item["ids"]])}
    assert set(legs.values()) == {("CNY", D("25276.78")), ("USD", D("3499"))}
    a, b = legs
    for held in ({a, b}, {b}, {a}, set()):
        _review(cid, held)
        for selected in ({a, b}, {a}, {b}):
            total, split = _selected(cid, selected)
            assert total["cnt"] == 1
            assert split["confirmed"]["cnt"] == int(bool(selected - held))
            assert split["open"]["cnt"] == int(selected <= held)
            assert {(v["currency"], D(v["amount"]), v["count"]) for v in split["open"]["amount_totals"]} == {
                (*legs[i], 1) for i in selected & held}
            state, part = confirmed_totals.open_among(cid, selected)
            assert state == "settled" and all(number >= 0 for number, _ in part.values())


def test_competing_held_receipts_cannot_both_consume_the_same_payer():
    # A covers either receipt and B only the first. The highest individual
    # gap is not the highest total of gaps over compatible choices.
    from test_confirmed_totals import questions as arithmetic
    found = arithmetic({1: ("CNY", 110), 2: ("CNY", 108), 3: ("CNY", 100), 4: ("CNY", 101)},
                       pairs=[(1, 3), (2, 3), (1, 4)], asked={3: True, 4: True})
    found.unlike = {1, 2, 3, 4}
    found.covers = [({1, 2}, {3}), ({1}, {4})]
    found.covered = {3: [0], 4: [1]}
    selected = set(found.money)
    assert found.open_part(selected, account=True, received=selected) == {"CNY": (2, D("218"))}


def test_report_with_a_supported_count_and_open_fee_does_not_certify_the_gross_amount():
    from app import report
    from app.services import import_report
    closed = {"state": "settled", "confirmed": {"cnt": 0, "amount_totals": []},
              "open": {"cnt": 0, "amount_totals": []}}
    frozen = {"state": "settled", "confirmed": {"cnt": 1, "amount_totals": [
        {"currency": "CNY", "count": 1, "amount": "1000.00"}]},
        "open": {"cnt": 0, "amount_totals": [{"currency": "CNY", "count": 0, "amount": "5.00"}]}}
    shown = report._overview({"flows": 1, "amount_totals": [{"currency": "CNY", "amount": "1005.00"}],
                              "certainty": frozen})
    assert "1,000.00" in shown and "5.00" in shown and "1,005.00" not in shown and " 0 笔" not in shown
    text = import_report.summary_certainty({"in_certainty": closed, "out_certainty": frozen})
    assert "1000.00" in text and "5.00" in text and "待认定0笔" not in text


@pytest.mark.parametrize("reversed_order", [False, True])
def test_a_held_receipt_cannot_raise_confirmed_income_for_rival_payers(client, make_case, reversed_order):
    from test_mirror_unequal import DAY, SECOND, PAYEE, PAYER, book, paid, got
    books = (book(PAYER, paid("110.00", DAY + SECOND), paid("108.00", DAY + 2 * SECOND)),
             book(PAYEE, got("100.00", DAY + 3 * SECOND), got("101.00", DAY + 4 * SECOND)))
    order = books[::-1] if reversed_order else books
    cid, [group] = questions(client, make_case, *order)
    assert group["facts"]["lead"]["kind"] == "short"
    p, q, a, b = group["ids"]
    assert set(funds_projection.open_two_sided(cid)[0][1]) == {
        ((pay,), (take,)) for pay in (p, q) for take in (a, b)}
    for held in (set(), {a}, {b}, {a, b}):
        _review(cid, held)
        state = confirmed_totals.questions(cid)
        selected = {state.fact_of[row] for row in (p, q, a, b)}
        assert state.open_part(selected) == {"CNY": (2, D("201"))}
        assert state.open_part(selected, account=True, received=selected) == {"CNY": (2, D("218"))}, held
        profile = client.get("/api/account-registry/profile", params={"case_id": cid, "account": PAYEE}).raise_for_status().json()
        peer = next(entry for entry in profile["top_counterparties"] if entry["acct"] == PAYER)
        assert peer["in_certainty"]["confirmed"] == {
            "cnt": 2, "amount_totals": [{"currency": "CNY", "amount": "201.00"}]}
        assert peer["in_certainty"]["open"] == profile["in_certainty"]["open"]
    _review(cid, set())
    assert answer(client, cid, group, "same", ids=[p, a], scope="pair").status_code == 200
    _review(cid, {a})
    total, split = _selected(cid, {p, a})
    assert total["cnt"] == split["confirmed"]["cnt"] == 1
    assert split["confirmed"]["amount_totals"][0]["amount"] == "110.00"


@pytest.mark.parametrize("reversed_order", [False, True])
def test_disputing_an_aggregate_receipt_cannot_make_both_parts_certain(client, make_case, reversed_order):
    from test_mirror_unequal import PAYEE, PAYER
    books = ASKED["paid in parts, received as one"][1]
    order = books[::-1] if reversed_order else books
    cid, [group] = questions(client, make_case, *order)
    assert group["facts"]["lead"]["kind"] == "parts"
    a, b, receipt = group["ids"]
    _review(cid, {receipt})
    counted, split = _selected(cid, {a, b, receipt})
    assert counted["cnt"] == 3
    assert split["confirmed"] == {"cnt": 1, "amount_totals": [{"currency": "CNY", "amount": "2163.23"}]}
    assert split["open"] == {"cnt": 2, "amount_totals": [{"currency": "CNY", "count": 2, "amount": "2163.23"}]}
    for account, key in ((PAYEE, "in_certainty"), (PAYER, "out_certainty")):
        profile = client.get("/api/account-registry/profile", params={"case_id": cid, "account": account}).raise_for_status().json()
        assert profile[key]["open"] == split["open"]
    _review(cid, set())
    assert answer(client, cid, group, "separate").status_code == 200
    _review(cid, {receipt})
    _, separate = _selected(cid, {a, b, receipt})
    assert separate["confirmed"]["cnt"] == 2 and separate["open"]["cnt"] == 1


def test_separate_edges_and_optional_receipts_against_all_admissible_pairings():
    """Independently enumerate attainable totals, without the projection's matching algorithm."""
    from itertools import combinations
    from test_confirmed_totals import questions as arithmetic

    def subsets(items):
        for length in range(len(items) + 1):
            for part in combinations(items, length):
                yield set(part)

    amounts = {1: D("110.01"), 2: D("108.02"), 3: D("100.03"), 4: D("101.04")}
    for links in ([(1, 3), (1, 4), (2, 3), (2, 4)], [(1, 3), (1, 4), (2, 3)]):
        found = arithmetic({i: ("CNY", value) for i, value in amounts.items()}, pairs=links)
        found.unlike = set(amounts)
        found.covers = [({p}, {r}) for p, r in links]
        found.covered = {r: [i for i, (_, k) in enumerate(links) if k == r] for _, r in links}
        found.proposals = dict.fromkeys(amounts, ((1, 2), (3, 4), True, True))
        candidates = [pairs for pairs in subsets(links) if len(set().union(*pairs)) == 2 * len(pairs)]
        for held in subsets(amounts):
            found.asked = dict.fromkeys(held, True)
            for selection in subsets(amounts):
                counted = sum(amounts[i] for i in selection)
                for named in (True, False):
                    worlds = []
                    for dropped in subsets(held & selection):
                        kept = selection - dropped
                        for candidate in candidates:
                            if not set().union(*candidate) <= kept:
                                continue
                            removed = {payer if named else taken for payer, taken in candidate}
                            worlds.append((len(kept - removed), sum(amounts[i] for i in kept - removed)))
                    minimum, lower = (min(values) for values in zip(*worlds))
                    part = found.open_part(selection, account=named, received=selection if named else set())
                    assert part.get("CNY", (0, D(0))) == (len(selection) - minimum, counted - lower), (
                        links, held, selection, named)


def test_optional_receipt_waiting_behind_equal_alternatives_keeps_its_capacity(client, make_case):
    from test_mirror_unequal import DAY, MINUTE, PAYEE, PAYER, book, paid, got
    case, [group] = questions(client, make_case,
        book(PAYER, paid("1005.00", summary="转账 含手续费5.00元"), paid("1005.00", DAY + 9 * MINUTE)),
        book(PAYEE, got("1005.00", DAY + 4 * MINUTE), got("1000.00", DAY + 5 * MINUTE)))
    assert group["payer"] == ["1005.00", "1005.00"] and group["payee"] == ["1005.00"]
    [waiting] = db.q_raw("select payer_id,payee_id from mirror_waiting where case_id=?", [case])
    receipt = waiting["payee_id"]
    ids = set(group["ids"]) | {receipt}
    _review(case, {receipt})
    found = confirmed_totals.questions(case)
    chosen = {found.fact_of[i] for i in ids}
    assert found.open_part(chosen, account=True, received=chosen) == {"CNY": (2, D("2010"))}
    assert found.open_part(chosen) == {"CNY": (2, D("2005"))}
    profile = client.get("/api/account-registry/profile", params={"case_id": case, "account": PAYEE}).raise_for_status().json()
    peer = next(row for row in profile["top_counterparties"] if row["acct"] == PAYER)
    assert peer["in_certainty"]["confirmed"] == {"cnt": 2, "amount_totals": [{"currency": "CNY", "amount": "2005.00"}]}
    assert peer["in_certainty"]["open"] == profile["in_certainty"]["open"]
    assert db.q_raw("select payer_id,payee_id from mirror_waiting where case_id=?", [case]) == [waiting]


@pytest.mark.parametrize("reverse", [False, True])
def test_an_additional_waiting_receipt_cannot_hide_a_lower_supported_income(client, make_case, reverse):
    from test_mirror_unequal import DAY, MINUTE, PAYEE, PAYER, book, paid, got

    books = (book(PAYER, paid("30.00"), paid("30.00", DAY + 9 * MINUTE)),
             book(PAYEE, got("30.00", DAY + 4 * MINUTE), got("10.00", DAY + 10 * MINUTE), got("15.00", DAY + 11 * MINUTE)))
    case, [group] = questions(client, make_case, *(books[::-1] if reverse else books))
    assert group["payer"] == ["30.00", "30.00"] and group["payee"] == ["30.00"]
    waiting = db.q_raw("""select w.payer_id,w.payee_id,f.amount from mirror_waiting w join flows f
           on f.case_id=w.case_id and w.payee_id=f.id where w.case_id=?""", [case])
    assert len(waiting) == 4 and {r["amount"] for r in waiting} == {D(10), D(15)}, waiting
    by_amount = {r["amount"]: r["payee_id"] for r in waiting}
    for hold_both in (False, True):
        held = {by_amount[D(10)]} | ({by_amount[D(15)]} if hold_both else set())
        _review(case, held)
        found = confirmed_totals.questions(case)
        chosen = {found.fact_of[i] for i in set(group["ids"]) | held}
        other = D(15) if hold_both else D(0)
        assert found.open_part(chosen) == {"CNY": (2 + hold_both, D(40) + other)}
        assert found.open_part(chosen, account=True, received=chosen) == {"CNY": (2 + hold_both, D(60) + other)}


@pytest.mark.parametrize("order,reverse_withdraw",[(True, False),(False, False),(True, True),(False, True)])
def test_an_independent_current_carrier_still_supports_an_observation_after_a_warning(client, make_case, database, order, reverse_withdraw):
    from test_cross_source_support import pair, withdraw, cold_reopen
    case = make_case("Two independent registrations")
    old, good = pair(client, case, order)
    original = int(old["rows"][2]["flow_id"])
    assert original == int(good["rows"][2]["flow_id"])
    src = old["source_id"]
    [reg] = database.q_raw("select record_no from import_records where case_id=? and source_id=? and source_row=2", [case, src])
    entry = {"source_id": src, "filename": "SYN.csv", "reason": reread.LOSES, "_affected_records": [reg["record_no"]]}
    with database.transaction():
        reread._set(case, generation=reread.REREAD_GENERATION, state="none", review_json=json.dumps([entry]))
    for cold in (False, True):
        if cold:
            cold_reopen(database)
        assert original not in reread.disputed_payments(case)
        assert any(x["source_id"] == src for x in reread.status(case)["needs_review"])
    assert reread.has_pending_payment_review(case)
    first, last = (old,good) if reverse_withdraw else (good,old)
    assert withdraw(client, case, first) == 200
    assert reread.disputed_payments(case) == (set() if reverse_withdraw else {original})
    assert withdraw(client, case,last) == 200
    assert not reread.disputed_payments(case)


def test_a_balanced_hold_cannot_cover_a_different_member_at_the_same_line():
    from app.services.import_posting_overlap import BALANCED_REASON, HOLD_REASONS
    plan={"records":[
          {"member_path":"a","source_row":2,"disposition":"review","reason_code":BALANCED_REASON},
          {"member_path":"b","source_row":2,"disposition":"review","reason_code":"invalid_time"},
          {"member_path":"a","source_row":4,"disposition":"accepted"},
          {"member_path":"a","source_row":5,"disposition":"unresolved","reason_code":"missing_amount"}],
          HOLD_REASONS:{1:BALANCED_REASON}}
    assert reread._balanced_coordinates(plan)=={("a",2)}
    plan["records"].append({"member_path":"a","source_row":2,"disposition":"review","reason_code":"invalid_time"})
    assert not reread._balanced_coordinates(plan)


def test_an_independent_witness_has_to_remain_intact_in_the_same_revision(client,make_case,database):
    from test_cross_source_support import pair
    from app.services import imports
    case=make_case("SYN active support invalidation")
    old,good=pair(client,case,True)
    fid=int(old["rows"][2]["flow_id"])
    src=old["source_id"]
    [row]=database.q_raw("select record_no from import_records where case_id=? and source_id=? and source_row=2",[case,src])
    entry={"source_id":src,"filename":"synthetic.csv","reason":reread.LOSES,"_affected_records":[row["record_no"]]}
    with database.transaction():
        reread._set(case,generation=reread.REREAD_GENERATION,state="none",review_json=json.dumps([entry]))
    current=confirmed_totals.questions(case)
    assert current.carrier_stamps and fid not in reread.disputed_payments(case)
    path=imports._path(good["source_id"],".xlsx")
    data=path.read_bytes()
    path.write_bytes(bytes([data[0]^1])+data[1:])
    assert not reread.support_is_current(current.carrier_stamps)
    assert confirmed_totals.questions(case) is not current
    assert reread.disputed_payments(case)=={fid}


def test_replayed_bytes_do_not_resolve_a_disputed_reading(client,make_case,database):
    from test_cross_source_support import register,base_rows,csv_carrier
    case=make_case("SYN replay identity")
    first=register(client,case,csv_carrier(base_rows()))
    same=register(client,case,("synthetic-repeat.csv",csv_carrier(base_rows())[1]))
    fid=int(first["rows"][2]["flow_id"])
    [row]=database.q_raw("select record_no from import_records where case_id=? and source_id=? and source_row=2",
                         [case,first["source_id"]])
    entry={"source_id":first["source_id"],"filename":"synthetic.csv","reason":reread.LOSES,"_affected_records":[row["record_no"]]}
    with database.transaction():
        reread._set(case,generation=reread.REREAD_GENERATION,state="none",review_json=json.dumps([entry]))
    assert same["source_id"] != first["source_id"]
    assert reread.disputed_payments(case)=={fid}

@pytest.mark.parametrize("reverse", [False, True])
def test_waiting_gross_uses_proven_payer_capacity_in_both_book_orders(client, make_case, reverse):
    """Two debits of 30 survive. Receipt C can disappear. B and D can be matched separately."""
    from test_mirror_unequal import DAY, MINUTE, PAYEE, PAYER, book, paid, got

    books = (book(PAYER, paid("30.00"), paid("30.00", DAY + 9 * MINUTE)),
             book(PAYEE, got("30.00", DAY + 4 * MINUTE), got("10.00", DAY + 10 * MINUTE),
                  got("15.00", DAY + 11 * MINUTE)))
    case, [group] = questions(client, make_case, *(books[::-1] if reverse else books))
    waiting = db.q_raw("""select w.payer_id,w.payee_id,f.amount from mirror_waiting w join flows f
           on f.case_id=w.case_id and w.payee_id=f.id where w.case_id=?""", [case])
    payers = {r["payer_id"] for r in waiting}
    receipts = {r["amount"]: r["payee_id"] for r in waiting}
    assert len(payers) == 2 and set(receipts) == {D(10), D(15)}
    assert {(r["payer_id"], r["payee_id"]) for r in waiting} == {(i, j) for i in payers for j in receipts.values()}
    equal, = set(group["ids"]) - payers
    assert set(group["ids"]) == payers | {equal}
    # Each row is independently selectable. The source warning affects only the 10 CNY row.
    held = {receipts[D(10)]}
    _review(case, held)
    found = confirmed_totals.questions(case)
    ids = set(group["ids"]) | set(receipts.values())
    chosen = {found.fact_of[i] for i in ids}
    for payer in payers:
        assert found.beside[found.fact_of[payer]] & chosen == {found.fact_of[i] for i in ids - payers}
    total, split = _selected(case, ids)
    assert total["cnt"] == 5 and D(total["amount_totals"][0]["amount"]) == 115
    assert split["confirmed"] == {"cnt": 2, "amount_totals": [{"currency": "CNY", "amount": "60.00"}]}, split
    assert split["open"] == {"cnt": 3, "amount_totals": [{"currency": "CNY", "amount": "55.00", "count": 3}]}
    assert found.open_part(chosen) == {"CNY": (3, D(55))}
    assert found.open_part(chosen, account=True, received=chosen) == {"CNY": (3, D(70))}

def _original_warning(case, source, physical=None):
    entry = {"source_id": source["source_id"], "filename": "SYN", "reason": reread.LOSES}
    if physical is not None:
        [row] = db.q_raw("""select record_no from import_records where case_id=? and source_id=?
                         and source_row=?""", [case, source["source_id"], physical])
        entry["_affected_records"] = [row["record_no"]]
    return entry


def _warnings(case, *items):
    with db.transaction():
        prior = reread._money_reviews(reread._row(case) or {})
        reread._set(case, generation=reread.REREAD_GENERATION, state="none", verified_sources=prior,
                    review_json=json.dumps(items))


@pytest.mark.parametrize("csv_first", [False, True])
def test_a_row_specific_warning_is_not_a_veto_on_another_position(client, make_case, database, csv_first):
    from test_cross_source_support import pair, cold_reopen, CNY_USD, funds
    case = make_case("Separate questions in independently supporting books")
    a, b = pair(client, case, csv_first)
    x, y = [int(a["rows"][i]["flow_id"]) for i in (2, 3)]
    assert x != y and [int(b["rows"][i]["flow_id"]) for i in (2, 3)] == [x, y]
    ax, bx, by = (_original_warning(case, a, 2), _original_warning(case, b, 2), _original_warning(case, b, 3))
    for entries, expected in (((ax,), set()), ((by,), set()), ((ax, by), set()), ((ax, bx), {x}),
                              ((ax, _original_warning(case, b)), {x}), ((ax, by), set())):
        _warnings(case, *entries)
        assert reread.disputed_payments(case) == expected
        cold_reopen(database)
        assert reread.disputed_payments(case) == expected
        assert funds(client, case) == (4, CNY_USD)


def test_two_independent_supports_fail_and_recover_individually(client, make_case, database):
    from app.services import imports
    from test_cross_source_support import pair, cold_reopen, register, base_rows, workbook_carrier, funds, CNY_USD
    case = make_case("Three verified locations")
    old, first = pair(client, case, True)
    second = register(client, case, workbook_carrier(base_rows(), "second.xlsx", padded=True))
    fid = int(old["rows"][2]["flow_id"])
    assert int(first["rows"][2]["flow_id"]) == int(second["rows"][2]["flow_id"]) == fid
    paths = [imports._path(source["source_id"], ".xlsx") for source in (first, second)]
    data = [p.read_bytes() for p in paths]
    assert data[0] != data[1]
    _warnings(case, _original_warning(case, old, 2))
    assert not reread.disputed_payments(case)
    # Only the synthetic copies created by this test are touched.
    for i, valid, expected in ((0, False, set()), (1, False, {fid}), (0, True, set()), (1, True, set())):
        current = confirmed_totals.questions(case)
        paths[i].write_bytes(data[i] if valid else bytes([data[i][0] ^ 1]) + data[i][1:])
        if expected or i == 0 and valid:
            assert not reread.support_is_current(current.carrier_stamps)
        assert reread.disputed_payments(case) == expected
        cold_reopen(database)
        assert reread.disputed_payments(case) == expected
        assert funds(client, case) == (4, CNY_USD)
