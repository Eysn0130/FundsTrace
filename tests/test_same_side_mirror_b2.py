"""Same-side payments judged one meet the two-ledger rule (design review B2).

The payer's own ledger lists one payment twice under two numbers that may be
one, SYN-1-23 and SYN123 (same-side pending; ruling D3 makes two rows apart
only by their row ordinal two payments without a dot, so the fixtures no
longer use an ordinal); the payee's ledger books it once. After the user
judges the payer's two rows one payment, the two-ledger rule and the user's
same-pair answers read that payment through its kept record: one payment,
whichever answer came first. ``app/mirror_pairs.py`` leaves a same-side
folded record out of its candidates and reads a same-pair fact on the kept
record, recomputed on every rebuild.
"""
import pytest

from test_cross_source_support import register
from test_same_side_pending import _decide, _flow_of

PAYER = ("payer.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
                       "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN-1-23\n"
                       "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN123\n").encode())
PAYEE = ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
                       "2026-01-02 10:00:30,SYN-B-0002,SYN-A-0001,贷,100.00,600.00\n").encode())


def _paid(client, cid):
    value = client.get(f"/api/v1/cases/{cid}/stats").json()
    return value["funds"]["count"]["upper"], value["amount_totals"]


def _separate_rule_pair(client, cid, payee):
    """Answer "two transfers" for the pair the two-ledger rule folded with the payee's record or, where the
    rule folds none (the payer's two rows against the payee's one, P0-M), for the payee's record and the
    first payer record of its pending group."""
    from app import mirror_pairs
    [group] = mirror_pairs.rule_groups(cid, [int(payee)]) or mirror_pairs.groups_for_rows(cid, [int(payee)])
    payer = next(flow_id for flow_id in group["member_ids"] if flow_id in group["payer_ids"])
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": [payer, str(payee)], "verdict": "separate",
        "analysis_revision": revision, "scope": "pair"})
    assert response.status_code == 200, response.text
    return int(payer)


def test_the_payers_two_rows_and_the_payees_row_fold_once_when_judged_one(client, make_case):
    """Control: the payer's two rows judged one payment and the payee's row: one transfer, nothing pending."""
    cid = make_case("Synthetic B2 control")
    register(client, cid, PAYER)
    register(client, cid, PAYEE)
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    # One payer-side fact now, but the payee's receipt has no shared serial or W5 balance proof.
    assert _paid(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}])
    assert _mirror_shape(cid) == [(1, [["payee.csv"]], None)]
    _confirm_pending_pairs(client, cid, [_flow_of(client, cid, ("payee.csv", 2))])
    assert _paid(client, cid) == (1, [{"currency": "CNY", "amount": "100.00"}])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (graph["mirror_pending"], graph["same_side_pending"]) == ([], [])


@pytest.mark.parametrize("same_side_first", [True, False])
def test_a_payment_judged_apart_from_the_payees_row_stays_apart_through_its_same_side_record(
        client, make_case, same_side_first):
    """The user says the payee's row is another transfer than the payer's payment (listed twice).

    Whichever answer comes first, the payer's other row (the same payment)
    is no candidate for the payee's row either: two transfers, 200.
    """
    cid = make_case(f"Synthetic B2 {same_side_first}")
    register(client, cid, PAYER)
    register(client, cid, PAYEE)
    payee = _flow_of(client, cid, ("payee.csv", 2))
    if same_side_first:
        assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
        _separate_rule_pair(client, cid, payee)
    else:
        from app import confirmed_totals
        payer = _separate_rule_pair(client, cid, payee)
        assert confirmed_totals.open_among(int(cid), [payer, int(payee)]) == ("settled", {})
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert stats["certainty"]["confirmed"]["cnt"] == 2
        assert stats["certainty"]["confirmed"]["amount_totals"][0]["amount"] == "200.00"
        assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    assert _paid(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}])


PAYEE_TWO = ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
                           "2026-01-02 10:00:30,SYN-B-0002,SYN-A-0001,贷,100.00,600.00\n"
                           "2026-01-02 10:00:40,SYN-B-0002,SYN-A-0001,贷,100.00,700.00\n").encode())


def _confirm_pending_pairs(client, cid, payees):
    """The user identifies the two pairs by their source rows. Timing alone leaves the group open."""
    from app import mirror_pairs
    pairs = []
    for row, payee in enumerate(payees, 2):
        payer = _flow_of(client, cid, ("payer.csv", row))
        [group] = mirror_pairs.groups_for_rows(cid, [int(payee)])
        assert payer in group["payer_ids"] and str(payee) in group["payee_ids"]
        revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
        response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": [payer, str(payee)], "verdict": "same",
            "analysis_revision": revision, "scope": "pair"})
        assert response.status_code == 200, response.text
        pairs.append((payer, str(payee)))
    return pairs


def test_one_payment_cannot_be_the_same_transfer_as_two_payee_rows(client, make_case):
    """The user explicitly pairs each payer row with one payee row (two user facts).

    K≡F would make one payment the same transfer as two receipts: refused (409).
    """
    cid = make_case("Synthetic B2 conflict")
    register(client, cid, PAYER)
    register(client, cid, PAYEE_TWO)
    pairs = _confirm_pending_pairs(client, cid, [_flow_of(client, cid, ("payee.csv", row)) for row in (2, 3)])
    assert len({payer for payer, _ in pairs}) == 2
    refused = _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "same_side_conflict")
    assert _paid(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}])


def test_a_folded_same_side_record_is_no_two_ledger_candidate(client, make_case):
    """After K≡F only the kept record K meets the payee's rows; F leaves the two-ledger group. One payment
    then stands against two receipts in one window: the rule folds neither (P0-M, v19), three records
    counted, waiting with a dot (v18 folded K with one: 2 笔 200.00)."""
    cid = make_case("Synthetic B2 candidates")
    register(client, cid, PAYER)
    register(client, cid, PAYEE_TWO)
    later = _flow_of(client, cid, ("payer.csv", 3))
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    from app import db
    assert db.q_raw("select flow_id from mirror_pairs where case_id=? and flow_id=?", [cid, int(later)]) == []
    assert _paid(client, cid) == (3, [{"currency": "CNY", "amount": "300.00"}])
    assert _mirror_shape(cid) == [(1, [["payee.csv"], ["payee.csv"]], None)]
    assert db.q_raw("select 1 from mirror_group_members where case_id=? and flow_id=?", [cid, int(later)]) == []




# Review of the implementation: the payer's ledger states one payment twice,
# once with its date only (K, SYN123) and once at 00:00:00 (F, SYN-1-23);
# the two numbers may be one. The payee receives 100 at 00:00:30. K arrives
# first. A midnight without an offset is read as possibly a date (R2,
# ledger-mirror-pairs-v10), so both payer records meet the payee's receipt by
# the same-day rule. Once the user judges K≡F, that one payment meets the
# receipt exactly as a single payer record would: the expected values are a
# case of the payee's receipt with K alone, or with F alone.
K_BOOK = ("K.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
                    "2026-01-02,SYN-A-0001,SYN-B-0002,借,100.00,SYN123\n").encode())
F_BOOK = ("F.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
                    "2026-01-02 00:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN-1-23\n").encode())
PAYEE_EARLY = ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
                             "2026-01-02 00:00:30,SYN-B-0002,SYN-A-0001,贷,100.00,600.00\n").encode())


def _midnight_case(client, make_case, name, books=(K_BOOK, F_BOOK, PAYEE_EARLY)):
    cid = make_case(name)
    for book in books:
        register(client, cid, book)
    return cid


def _mirror_shape(cid):
    """Each two-ledger group: (payer records, payee files, verdict)."""
    from app import db
    names = {}
    for row in db.q_raw("""select fs.flow_id,s.filename from flow_sources fs
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id where fs.case_id=?""", [cid]):
        names.setdefault(row["flow_id"], set()).add(row["filename"])
    groups = {}
    for row in db.q_raw("""select m.group_key,m.flow_id,m.side,g.verdict from mirror_group_members m
            join mirror_groups g on g.case_id=m.case_id and g.group_key=m.group_key where m.case_id=?""", [cid]):
        groups.setdefault((row["group_key"], row["verdict"]), []).append((row["side"], row["flow_id"]))
    return sorted((sum(side == "payer" for side, _ in members),
                   sorted(sorted(names[flow_id]) for side, flow_id in members if side == "payee"), verdict)
                  for (_, verdict), members in groups.items())


def test_a_date_only_record_and_a_midnight_record_that_may_share_a_number_are_pending(client, make_case):
    """Control for the two tests below: K and F form one same-side pending pair the user can judge."""
    cid = _midnight_case(client, make_case, "Synthetic K F control")
    pending = client.get("/api/graph", params={"case_id": cid}).json()
    k, f = (_flow_of(client, cid, (name, 2)) for name in ("K.csv", "F.csv"))
    from app import db
    groups = db.q_raw("select group_key,flow_id from same_side_group_members where case_id=? order by flow_id", [cid])
    assert sorted(str(row["flow_id"]) for row in groups) == sorted([k, f]) and pending["analysis_revision"]
    assert _decide(client, cid, [("K.csv", 2), ("F.csv", 2)], "same").status_code == 200


@pytest.mark.parametrize("first", ["K", "F"])
def test_a_date_only_payment_judged_one_with_its_midnight_record_meets_the_payees_receipt_as_one_record(
        client, make_case, first):
    """After K≡F the payer's one payment meets the payee's receipt by the same-day rule as K alone or F
    alone does: the same count and the same two-ledger group of one payer record and the receipt."""
    books = (K_BOOK, F_BOOK) if first == "K" else (F_BOOK, K_BOOK)
    cid = _midnight_case(client, make_case, f"Synthetic K F payee {first}", (*books, PAYEE_EARLY))
    assert _decide(client, cid, [("K.csv", 2), ("F.csv", 2)], "same").status_code == 200
    for alone in (K_BOOK, F_BOOK):
        control = _midnight_case(client, make_case, f"Synthetic {alone[0]} alone", (alone, PAYEE_EARLY))
        assert _paid(client, cid) == _paid(client, control)
        assert _mirror_shape(cid) == _mirror_shape(control)


def test_a_frame_inside_the_day_states_a_payment_judged_one_once(client, make_case):
    """A 06:00 frame after K≡F: the one payment is counted, or listed as of unknown time, once, as F alone
    with the receipt is; when listed, it names both of its records."""
    from test_time_playback_date_only import projection

    def frame(books, judge):
        cid = _midnight_case(client, make_case, f"Synthetic frame {len(books)}", books)
        flows = [row["id"] for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
        assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
        if judge:
            assert _decide(client, cid, [("K.csv", 2), ("F.csv", 2)], "same").status_code == 200
        value = projection(client, cid, until="2026-01-02 06:00:00")
        unknown = value["summary"].get("time_of_day_unknown") or {"cnt": 0, "ids": []}
        return cid, value["transaction_count"], unknown

    cid, counted, unknown = frame((K_BOOK, F_BOOK, PAYEE_EARLY), True)
    _, control_counted, control_unknown = frame((F_BOOK, PAYEE_EARLY), False)
    assert (counted, unknown["cnt"]) == (control_counted, control_unknown["cnt"])
    payer = {_flow_of(client, cid, ("K.csv", 2)), _flow_of(client, cid, ("F.csv", 2))}
    listed = payer & set(unknown["ids"])
    assert listed in (set(), payer)


# Final review of d95b76e, low 2: both ledgers list one payment twice, under
# two numbers that may be one (ruling D3: formerly apart only by their row
# ordinal, now two payments without a dot), and the user pairs P1–Q1 and P2–Q2. Once the user
# confirms both pairs, P1≡P2 and Q1≡Q2 together are one transfer, so either
# can be judged first.
PAYER_LISTED = ("payer.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
                              "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN-1-23\n"
                              "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN123\n").encode())
PAYEE_LISTED = ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
                              "2026-01-02 10:00:30,SYN-B-0002,SYN-A-0001,贷,100.00,SYN-1-23\n"
                              "2026-01-02 10:00:30,SYN-B-0002,SYN-A-0001,贷,100.00,SYN123\n").encode())


def _listed_case(client, make_case, name):
    cid = make_case(name)
    register(client, cid, PAYER_LISTED)
    register(client, cid, PAYEE_LISTED)
    pairs = _confirm_pending_pairs(client, cid, [_flow_of(client, cid, ("payee.csv", row)) for row in (2, 3)])
    assert sorted(pairs) == sorted((_flow_of(client, cid, ("payer.csv", row)), _flow_of(client, cid, ("payee.csv", row)))
                                   for row in (2, 3))
    return cid


@pytest.mark.parametrize("payer_first", [True, False], ids=["payer-first", "payee-first"])
def test_both_ledgers_listing_one_payment_twice_reach_one_transfer_in_either_order(client, make_case, payer_first):
    cid = _listed_case(client, make_case, f"Synthetic listed both sides {payer_first}")
    sides = [[("payer.csv", 2), ("payer.csv", 3)], [("payee.csv", 2), ("payee.csv", 3)]]
    for rows in (sides if payer_first else sides[::-1]):
        answered = _decide(client, cid, rows, "same")
        assert answered.status_code == 200, answered.text
    assert _paid(client, cid) == (1, [{"currency": "CNY", "amount": "100.00"}])


def test_a_payment_cannot_be_the_same_transfer_as_two_receipts_told_apart(client, make_case):
    """Q1 and Q2 judged two payments: P1≡P2 would make one payment the same transfer as both (409)."""
    cid = _listed_case(client, make_case, "Synthetic listed receipts apart")
    assert _decide(client, cid, [("payee.csv", 2), ("payee.csv", 3)], "separate").status_code == 200
    refused = _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "same_side_conflict")
