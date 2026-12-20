"""Counterparty evidence for a book exported under several numbers. All records are synthetic."""
from types import SimpleNamespace

import pytest

from app import account_identity, analysis_snapshot, db
from app.services.decisions import counterparty_numbers as numbers, evidence, evidence_pair, evidence_trace
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, THIRD, _busy
from test_mirror_second_review import book

MEMBER, SECOND_CARD = THIRD, "6222000011110002"
OUTSIDE = "6230000000000999"
HEAD = "交易时间 本方账号 本方卡号 本方户名 对方账号 对方户名 借贷标志 交易金额 余额 交易流水号 摘要".split()


def _export(account, card):
    # Eight identical postings, including four uniquely numbered debits. Each export names its own card.
    note = f"换卡 {CARD}、{MEMBER}、{SECOND_CARD}"
    rows = [[str(stamp), account, card, "合成甲", peer, "合成乙", side, amount, balance, serial, note]
            for stamp, peer, side, amount, balance, serial in _busy(8)]
    return book(account + ".csv", rows, HEAD)


def _record(cid, source, line=3):
    [record] = evidence_pair.load(cid, [source["rows"][line]["flow_id"]], neighbours=False).records
    return record


def _lookup(cid, record):
    # Only column five is a counterparty. The three numbers in the note all belong to this book.
    binding = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid),
               "record_id": record.id, "candidate": [5, 0, len(COUNTERS[1])]}
    return evidence_trace.COUNTERPARTY_TOOLS["counterpart_cells"].run(binding, {}).numbers


def test_member_cards_follow_the_live_book_through_reopen_and_withdrawal(client, database, make_case):
    cid = make_case("SYN member cards")
    first = register(client, cid, _export(ACCOUNT, CARD))

    def separate():
        own = _record(cid, first)
        assert numbers.own_numbers(cid, own) == {ACCOUNT, CARD}
        assert numbers.ledger_key(cid, SECOND_CARD) is None
        assert [item.column for item in numbers.external_numbers(cid, own)] == [5, 11, 11]

    separate()
    second = register(client, cid, _export(MEMBER, SECOND_CARD))
    assert account_identity.wait_idle(30)
    assert numbers.ledger_key(cid, SECOND_CARD) == ACCOUNT
    for source in (first, second):
        own = _record(cid, source)
        assert own.account == ACCOUNT
        for original in (False, True):
            assert numbers.own_numbers(cid, own, originals_only=original) == {ACCOUNT, CARD, MEMBER, SECOND_CARD}
        assert [item.column for item in numbers.external_numbers(cid, own)] == [5]

    # Two receipts of 50. One names the member's card, the other a different number of the same name.
    register(client, cid, book("receipts.csv", [
        [f"2026-01-02 15:01:0{i}", COUNTERS[1], "", "合成乙", peer, "合成甲", "贷", 50, 50 * i, "", ""]
        for i, peer in enumerate((SECOND_CARD, OUTSIDE), 1)], HEAD))
    assert account_identity.wait_idle(30)
    cold_reopen(database)
    account_identity.ensure_all()
    assert account_identity.wait_idle(30)
    own = _record(cid, first)
    with db.read_snapshot():
        counts = _lookup(cid, own)
    assert (counts["mirror_rows"], counts["mirror_names_us"], counts["mirror_names_other"]) == (2, 1, 1)
    assert not numbers.own_numbers(make_case("SYN unrelated case"), own)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(account_identity, "_read", lambda case_id: None)
        assert withdraw(client, cid, second) == 200
        assert account_identity.wait_idle(30) and account_identity.unread(cid) == "pending"
        assert db.q_raw("select member from ledger_identities where case_id=?", [cid]) == [{"member": MEMBER}]
        separate()
        with pytest.raises(evidence.Unavailable, match="stale"):
            _lookup(cid, _record(cid, first))
    account_identity.ensure_all()
    assert account_identity.wait_idle(30) and account_identity.unread(cid) is None
    separate()


def test_a_projected_answer_is_not_the_number_written_by_the_other_book(client, make_case):
    from test_card_account_alias import CARD as ANSWERED, LI, PAYER, _answer, _payee, track_all

    cid = make_case("SYN answer and original")
    payment = register(client, cid, PAYER)
    receipt = register(client, cid, _payee(card=False))
    track_all(client, cid)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    assert account_identity.wait_idle(30)
    own, mirror = _record(cid, receipt, 2), _record(cid, payment, 2)
    assert mirror.counterpart == LI and numbers.ledger_key(cid, ANSWERED) == LI
    assert numbers.own_numbers(cid, own) == {LI, ANSWERED}
    assert numbers.own_numbers(cid, own, originals_only=True) == {LI}
    assert numbers.names_us(cid, own, mirror) == "blank"
    # A later original explicitly pairs the card with that account. Only while it stands can it corroborate.
    binding = register(client, cid, book("binding.csv", [
        ["2026-01-05 10:00:00", LI, ANSWERED, "李四", OUTSIDE, "合成乙", "贷", 5, 605, "", ""]], HEAD))
    assert account_identity.wait_idle(30)
    assert numbers.names_us(cid, own, _record(cid, payment, 2)) == "us"
    assert withdraw(client, cid, binding) == 200 and account_identity.wait_idle(30)
    assert numbers.names_us(cid, own, _record(cid, payment, 2)) == "blank"


def test_two_answers_allow_lookup_only_and_do_not_erase_independent_members(client, make_case):
    cid = make_case("SYN mixed evidence")
    first = register(client, cid, _export(ACCOUNT, CARD))
    register(client, cid, _export(MEMBER, SECOND_CARD))
    assert account_identity.wait_idle(30)
    own = _record(cid, first)
    middle, tail = "6222000011110003", "6222000011110004"
    # Exercise both orders of the derived aliases, including a redundant answer for an original binding.
    links = [(tail, middle), (middle, MEMBER), (CARD, ACCOUNT)]
    for order in (links, links[::-1]):
        with db.transaction():
            db.x("delete from mirror_card_aliases where case_id=?", [cid])
            for card, account in order:
                db.x("insert into mirror_card_aliases values (?,?,?,?)", [cid, card, account, "SYN-" + card])
        assert numbers.own_numbers(cid, own) == {ACCOUNT, CARD, MEMBER, SECOND_CARD, middle, tail}
        assert numbers.own_numbers(cid, own, originals_only=True) == {ACCOUNT, CARD, MEMBER, SECOND_CARD}
        assert numbers.ledger_key(cid, tail) == ACCOUNT
        for value in (middle, tail):
            assert numbers.names_us(cid, own, SimpleNamespace(counterpart=value)) == "blank"
        assert numbers.names_us(cid, own, SimpleNamespace(counterpart=SECOND_CARD)) == "us"
        assert numbers.names_us(cid, own, SimpleNamespace(counterpart=OUTSIDE)) == "other"

    # An inconsistent alias for the member must not bridge its former ledger to another live book.
    db.x("insert into mirror_card_aliases values (?,?,?,?)", [cid, MEMBER, OUTSIDE, "SYN-conflict"])
    assert OUTSIDE not in numbers.own_numbers(cid, own)
    assert numbers.ledger_key(cid, OUTSIDE) == OUTSIDE
    with pytest.raises(ValueError, match="number_ambiguous"):
        numbers.ledger_key(cid, MEMBER)


def test_colliding_spellings_cannot_hide_a_competing_book(client, make_case):
    cid = make_case("SYN two different books")
    left, right = "6222-000011110001", "62220000-11110001"
    source = register(client, cid, book("two.csv", [
        ["2026-01-02 10:00:00", ACCOUNT, left, "合成甲", OUTSIDE, "合成甲", "借", 9, 1, "", f"对方卡 {right}"],
        ["2026-01-02 10:00:05", OUTSIDE, right, "合成甲", ACCOUNT, "合成甲", "贷", 9, 9, "", ""],
    ], HEAD))
    assert account_identity.wait_idle(30)
    own = _record(cid, source, 2)
    with pytest.raises(ValueError, match="number_ambiguous"):
        numbers.ledger_key(cid, right)
    assert OUTSIDE not in numbers.own_numbers(cid, own)
    assert numbers.names_us(cid, own, SimpleNamespace(counterpart=OUTSIDE)) == "other"
    assert numbers.names_us(cid, own, SimpleNamespace(counterpart=right)) != "us"
    assert [item.column for item in numbers.external_numbers(cid, own)] == [5, 11]
    assert numbers.ledger_key(cid, OUTSIDE) == OUTSIDE


def test_a_card_bound_to_two_accounts_is_neither_accounts_alias(client, make_case):
    cid = make_case("SYN competing card bindings")
    source = register(client, cid, book("two.csv", [
        ["2026-01-02 10:00:00", ACCOUNT, CARD, "合成甲", OUTSIDE, "合成乙", "借", 9, 1, "", f"待核 {CARD}"],
        ["2026-01-02 10:00:05", OUTSIDE, CARD, "合成乙", ACCOUNT, "合成甲", "贷", 9, 9, "", ""],
    ], HEAD))
    assert account_identity.wait_idle(30)
    own = _record(cid, source, 2)
    assert numbers.own_numbers(cid, own) == {ACCOUNT}
    listed = numbers.external_numbers(cid, own)
    assert [(item.column, item.reused) for item in listed] == [(5, False), (11, True)]
    with pytest.raises(ValueError, match="number_ambiguous"):
        numbers.ledger_key(cid, CARD)


def test_an_account_also_used_as_a_card_cannot_bridge_two_live_books(client, make_case):
    cid = make_case("SYN overlapping aliases")
    source = register(client, cid, book("overlap.csv", [
        ["2026-01-02 10:00:00", ACCOUNT, CARD, "合成甲", OUTSIDE, "合成乙", "借", 9, 1, "", f"另付 {MEMBER}"],
        ["2026-01-02 10:00:05", CARD, MEMBER, "合成甲", OUTSIDE, "合成乙", "贷", 6, 7, "", ""],
        ["2026-01-02 10:00:10", MEMBER, "", "合成甲", OUTSIDE, "合成乙", "贷", 5, 5, "", ""],
    ], HEAD))
    assert account_identity.wait_idle(30)
    first, second = _record(cid, source, 2), _record(cid, source, 4)
    assert (first.account, second.account) == (ACCOUNT, CARD)
    assert MEMBER not in numbers.own_numbers(cid, first)
    assert ACCOUNT not in numbers.own_numbers(cid, second)
    assert numbers.ledger_key(cid, MEMBER) == CARD
    with pytest.raises(ValueError, match="number_ambiguous"):
        numbers.ledger_key(cid, CARD)
    assert [item.column for item in numbers.external_numbers(cid, first)] == [5, 11]


def test_resolved_endpoint_numbers_identify_the_book_without_using_its_display(client, make_case):
    from test_folder_evidence import accepted, account, table, transaction

    cid = make_case("SYN resolved endpoints")
    rows = [transaction(交易账号=ACCOUNT, 交易卡号=CARD, 交易对手账卡号=SECOND_CARD, 对手开户银行="Synthetic bank"),
            transaction(交易账号=MEMBER, 交易卡号=SECOND_CARD, 交易对手账卡号=CARD, 对手开户银行="Synthetic bank",
                        收付标志="入", 交易流水号="SYN-T2")]
    accepted(client, cid, [("transactions.csv", table("transaction", rows)),
                           ("accounts.csv", table("account", [account(ACCOUNT, CARD), account(MEMBER, SECOND_CARD)]))])
    assert account_identity.wait_idle(30)
    ids = [item["id"] for item in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
    first, second = sorted(evidence_pair.load(cid, ids, neighbours=False).records, key=lambda r: r.trade_no)
    assert first.account.startswith("fte_") and first.account == second.counterpart
    assert numbers.own_numbers(cid, first, originals_only=True) == {ACCOUNT, CARD}
    assert numbers.ledger_key(cid, CARD) == first.account
    assert numbers.names_us(cid, first, second) == "us"


def test_two_typed_exports_keep_the_numbers_of_both_originals(client, make_case):
    from test_folder_evidence import accepted, account, table, transaction

    cid = make_case("SYN typed ledger exports")
    for number, card in ((ACCOUNT, CARD), ("", SECOND_CARD)):
        rows = [transaction(交易账号=number, 交易卡号=card, 交易时间=str(stamp), 交易金额=str(amount),
                            交易余额=str(balance), 收付标志="进" if side == "贷" else "出",
                            交易对手账卡号=counter, 交易流水号=serial)
                for stamp, counter, side, amount, balance, serial in _busy(8)]
        accepted(client, cid, [("transactions.csv", table("transaction", rows)),
                               ("accounts.csv", table("account", [account(number, card)]))])
    assert account_identity.wait_idle(30)
    rows = db.q_raw("select min(id) id,self_account from effective_flows where case_id=? group by self_account", [cid])
    [joined] = rows
    assert joined["self_account"].startswith("fte_")
    [own] = evidence_pair.load(cid, [joined["id"]], neighbours=False).records
    assert numbers.own_numbers(cid, own, originals_only=True) == {ACCOUNT, CARD, SECOND_CARD}
    assert numbers.ledger_key(cid, SECOND_CARD) == joined["self_account"]


def test_an_exact_card_under_an_incompatible_holder_cannot_corroborate(client, make_case):
    cid = make_case("SYN incompatible holder")
    source = register(client, cid, book("names.csv", [
        ["2026-01-02 10:00:00", ACCOUNT, CARD, "合成甲", OUTSIDE, "合成乙", "借", 9, 1, "", ""],
        ["2026-01-02 10:00:05", OUTSIDE, "", "合成乙", CARD, "合成丙", "贷", 9, 9, "", ""],
    ], HEAD))
    assert account_identity.wait_idle(30)
    own, mirror = _record(cid, source, 2), _record(cid, source, 3)
    assert mirror.counterpart == ACCOUNT and numbers.reused(cid, CARD)
    assert numbers.names_us(cid, own, mirror) == "blank"
