"""Independent arithmetic under a retained-source dispute. No changes to prior observations."""
from decimal import Decimal as D
import json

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
