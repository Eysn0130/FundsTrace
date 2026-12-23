"""One payment and one receipt, one closed ledger: from the question to the receipt, readback and withdrawal."""
import json

import pytest

from app import db
from app.services.decisions import calibration, card_queue, pair_assessed, pair_group, queue, registry
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import decide, name_pairs
from test_mirror_second_review import A, B, Z, book, row, state
from test_pair_group import _question
from test_product_card_queue import calibrate, local, _settled
from test_trace_review import review

C = "SYN-C-0003"


@pytest.fixture(autouse=True)
def model_path(monkeypatch):
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)


def _books(client, make_case, paid=(), received=(), after=(), summary=("", ""), kind=("转账", "转账"),
           clocks=("10:00:00", "10:00:05"), wide=False, name="Synthetic one closed ledger"):
    """The payer's ledger closes around its 43, or over the whole reach if wide; the payee's stays open."""
    cid = make_case(name)
    left = [row("2041-02-20 09:00:00" if wide else "09:00:00", A, Z, "借", 1, 1000), *paid,
            row(clocks[0], A, B, "借", 43, 957, "SN-P008", summary[0], kind[0]),
            row("2041-03-20 11:00:00" if wide else "11:00:00", A, Z, "贷", 1, 958)]
    right = [*received, row(clocks[1], B, A, "贷", 43, 543, "SN-R009", summary[1], kind[1]), *after]
    ours, theirs = register(client, cid, book("debit.csv", left)), register(client, cid, book("credit.csv", right))
    return cid, int(ours["rows"][3 + len(paid)]["flow_id"]), int(theirs["rows"][2 + len(received)]["flow_id"])


def _unread(item):
    """The row without its own account: registered, never entered."""
    return [item[0], "", *item[2:]]


def _other(stamp, own, way, balance, serial, number="", name=""):
    """A 43 of this ledger whose other end writes only what is given."""
    return [stamp, own, "合成甲" if own == A else "合成乙", number, name, way, "43.00", str(balance), "CNY", serial, "转账", ""]


def _runtime(local, monkeypatch, path=pair_assessed.NEAR_PATH, choice="R2"):
    runtime = local()
    entry = calibrate(monkeypatch, runtime, "pair", pair_assessed.CLAIM, path, _question())
    runtime.response = choice
    return runtime, entry


def _decisions(cid):
    return db.q_raw("select actor,verdict,basis_json from mirror_decisions where case_id=? order by seq", [cid])


def test_an_assessed_pair_is_written_read_back_cold_and_overturned(client, database, make_case, local, monkeypatch):
    cid, anchor, peer = _books(client, make_case)
    before = state(client, cid)
    assert before[2] == 1
    runtime, entry = _runtime(local, monkeypatch)
    card = review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted" and len(runtime.seen) == 2
    [written] = _decisions(cid)
    proof = json.loads(written["basis_json"])["model_proof"]
    assert (written["actor"], written["verdict"], proof["level"]) == ("model", "same", "assessed")
    assert (proof["claim"], proof["path"], proof["unit"]) == (entry.claim, entry.path, calibration.unit_code(entry))
    assert not any(text in written["basis_json"] for text in (A, B, "SN-P008", "SN-R009"))
    folded = state(client, cid)
    assert folded[0] == before[0] - 1 and folded[2] == 0
    cold_reopen(database)
    assert state(client, cid) == folded
    [group] = review(client, cid, peer)["mirror_groups"]
    assert group["verdict"] == "same" and not calibration.paused(entry)
    assert decide(client, cid, group, "separate").status_code == 200
    assert state(client, cid) == (*before[:2], 0) and calibration.paused(entry)
    # The unit writes nothing more, in any case of this computer.
    other, second, _ = _books(client, make_case, name="Synthetic second case")
    review(client, other, second)
    assert _settled(client, other, "pair")["reason"] == "assessed_paused" and not _decisions(other)
    assert registry.reason_class("assessed_paused") == "improvable"


def test_without_a_calibrated_unit_nothing_is_written(client, make_case, local, monkeypatch):
    cid, anchor, _ = _books(client, make_case)
    _runtime(local, monkeypatch, path=pair_assessed.REACH_PATH)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == "first_vote_unmeasured" and not _decisions(cid)


@pytest.mark.parametrize("change,reason", [
    ({"summary": ("", "代付货款")}, "pair_text_objects"),
    ({"summary": ("退回", "")}, "pair_text_objects"),
    ({"summary": ("第 1 期 AB01", "第 2 期 AB02")}, "pair_text_objects"),
    *[({"summary": ("", word)}, "pair_text_objects") for word in (
        "冲帐", "抹帐", "退票", "红冲", "原路返还", "撤回", "REFUND", "Reversal")],
    *[({"kind": ("转账", word)}, "pair_text_objects") for word in ("代付", "退款", "委托代付")],
    ({"clocks": ("10:01:00", "10:00:05")}, "pair_order_unproved"),
    # The other ledger's balances miss the very amount once more.
    ({"received": [row("09:30:00", B, Z, "借", 1, 457)], "after": [row("10:30:00", B, Z, "借", 1, 542)]},
     "pair_ledger_short"),
    # Rows never entered: the counterpart itself, and a payment with its return that balances hide.
    ({"after": [_unread(row("10:00:02", B, A, "贷", 43, 586, "SN-R010"))]}, "pair_unread_open"),
    ({"wide": True, "paid": [_unread(row("09:59:50", A, B, "借", 43, 957, "SN-P001")),
                             _unread(row("09:59:55", A, B, "贷", 43, 1000, "SN-P002"))]}, "pair_unread_open"),
    # Another number beside no name may be the peer's other card. (Under the peer's name it joins the group.)
    ({"received": [_other("2041-03-02 10:00:03", B, "贷", 500, "SN-R001", "6222020000000001234")]}, "pair_rival_open"),
    # Three calendar days, however many hours; a bare date is its whole day.
    *[({"received": [_other(stamp, B, "贷", 500, "SN-R001")]}, "pair_rival_open")
      for stamp in ("2041-02-27 09:00:00", "2041-02-27")],
    # A receipt of the amount that writes no payer may be the payment's own.
    ({"received": [["2041-03-02 08:00:00", B, "合成乙", "", "", "贷", "43.00", "500", "CNY", "SN-R001", "转账", ""]]},
     "pair_rival_open"),
])
def test_what_the_originals_leave_open_asks_no_model_and_keeps_its_own_reason(
        client, make_case, local, monkeypatch, change, reason):
    cid, anchor, _ = _books(client, make_case, **change)
    before = state(client, cid)
    assert before[2] == 1
    runtime, _ = _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["reason"] == reason
    assert not runtime.seen and not _decisions(cid) and state(client, cid) == before


@pytest.mark.parametrize("wide,path", [(True, pair_assessed.REACH_PATH), (False, pair_assessed.NEAR_PATH)])
def test_each_path_writes_under_its_own_unit(client, make_case, local, monkeypatch, wide, path):
    cid, anchor, _ = _books(client, make_case, wide=wide)
    _runtime(local, monkeypatch, path=path)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert json.loads(_decisions(cid)[0]["basis_json"])["model_proof"]["path"] == path


@pytest.mark.parametrize("change", [
    {"received": [row("08:00:00", B, C, "贷", 43, 500, "SN-R001")]},
    {"received": [_other("2041-02-26 23:59:59", B, "贷", 500, "SN-R001")]},
    {"after": [_unread(row("10:00:02", B, A, "贷", 44, 587, "SN-R010"))]},
    {"after": [_unread(row("2041-03-20 10:00:02", B, A, "贷", 43, 586, "SN-R010"))]},
])
def test_what_its_own_original_sets_aside_is_no_rival(client, make_case, local, monkeypatch, change):
    cid, anchor, _ = _books(client, make_case, **change)
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"


@pytest.mark.parametrize("position", [3, 4])
def test_a_competition_that_changes_before_the_write_is_refused(client, make_case, local, monkeypatch, position):
    """The checks are the precheck, the answer's, the authorization's and the write's own."""
    cid, anchor, _ = _books(client, make_case)
    _runtime(local, monkeypatch)
    real, calls = pair_assessed.verify, []

    def verify(*args):
        held = real(*args)
        calls.append(held)
        return held._replace(scope_digest="0" * 64) if len(calls) == position else held

    monkeypatch.setattr(pair_assessed, "verify", verify)
    review(client, cid, anchor)
    _settled(client, cid, "pair")
    assert len(calls) == position and not _decisions(cid)


def test_competition_lists_every_posting_an_independent_search_finds(client, make_case):
    extra = [row("08:00:00", B, A, "贷", 43, 457, "SN-R001"), row("08:10:00", B, C, "贷", 43, 500, "SN-R002"),
             row("08:20:00", B, A, "贷", 7, 507, "SN-R003"), row("08:30:00", B, A, "借", 7, 500, "SN-R004")]
    cid, anchor, peer = _books(client, make_case, received=extra)
    rows = {r["id"]: r for r in db.q_raw("select * from effective_flows where case_id=?", [cid])}
    pair = rows[anchor], rows[peer]
    found = {rival.flow_id: rival.why for rival in pair_assessed.competition(cid, pair)}
    expected = {key: "names_another" if C in (r["payer_account"], r["payee_account"]) else None
                for key, r in rows.items() if key not in (anchor, peer) and r["amount"] == 43
                and any(r["self_account"] == own["self_account"]
                        and (r["payer_account"] == own["self_account"]) == (own["payer_account"] == own["self_account"])
                        for own in pair)}
    assert len(expected) == 2 and found == expected


def test_the_background_asks_without_a_card_and_an_opened_card_reuses_the_answer(
        client, make_case, local, monkeypatch):
    cid, anchor, peer = _books(client, make_case)
    runtime, _ = _runtime(local, monkeypatch, choice=card_queue._ABSTAIN)
    [position] = pair_group.feed(cid)
    assert pair_group.ask(client.app, cid, position)["state"] == "pending"
    assert _settled(client, cid, "pair")["outcome"] == "undecided" and len(runtime.seen) == 2
    for opened in (anchor, peer):
        assert review(client, cid, opened)["review"]["model_check"]["state"] == "unresolved"
    assert len(runtime.seen) == 2
    assert pair_group.ask(client.app, cid, "group:" + "0" * 64) is None


def test_the_background_writes_what_the_card_would(client, make_case, local, monkeypatch):
    cid, _, _ = _books(client, make_case)
    before = state(client, cid)
    _runtime(local, monkeypatch)
    [position] = pair_group.feed(cid)
    pair_group.ask(client.app, cid, position)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    assert state(client, cid)[0] == before[0] - 1 and pair_group.feed(cid) == []


@pytest.mark.parametrize("last", ["same", "separate"])
def test_a_model_never_takes_a_record_the_user_paired(client, make_case, local, monkeypatch, last):
    """The user's own "same" outlives the withdrawal of its other record; only the user takes it back."""
    from app import mirror_pairs

    cid, anchor, peer = _books(client, make_case)
    other = register(client, cid, book("other.csv", [row("2041-03-09 10:00:20", B, A, "贷", 43, 700, "SN-R050")]))
    far = int(other["rows"][2]["flow_id"])
    name_pairs(client, cid, [{"kept": str(anchor), "folded": str(far)}])
    if last == "separate":
        [group] = [g for g in review(client, cid, anchor)["mirror_groups"] if str(far) in g["member_ids"]]
        assert decide(client, cid, group, "separate").status_code == 200
    assert withdraw(client, cid, other) == 200
    assert mirror_pairs._user_paired(cid, {anchor, peer}) is (last == "same")
    _runtime(local, monkeypatch)
    review(client, cid, anchor)
    _settled(client, cid, "pair")
    assert [d for d in _decisions(cid) if d["actor"] == "model"] == [] or last == "separate"


def test_overturning_the_same_rows_imported_again_still_pauses_the_unit(client, make_case, local, monkeypatch):
    from app import mirror_pairs

    cid = make_case("Synthetic imported again")
    ours = register(client, cid, book("debit.csv", [row("09:00:00", A, Z, "借", 1, 1000),
        row("10:00:00", A, B, "借", 43, 957, "SN-P008"), row("11:00:00", A, Z, "贷", 1, 958)]))
    receipt = [row("10:00:05", B, A, "贷", 43, 543, "SN-R009")]
    theirs, anchor = register(client, cid, book("credit.csv", receipt)), int(ours["rows"][3]["flow_id"])
    _, entry = _runtime(local, monkeypatch)
    review(client, cid, anchor)
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    monkeypatch.delattr(client.app.state, "model_runtime")
    assert withdraw(client, cid, theirs) == 200
    again = int(register(client, cid, book("credit-again.csv", receipt))["rows"][2]["flow_id"])
    [group] = [g for g in mirror_pairs.groups_for_rows(cid, [anchor]) if str(again) in g["member_ids"]]
    assert group["verdict"] is None and not calibration.paused(entry)
    assert decide(client, cid, group, "separate").status_code == 200
    assert calibration.paused(entry)


def test_the_shipped_domain_still_reports_a_case_over_the_unread_limit(client, make_case, local, monkeypatch):
    from app.services.decisions import pending_clock

    cid, anchor, _ = _books(client, make_case)
    local()
    monkeypatch.setattr(pair_group, "MODEL_PATH", False)
    monkeypatch.setattr(pending_clock, "over_budget", lambda case_id: True)
    review(client, cid, anchor)
    [attempt] = db.q_raw("select outcome,reason from model_attempts where case_id=?", [cid])
    assert (attempt["outcome"], attempt["reason"]) == ("over_budget", "input_over_budget")


@pytest.mark.parametrize("cells,issues,amount,open_row", [
    (["A1", "1,043.00", "x"], {"missing_identity"}, "1043", True),
    (["A1", "1", "043.00", "x"], {"column_count_mismatch"}, "1043", True),
    (["A1", "0.43", "x"], {"unknown_unit"}, "43", True),
    (["A1", "0.43", "x"], {"missing_identity"}, "43", False),
    (["A1", "", "x"], {"missing_amount"}, "43", True),
    (["A1", "肆拾叁元整", "x"], {"missing_identity"}, "43", True),
    (["本页合计 43.00 元"], {"unknown_table"}, "43", True),
    (["以下空白"], {"unknown_table"}, "43", False),
])
def test_an_unread_row_is_set_aside_only_by_a_legible_other_amount(cells, issues, amount, open_row):
    from decimal import Decimal
    from app import table_import
    from app.services.decisions import unread_postings

    heading = {1: ("text", "交易流水号"), 2: ("text", "交易金额"), 3: ("text", "摘要")}
    numbers, legible, _ = unread_postings._amounts(
        {n: ("text", text) for n, text in enumerate(cells, 1)}, heading, table_import.IDENTITY_PROFILE, issues)
    amount = Decimal(amount)
    same = (unread_postings._digits(amount) in map(unread_postings._digits, numbers) if "unknown_unit" in issues
            else amount in numbers)
    assert (not legible or same) is open_row
