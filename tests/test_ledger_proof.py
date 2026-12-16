"""On what a record's number is read as a ledger, and which readings a rule may rest on (ledger_proof).

Zhang San pays Li Si 100 at a number his ledger writes; Li Si's ledger books the receipt on her account.
The number is her account spelled another way, her card written beside the account on her rows, her card
by the user's answer alone, or a card two of her accounts share. Every case is synthetic.
"""
from app import db, ledger_proof
from test_account_spellings import PAYEE as SPELLED_PAYEE, _payer as spelled_payer
from test_card_account_alias import CARD, LI, PAYER, ZHANG, _answer, _payee
from test_cross_source_support import register
from test_ledger_mirror_pairs import track_all


def _read(cid):
    """Every endpoint of the case, each agreeing with the account ``effective_flows`` shows."""
    shown = {(row["id"], role): row[f"{role}_account"] or "" for row in db.q_raw(
        "select id,payer_account,payee_account,self_account from effective_flows where case_id=?", [cid])
        for role in ("payer", "payee", "self")}
    found = ledger_proof.readings(cid, {flow_id for flow_id, _ in shown})
    assert {key: reading.ledger for key, reading in found.items()} == shown
    # The relation a query groups by gives the same two ledgers a record.
    for row in db.q_raw(ledger_proof.flow_ledgers(cid)):
        for role in ("payer", "payee", "self"):
            assert (row["case_id"], row[f"{role}_ledger"] or "", row[f"{role}_premise_ledger"], row[f"{role}_open"]) == (
                cid, found[(row["id"], role)].ledger, found[(row["id"], role)].premise_ledger,
                found[(row["id"], role)].open)
    return found


def _payment(found, written):
    """Zhang San's payment as his ledger writes its payee, and Li Si's own side of her receipt."""
    paid = next(reading for reading in found.values() if reading.role == "payee" and reading.written == written)
    received = next(reading for (flow_id, role), reading in found.items()
                    if role == "self" and reading.ledger == LI and flow_id != paid.flow_id)
    return paid, received


def test_a_number_as_written_and_a_spelling_of_it_are_one_ledger(client, make_case):
    cid = make_case("Synthetic proof spelling")
    register(client, cid, spelled_payer("6222-0000-3333-4444"))
    register(client, cid, SPELLED_PAYEE)
    track_all(client, cid)
    found = _read(cid)
    paid = next(reading for reading in found.values() if reading.written == "6222-0000-3333-4444")
    received = next(reading for reading in found.values() if reading.role == "self" and reading.ledger == paid.ledger)
    verdict = ledger_proof.compare(paid, received)
    assert verdict[:3] == ("same", "spelling", True) and received.steps == ()
    [step] = paid.steps
    assert (step.code, step.source, step.count) == ("spelling", "rule", 1) and len(step.where) == 1
    # Each side of a record against itself, and the payer against the payee.
    assert ledger_proof.compare(received, received)[:3] == ("same", "written", True)
    payer = found[(paid.flow_id, "payer")]
    assert ledger_proof.compare(payer, paid)[:3] == ("unknown", "no_evidence", False)
    assert ledger_proof.compare(paid, None)[:2] == ("unknown", "not_recorded")
    assert ledger_proof.revision(cid) == client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    # A typed source entity names the ledger shown. A rule still reads the number by its spelling.
    db.x("""insert into resolved_endpoints(case_id,flow_id,role,entity_id,state,reason)
        values (?,?,'payee','fte_synthetic','resolved','synthetic')""", [cid, paid.flow_id])
    typed = _read(cid)[(paid.flow_id, "payee")]
    assert (typed.ledger, typed.premise_ledger, [step.code for step in typed.steps]) == (
        "fte_synthetic", received.ledger, ["typed_entity"])
    assert ledger_proof.compare(typed, received)[:2] == ("unknown", "no_evidence")
    assert ledger_proof.compare(typed, typed)[:3] == ("same", "typed_entity", True)


def test_a_card_written_beside_its_account_is_that_ledger_by_the_rows(client, make_case):
    cid = make_case("Synthetic proof same row")
    register(client, cid, PAYER)
    register(client, cid, _payee())
    track_all(client, cid)
    paid, received = _payment(_read(cid), CARD)
    assert (paid.ledger, paid.premise_ledger, paid.open) == (LI, LI, None)
    [step] = paid.steps
    # The row of Li Si's ledger that writes both states it.
    assert (step.code, step.source, step.count) == ("same_row", "rule", 1)
    assert step.where == tuple((row["source_id"], row["source_row"]) for row in db.q_raw(
        "select source_id,source_row from flow_sources where case_id=? and flow_id=?", [cid, received.flow_id]))
    assert ledger_proof.compare(paid, received)[:3] == ("same", "same_row", True)
    # Another case, where the card stands beside two accounts, leaves this case's reading as it is.
    other = make_case("Synthetic proof same row, another case")
    register(client, other, PAYER)
    register(client, other, _payee(cards=(CARD, CARD)))
    assert _payment(_read(cid), CARD) == (paid, received)
    assert {row["case_id"] for row in db.q_raw(ledger_proof.flow_ledgers(other))} == {other}
    # An answer that put the card beside another account would leave the canvas the card as a node of its
    # own. The rows still write it beside this account alone: a rule reads it there.
    db.x("insert into mirror_card_aliases(case_id,card,account,decision_id) values (?,?,?,'synthetic')", [cid, CARD, ZHANG])
    paid, received = _payment(_read(cid), CARD)
    assert (paid.ledger, paid.premise_ledger, paid.open) == (CARD, LI, "card_serves_ledgers")
    assert ledger_proof.compare(paid, received)[:3] == ("unknown", "card_serves_ledgers", False)


def test_a_card_an_answer_alone_makes_the_accounts_is_no_premise(client, make_case):
    """F34: the user's "same" reads the answered record's number as Li Si's account and makes the card hers
    on its other records. The canvas shows one ledger; a rule about one payment may not rest on what such
    an answer brought. A model's answer is told from the user's."""
    cid = make_case("Synthetic proof answer")
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
    register(client, cid, PAYER)
    register(client, cid, _payee(card=False))
    register(client, cid, ("wang.csv", (head + f"2026-01-05 09:00:00,6299000000000009,王五,{CARD},李四,借,7.00,93.00,SYN-PAY-009\n").encode()))
    track_all(client, cid)

    def read():
        found = _read(cid)
        answered, other = sorted((reading for reading in found.values()
                                  if reading.role == "payee" and reading.written == CARD), key=lambda one: one.flow_id)
        return answered, other, next(reading for reading in found.values()
                                     if reading.role == "self" and reading.written == LI)
    answered, other, received = read()
    assert (answered.ledger, answered.steps) == (CARD, ())
    assert ledger_proof.compare(answered, received)[:2] == ("unknown", "no_evidence")
    [group] = [group for group in client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
               if str(answered.flow_id) in group["member_ids"]]
    assert _answer(client, cid, "same", group).status_code == 200
    answered, other, received = read()
    assert (answered.ledger, answered.premise_ledger, other.ledger, other.premise_ledger) == (LI, CARD, LI, CARD)
    verdict = ledger_proof.compare(answered, received)
    assert verdict[:3] == ("same", "answer_read", False)
    [step] = verdict.steps
    assert (step.source, step.where[0][0], step.count) == ("user", "decision", 1)
    verdict = ledger_proof.compare(other, received)
    assert verdict[:3] == ("same", "user_same", False)
    assert [(step.code, step.source, step.where[0][0]) for step in verdict.steps] == [("user_same", "user", "decision")]
    # Two records that write the card are one number as written, whatever the card is read as.
    assert ledger_proof.compare(answered, other)[:3] == ("same", "answer_read", True)
    db.x("update mirror_decisions set actor='model' where case_id=?", [cid])
    answered, other, received = read()
    assert ledger_proof.compare(other, received)[:3] == ("same", "model_same", False)
    assert ledger_proof.compare(answered, received).steps[0].source == "model"
    # With no answer on record for what the case reads, the reading is not put down to the user.
    db.x("delete from mirror_decisions where case_id=?", [cid])
    answered, other, received = read()
    verdict = ledger_proof.compare(other, received)
    assert verdict[:3] == ("same", "unexplained", False) and verdict.steps == (ledger_proof.Basis("unexplained", "unknown", (), 0),)
    assert ledger_proof.compare(answered, received).steps[0][:2] == ("answer_read", "unknown")


def test_a_card_two_accounts_share_names_neither_until_the_row_is_placed(client, make_case):
    """Li Si's ledger writes the card beside two of her accounts. A payment to the card is not known to be
    either account's: never the same, never proved different."""
    cid = make_case("Synthetic proof shared card")
    register(client, cid, PAYER)
    register(client, cid, _payee(cards=(CARD, CARD)))
    track_all(client, cid)
    paid, received = _payment(_read(cid), CARD)
    assert (paid.ledger, paid.open) == (CARD, "card_serves_ledgers")
    # Nor is it a ledger of its own that a rule could group two such payments by.
    assert paid.premise_ledger not in (CARD, LI, received.premise_ledger)
    assert ledger_proof.compare(paid, received)[:3] == ("unknown", "card_serves_ledgers", False)
    # The rows that write the account beside the card are that account's.
    assert (received.ledger, received.open) == (LI, None)


def test_a_blank_number_is_no_ledger(client, make_case):
    cid = make_case("Synthetic proof blank")
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
    register(client, cid, ("fees.csv", (head + f"2026-01-02 10:00:00,{ZHANG},张三,,,借,1.00,899.00,SYN-FEE-1\n"
                                        + f"2026-01-03 10:00:00,{ZHANG},张三,,,借,1.00,898.00,SYN-FEE-2\n").encode()))
    found = _read(cid)
    first, second = (reading for reading in found.values() if reading.role == "payee")
    assert first.open == second.open == "placeholder" and first.premise_ledger != second.premise_ledger
    assert ledger_proof.compare(first, second)[:3] == ("unknown", "placeholder", False)


def test_a_masked_number_read_by_its_digits_and_a_name_is_no_premise(client, make_case):
    """A masked or damaged number is read on the one account its digits and the stated name fit, or stays a
    node of its own. Neither reading is one a rule may rest on, and the same damaged number is not one number."""
    from test_partial_account_numbers import LI as FULL, PAYEE as PAYEE_OF_FULL, _payer as masked_payer
    cid = make_case("Synthetic proof masked")
    register(client, cid, masked_payer((2, "6.22200E+15", "李四", "100.00"), (3, "6.22200E+15", "李四", "7.00"),
                                       (4, "6.22202E+15", "赵六", "5.00")))
    register(client, cid, PAYEE_OF_FULL)
    track_all(client, cid)
    found = _read(cid)
    first, second = sorted((reading for reading in found.values() if reading.written == "6.22200E+15"),
                           key=lambda one: one.flow_id)
    received = next(reading for reading in found.values() if reading.role == "self" and reading.ledger == FULL)
    assert first.ledger == second.ledger == FULL and first.premise_ledger != second.premise_ledger
    assert ledger_proof.compare(first, received)[:3] == ("same", "masked", False)
    assert ledger_proof.compare(first, second)[:3] == ("same", "masked", False)
    apart = next(reading for reading in found.values() if reading.written == "6.22202E+15")
    assert apart.open == "masked_apart" and ledger_proof.compare(apart, received)[:2] == ("unknown", "masked_apart")
