"""Review regressions for the balance chain: breakpoints, per-segment order, exclusions.

Synthetic single- and two-ledger CSVs through the public import, flows, paths,
principal and stats endpoints. Every expectation follows by hand from the
written rows.
"""
import json

import pytest

from test_balance_chain import LEDGER, OWN, imported, principal, shares, statement
from test_feedback_import_api import complete

UNFLAGGED = "交易时间,本方账号,对方账号,对方户名,交易金额,余额,币种\n"


def unflagged(rows, header=UNFLAGGED):
    return (header + "".join(f"{stamp},{OWN},{other},李四,{amount},{balance},CNY\n"
                             for stamp, other, amount, balance in rows)).encode()


def records(client, cid, view):
    return {row["source_row"]: row for row in
            client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]}


def observations(client, cid):
    return client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]


def test_b1_a_pending_row_keeps_its_place_in_the_chain(client, make_case):
    # 1000 → (a pending 200) 800 → 900 → 950: row 4 rose by 100 from its own
    # predecessor; read across the pending row it would look like a fall of 100.
    # The pending row is held for its time (a negative amount is read by its
    # sign since S0, so it no longer stays pending).
    cid = make_case("Synthetic pending breakpoint")
    view, _ = imported(client, cid, unflagged([
        ("2026-07-01 09:00:00", "SYN-A", "500.00", "1000.00"), ("SYN-UNREADABLE-TIME", "SYN-B", "200.00", "800.00"),
        ("2026-07-01 09:20:00", "SYN-C", "100.00", "900.00"), ("2026-07-01 09:30:00", "SYN-D", "50.00", "950.00")]))
    found = records(client, cid, view)
    assert (found[2]["reason_code"], found[3]["disposition"]) == ("missing_direction", "unresolved")
    assert found[3]["reason_code"] in {"invalid_time", "missing_time"}
    assert sorted((row["payer_account"], row["payee_account"], row["amount"]) for row in observations(client, cid)) == [
        ("SYN-C", OWN, "100.00"), ("SYN-D", OWN, "50.00")]


def test_b1_analysis_does_not_link_across_a_pending_row(client, make_case):
    from app import event_resolution
    cid = make_case("Synthetic analysis breakpoint")
    content = statement([("2026-07-02 09:00:00", "SYN-A", "收", "100.00", "100.00"),
                         ("2026-07-02 09:10:00", "SYN-B", "收", "abc", "50.00"),
                         ("2026-07-02 09:20:00", "SYN-C", "付", "50.00", "50.00"),
                         ("2026-07-02 09:30:00", "SYN-D", "付", "10.00", "40.00")])
    _, flows = imported(client, cid, content)
    first, third, fourth = flows[("SYN-A", OWN)], flows[(OWN, "SYN-C")], flows[(OWN, "SYN-D")]
    metadata = event_resolution.ledger_metadata(cid, [int(row["id"]) for row in (first, third, fourth)])
    # 100 → 50 skipping the pending row would close as -50; it is a break.
    assert metadata[first["id"]]["balance_kind"] == "unknown"
    assert metadata[first["id"]]["chain_break"] is False
    assert metadata[third["id"]]["chain_break"] is True and metadata[third["id"]]["balance_kind"] == "post_book"
    assert metadata[fourth["id"]]["balance_kind"] == "post_book"


def test_b2_a_segment_with_only_two_way_links_proves_no_direction(client, make_case):
    cid = make_case("Synthetic two-way segment")
    rows = [("2026-07-03 09:00:00", "SYN-A", "300.00", "1300.00"), ("2026-07-03 09:00:00", "SYN-B", "50.00", "1350.00"),
            ("2026-07-03 09:00:00", "SYN-C", "200.00", "950.00"), ("2026-07-03 09:00:00", "SYN-D", "200.00", "1150.00")]
    view, _ = imported(client, cid, unflagged(rows))
    # 950 → 1150 closes as +200 forward and as -200 backward in one second;
    # the forward link before the break (1300 → 1350, in 50) says nothing
    # about this segment, which stays undecided.
    assert view["table_summary"]["accepted"] == 1
    assert [(row["payer_account"], row["payee_account"], row["amount"]) for row in observations(client, cid)] == [
        ("SYN-B", OWN, "50.00")]
    found = records(client, cid, view)
    assert [found[row]["reason_code"] for row in (2, 4, 5)] == ["missing_direction"] * 3


def test_b2_a_same_second_pair_across_a_break_stays_unordered(client, make_case):
    cid = make_case("Synthetic tie behind a break")
    rows = [("2026-07-04 09:00:00", "SYN-SEED", "收", "50.00", "50.00"),
            ("2026-07-04 09:30:00", "SYN-N", "收", "10.00", "60.00"),
            ("2026-07-04 10:00:00", "SYN-Z", "付", "100.00", "0.00"),
            ("2026-07-04 10:00:00", "SYN-X", "收", "100.00", "100.00"),
            ("2026-07-04 11:00:00", "SYN-Q", "付", "20.00", "70.00")]
    _, flows = imported(client, cid, statement(rows))
    response = client.post("/api/analysis/paths", json={"case_id": cid, "src": "SYN-X", "dst": "SYN-Z", "order": "time"})
    [path] = response.json()["paths"]
    assert path["temporal_status"] == "unknown", path
    value = principal(client, cid, flows[("SYN-X", OWN)], [flows[(OWN, "SYN-Z")]],
                      start="2026-07-04T00:00:00", end="2026-07-04T23:59:59")
    assert value["status"] == "unknown" and value["targets"] == [], value
    context = client.get(f"/api/context/{flows[('SYN-X', OWN)]['id']}", params={"case_id": cid, "x": 4}).json()
    relation = {row["id"]: row["context_relation"] for row in context["rows"]}
    assert relation[int(flows[(OWN, "SYN-Z")]["id"])] == "same_time"


# Mid 1: only the ordinary vocabulary feeds the chain; anything else, mapped by
# hand, still shows its values but proves nothing.
NOT_ORDINARY = ["可动用余额", "Available Balance", "账户可用余额", "可支取余额", "可使用余额", "可提现余额", "Avl Bal",
                "Usable Balance", "日终余额"]


@pytest.mark.parametrize("heading", NOT_ORDINARY)
def test_b3_a_hand_mapped_available_balance_is_never_chained(client, make_case, heading):
    cid = make_case("Synthetic hand-mapped available balance")
    header = f"交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,{heading},币种\n"
    content = (header + "".join(f"{stamp},{OWN},{other},李四,{direction},{amount},{balance},CNY\n"
                                for stamp, other, direction, amount, balance in LEDGER)).encode()
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic-available.csv", content)})
    view = response.json()
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    recheck = client.post(path + "/preview", json={"mode": "B", "mapping": {**view["mapping"], "balance": heading}})
    assert recheck.status_code == 200, recheck.text
    assert complete(client, cid, recheck.json())["stage"] == "done"
    flows = {(row["payer_account"], row["payee_account"]): row for row in observations(client, cid)}
    assert flows[("SYN-EXT1", OWN)]["balance"] == "100.00"  # kept as written
    value = principal(client, cid, flows[("SYN-EXT1", OWN)], [flows[(OWN, "SYN-OUT1")]])
    assert value["status"] == "unknown" and value["conditions"]["balance_kind"] == "unknown"


@pytest.mark.parametrize("heading", NOT_ORDINARY)
def test_b3_an_available_balance_never_settles_an_unwritten_direction(client, make_case, heading):
    cid = make_case("Synthetic available balance at import")
    rows = [(stamp, other, amount, balance) for stamp, other, _, amount, balance in LEDGER]
    content = unflagged(rows, UNFLAGGED.replace("余额", heading))
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic-available.csv", content)})
    view = response.json()
    recheck = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview",
                          json={"mode": "B", "mapping": {**view["mapping"], "balance": heading}})
    assert recheck.status_code == 200, recheck.text
    summary = recheck.json()["table_summary"]
    assert (summary["accepted"], summary["reason_counts"]) == (0, {"missing_direction": 5})


def test_mid3_a_date_only_row_cannot_carry_an_earlier_clock(client, make_case):
    cid = make_case("Synthetic date-only clock split")
    rows = [("2026-07-05 10:00:00", "SYN-A", "收", "100.00", "100.00"),
            ("2026-07-05", "SYN-X", "收", "50.00", "150.00"),
            ("2026-07-05 09:00:00", "SYN-Z", "付", "30.00", "120.00")]
    imported(client, cid, statement(rows))
    response = client.post("/api/analysis/paths", json={"case_id": cid, "src": "SYN-X", "dst": "SYN-Z", "order": "time"})
    [path] = response.json()["paths"]
    # The 09:00 debit cannot be posted after the 10:00 credit; nothing orders
    # it against the date-only credit of that day.
    assert path["temporal_status"] == "unknown", path


def test_mid8_equal_same_day_movements_with_rising_balances_prove_no_inflow(client, make_case):
    # A card statement's spending raises its debt balance: 100, 200, 300. With no
    # direction and one day for all three, the chain must not call them inflows.
    cid = make_case("Synthetic liability-like rows")
    view, _ = imported(client, cid, unflagged([("2026-07-06", "SYN-M1", "100.00", "100.00"),
                                               ("2026-07-06", "SYN-M2", "100.00", "200.00"),
                                               ("2026-07-06", "SYN-M3", "100.00", "300.00")]))
    assert view["table_summary"]["accepted"] == 0 and observations(client, cid) == []


def test_mid4_complete_balances_with_only_two_way_links_stay_unknown(client, make_case):
    cid = make_case("Synthetic two-way principal")
    rows = [("2026-07-07 10:00:00", "SYN-IN1", "收", "100.00", "100.00"),
            ("2026-07-07 10:00:00", "SYN-OUT1", "付", "100.00", "0.00"),
            ("2026-07-07 10:00:00", "SYN-IN2", "收", "100.00", "100.00"),
            ("2026-07-07 10:00:00", "SYN-OUT2", "付", "100.00", "0.00")]
    _, flows = imported(client, cid, statement(rows))
    value = principal(client, cid, flows[("SYN-IN1", OWN)], [flows[(OWN, "SYN-OUT2")]],
                      start="2026-07-07T00:00:00", end="2026-07-07T23:59:59")
    assert value["status"] == "unknown" and value["conditions"]["balance_kind"] == "unknown"


def test_mid10_the_break_is_shown_where_the_chain_parts(client, make_case):
    cid = make_case("Synthetic shown break")
    rows = list(LEDGER)
    rows[2] = (*rows[2][:4], "31.00")
    _, flows = imported(client, cid, statement(rows))
    value = principal(client, cid, flows[("SYN-EXT1", OWN)], [flows[(OWN, "SYN-OUT1")]])
    kind = next(item for item in value["assessment"] if item["condition"] == "balance_kind")
    assert set(kind["chain_breaks"]) == {flows[(OWN, "SYN-OUT1")]["id"], flows[(OWN, "SYN-OUT2")]["id"]}


@pytest.mark.parametrize("headers,balance,expected", [
    ("交易时间,本方账号,对方账号,收付标志,交易金额,余额,账户余额,币种", "10.00", 200),
    ("交易时间,本方账号,对方账号,收付标志,交易金额,可用余额,币种", "10.00", 200),
    ("交易时间,本方账号,对方账号,收付标志,交易金额,币种", "10.00", 200),
    # The former reading withheld a row whose balance it could not read.
    ("交易时间,本方账号,对方账号,收付标志,交易金额,余额,币种", "SYN-UNREADABLE", 409),
])
def test_mid6_an_earlier_ready_with_a_balance_column_is_compared_by_the_reading_gate(
        client, database, make_case, headers, balance, expected):
    """A ready saved before the balance reading is compared through the one
    reading gate (12-05 ruling on T2: each reading compares only itself): it
    commits when both readings read the rows alike and is refused with
    balance_reading_repreview when they differ."""
    cid = make_case("Synthetic earlier balance ready")
    cells = {"交易时间": "2026-07-08 10:00:00", "本方账号": OWN, "对方账号": "SYN-B", "收付标志": "收",
             "交易金额": "10.00", "余额": balance, "账户余额": balance, "可用余额": balance, "币种": "CNY"}
    content = (headers + "\n" + ",".join(cells[name] for name in headers.split(",")) + "\n").encode()
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("synthetic-ready.csv", content)}).json()
    stored = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                       [view["import_id"]])[0]["request_json"])
    assert stored["_readings"].pop("balance_reading") == 1
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    from test_amount_spellings import _commit
    job = _commit(client, cid, view)
    if expected == 200:
        assert job["stage"] == "done", job
    else:
        assert (job["stage"], job["error_code"]) == ("error", "balance_reading_repreview"), job


def test_b4_a_chained_posting_order_does_not_identify_two_overlapping_transfers(client, make_case):
    """A pays B 100 twice in one second; a 50 to C between them. B books two receipts.

    A's balances 900 → 850 → 750 order the two payments only through the 50 in
    between. Each payment may still match either receipt. All five records
    count (4 × 100.00 plus 50.00), with no fold.
    """
    from test_cross_source_support import register
    head = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
    payer = (head + "2026-07-09 10:00:00,SYN-A,SYN-B,借,100.00,900.00\n"
             "2026-07-09 10:00:00,SYN-A,SYN-C,借,50.00,850.00\n"
             "2026-07-09 10:00:00,SYN-A,SYN-B,借,100.00,750.00\n").encode()
    payee = (head + "2026-07-09 10:00:01,SYN-B,SYN-A,贷,100.00,600.00\n"
             "2026-07-09 10:00:30,SYN-B,SYN-A,贷,100.00,700.00\n").encode()
    cid = make_case("Synthetic chained two-ledger burst")
    register(client, cid, ("payer.csv", payer))
    register(client, cid, ("payee.csv", payee))
    value = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert value["funds"]["count"]["upper"] == 5
    assert value["amount_totals"] == [{"currency": "CNY", "amount": "450.00"}]
    assert value["funds"].get("folded_observation_count", 0) == 0
    from app import mirror_pairs
    assert mirror_pairs.undecided_count(cid) == 1


@pytest.mark.parametrize("second,reason", [
    ("0.00", "closes both ways"),   # 100 → 0 is -100 forward and +100 backward
    ("50.00", "closes neither way"),  # 100 → 50 is no ±30: a break
])
def test_a_two_row_link_that_is_not_one_way_decides_nothing(client, make_case, second, reason):
    cid = make_case(f"Synthetic two-row link {reason}")
    amount = "100.00" if second == "0.00" else "30.00"
    view, _ = imported(client, cid, unflagged([("2026-07-10", "SYN-A", "100.00", "100.00"),
                                               ("2026-07-10", "SYN-B", amount, second)]))
    assert view["table_summary"]["accepted"] == 0 and observations(client, cid) == []
    assert {row["reason_code"] for row in records(client, cid, view).values()} == {"missing_direction"}


def test_n2_a_row_without_a_clock_is_never_where_a_proof_starts(client, make_case):
    """Newest first. Readable: 1000 → 900 can only be read backwards (09:30 is
    later than 09:20), so the run is reversed: 09:30 in 100, 09:20 out 100, the
    first-posted 09:20 row unproved. With the 09:30 date unreadable that row is
    pending: compared as ±100 with no clock, its link closes both ways, the
    other link does too, and nothing is proved (not the opposite order)."""
    rows = [("2026-07-03 09:30:00", "SYN-A", "100.00", "1000.00"), ("2026-07-03 09:20:00", "SYN-B", "100.00", "900.00"),
            ("2026-07-03 09:20:00", "SYN-C", "100.00", "1000.00")]
    cid = make_case("Synthetic readable clocks")
    imported(client, cid, unflagged(rows))
    assert sorted((row["payer_account"], row["payee_account"], row["amount"]) for row in observations(client, cid)) == [
        (OWN, "SYN-B", "100.00"), ("SYN-A", OWN, "100.00")]
    cid = make_case("Synthetic unreadable clock")
    view, _ = imported(client, cid, unflagged([("not-a-date", *rows[0][1:]), *rows[1:]]))
    assert observations(client, cid) == []
    found = records(client, cid, view)
    assert [found[row]["reason_code"] for row in (3, 4)] == ["missing_direction"] * 2


def test_n2_a_pending_row_of_another_account_proves_nothing_here(client, make_case):
    """FICT-A 1000 → 900 is out 100 (in 100 would need 09:20 before 09:00).
    FICT-B's row (unreadable date, so pending before it is interpreted) holds
    800: it belongs to FICT-B's own stream; read in FICT-A's it would make the
    900 an inflow of 100."""
    header = "交易时间,本方账号,对方账号,对方户名,交易金额,余额,币种\n"
    content = (header + "2026-07-03 09:00:00,FICT-A,SYN-X,李四,100.00,1000.00,CNY\n"
               "not-a-date,FICT-B,SYN-Y,李四,30.00,800.00,CNY\n"
               "2026-07-03 09:20:00,FICT-A,SYN-Z,李四,100.00,900.00,CNY\n").encode()
    cid = make_case("Synthetic cross-account pending row")
    view, _ = imported(client, cid, content)
    assert [(row["payer_account"], row["payee_account"], row["amount"]) for row in observations(client, cid)] == [
        ("FICT-A", "SYN-Z", "100.00")]
    found = records(client, cid, view)
    assert found[2]["reason_code"] == "missing_direction" and found[3]["disposition"] != "imported"
    # The pending rows' stored facts travel in a package; analysis there reads the same.
    from app import case_packages, event_resolution
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    [flow] = observations(client, restored)
    assert (flow["payer_account"], flow["payee_account"], flow["amount"]) == ("FICT-A", "SYN-Z", "100.00")
    assert event_resolution.ledger_metadata(restored, [int(flow["id"])])[flow["id"]]["chain_break"] is False


def test_mid2_the_chain_cache_keeps_the_current_revision_only(client, make_case):
    from app import balance_chain, db
    cid = make_case("Synthetic cache revisions")
    _, flows = imported(client, cid, statement(LEDGER))
    ids = [int(row["id"]) for row in flows.values()]

    def revisions():
        return {key[2] for key in balance_chain._CACHE if key[0][0] == str(db.DB_PATH) and key[1] == cid}

    balance_chain.ledger_evidence(cid, ids)
    first = db.q_raw("select revision from analysis_state where case_id=?", [cid])[0]["revision"]
    assert revisions() == {first}
    imported(client, cid, statement([("2026-03-02 09:00:00", "SYN-EXT9", "收", "1.00", "1.00")]),
             filename="synthetic-later.csv")
    balance_chain.ledger_evidence(cid, ids)
    second = db.q_raw("select revision from analysis_state where case_id=?", [cid])[0]["revision"]
    assert second != first and revisions() == {second}


def test_the_chain_cache_never_answers_for_another_database(client, make_case, tmp_path, monkeypatch):
    """Review of 7d7da5a: a second database restarts case ids and flow ids,
    and one restored from a copy of the first carries its analysis revision
    too; the chain facts read in the first never answer for it. The first
    ledger closes (post-book balances); the second's balances never move, so
    none of its rows is a post-book balance."""
    from app import db, event_resolution
    revisions = []

    def analysed(rows):
        cid = make_case("Synthetic database identity")
        _, flows = imported(client, cid, statement(rows))
        ids = sorted(int(row["id"]) for row in flows.values())
        if revisions:
            # As a copy restored elsewhere: the first database's revision.
            db.x("update analysis_state set revision=? where case_id=?", [revisions[0], cid])
        revision = db.q_raw("select revision from analysis_state where case_id=?", [cid])[0]["revision"]
        revisions.append(revision)
        kinds = {item["balance_kind"] for item in event_resolution.ledger_metadata(cid, ids).values()}
        return (cid, ids, revision), kinds

    first, closed = analysed(LEDGER)
    with db._lock:
        db._con.close()
        db._con = None
        data_dir = tmp_path / "second-data"
        data_dir.mkdir()
        monkeypatch.setattr(db, "DATA_DIR", data_dir)
        monkeypatch.setattr(db, "DB_PATH", data_dir / "fund.duckdb")
        db.con()
    second, still = analysed([(stamp, other, way, amount, "999.00") for stamp, other, way, amount, _ in LEDGER])
    assert first == second  # the same case id, flow ids and revision
    assert "post_book" in closed and "post_book" not in still


def cancelled_pair(after_direction, back="100.00", after="95.00", last="93.00"):
    """32-column feedback archive: 100 (witness, out 1), a cancelled original
    (out 10 → 90) and its reversal (冲正 → ``back``), then ``after`` and ``last``."""
    from test_table_cancellations import source, transaction
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00",
                           "交易流水号": "SYN-PAIR1"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "交易余额": back,
                           "摘要说明": "冲正", "交易流水号": "SYN-PAIR1"}),
            transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "5.00", "交易余额": after,
                           "收付标志": after_direction, "交易流水号": "SYN-AFTER1"}),
            transaction(**{"交易时间": "2026-01-01 10:04:00", "交易金额": "2.00", "交易余额": last,
                           "交易流水号": "SYN-LAST1"})]
    return source(rows)[1]


def test_a_row_after_a_pair_that_restored_the_balance_moves_as_both_its_balances_say(client, make_case):
    # The reversal puts the balance back to 100; 100 - 5 = 95 and the next row goes on from 95. The whole
    # ledger rebuilt from its balances has one place and one way for the row (coordinator ruling 2026-12-25).
    cid = make_case("Synthetic cancelled pair at import")
    view, _ = imported(client, cid, cancelled_pair(""), filename="synthetic.zip")
    found = records(client, cid, view)
    assert [found[row]["disposition"] for row in (3, 4)] == ["cancelled", "cancelled"]  # still shown
    assert (found[5]["disposition"], found[5]["reason_code"]) == ("imported", "transaction_valid")
    assert found[5]["details"]["direction_basis"] == "source_running_balance"
    assert "amount_sign_question" not in found[5]["details"]
    value = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert value["amount_totals"] == [{"currency": "CNY", "amount": "8.00"}]  # 1.00 + 5.00 + 2.00


@pytest.mark.parametrize("balances", [
    ("97.00", "92.00", "90.00"),  # the reversal does not restore 100, though the row closes with it
    ("99.00", "95.00", "93.00"),  # nor here, and the row does not close with it either
    ("90.00", "85.00", "83.00"),  # the reversal moved no balance
    ("", "95.00", "93.00"),  # its balance is not written
    ("100.00", "95.00", "80.00"),  # restored, but the row after does not go on from 95: one end only
])
def test_a_pair_that_does_not_restore_the_balance_or_one_end_alone_proves_no_direction(client, make_case, balances):
    cid = make_case("Synthetic pair that breaks the chain")
    view, _ = imported(client, cid, cancelled_pair("", *balances), filename="synthetic.zip")
    found = records(client, cid, view)
    assert (found[5]["disposition"], found[5]["reason_code"]) == ("unresolved", "missing_direction")
    assert found[5]["details"]["amount_sign_question"]


def test_a_cancelled_pair_breaks_the_chain_in_place_at_analysis(client, make_case):
    from app import event_resolution
    cid = make_case("Synthetic cancelled pair at analysis")
    imported(client, cid, cancelled_pair("出"), filename="synthetic.zip")
    flows = {(row["trade_no"], row["amount"]): row for row in observations(client, cid)}
    metadata = event_resolution.ledger_metadata(cid, [int(row["id"]) for row in flows.values()])
    kind = {key: metadata.get(row["id"], {}).get("balance_kind", "unknown") for key, row in flows.items()}
    # The witness has no neighbour left to close with; 95 → 93 closes after the break.
    assert kind == {("SYN-WITNESS1", "1.00"): "unknown", ("SYN-PAIR1", "10.00"): "unknown",
                    ("SYN-PAIR1", "-10.00"): "unknown", ("SYN-AFTER1", "5.00"): "post_book",
                    ("SYN-LAST1", "2.00"): "post_book"}
    assert metadata[flows[("SYN-AFTER1", "5.00")]["id"]]["chain_break"] is True
    value = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert value["amount_totals"] == [{"currency": "CNY", "amount": "8.00"}]


def test_a_pending_rows_stored_facts_are_the_same_in_both_passes(client, make_case):
    """100.005 between 1000.00 and 1100.02 closes as neither cent value and
    stays pending; a later 7.005 the chain settles (+7.01) starts a second
    pass, after which that row still shows the same facts (100.00, 1100.02)."""
    rows = [("2026-07-11 09:00:00", "SYN-A", "收", "50.00", "1000.00"),
            ("2026-07-11 09:10:00", "SYN-B", "收", "100.005", "1100.02"),
            ("2026-07-11 09:20:00", "SYN-C", "付", "10.00", "1090.02")]
    stored = []
    for extra in ([], [("2026-07-11 09:30:00", "SYN-D", "收", "7.005", "1097.03")]):
        cid = make_case(f"Synthetic pending facts {len(extra)}")
        view, _ = imported(client, cid, statement(rows + extra))
        found = records(client, cid, view)
        assert found[3]["disposition"] == "unresolved"
        stored.append(json.loads(found[3]["details"]["balance_chain_row"]))
    assert stored[0] == stored[1]
    assert (stored[0]["amount"], stored[0]["balance"]) == ("100.00", "1100.02")


@pytest.mark.parametrize("other", [{}, {"交易金额": "不详"}])
def test_a_reversal_of_another_account_breaks_only_its_own(client, make_case, other):
    """SYN-OTHER's reversal (no balance written) sits between SYN-OWN's 100.00
    and 95.00: counted by its sign, its original unknown, or held for an amount
    nobody can read, it leaves SYN-OWN's 5.00 settled as out 5.00, with no break
    at analysis."""
    from app import event_resolution
    from test_table_cancellations import source, transaction
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易账号": "SYN-OTHER", "交易金额": "-10.00",
                           "交易余额": "", "摘要说明": "冲正", "交易流水号": "SYN-X1", **other}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "5.00", "交易余额": "95.00",
                           "收付标志": "", "交易流水号": "SYN-AFTER1"})]
    cid = make_case("Synthetic reversal of another account")
    view, _ = imported(client, cid, source(rows)[0])
    found = records(client, cid, view)
    assert found[3]["disposition"] == ("unresolved" if other else "imported") and found[4]["disposition"] == "imported"
    if not other:
        assert found[3]["details"]["reversal_note"] == "冲正行，原交易未定" and "possible_reversal_pair" in found[3]["details"]
    flows = {row["trade_no"]: row for row in observations(client, cid)}
    assert flows["SYN-AFTER1"]["amount"] == "5.00" and flows["SYN-AFTER1"]["payer_account"] == "SYN-OWN"
    metadata = event_resolution.ledger_metadata(cid, [int(flows["SYN-AFTER1"]["id"])])
    assert metadata[flows["SYN-AFTER1"]["id"]]["chain_break"] is False
