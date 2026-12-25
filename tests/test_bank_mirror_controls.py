"""Synthetic counterexamples and independent controls for bank ledger folds."""
from datetime import datetime
import json

import pytest

from app import balance_chain, mirror_pairs
from test_bank_posting_pairs import _check_reused_pair, _reused_book, encoded, entries, targets, tracked_graph
from test_source_ledger import add_source


def _reopen(database):
    with database._lock:
        database.con().execute("checkpoint")
        database._con.close()
        database._con = None
        database.con()


@pytest.mark.parametrize("last_debit_balance,folded", [("958.59", True), ("958.58", False)])
def test_two_bank_excerpts_need_independent_ledger_support(client, database, make_case, last_debit_balance, folded):
    # One second, numbers of their own, and no common bank posting contract.
    cid = make_case("SYN two bank excerpts")
    original = entries()
    original[3].update({"对手开户银行": "SYN Other Institution", "交易流水号": "SYN-PAIR-B1"})
    raw = encoded(original)
    view, _ = add_source(client, cid, raw)
    base = f"/api/v1/cases/{cid}"
    source = view["import_id"]
    receipt = client.get(f"{base}/imports/{source}").json()
    observed = targets(client, cid)
    ids = {row["id"] for row in observed}
    assert len(ids) == 2
    balances = {row["balance"]: row["id"] for row in observed}
    assert set(balances) == {"962.59", "2037.41"}
    tracked_graph(client, cid, observed)

    def check(paired, count, amount):
        graph = client.get("/api/graph", params={"case_id": cid}).json()
        edge, = graph["edges"]
        assert set(map(str, edge["ids"])) == ids
        assert (graph["transaction_count"], edge["cnt"], edge["total"]) == (
            (1, 1, "37.41") if paired else (2, 2, "74.82"))
        assert graph["funds"]["confirmed_event_count"] == 0
        assert graph["funds"]["observation_count"] == 2
        assert graph["funds"].get("folded_observation_count", 0) == int(paired)
        assert graph["funds"]["totals"] == [{"currency": "CNY", "amount": None, "lower": "0.00",
                                            "upper": "37.41" if paired else "74.82"}]
        stats = client.get(f"{base}/stats").json()
        assert (stats["flows"], stats["amount_total"]) == (count, amount)
        proof = mirror_pairs.rule_pairs(cid, ids)
        if paired:
            assert not graph["mirror_pending"]
            assert set(proof) == set(map(int, ids))
            for key, item in proof.items():
                assert item["peer_id"] in ids - {str(key)} and "闭合" in item["statement"]
        else:
            assert not proof
            group, = graph["mirror_pending"]
            assert set(group["member_ids"]) == ids
        current = targets(client, cid)
        assert {row["balance"]: row["id"] for row in current} == balances
        assert [row["amount"] for row in current] == ["37.41", "37.41"]
        assert client.get(f"{base}/imports/{source}").json() == receipt
        assert client.get(f"{base}/sources/{source}/file").content == raw

    check(False, 4, "76.82")
    # A: 1001 - 1 - 37.41 - 4 = 958.59. B: 1999 + 1 + 37.41 + 5 = 2042.41.
    # Witnesses enclose the entire time window. The control breaks one link by a cent.
    witnesses = [
        {**original[index], "交易流水号": "SYN-PREV-" + number, "交易时间": "2038-02-04 " + stamp,
         "交易金额": amount, "交易余额": balance}
        for index, number, stamp, amount, balance in (
            (0, "EARLY-A1", "08:51:00", "2.00", "1001.00"),
            (2, "EARLY-B1", "08:51:00", "3.00", "1999.00"),
            (0, "LATE-A1", "09:11:00", "4.00", last_debit_balance),
            (2, "LATE-B1", "09:11:00", "5.00", "2042.41"),
        )]
    _, support = add_source(client, cid, encoded(witnesses), "balance-witnesses.csv")
    totals = (7, "53.41") if folded else (8, "90.82")
    check(folded, *totals)
    _reopen(database)
    check(folded, *totals)
    removed = client.delete(f"/api/batches/{support['result']['batch_id']}", params={"case_id": cid})
    assert removed.status_code == 200, removed.text
    check(False, 4, "76.82")


@pytest.mark.parametrize("field", ["日志号", "凭证号", "传票号"])
def test_reused_serial_cannot_ignore_an_independent_reference_on_duplicate_support(client, make_case, field):
    rows = _reused_book()
    rows.append({**rows[1], field: "SYN-OTHER-DOCUMENT"})
    cid = make_case("SYN duplicate with a separate document")
    view, _ = add_source(client, cid, encoded(rows))
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    assert records[4]["flow_id"] == records[1]["flow_id"]
    assert json.loads(records[4]["details"]["bank_posting_pair_evidence"])["independent_references"]
    observed = [row for row in targets(client, cid) if row["amount"] == "37.41"]
    assert len(observed) == 2
    graph = tracked_graph(client, cid, observed)
    edge, = graph["edges"]
    assert graph["funds"]["confirmed_event_count"] == 0
    assert (graph["transaction_count"], edge["cnt"], edge["total"]) == (2, 2, "74.82")
    assert len(graph["mirror_pending"]) == 1


@pytest.mark.parametrize("shared", [True, False], ids=["one number", "two numbers"])
def test_one_number_of_one_second_tells_the_pair_among_two_payments(client, make_case, shared):
    # The history behind these rows is two payments, each received 101 s later: the payment of 09:00:01 is the second,
    # the receipt of 09:00:01 the first's. Under one number the two are read as one transfer (v44) and one payment is
    # counted short: the residual risk docs/money-contract.md states for two ledgers that number on their own.
    # Under two numbers nothing tells which receipt is whose, and the two are never folded as one.
    cid = make_case("SYN opposite sides of two payments")
    original = entries()
    original[3]["对手开户银行"] = "SYN Other Institution"
    if not shared:
        original[3]["交易流水号"] = "SYN-PAIR-B1"
    add_source(client, cid, encoded(original))
    observed = targets(client, cid)
    graph = tracked_graph(client, cid, observed)
    assert (graph["transaction_count"], len(graph["mirror_pending"])) == ((1, 0) if shared else (2, 1))
    # Both complete books balance to the cent, including the previously
    # visible 1.00 postings.
    rest = [
        {**original[0], "交易流水号": "SYN-PREV-OPEN-A1", "交易时间": "2038-02-04 08:51:00",
         "交易金额": "2.00", "交易余额": "1038.41"},
        {**original[1], "交易流水号": "SYN-FIRST-DEBIT1", "交易时间": "2038-02-04 08:58:20", "交易余额": "1001.00"},
        {**original[0], "交易流水号": "SYN-PREV-CLOSE-A1", "交易时间": "2038-02-04 09:11:00",
         "交易金额": "4.00", "交易余额": "958.59"},
        {**original[2], "交易流水号": "SYN-PREV-OPEN-B1", "交易时间": "2038-02-04 08:51:00",
         "交易金额": "3.00", "交易余额": "1999.00"},
        {**original[3], "交易流水号": "SYN-SECOND-CREDIT1", "交易时间": "2038-02-04 09:01:42", "交易余额": "2074.82"},
        {**original[2], "交易流水号": "SYN-PREV-CLOSE-B1", "交易时间": "2038-02-04 09:11:00",
         "交易金额": "5.00", "交易余额": "2079.82"},
    ]
    add_source(client, cid, encoded(rest), "other-postings.csv")
    all_four = targets(client, cid)
    assert len(all_four) == 4
    current = tracked_graph(client, cid, all_four)
    edge, = current["edges"]
    assert (current["transaction_count"], edge["total"]) == ((3, "112.23") if shared else (4, "149.64"))
    [group] = current["mirror_pending"]
    waiting = {row["id"] for row in all_four} - ({row["id"] for row in observed} if shared else set())
    assert set(group["member_ids"]) == waiting and current["funds"]["confirmed_event_count"] == 0


@pytest.mark.parametrize("account,direction,stamp,unit,folded", [
    ("SYN-A", "进", "08:55:00", "CNY", False),
    ("SYN-B", "出", "08:55:00", "CNY", False),
    ("SYN-A", "进", "08:55:00", "USD", True),
    ("SYN-A", "进", "08:35:00", "CNY", True),
    ("SYN-X", "进", "08:55:00", "CNY", True),
])
def test_third_book_can_disprove_a_native_balance_movement(
        client, make_case, account, direction, stamp, unit, folded):
    cid = make_case("SYN third party contests a bank posting")
    rows = _reused_book()
    rows[2 if account == "SYN-B" else 0]["交易时间"] = "2038-02-04 08:50:00"
    add_source(client, cid, encoded(rows))
    _check_reused_pair(client, cid, folded=True)
    extra = {**rows[0], "交易账号": "SYN-C", "交易卡号": "SYN-C", "交易对手账卡号": account,
             "交易时间": "2038-02-04 " + stamp, "交易流水号": "SYN-OTHER-OP1", "交易币种": unit,
             "交易金额": "5.00", "交易余额": "995.00", "收付标志": direction}
    _, source = add_source(client, cid, encoded([extra]), "third.csv")
    _check_reused_pair(client, cid, folded=folded)
    removed = client.delete(f"/api/batches/{source['result']['batch_id']}", params={"case_id": cid})
    assert removed.status_code == 200, removed.text
    _check_reused_pair(client, cid, folded=True)


def test_third_book_receipts_cannot_share_one_corresponding_posting(client, make_case):
    cid = make_case("SYN a separate posting for each receipt")
    rows = _reused_book()
    rows[0].update({"交易时间": "2038-02-04 08:50:00", "交易对手账卡号": "SYN-C"})
    add_source(client, cid, encoded(rows))
    # The native proof has its own two witnessed rows. Neither ledger
    # meets the ordinary rule requiring neighbours outside the window.
    spans = [(own, "CNY", datetime(2038, 2, 4, 8, 58, 1), datetime(2038, 2, 4, 9, 2, 1))
             for own in ("SYN-A", "SYN-B")]
    assert balance_chain.closed_by_time(cid, spans) == [False, False]
    # The debit of 23.54 preceding the target can explain only one receipt.
    first = {**rows[0], "交易账号": "SYN-C", "交易卡号": "SYN-C", "交易对手账卡号": "SYN-A",
             "交易时间": "2038-02-04 08:50:05", "交易流水号": "SYN-C-FIRST1",
             "交易余额": "1023.54", "收付标志": "进"}
    add_source(client, cid, encoded([first]), "first.csv")
    _check_reused_pair(client, cid, folded=True)
    second = {**first, "交易时间": "2038-02-04 08:50:06", "交易流水号": "SYN-C-SECOND1", "交易余额": "1047.08"}
    add_source(client, cid, encoded([second]), "second.csv")
    _check_reused_pair(client, cid, folded=False)
