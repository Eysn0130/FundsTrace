"""Same-side payments judged one meet the two-ledger rule (design review B2).

The payer's own ledger lists one payment twice, apart only by its row
ordinal (same-side pending); the payee's ledger books it once. After the user
judges the payer's two rows one payment, the two-ledger rule and the user's
same-pair answers read that payment through its kept record: one payment,
whichever answer came first. This needs ``app/mirror_pairs.py`` to exclude a
same-side folded record from its candidates and to map a same-pair fact onto
the kept record; it waits for the same-pair branch to merge (strict xfail).
"""
import pytest

from test_cross_source_support import register
from test_same_side_pending import _decide, _flow_of

PAYER = ("payer.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,行号\n"
                       "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,1\n"
                       "2026-01-02 10:00:00,SYN-A-0001,SYN-B-0002,借,100.00,2\n").encode())
PAYEE = ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
                       "2026-01-02 10:00:30,SYN-B-0002,SYN-A-0001,贷,100.00,600.00\n").encode())
WAITS_FOR_MIRROR_HOOK = pytest.mark.xfail(strict=True, reason="B2: needs the same-side hook in app/mirror_pairs.py")


def _paid(client, cid):
    value = client.get(f"/api/v1/cases/{cid}/stats").json()
    return value["funds"]["count"]["upper"], value["amount_totals"]


def _separate_rule_pair(client, cid, payee):
    """Answer "two transfers" for the pair the two-ledger rule folded with the payee's record."""
    from app import mirror_pairs
    [group] = mirror_pairs.rule_groups(cid, [int(payee)])
    payer = next(flow_id for flow_id in group["member_ids"] if flow_id in group["payer_ids"])
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": [payer, str(payee)], "verdict": "separate",
        "analysis_revision": revision, "scope": "pair"})
    assert response.status_code == 200, response.text


def test_the_payers_two_rows_and_the_payees_row_fold_once_when_judged_one(client, make_case):
    """Control: the payer's two rows judged one payment and the payee's row: one transfer, nothing pending."""
    cid = make_case("Synthetic B2 control")
    register(client, cid, PAYER)
    register(client, cid, PAYEE)
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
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
        _separate_rule_pair(client, cid, payee)
        assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    assert _paid(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}])


PAYEE_TWO = ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
                           "2026-01-02 10:00:30,SYN-B-0002,SYN-A-0001,贷,100.00,600.00\n"
                           "2026-01-02 10:00:40,SYN-B-0002,SYN-A-0001,贷,100.00,700.00\n").encode())


def _confirm_rule_pairs(client, cid, payees):
    """Answer "same" for each pair the two-ledger rule folded with these payee rows (user facts now)."""
    from app import mirror_pairs
    pairs = []
    for payee in payees:
        [group] = mirror_pairs.rule_groups(cid, [int(payee)])
        payer = next(flow_id for flow_id in group["member_ids"] if flow_id in group["payer_ids"])
        revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
        response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": [payer, str(payee)], "verdict": "same",
            "analysis_revision": revision, "scope": "pair"})
        assert response.status_code == 200, response.text
        pairs.append((payer, str(payee)))
    return pairs


@WAITS_FOR_MIRROR_HOOK
def test_one_payment_cannot_be_the_same_transfer_as_two_payee_rows(client, make_case):
    """The rule pairs each payer row with one payee row; the user confirms both pairs (user facts).

    K≡F would make one payment the same transfer as two receipts: refused (409).
    """
    cid = make_case("Synthetic B2 conflict")
    register(client, cid, PAYER)
    register(client, cid, PAYEE_TWO)
    pairs = _confirm_rule_pairs(client, cid, [_flow_of(client, cid, ("payee.csv", row)) for row in (2, 3)])
    assert len({payer for payer, _ in pairs}) == 2
    refused = _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "same_side_conflict")
    assert _paid(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}])


@WAITS_FOR_MIRROR_HOOK
def test_a_folded_same_side_record_is_no_two_ledger_candidate(client, make_case):
    """After K≡F only the kept record K meets the payee's rows; F leaves the two-ledger group."""
    cid = make_case("Synthetic B2 candidates")
    register(client, cid, PAYER)
    register(client, cid, PAYEE_TWO)
    later = _flow_of(client, cid, ("payer.csv", 3))
    assert _decide(client, cid, [("payer.csv", 2), ("payer.csv", 3)], "same").status_code == 200
    from app import db
    assert db.q_raw("select flow_id from mirror_pairs where case_id=? and flow_id=?", [cid, int(later)]) == []
    assert _paid(client, cid) == (2, [{"currency": "CNY", "amount": "200.00"}])


# Review of the implementation: the payer's ledger states one payment twice,
# once with its date only (K, SYN123) and once at 00:00:00 (F, SYN-1-23);
# the two numbers may be one. The payee receives 100 at 00:00:30. K arrives
# first. A midnight is read as possibly a date (the time-precision branch),
# so the expected values hold whether F counts as a time or as a date.
K_BOOK = ("K.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
                    "2026-01-02,SYN-A-0001,SYN-B-0002,借,100.00,SYN123\n").encode())
F_BOOK = ("F.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,支付唯一编号\n"
                    "2026-01-02 00:00:00,SYN-A-0001,SYN-B-0002,借,100.00,SYN-1-23\n").encode())
PAYEE_EARLY = ("payee.csv", ("交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
                             "2026-01-02 00:00:30,SYN-B-0002,SYN-A-0001,贷,100.00,600.00\n").encode())
WAITS_FOR_TIME_HOOK = pytest.mark.xfail(
    strict=True, reason="needs the same-side hook in app/canvas_investigation.py (time-precision branch)")


def _midnight_case(client, make_case, name):
    cid = make_case(name)
    for book in (K_BOOK, F_BOOK, PAYEE_EARLY):
        register(client, cid, book)
    return cid


def test_a_date_only_record_and_a_midnight_record_that_may_share_a_number_are_pending(client, make_case):
    """Control for the two tests below: K and F form one same-side pending pair the user can judge."""
    cid = _midnight_case(client, make_case, "Synthetic K F control")
    pending = client.get("/api/graph", params={"case_id": cid}).json()
    k, f = (_flow_of(client, cid, (name, 2)) for name in ("K.csv", "F.csv"))
    from app import db
    groups = db.q_raw("select group_key,flow_id from same_side_group_members where case_id=? order by flow_id", [cid])
    assert sorted(str(row["flow_id"]) for row in groups) == sorted([k, f]) and pending["analysis_revision"]
    assert _decide(client, cid, [("K.csv", 2), ("F.csv", 2)], "same").status_code == 200


@WAITS_FOR_MIRROR_HOOK
def test_a_date_only_payment_judged_one_with_its_midnight_record_meets_the_payees_receipt_once(client, make_case):
    """After K≡F the payer's one payment and the payee's receipt are one transfer: 1 and 100, not 2 and 200."""
    cid = _midnight_case(client, make_case, "Synthetic K F payee")
    assert _decide(client, cid, [("K.csv", 2), ("F.csv", 2)], "same").status_code == 200
    assert _paid(client, cid) == (1, [{"currency": "CNY", "amount": "100.00"}])


@WAITS_FOR_TIME_HOOK
def test_a_frame_inside_the_day_states_a_payment_judged_one_once(client, make_case):
    """A 06:00 frame after K≡F: the one payment is either counted or listed as of unknown time, never both."""
    from test_time_playback_date_only import projection
    cid = _midnight_case(client, make_case, "Synthetic K F frame")
    flows = [row["id"] for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    assert _decide(client, cid, [("K.csv", 2), ("F.csv", 2)], "same").status_code == 200
    frame = projection(client, cid, until="2026-01-02 06:00:00")
    unknown = frame["summary"].get("time_of_day_unknown") or {"cnt": 0}
    assert frame["transaction_count"] + unknown["cnt"] == 1, (frame["transaction_count"], unknown)
