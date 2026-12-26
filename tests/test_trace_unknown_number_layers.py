"""A route through several books, one of which is paid under a number the case does not know as its own."""
from app import analysis_snapshot, db, mirror_pairs
from test_mirror_cards import A, B, D, SHOP, UNKNOWN, _balanced, _case
from test_proven_destinations import trace

END = "7000000000000404"


def _route(client, make_case, *more):
    """SHOP pays A, A pays the unknown number, whose receipt stands in the book of B; B pays D and D the last one.
    Every book prints its balances."""
    cid = _case(client, make_case,
                _balanced(A, "", 1000, ("09:00:00", "进", SHOP, "", 1300), ("10:00:00", "出", UNKNOWN, "", 1000)),
                _balanced(B, "", 2000, ("10:00:02", "进", A, "", 2300), ("11:00:00", "出", D, "", 2000)),
                _balanced(D, "", 3000, ("11:00:02", "进", B, "", 3300), ("12:00:00", "出", END, "", 3000)), *more)
    for account in (A, B, D):
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    ids = {(row["payer"], row["payee"], row["own"]): row["id"] for row in db.q_raw(
        "select id,raw_payer_account payer,raw_payee_account payee,raw_self_account own from effective_flows where case_id=? and amount=300", [cid])}
    return cid, ids


def _judge(cid, pair, verdict="same"):
    """The answer about the payment to the unknown number and this receipt: one transfer, or not."""
    [group] = db.q_raw("""select group_key from mirror_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))
        group by group_key having count(*)=2""", [cid, list(pair)])
    mirror_pairs.decide(cid, group["group_key"], list(pair), verdict, analysis_snapshot.revision(cid))


def _walk(client, cid, first):
    """The accounts the route from `first` reaches, step by step, and why it ends."""
    reached, step = [], first
    while True:
        got = trace(client, cid, step)
        reached.append(got.get("account"))
        if len(got.get("picked_ids") or []) != 1:
            return reached, got.get("reason"), (got.get("decision") or {}).get("note")
        [step] = map(int, got["picked_ids"])


def test_the_route_goes_on_when_the_number_is_accepted_and_not_before(client, make_case):
    cid, ids = _route(client, make_case)
    first, pair = ids[SHOP, A, A], (ids[A, UNKNOWN, A], ids[A, B, B])
    assert [(row["flow_id"], row["peer_id"], row["account"], row["alone"]) for row in db.q_raw(
        "select * from mirror_card_doubts where case_id=?", [cid])] == [(*pair, B, True)]
    print("BEFORE", _walk(client, cid, first))
    _judge(cid, pair)
    print("AFTER", _walk(client, cid, first))
    print("GROUPS", db.q_raw("select flow_id,peer_id,rule from mirror_pairs where case_id=?", [cid]))
    raise AssertionError


def test_a_refused_number_leads_nowhere(client, make_case):
    cid, ids = _route(client, make_case)
    first, pair = ids[SHOP, A, A], (ids[A, UNKNOWN, A], ids[A, B, B])
    _judge(cid, pair, "separate")
    print("REFUSED", _walk(client, cid, first))
    raise AssertionError
