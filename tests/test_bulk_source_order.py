"""Existing tracking actions must not turn import order into money chronology."""
from decimal import Decimal

import pytest

from app import balance_chain

from test_principal_book_model import book_row, import_books
from test_event_import import csv_rows
from test_folder_evidence import accepted


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("direction", ["source", "target"])
def test_bulk_respects_explicit_order_independently_of_file_rows(client, make_case, reverse, direction):
    cid = make_case("Synthetic posting order")
    rows = [book_row("B", "EXT", "B", "100.00", "100.00", 0, 2, "LATER-IN"),
            book_row("B", "B", "C", "100.00", "0.00", 0, 1, "EARLIER-OUT")]
    imported = import_books(client, cid, rows[::-1] if reverse else rows)
    incoming, outgoing = imported["SYN-B1-LATER-IN"], imported["SYN-B1-EARLIER-OUT"]
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": incoming["self_account"]}).status_code == 200
    anchor = incoming if direction == "target" else outgoing
    result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])],
                                                "direction": direction, "x": 5})
    assert result.status_code == 200, result.text
    assert result.json()["detail"][0]["picked"] == 0
    assert result.json()["detail"][0]["picked_ids"] == []
    assert result.json()["tracked_ids"] == [int(anchor["id"])]
    context = client.get(f"/api/context/{anchor['id']}", params={"case_id": cid,
        "side": "payer" if direction == "source" else "payee"}).json()
    other = next(row for row in context["rows"] if str(row["id"]) != anchor["id"])
    assert other["context_relation"] == ("after" if direction == "source" else "before")


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("direction", ["source", "target"])
def test_bulk_includes_proven_same_time_neighbor(client, make_case, reverse, direction):
    cid = make_case("Synthetic ordered neighbor")
    rows = [book_row("B", "EXT", "B", "100.00", "100.00", 0, 1, "IN"),
            book_row("B", "B", "C", "100.00", "0.00", 0, 2, "OUT")]
    imported = import_books(client, cid, rows[::-1] if reverse else rows)
    incoming, outgoing = imported["SYN-B1-IN"], imported["SYN-B1-OUT"]
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": incoming["self_account"]}).status_code == 200
    anchor = incoming if direction == "target" else outgoing
    result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])],
                                                "direction": direction, "x": 5}).json()
    assert result["detail"][0]["picked"] == 1
    assert result["detail"][0]["picked_ids"] == [str(outgoing["id"] if direction == "target" else incoming["id"])]
    assert set(result["tracked_ids"]) == {int(incoming["id"]), int(outgoing["id"])}


@pytest.mark.parametrize("held,moves,numbers", [
    ("150.00", "50.00", (1, 2)), ("100.00", "", (1, 2)), ("100.00", "0.00", ("", "")), ("100.00", "0.00", (1, 3)), ("100.00", "0.00", (2, 1))],
    ids=["older money", "balance missing", "no numbers", "a number missing", "paid first"])
@pytest.mark.parametrize("direction", ["source", "target"])
def test_a_first_receipt_proves_no_equal_payment_where_older_money_or_no_balance_stands(client, make_case, held, moves, numbers, direction):
    """The balance after the first receipt says what was there before it: 50.00 could have paid a part. 100.00 and 0.00 in
    one second also fit a book that held 100.00, paid it and then received it: only the source's numbers tell."""
    cid = make_case("Synthetic first receipt")
    imported = import_books(client, cid, [book_row("B", "EXT", "B", "100.00", held, 0, numbers[0], "IN"),
                                          book_row("B", "B", "C", "100.00", moves, 0, numbers[1], "OUT")])
    anchor = imported["SYN-B1-IN" if direction == "target" else "SYN-B1-OUT"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": anchor["self_account"]}).raise_for_status()
    result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])], "direction": direction, "x": 5}).json()
    assert result["detail"][0]["picked"] == 0


_FITS = {"it follows": [("5.00", "5.00", 5, 3)], "no balance": [("5.00", "", 5, 3)], "no balance, then it follows": [("5.00", "", 5, 3), ("2.00", "7.00", 6, 4)],
         "one moment, both follow": [("2.00", "7.00", 5, 4), ("5.00", "5.00", 5, 3)],
         # 5.00 right after 0.00 proves the order by the balances alone, whatever the numbers or later rows say.
         "the balances prove it": [("5.00", "5.00", 5, 2)], "a break after that": [("5.00", "5.00", 5, 3), ("2.00", "107.00", 5, 4)]}
_CONTRADICTS = {"another counter": [("5.00", "105.00", 5, 2)], "paid first": [("5.00", "105.00", 5, 3)],
                "no balance, then paid first": [("5.00", "", 5, 3), ("2.00", "107.00", 6, 4)],
                "no balance beside it, paid first": [("5.00", "", 5, 3), ("2.00", "107.00", 5, 4)],
                "only a later one fits": [("5.00", "105.00", 5, 3), ("2.00", "2.00", 6, 4)],
                "a number twice in a day": [("5.00", "", 5, 2)], "a number twice later on": [("5.00", "", 5, 3), ("2.00", "", 6, 3)]}


@pytest.mark.parametrize("direction", ["source", "target"])
@pytest.mark.parametrize("name", [*_FITS, *_CONTRADICTS])
def test_the_next_printed_balance_must_follow_from_the_rows_the_numbers_order(client, make_case, name, direction):
    """105.00 after 100.00 and 0.00 in one second: the payment came first, and the 100.00 is still there."""
    cid = make_case("Synthetic row after")
    imported = import_books(client, cid, [
        book_row("B", "EXT", "B", "100.00", "100.00", 0, 1, "IN"), book_row("B", "B", "C", "100.00", "0.00", 0, 2, "OUT"),
        *(book_row("B", "EXT", "B", amount, balance, minute, number, f"LATE{at}")
          for at, (amount, balance, minute, number) in enumerate({**_FITS, **_CONTRADICTS}[name]))])
    anchor = imported["SYN-B1-IN" if direction == "target" else "SYN-B1-OUT"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": anchor["self_account"]}).raise_for_status()
    result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])], "direction": direction, "x": 5}).json()
    assert result["detail"][0]["picked"] == (1 if name in _FITS else 0)


@pytest.mark.parametrize("name, reach, late, picked", [
    ("ends unread by one", 3, [("5.00", "", 5 + at, 3 + at) for at in range(3)], 1),
    ("the balance beyond the stop", 3, [*(("5.00", "", 5 + at, 3 + at) for at in range(3)), ("2.00", "117.00", 8, 6)], 0),
    ("the balance in the moment that is cut", 3, [("5.00", "", 5, 3), ("5.00", "", 6, 4), ("2.00", "12.00", 7, 5), ("5.00", "", 7, 6)], 0),
    ("same number beyond the stop", 3, [("5.00", "", 5, 3), ("2.00", "7.00", 6, 4), ("5.00", "", 7, 5), ("5.00", "", 8, 2)], 0),
    ("tied, only the reverse fits", 3, [("5.00", "", 5, 3), ("2.00", "2.00", 5, 4)], 0),
    ("tied, the printed order fits", 3, [("5.00", "", 5, 3), ("2.00", "7.00", 5, 4)], 1),
    ("it follows before the stop", 3, [("5.00", "", 5, 3), ("2.00", "7.00", 6, 4), ("5.00", "", 7, 5), ("5.00", "", 8, 6)], 1),
    # Moves inside the account that state no way: 128 values are possible after seven of them.
    ("too many values possible", 500, [*((f"{2 ** at}.00", "", 5 + at, 3 + at) for at in range(7)), ("1000.00", "1500.00", 20, 10)], 0)])
@pytest.mark.parametrize("direction", ["source", "target"])
def test_rows_ordered_by_numbers_prove_nothing_where_the_reading_stops_before_a_balance(client, make_case, monkeypatch, name, reach, late, picked, direction):
    cid = make_case("Synthetic reading stop")
    imported = import_books(client, cid, [
        book_row("B", "EXT", "B", "100.00", "100.00", 0, 1, "IN"), book_row("B", "B", "C", "100.00", "0.00", 0, 2, "OUT"),
        *(book_row("B", "EXT", "B", amount, balance, minute, number, f"LATE{at}") for at, (amount, balance, minute, number) in enumerate(late))])
    monkeypatch.setattr(balance_chain, "NUMBERED_REACH", reach)
    if reach == 500:
        moves = balance_chain._moves
        monkeypatch.setattr(balance_chain, "_moves", lambda row: (Decimal(row["amount"]), -Decimal(row["amount"]))
                            if row["balance"] is None else moves(row))
    anchor = imported["SYN-B1-IN" if direction == "target" else "SYN-B1-OUT"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": anchor["self_account"]}).raise_for_status()
    result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])], "direction": direction, "x": 5}).json()
    assert result["detail"][0]["picked"] == picked
    other = imported["SYN-B1-OUT" if direction == "target" else "SYN-B1-IN"]
    assert result["detail"][0]["picked_ids"] == [str(other["id"])] * picked


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("direction", ["source", "target"])
def test_bulk_cannot_compare_missing_or_unrelated_source_orders(client, make_case, split, direction):
    cid = make_case("Synthetic unordered same time")
    rows = [book_row("B", "EXT", "B", "100.00", "100.00", 0, 1 if split else "", "IN"),
            book_row("B", "B", "C", "100.00", "0.00", 0, 2 if split else "", "OUT")]
    if split:
        accepted(client, cid, [(f"synthetic-{i}.csv", csv_rows([row])) for i, row in enumerate(rows)], scope_bank=None)
        imported = {row["trade_no"]: row for row in client.get(f"/api/v1/cases/{cid}/flows",
                    params={"granularity": "observations"}).json()["items"]}
    else:
        imported = import_books(client, cid, rows)
    anchor = imported["SYN-B1-IN" if direction == "target" else "SYN-B1-OUT"]
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": anchor["self_account"]}).status_code == 200
    result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])],
                                                "direction": direction}).json()
    assert result["detail"][0]["picked"] == 0
    assert result["detail"][0]["ordering"]["reasons"] == ["posting_order_unknown"]


def test_bulk_counter_observation_uses_only_confirmed_own_order_and_same_currency(client, make_case):
    cid = make_case("Synthetic opposite observation")
    rows = [book_row("A", "A", "B", "100.00", "0.00", 0, 99, "IN"),
            book_row("B", "A", "B", "100.00", "100.00", 0, 1, "IN"),
            book_row("B", "B", "C", "100.00", "0.00", 0, 2, "OUT"),
            {**book_row("B", "B", "D", "100.00", "0.00", 1, 3, "USD"), "交易币种": "USD"}]
    imported = import_books(client, cid, rows)
    anchor, own, outgoing = imported["SYN-A1-IN"], imported["SYN-B1-IN"], imported["SYN-B1-OUT"]
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": own["self_account"]}).status_code == 200
    result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])],
                                                "direction": "target"}).json()
    assert result["detail"][0]["picked"] == 1
    assert result["detail"][0]["picked_ids"] == [str(outgoing["id"])]
    assert set(result["tracked_ids"]) == {int(anchor["id"]), int(outgoing["id"])}


@pytest.mark.parametrize("printed", [False, True])
def test_bulk_does_not_split_an_unordered_nearest_boundary_by_import_id(client, make_case, printed):
    cid = make_case("Synthetic boundary tie")
    # The equal sum alone proves nothing; balances that run down to 0.00 from nothing before the receipt do (2026-12-29).
    rows = [book_row("B", "EXT", "B", "3.00", "3.00", 0, "", "EARLY-IN"), book_row("B", "B", "EXT", "3.00", "0.00", 1, "", "EARLY-OUT"),
            book_row("B", "EXT", "B", "100.00", "100.00", 2, "", "IN"),
            book_row("B", "B", "C", "50.00", "50.00" if printed else "", 3, "", "OUT1"),
            book_row("B", "B", "D", "50.00", "0.00" if printed else "", 3, "", "OUT2")]
    imported = import_books(client, cid, rows)
    anchor = imported["SYN-B1-IN"]
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": anchor["self_account"]}).status_code == 200
    # The listed nearest records stop inside the tie at N=1; the proof reads
    # its own window, and 50+50 takes the whole tie, so it holds in either
    # order and whatever N lists (F31 review, Mid 1 and B2). Balances also tell the order, so nothing is split then.
    for count in (1, 2):
        client.delete("/api/graph", params={"case_id": cid})
        result = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])],
                                                    "direction": "target", "x": count}).json()
        assert result["detail"][0]["picked"] == (2 if printed else 0)
        assert result["detail"][0]["ordering"]["reasons"] == (["neighbor_boundary_order_unknown"] if count == 1 and not printed else [])


@pytest.mark.parametrize("direction", ["source", "target"])
def test_original_bulk_action_calculates_conditional_share_with_untracked_competitor(client, make_case, direction):
    cid = make_case("Synthetic original tracking allocation")
    rows = [book_row("B", "EXT", "B", "100.00", "140.00", 0, 1, "IN"),
            book_row("B", "B", "D", "50.00", "90.00", 1, 2, "COMPETITOR"),
            book_row("B", "B", "C", "90.00", "0.00", 2, 3, "OUT")]
    imported = import_books(client, cid, rows)
    incoming, outgoing = imported["SYN-B1-IN"], imported["SYN-B1-OUT"]
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": incoming["self_account"]}).status_code == 200
    anchor = incoming if direction == "target" else outgoing
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor["id"])],
                                                  "direction": direction, "x": 5})
    assert response.status_code == 200, response.text
    value = response.json()["detail"][0]["principal"]
    assert value["revision"]
    if direction == "source":
        assert value["candidate_semantics"] == "independent_conditional_source_shares"
        value = value["source_candidates"][0]
        assert imported["SYN-B1-COMPETITOR"]["id"] not in {str(key) for key in response.json()["tracked_ids"]}
    assert value["status"] == "ok" and value["ledger_count"] == 3
    target = next(row for row in value["targets"] if str(row["id"]) == outgoing["id"])
    assert (target["min"], target["max"], target["fifo"]) == ("50.00", "90.00", "90.00")
    context = client.get(f"/api/context/{anchor['id']}", params={"case_id": cid,
                         "side": "payee" if direction == "target" else "payer"}).json()["principal"]
    if direction == "source":
        context = context["source_candidates"][0]
    assert context["targets"] == value["targets"]


def test_context_source_candidates_stay_inside_displayed_window(client, make_case):
    cid = make_case('Synthetic context bounded candidates')
    imported = import_books(client, cid, [
        book_row('B', 'EXT', 'B', '100.00', '100.00', 0, 1, 'IN'),
        book_row('B', 'B', 'C', '50.00', '50.00', 1, 2, 'OUT1'),
        book_row('B', 'B', 'D', '50.00', '0.00', 2, 3, 'OUT2')])
    anchor = imported['SYN-B1-OUT2']
    result = client.get(f"/api/context/{anchor['id']}", params={'case_id': cid, 'side': 'payer', 'x': 1})
    assert result.status_code == 200
    body = result.json()
    assert str(imported['SYN-B1-IN']['id']) not in {str(row['id']) for row in body['rows']}
    assert not body['principal'].get('source_candidates')


def test_context_and_bulk_preserve_fractional_second_chronology(client, make_case):
    cid = make_case('Synthetic fractional seconds')
    inputs = [book_row('B', 'EXT', 'B', '100.00', '100.00', 0, '', 'IN'),
              book_row('B', 'B', 'C', '50.00', '50.00', 0, '', 'OUT1'),
              book_row('B', 'B', 'D', '50.00', '0.00', 0, '', 'OUT2')]
    for row, fraction in zip(inputs, ('100000', '200000', '300000')):
        row['交易时间'] = '2026-01-01 10:00:00.' + fraction
    imported = import_books(client, cid, inputs[::-1])
    anchor = imported['SYN-B1-OUT2']
    result = client.get(f"/api/context/{anchor['id']}", params={'case_id': cid, 'side': 'payer', 'x': 1}).json()
    assert result['pos'] == 3
    assert {str(row['id']) for row in result['rows']} == {imported['SYN-B1-OUT1']['id'], anchor['id']}
    assert next(row for row in result['rows'] if str(row['id']) != anchor['id'])['context_relation'] == 'before'
    wider = client.get(f"/api/context/{anchor['id']}", params={'case_id': cid, 'side': 'payer', 'x': 3}).json()
    assert {str(i) for item in wider['suggestions']['sources'] for i in item['ids']} == {imported['SYN-B1-IN']['id']}
    assert client.post('/api/main-accounts', json={'case_id': cid, 'account': anchor['self_account']}).status_code == 200
    tracked = client.post('/api/track/bulk', json={'case_id': cid, 'flow_ids': [int(anchor['id'])], 'direction': 'source'}).json()
    # The ledger's nearest earlier credit; 100.00 is not a proven source of 50.00, so it is not drawn (F31).
    assert tracked['detail'][0]['candidate_ids'] == [imported['SYN-B1-IN']['id']]
    assert set(tracked['tracked_ids']) == {int(anchor['id'])}
