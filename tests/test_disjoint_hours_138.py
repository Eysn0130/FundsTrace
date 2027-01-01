"""Opposite marks in independent synthetic statements. Expected amounts are from the printed rows."""
import json

import pytest

from app import account_identity, db
from test_cross_source_support import cold_reopen, register
from test_table_currency_region_lifecycle import receipt
from test_table_structure_reading import lines


DAY = "2025-08-31"
OWN, OTHER = "6200000000000001", "6200000000000002"
HEAD = ["日期", "时间", "本方账号", "对方账号", "收付标志", "交易金额", "摘要", "交易流水号"]


def row(clock, way, amount="12.34", number="SYN-8401742", memo="转账", *, own=OWN, other=OTHER):
    return [DAY, clock, own, other, way, amount, memo, number]


def figures(client, case):
    account_identity.ensure_all()
    assert account_identity.wait_idle(30)
    base = f"/api/v1/cases/{case}"
    stats = client.get(base + "/stats").raise_for_status().json()
    page = client.get(base + "/flows").raise_for_status().json()
    # A paired cancellation stays available in the record list, with no economic effect.
    offset = {str(item["flow_id"]) for item in reversals(case)}
    assert {item["id"]: info["economic_amount"] for item in page["items"]
            if (info := item["source_ledger"]) and info["economic_effect"] == "paired_cancellation"} == {
        key: "0.00" for key in offset}
    assert page["total"] == len(page["items"]) == stats["flows"] + len(offset)
    assert (page["cnt"], page["amount_totals"]) == (stats["flows"], stats["amount_totals"])
    return stats["flows"], [(item["currency"], item["amount"]) for item in stats["amount_totals"]]


def questions(case):
    return db.q_raw("""select left_id,right_id,relation,judged from same_side_group_pairs
        where case_id=? order by left_id,right_id""", [case])


def reversals(case):
    return db.q_raw("""select source_id,flow_id,role,partner_source from case_reversals
        where case_id=? and paired order by source_id""", [case])


@pytest.mark.parametrize("order", [1, -1])
def test_only_the_marked_return_leaves_the_books(client, database, make_case, order):
    # The local number and the disjoint hours are present on both pairs. Only the first says 冲正.
    case = make_case("SYN paid, returned and independent transfers")
    files = [
        ("paid.csv", lines(HEAD, row("上午9时", "出"), row("0时", "出", "5.67", "SYN-4563752"))),
        ("back.csv", lines(HEAD, row("上午10时", "进", memo="冲正"), row("1时", "进", "5.67", "SYN-4563752"))),
    ]
    sources = {name: register(client, case, (name, raw)) for name, raw in files[::order]}
    paid, back = (sources[name]["source_id"] for name, _ in files)
    receipts = {source: receipt(client, case, source) for source in (paid, back)}
    assert all(result["ok"] == 2 and result["readings"]["table_structure"] == "table-structure-reading-v34"
               for result in receipts.values())

    def check():
        totals = figures(client, case)
        assert questions(case) == []
        assert not db.q_raw("select 1 from same_side_folds where case_id=?", [case])
        assert totals == (2, [("CNY", "11.34")])
        assert {(r["source_id"], r["role"], r["partner_source"]) for r in reversals(case)} == {
            (paid, "reversed", back), (back, "reversal", paid)}
        stamps = db.q_raw("select trade_time,trade_time_utc from flows where case_id=?", [case])
        assert len(stamps) == 4 and all(str(s["trade_time"]) == DAY + " 00:00:00" and s["trade_time_utc"] is None for s in stamps)
        for name, raw in files:
            source = sources[name]["source_id"]
            assert receipt(client, case, source) == receipts[source]
            assert client.get(f"/api/v1/cases/{case}/sources/{source}/file").raise_for_status().content == raw

    check()
    cold_reopen(database)
    check()


@pytest.mark.parametrize("version,generation", [(28, 108), (29, 109)])
def test_day_only_readings_upgrade_and_undo(client, database, make_case, monkeypatch, version, generation):
    from app.services import upgrade_reread
    from test_printed_clock_118 import _before_hour_reading
    from test_same_ledger_repeat import _records
    from test_upgrade_reread import revert_current, status

    case = make_case("SYN same cells, older day-only reading")
    files = [("paid.csv", lines(HEAD, row("上午9时", "出"))),
             ("back.csv", lines(HEAD, row("上午10时", "进", memo="冲正")))]
    with monkeypatch.context() as old:
        _before_hour_reading(old, version, generation)
        ids = [register(client, case, file)["source_id"] for file in files]
    receipts = {key: receipt(client, case, key) for key in ids}
    journal = {key: _records(case, key) for key in ids}
    for key in ids:
        assert receipts[key]["readings"]["table_structure"] == f"table-structure-reading-v{version}"
        details = json.loads(journal[key][2]["details_json"])
        assert json.loads(details["source_time_evidence"])["policy"] == "source-time-roles-v1"

    def previous():
        assert figures(client, case) == (2, [("CNY", "24.68")])
        [pair] = questions(case)
        assert (pair["relation"], pair["judged"]) == ("unproved", None)
        assert reversals(case) == []
        for key, (_, raw) in zip(ids, files):
            assert _records(case, key) == journal[key]
            assert receipt(client, case, key) == receipts[key]
            assert client.get(f"/api/v1/cases/{case}/sources/{key}/file").raise_for_status().content == raw

    previous()
    cold_reopen(database)
    previous()
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert status(client, case)["state"] == "current"
    assert figures(client, case) == (0, [])
    assert not questions(case)
    assert sorted(item["role"] for item in reversals(case)) == ["reversal", "reversed"]
    for key in ids:
        assert receipt(client, case, key) == receipts[key]
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    previous()


def test_only_compatible_opposite_marks_remain_questions(client, make_case):
    # Each amount occurs twice. The same local number means nothing across own books or currencies.
    case = make_case("SYN clocks, balances and number scopes")
    head = [*HEAD, "余额", "币种"]
    apart = "6200000000000003"
    tests = [
        ("上午9时", "9时"),             # same interval
        ("上午9时", ""),                # day only
        ("上午9时", "00:00:00"),        # no proof of a time of day
        ("上午9时", "93005000"),        # opaque clock
        ("09:35", "09:35:00"),         # minute and a possible second
        ("09:35:01", "09:35:01"),      # same second
        ("09:35:01", "09:35:02"),      # different seconds
        ("上午9时", "上午9时"),         # blank number
        ("上午9时", "上午9时"),         # placeholder
        ("上午9时", "上午9时"),         # different counterparty, still a dispute
        ("上午9时", "上午9时"),         # another own ledger
        ("上午9时", "上午9时"),         # another currency
        ("上午9时", "上午9时"),         # distinct serials
        ("上午9时", "上午9时"),         # 98.86 + 1.14 = 100.00, two movements
        ("上午9时", "上午9时"),         # zero could be a placeholder
    ]
    sources = []
    for side, way in enumerate(("出", "进")):
        entries = []
        for index, clocks in enumerate(tests, 1):
            number = {8: "", 9: "000000", 13: f"SYN-390715{side}"}.get(index, f"SYN-73490{index:02d}")
            balance = {14: ("98.86", "100.00"), 15: ("0.00", "1.15")}.get(index, ("", ""))[side]
            entry = row(clocks[side], way, f"1.{index:02d}", number, own=apart if side and index == 11 else OWN,
                        other=apart if side and index == 10 else OTHER)
            entries.append([*entry, balance, "USD" if side and index == 12 else "CNY"])
        sources.append(register(client, case, (f"book-{side}.csv", lines(head, *entries))))
    assert figures(client, case) == (30, [("CNY", "31.28"), ("USD", "1.12")])
    assert reversals(case) == []
    assert not db.q_raw("select 1 from same_side_folds where case_id=?", [case])
    expected = {tuple(sorted(int(src["rows"][n + 1]["flow_id"]) for src in sources))
                for n in (1, 2, 3, 4, 5, 6, 10, 15)}
    assert [(p["left_id"], p["right_id"], p["relation"], p["judged"]) for p in questions(case)] == [
        (left, right, "unproved", None) for left, right in sorted(expected)]


def test_earlier_return_and_overlap_do_not_cancel_even_after_separation(client, database, make_case):
    from test_same_side_pending import _decide

    case = make_case("SYN unknown order and decision undo")
    register(client, case, ("a.csv", lines(HEAD, row("上午9时", "出"), row("上午11时", "出", "2.01", "SYN-9824571"))))
    register(client, case, ("b.csv", lines(HEAD, row("9时", "进", memo="冲正"),
                                          row("上午10时", "进", "2.01", "SYN-9824571", "冲正"))))

    def check(verdict):
        assert figures(client, case) == (4, [("CNY", "28.70")])
        assert reversals(case) == []
        [pair] = questions(case)
        assert (pair["relation"], pair["judged"]) == ("unproved", verdict)
        assert [str(r["amount"]) for r in db.q_raw("select amount from flows where case_id=? and id in (?,?)",
                                                  [case, pair["left_id"], pair["right_id"]])] == ["12.34", "12.34"]

    check(None)
    pair = [("a.csv", 2), ("b.csv", 2)]
    _decide(client, case, pair, "separate").raise_for_status()
    check("separate")
    _decide(client, case, pair, "open").raise_for_status()
    cold_reopen(database)
    check(None)


def withdraw(client, case, source):
    client.delete(f"/api/v1/cases/{case}/sources/{source['source_id']}/operation",
                  params={"expected_batch_id": source["batch_id"]}).raise_for_status()


def test_multiple_supports_survive_withdrawal_and_reimport(client, database, make_case):
    case = make_case("SYN active supports")
    paid = lines(HEAD, row("上午9时", "出"))
    back = lines(HEAD, row("上午10时", "进", memo="冲正"))
    source = register(client, case, ("paid.csv", paid))
    returned = register(client, case, ("back.csv", back))
    assert figures(client, case) == (0, [])
    copy = register(client, case, ("again.csv", paid))
    assert copy["rows"][2]["disposition"] == "duplicate"
    flow = source["rows"][2]["flow_id"]
    assert copy["rows"][2]["flow_id"] == flow
    saved = receipt(client, case, copy["source_id"])
    assert (saved["ok"], saved["rows_dup"]) == (0, 1)

    def supports(*active):
        assert figures(client, case) == (0, [])
        assert questions(case) == []
        card = client.get(f"/api/v1/cases/{case}/flows/{flow}/sources").raise_for_status().json()
        assert sorted(item["source_id"] for item in card["items"]) == sorted(item["source_id"] for item in active)
        assert sorted((entry["source_id"], entry["role"]) for entry in reversals(case)) == sorted([
            (returned["source_id"], "reversal"), *((item["source_id"], "reversed") for item in active)])
        assert receipt(client, case, copy["source_id"]) == saved

    supports(source, copy)
    cold_reopen(database)
    supports(source, copy)
    withdraw(client, case, source)
    supports(copy)
    withdraw(client, case, returned)
    cold_reopen(database)
    assert figures(client, case) == (1, [("CNY", "12.34")])
    assert not reversals(case) and not questions(case)
    [item] = client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["items"]
    assert (item["id"], item["payer_account"], item["payee_account"]) == (flow, OWN, OTHER)
    returned = register(client, case, ("restored.csv", back))
    supports(copy)


def test_startup_rechecks_the_old_dispute_once(client, database, make_case, monkeypatch):
    from app import analysis_snapshot, same_side_clock_evidence, same_side_pairs

    case = make_case("SYN stale midnight dispute")
    # v44 compared exactly these rows by the stored timestamp alone. The source reading already retained the printed hour.
    with monkeypatch.context() as earlier:
        earlier.setattr(same_side_pairs, "POLICY", "same-side-pending-v44")
        earlier.setattr(same_side_clock_evidence, "hours", lambda *_: {})
        paid = register(client, case, ("paid.csv", lines(HEAD, row("上午9时", "出"))))
        register(client, case, ("back.csv", lines(HEAD, row("上午10时", "进", memo="冲正"))))
        assert figures(client, case) == (2, [("CNY", "24.68")])
        # Finish the ordinary first-open number backfill under v44. Only the policy can trigger the next rebuild.
        cold_reopen(database)
        assert not same_side_pairs.stale(case)
        assert db.q_raw("select policy,numbers_version from same_side_state where case_id=?", [case]) == [
            {"policy": "same-side-pending-v44", "numbers_version": same_side_pairs.NUMBERS_VERSION}]
        [pair] = questions(case)
        assert (pair["relation"], pair["judged"]) == ("unproved", None)
        before = analysis_snapshot.revision(case)
        saved = receipt(client, case, paid["source_id"])
        assert saved["readings"]["table_structure"] == "table-structure-reading-v34"

    cold_reopen(database)
    assert figures(client, case) == (0, [])
    assert not questions(case) and len(reversals(case)) == 2
    assert not same_side_pairs.stale(case)
    after = analysis_snapshot.revision(case)
    assert after != before
    cold_reopen(database)
    assert figures(client, case) == (0, [])
    assert analysis_snapshot.revision(case) == after
    assert receipt(client, case, paid["source_id"]) == saved


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("second_clock", ["上午10时", ""], ids=["same-hour", "day-only"])
def test_the_other_payment_cannot_use_up_a_same_hour_dispute(client, make_case, order, second_clock):
    # Two debits of 12.34 with successive balances prove separate payments.
    # Their number is reused. Only the second row could match the opposing mark.
    case = make_case("SYN equal payments under a batch number")
    head = [*HEAD, "余额"]
    files = [("both.csv", lines(head, [*row("上午9时", "出"), "87.66"], [*row(second_clock, "出"), "75.32"])),
             ("back.csv", lines(head, [*row("10时", "进", memo="冲正"), ""]))]
    sources = {name: register(client, case, (name, raw)) for name, raw in files[::order]}
    assert figures(client, case) == (3, [("CNY", "37.02")])
    assert not reversals(case)
    paid, returned = sources["both.csv"]["rows"], sources["back.csv"]["rows"]
    assert paid[2]["flow_id"] != paid[3]["flow_id"]
    assert not db.q_raw("select 1 from same_side_folds where case_id=?", [case])
    [pair] = questions(case)
    assert {pair["left_id"], pair["right_id"]} == {int(paid[3]["flow_id"]), int(returned[2]["flow_id"])}
    assert (pair["relation"], pair["judged"]) == ("unproved", None)


def test_an_older_active_print_cannot_borrow_the_new_hour(client, database, make_case, monkeypatch):
    from test_printed_clock_118 import _before_hour_reading

    case = make_case("SYN same observation under two readings")
    raw = lines(HEAD, row("上午9时", "出"))
    current = register(client, case, ("a.csv", raw))
    register(client, case, ("b.csv", lines(HEAD, row("上午10时", "进", memo="冲正"))))
    assert figures(client, case) == (0, [])
    with monkeypatch.context() as old:
        _before_hour_reading(old)
        prior = register(client, case, ("earlier.csv", raw))
    assert prior["rows"][2]["disposition"] == "duplicate"
    assert prior["rows"][2]["flow_id"] == current["rows"][2]["flow_id"]
    assert receipt(client, case, prior["source_id"])["readings"]["table_structure"] == "table-structure-reading-v29"
    assert figures(client, case) == (2, [("CNY", "24.68")])
    [pair] = questions(case)
    assert pair["judged"] is None and reversals(case) == []
    cold_reopen(database)
    assert figures(client, case) == (2, [("CNY", "24.68")])
    withdraw(client, case, prior)
    assert figures(client, case) == (0, [])
    assert questions(case) == [] and len(reversals(case)) == 2


def test_all_active_prints_must_agree_even_if_one_alone_would_exclude_a_match(client, make_case):
    from app import same_side_pairs
    from test_exported_codes import _read

    case = make_case("SYN damaged duplicate evidence")
    paid = lines(HEAD, row("上午9时", "出"))
    original = register(client, case, ("a.csv", paid))
    copy = register(client, case, ("b.csv", paid))
    opposite = register(client, case, ("c.csv", lines(HEAD, row("上午10时", "进"))))
    first = int(original["rows"][2]["flow_id"])
    assert first == int(copy["rows"][2]["flow_id"])
    pair = tuple(sorted([first, int(opposite["rows"][2]["flow_id"])]))
    assert figures(client, case) == (2, [("CNY", "24.68")])
    assert questions(case) == []

    def printed(clock):
        [record] = _read(HEAD, row(clock, "出"))["records"]
        return record["details"]["source_time_evidence"]

    # Simulate an incomplete synthetic journal, not changes to the originals. One valid 09 print
    # survives every fault. A conflicting 08 must veto the exclusion even though both precede 10.
    for source in (original, copy):
        key = [case, source["source_id"]]
        [saved] = db.q_raw("select details_json from import_records where case_id=? and source_id=? and source_row=2", key)
        details = json.loads(saved["details_json"])
        valid = details.pop("source_time_evidence")
        update = "update import_records set details_json=? where case_id=? and source_id=? and source_row=2"
        with db.transaction():
            for fault in ({}, {"source_time_evidence": ""}, {"source_time_evidence": "{"},
                          {"source_time_evidence": valid, "source_time_evidence_limited": "true"},
                          {"source_time_evidence": printed("上午8时")}, {"source_time_evidence": printed("上午10时")}):
                db.x(update, [json.dumps({**details, **fault}), *key])
                full, pending, _, turned = same_side_pairs._marked_otherwise(case)
                assert (full, pending, turned) == (set(), {pair}, set()), fault
            db.x(update, [saved["details_json"], *key])
            assert same_side_pairs._marked_otherwise(case) == (set(), set(), {}, set())


@pytest.mark.parametrize("second", ["上午9时", "上午10时"], ids=["disjoint", "overlap"])
def test_local_number_cannot_supersede_the_cited_original(client, make_case, second):
    from test_same_side_pending import _decide

    case = make_case("SYN distinct local and original references")
    payments = register(client, case, ("p.csv", lines(
        HEAD, row("上午8时", "出", number="SYN-5610329"), row(second, "出"))))
    returned = register(client, case, ("r.csv", lines(
        HEAD, row("上午10时", "进", memo="冲正 原交易流水号：SYN-5610329"))))
    if second == "上午10时":
        # A real same-hour dispute on the return blocks even the expressly named original.
        assert figures(client, case) == (3, [("CNY", "37.02")])
        assert not reversals(case)
        [pending] = questions(case)
        assert pending["judged"] is None
        _decide(client, case, [("p.csv", 3), ("r.csv", 2)], "separate").raise_for_status()
        assert questions(case) == [{**pending, "judged": "separate"}]
    else:
        assert not questions(case)
    assert figures(client, case) == (1, [("CNY", "12.34")])
    assert {(str(r["flow_id"]), r["role"]) for r in reversals(case)} == {
        (payments["rows"][2]["flow_id"], "reversed"), (returned["rows"][2]["flow_id"], "reversal")}
    [kept] = db.q_raw("select id,trade_no from effective_flows where case_id=?", [case])
    assert (str(kept["id"]), kept["trade_no"]) == (payments["rows"][3]["flow_id"], "SYN-8401742")


@pytest.mark.parametrize("clock", ["", "上午10时"], ids=["overlap", "disjoint"])
def test_a_print_whose_currency_was_named_elsewhere_still_contributes_its_clock(client, make_case, clock):
    from app import source_ledger

    case = make_case("SYN clock of another currency print")
    head = [*HEAD, "余额", "币种"]
    paid = register(client, case, ("cny.csv", lines(head, [*row("上午9时", "出"), "87.66", "CNY"])))
    other = register(client, case, ("unknown.csv", lines(head, [*row(clock, "出"), "87.66", "SYN-UNREAD"])))
    back = register(client, case, ("in.csv", lines(head, [*row("上午10时", "进"), "", "CNY"])))
    assert account_identity.wait_idle(30)
    first, second, opposite = (int(src["rows"][2]["flow_id"]) for src in (paid, other, back))
    twins = db.q_raw(f"select flow_id,kept_id from ({source_ledger.open_currency_twins_sql(case)})")
    if clock:
        # [09,10) and [10,11) cannot be prints of this payment, even with the same local number.
        assert twins == []
        assert figures(client, case) == (3, [("CNY", "24.68"), ("SYN-UNREAD", "12.34")])
        assert questions(case) == [] and reversals(case) == []
    else:
        # A whole-day print can be the 09 payment but cannot help exclude the opposite 10 mark.
        assert {(item["flow_id"], item["kept_id"]) for item in twins} == {(first, first), (second, first)}
        [pair] = questions(case)
        assert (pair["left_id"], pair["right_id"], pair["judged"]) == (first, opposite, None)
        assert figures(client, case) == (2, [("CNY", "24.68")])
    withdraw(client, case, other)
    assert figures(client, case) == (2, [("CNY", "24.68")])
    assert questions(case) == [] and reversals(case) == []


def test_mixed_hours_keep_all_possible_opponents_and_grant_no_new_fold():
    from app import same_side_pairs

    # A missing hour can be anywhere on that day. The only impossible edge is 1 (10) to 3 (09).
    left, right = [{"id": 1}, {"id": 2}], [{"id": 3}, {"id": 4}, {"id": 5}]
    hours = {1: 10, 3: 9, 4: 10}
    expected = {(1, 4), (1, 5), (2, 3), (2, 4), (2, 5)}
    for a, b in ((left, right), (right, left)):
        found = list(same_side_pairs._opposite_marks(a, b, hours))
        assert {tuple(sorted((one["id"], other["id"]))) for one, other, _ in found} == expected
        assert len(found) == len(expected) and all(competing for _, _, competing in found)


def test_an_impossible_row_cannot_push_every_ordinary_dispute_out_of_pair_review():
    from app import same_side_pairs

    # Electronic statements can reuse one batch number. One unrelated 09 row precedes 33 at 10.
    # Groups above GROUP_LIMIT store no individual pairs for the case-wide reversal check.
    left = [{"id": i} for i in range(1, 34)]
    right = [{"id": i} for i in range(34, 68)]
    hours = {**dict.fromkeys(range(1, 68), 10), 34: 9}
    found = list(same_side_pairs._opposite_marks(left, right, hours))
    assert {one["id"] for one, _, _ in found} == set(range(1, 34))
    assert {other["id"] for _, other, _ in found} == set(range(35, 68))
    assert all(competing for _, _, competing in found)
    linked = same_side_pairs._Classes()
    for one, other, _ in found:
        linked.union(one["id"], other["id"])
    assert max(map(len, linked.sets.values())) <= same_side_pairs.GROUP_LIMIT
    assert len(linked.sets) == len(found) == 33
