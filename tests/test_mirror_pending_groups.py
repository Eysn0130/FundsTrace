"""Pending same-pair groups (ticket P0-2; counting changed by P0-3).

Two own-ledger records of one key that the 120-second, same-day and three-day
rules did not fold are registered as a group when within 10 natural days (F35,
ruling P2; within 24 hours, or the same or adjacent date, before). The single
pairs below lie 5 days apart, past the three-day rule. Until a user
decides, every record counts as recorded (maintainer decision 2026-12-02: the
canvas shows what the records say and marks the edge); "same" folds the pairs
as light linked rows, "separate" counts every record.
"""
from app import mirror_pairs
from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import ledger, listing, stats, track_all
from package_formats import layered

# Five days after 2026-01-02 10:00:00: past the three-day rule, still pending (F35).
LATER = "2026-01-07 10:10:00"


def payer(*times, amount="100.00"):
    return ledger("payer.csv", [f"{stamp},SYN-A-0001,SYN-B-0002,借,{amount},{1000 - n}.00" for n, stamp in enumerate(times, 1)])


def payee(*times, amount="100.00"):
    return ledger("payee.csv", [f"{stamp},SYN-B-0002,SYN-A-0001,贷,{amount},{500 + n}.00" for n, stamp in enumerate(times, 1)])


def setup(client, make_case, name, payer_times, payee_times):
    cid = make_case(name)
    sources = [register(client, cid, payer(*payer_times)), register(client, cid, payee(*payee_times))]
    return cid, sources


def upper(client, cid):
    count, totals, folded = stats(client, cid)
    return count["upper"], totals[0]["amount"], folded


def pending(client, cid):
    track_all(client, cid)
    return client.get("/api/graph", params={"case_id": cid}).json()


def decide(client, cid, group, verdict, revision=None):
    revision = revision or client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    return client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": verdict,
        "analysis_revision": revision})


def refused_whole_same(response):
    """A whole-group "same" whose suggested pairs leave a member unpaired: 409, name pairs instead."""
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "mirror_pair_scope_required"


def confirm_local_pair(client, cid, ids):
    """Check both observations are counted before the user links them."""
    left, right = map(str, ids)
    by_id = {str(r["id"]): r for r in listing(client, cid)["items"]}
    assert left != right and all(by_id[key]["mirror_role"] is None for key in (left, right))
    name_pairs(client, cid, [{"kept": left, "folded": right}])


def name_pairs(client, cid, pairs, verdict="same"):
    """Answer the given (kept, folded) pairs one by one (scope "pair"), as the
    modal's pair list does; each request names the group holding the pair now."""
    for pair in pairs:
        ids = {str(pair["kept"]), str(pair["folded"])}
        group = next(item for item in mirror_pairs.groups_for_rows(cid, sorted(map(int, ids))) if ids <= set(item["member_ids"]))
        payer = next(flow_id for flow_id in ids if flow_id in group["payer_ids"])
        revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
        response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
            "group_key": group["group_key"], "member_ids": [payer, *(ids - {payer})], "verdict": verdict,
            "analysis_revision": revision, "scope": "pair"})
        assert response.status_code == 200, response.text


def test_a_five_day_pair_counts_as_recorded_until_judged_and_can_be_changed(client, make_case):
    cid, _ = setup(client, make_case, "Synthetic five day pair", ["2026-01-02 10:00:00"], [LATER])
    assert upper(client, cid) == (2, "200.00", 0)
    # Pending rows are listed plainly: no light row, no link.
    assert [item["mirror_role"] for item in listing(client, cid)["items"]] == [None, None]
    graph = pending(client, cid)
    [group] = graph["mirror_pending"]
    assert (group["payer_ids"].__len__(), group["payee_ids"].__len__(), group["score_same"]) == (1, 1, 60)
    assert group["facts"]["pairs"][0]["gap_seconds"] == 5 * 86400 + 600
    assert graph["edges"][0]["cnt"] == 2 and graph["edges"][0]["total"] == "200.00"

    separate = decide(client, cid, group, "separate")
    assert separate.status_code == 200, separate.text
    assert upper(client, cid) == (2, "200.00", 0)
    assert client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"] == []
    # A repeated click carrying the old revision is refused and writes nothing.
    assert decide(client, cid, group, "separate", graph["analysis_revision"]).status_code == 409

    same = decide(client, cid, group, "same")
    assert same.status_code == 200 and same.json()["analysis_revision"] != separate.json()["analysis_revision"]
    assert upper(client, cid) == (1, "100.00", 1)
    assert sorted(item["mirror_role"] for item in listing(client, cid)["items"]) == ["folded", "kept"]
    from app import db
    assert [row["n"] for row in db.q_raw(
        "select count(*) n from mirror_decisions where case_id=?", [cid])] == [2]


def test_three_against_two_beyond_tolerance_counts_five_until_judged(client, make_case):
    cid, _ = setup(client, make_case, "Synthetic three against two",
                   ["2026-01-02 10:00:00", "2026-01-02 11:00:00", "2026-01-02 12:00:00"],
                   ["2026-01-02 10:30:00", "2026-01-02 11:30:00"])
    assert upper(client, cid) == (5, "500.00", 0)
    [group] = pending(client, cid)["mirror_pending"]
    assert (len(group["payer_ids"]), len(group["payee_ids"]), group["score_same"]) == (3, 2, 30)
    assert decide(client, cid, group, "separate").status_code == 200
    assert upper(client, cid) == (5, "500.00", 0)
    # Three payers against two payees: a whole-group "same" would let the
    # suggestion choose the unpaired payer, so the pairs are named one by one.
    [answered] = mirror_pairs.groups_for_rows(cid, [int(value) for value in group["member_ids"]])
    refused_whole_same(decide(client, cid, answered, "same"))
    assert upper(client, cid) == (5, "500.00", 0)
    name_pairs(client, cid, answered["facts"]["pairs"])
    assert upper(client, cid) == (3, "300.00", 2)


def test_a_date_only_side_registers_five_days_on(client, make_case):
    """A date-only payment and a receipt 5 days later wait (F35); the next morning folds by the three-day
    rule (test_mirror_three_day_window)."""
    cid = make_case("Synthetic date only five days on")
    register(client, cid, ledger("payer.csv", ["2026-01-01,SYN-A-0001,SYN-B-0002,借,1.00,999.00",
                                               "2026-01-03,SYN-A-0001,SYN-B-0002,借,100.00,899.00",
                                               "2026-01-06,SYN-A-0001,SYN-B-0002,借,2.00,897.00"]))
    register(client, cid, ledger("payee.csv", ["2026-01-01 08:00:00,SYN-B-0002,SYN-A-0001,贷,3.00,503.00",
                                               "2026-01-08 08:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,603.00",
                                               "2026-01-09 08:00:00,SYN-B-0002,SYN-A-0001,贷,4.00,607.00"]))
    hundred = [item for item in listing(client, cid)["items"] if item["amount"] == "100.00"]
    assert len(hundred) == 2
    groups = mirror_pairs.groups_for_rows(cid, [int(item["id"]) for item in hundred])
    assert len(groups) == 1 and groups[0]["facts"]["pairs"][0]["gap_seconds"] is None
    assert groups[0]["score_same"] == 30
    count, totals, folded = stats(client, cid)
    assert folded == 0


def _node(key, day, hour=None, basis="unqualified"):
    from datetime import datetime
    stamp = datetime(2026, 1, day, hour or 0)
    return {"id": key, "trade_time": stamp, "trade_time_utc": stamp if basis == "utc" else None, "basis": basis}


def test_maximum_matching_across_mixed_bases_and_date_precision_is_not_greedy():
    # P1 (wall clock) reaches Q1 (same basis, 1 h later) and the date-only Q2
    # (next day). P2 (UTC, 23 h after Q1's wall clock) reaches only Q1, by
    # date. The clock greedy alone matches P1-Q1 and leaves P2; the augmenting
    # pass must reach the maximum 2.
    payers = [_node(1, 2, 10), _node(2, 3, 10, basis="utc")]
    payees = [_node(3, 2, 11), _node(4, 3)]
    assert len(mirror_pairs._matching(payers, payees, dated={4})) == 2


def test_a_long_daily_chain_registers_quickly_and_counts_by_the_least_number():
    import time
    from datetime import datetime, timedelta
    payers = [{"id": n, "trade_time": datetime(2026, 1, 1, 9) + timedelta(days=n), "trade_time_utc": None,
               "basis": "unqualified"} for n in range(3000)]
    payees = [{"id": 10000 + n, "trade_time": datetime(2026, 1, 1, 11) + timedelta(days=n), "trade_time_utc": None,
               "basis": "unqualified"} for n in range(3000)]
    start = time.perf_counter()
    groups = mirror_pairs._components(payers, payees, set())
    matching = mirror_pairs._matching(payers, payees, set())
    assert time.perf_counter() - start < 5
    assert len(matching) == 3000
    assert sum(len(left) + len(right) for left, right in groups) == 6000


def test_imbalanced_groups_across_bases_or_dates_reach_the_maximum_matching():
    # Every day has more payers than payees and every same-day pair is adjacent
    # (different time bases, or a date-only side), so each payee can take a
    # payer of its own day: the maximum matching is the payee count. A bounded
    # search stopped far short of it and counted hundreds of records too many.
    import time
    from datetime import datetime, timedelta
    day = datetime(2026, 1, 1)
    mixed_payers = [{"id": n, "trade_time": day + timedelta(days=n // 2, hours=8 + 6 * (n % 2)),
                     "trade_time_utc": None, "basis": "unqualified"} for n in range(3000)]
    mixed_payees = [{"id": 10000 + n, "trade_time": day + timedelta(days=n, hours=10),
                     "trade_time_utc": day + timedelta(days=n, hours=2), "basis": "utc"} for n in range(1500)]
    timed_payers = [{"id": 20000 + n, "trade_time": day + timedelta(days=n // 3, hours=9 + n % 3),
                     "trade_time_utc": None, "basis": "unqualified"} for n in range(1200)]
    dated_payees = [{"id": 30000 + n, "trade_time": day + timedelta(days=n // 2),
                     "trade_time_utc": None, "basis": "unqualified"} for n in range(800)]
    start = time.perf_counter()
    for payers, payees, dated, expected in ((mixed_payers, mixed_payees, set(), 1500),
                                            (timed_payers, dated_payees, {row["id"] for row in dated_payees}, 800)):
        assert len(mirror_pairs._components(payers, payees, dated)) == 1
        matching = mirror_pairs._matching(payers, payees, dated)
        assert len(matching) == expected and len(set(matching.values())) == expected
    assert time.perf_counter() - start < 5


def test_withdrawing_a_side_and_adding_it_again_keeps_the_decision(client, make_case):
    """Review of b57bdd9 (low): the answer names its original rows. Withdrawn, the side's record is gone and
    the answer with it; the same bytes imported again hold that row, so the answer applies again (as the
    same-side answers do). Before, the question was open again."""
    cid, sources = setup(client, make_case, "Synthetic decision withdrawal", ["2026-01-02 10:00:00"], [LATER])
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    assert upper(client, cid)[0] == 2
    assert withdraw(client, cid, sources[1]) == 200
    assert upper(client, cid)[0] == 1
    register(client, cid, payee(LATER))
    assert upper(client, cid) == (2, "200.00", 0)
    assert pending(client, cid)["mirror_pending"] == []


def test_requests_for_another_group_or_case_are_refused(client, make_case):
    cid, _ = setup(client, make_case, "Synthetic refused decision", ["2026-01-02 10:00:00"], [LATER])
    other, _ = setup(client, make_case, "Synthetic other decision", ["2026-01-02 10:00:00"], [LATER])
    [group] = pending(client, cid)["mirror_pending"]
    revision = client.get("/api/graph", params={"case_id": other}).json()["analysis_revision"]
    response = client.post(f"/api/v1/cases/{other}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": "same", "analysis_revision": revision})
    assert response.status_code == 409
    wrong = decide(client, cid, {**group, "member_ids": group["member_ids"][:1] + ["999999"]}, "same")
    assert wrong.status_code == 409


def export_import(client, cid):
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    return package.content, restored.json()["case_id"]


def package_meta(content):
    import io, json, zipfile
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return json.loads(archive.read("meta.json")), set(archive.namelist())


def test_decisions_survive_package_round_trips_and_repeated_imports(client, make_case):
    for verdict, expected in (("separate", (2, "200.00", 0)), ("same", (1, "100.00", 1))):
        cid, _ = setup(client, make_case, f"Synthetic packaged {verdict}", ["2026-01-02 10:00:00"], [LATER])
        [group] = pending(client, cid)["mirror_pending"]
        assert decide(client, cid, group, verdict).status_code == 200
        content, restored = export_import(client, cid)
        meta, names = package_meta(content)
        assert layered(meta) == 8 and meta["base_format"] in range(2, 8)
        assert {"mirror_decisions.parquet", "mirror_decision_members.parquet"} <= names
        assert upper(client, restored) == expected
        # The same package imports again as another independent case.
        again = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", content)})
        assert again.status_code == 200 and upper(client, again.json()["case_id"]) == expected


def test_a_case_without_decisions_keeps_its_ordinary_format(client, make_case):
    cid, _ = setup(client, make_case, "Synthetic undecided package", ["2026-01-02 10:00:00"], [LATER])
    content, restored = export_import(client, cid)
    meta, names = package_meta(content)
    assert layered(meta) in range(2, 8) and "mirror" not in meta.get("layers", ())
    assert not any(name.startswith("mirror_") for name in names)
    assert upper(client, restored) == (2, "200.00", 0)


def test_a_format_eight_package_without_base_or_with_bad_references_is_refused(client, database, make_case):
    import io, json, zipfile
    cid, _ = setup(client, make_case, "Synthetic broken package", ["2026-01-02 10:00:00"], [LATER])
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    content = client.get(f"/api/cases/{cid}/export").content
    cases_before = database.q_raw("select count(*) n from cases")[0]["n"]

    def rewrite(change):
        source, target = zipfile.ZipFile(io.BytesIO(content)), io.BytesIO()
        with zipfile.ZipFile(target, "w") as archive:
            for item in source.infolist():
                data = source.read(item.filename)
                archive.writestr(item.filename, change(item.filename, data))
        from package_formats import resealed
        return resealed(target.getvalue())

    def no_base(name, data):
        if name != "meta.json":
            return data
        meta = json.loads(data)
        meta.pop("base_format")
        return json.dumps(meta).encode()

    def as_seven(name, data):
        if name != "meta.json":
            return data
        meta = json.loads(data)
        meta["format"] = meta.pop("base_format")
        return json.dumps(meta).encode()

    for broken in (rewrite(no_base), rewrite(as_seven)):
        response = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", broken)})
        assert response.status_code in (400, 422), response.text
    assert database.q_raw("select count(*) n from cases")[0]["n"] == cases_before


def test_deleting_the_case_leaves_no_group_or_decision_rows(client, database, make_case):
    from test_mirror_group_folds import TWO, _case, _groups

    cid, _ = setup(client, make_case, "Synthetic delete decisions", ["2026-01-02 10:00:00"], [LATER])
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert client.delete(f"/api/cases/{cid}").status_code == 200
    grouped = _case(client, make_case, *TWO)
    assert _groups(grouped)
    assert client.delete(f"/api/cases/{grouped}").status_code == 200
    assert database.q_raw("select count(*) n from mirror_fold_groups")[0]["n"] == 0
    for table in ("mirror_groups", "mirror_group_members", "mirror_decisions", "mirror_decision_members", "mirror_pairs"):
        assert database.q_raw(f"select count(*) n from {table} where case_id=?", [cid])[0]["n"] == 0


def test_a_sourceless_base_format_two_case_keeps_its_decision(client, database, make_case):
    from datetime import datetime
    from decimal import Decimal
    cid = make_case("Synthetic sourceless decision")
    # Five days apart: past the three-day rule (F35), so the pair waits.
    for day, minute, own in ((2, 0, "SYN-A"), (7, 10, "SYN-B")):
        database.q("""insert into flows(case_id,trade_time,payer_account,payee_account,amount,currency,self_account)
            values (?,?,?,?,?,?,?) returning id""", [cid, datetime(2026, 1, day, 10, minute), "SYN-A", "SYN-B",
                                                       Decimal("100.00"), "CNY", own])
    with database.transaction():
        mirror_pairs.rebuild(cid)
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    content, restored = export_import(client, cid)
    meta, _ = package_meta(content)
    assert (layered(meta), meta["base_format"]) == (8, 2)
    count, totals, folded = stats(client, restored)
    assert (count["upper"], folded) == (2, 0)


def test_exports_state_undecided_groups_only_when_present(client, make_case):
    import io
    import openpyxl
    cid, _ = setup(client, make_case, "Synthetic export note", ["2026-01-02 10:00:00"], [LATER])
    graph = pending(client, cid)
    revision = graph["analysis_revision"]
    note = "1 组可能为同一笔的两侧记录尚未认定，暂按原始记录分别计"

    def workbook_note():
        book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={
            "case_id": cid, "expected_revision": client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]}).content))
        return dict(list(book["统计口径"].values)[1:]).get("同笔待认定") if "统计口径" in book.sheetnames else None

    def report_text():
        current = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
        return client.post("/api/analysis/report", json={"case_id": cid, "expected_revision": current}).text

    def html_text():
        current = client.get("/api/graph", params={"case_id": cid}).json()
        snapshot = {"case_name": "Synthetic", "case_id": cid, "nodes": [], "edges": [],
                    "view": {"scope": "all", "mode": "overview", "total_nodes": 0, "total_edges": 0, "visible_nodes": 0,
                             "visible_edges": 0, "label_mode": "auto", "analysis_revision": current["analysis_revision"]}}
        return client.post("/api/export/graph.html", json=snapshot).text

    assert workbook_note() == note and note in report_text() and note in html_text()
    [group] = graph["mirror_pending"]
    assert decide(client, cid, group, "same", revision).status_code == 200
    assert workbook_note() is None and note not in report_text() and note not in html_text()


def test_a_partial_selection_of_unmatched_sides_counts_each_record(client, database, make_case):
    """Pairs are fixed case-wide (as in P0-1): two sides of different pairs count separately."""
    cid, _ = setup(client, make_case, "Synthetic partial pending selection",
                   ["2026-01-02 10:00:00", "2026-01-02 11:00:00", "2026-01-02 12:00:00"],
                   ["2026-01-02 10:30:00", "2026-01-02 11:30:00"])
    import json
    pairs = {int(pair["kept"]): int(pair["folded"]) for row in database.q_raw(
        "select facts_json from mirror_groups where case_id=? and verdict is null", [cid])
        for pair in json.loads(row["facts_json"])["pairs"]}
    items = listing(client, cid)["items"]
    payer = next(int(item["id"]) for item in items if item["self_account"] == "SYN-A-0001" and int(item["id"]) in pairs)
    other_payee = next(int(item["id"]) for item in items if item["self_account"] == "SYN-B-0002"
                       and int(item["id"]) != pairs[payer])
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [payer, other_payee]}).status_code == 200
    edge = client.get("/api/graph", params={"case_id": cid}).json()["edges"][0]
    assert (edge["cnt"], edge["total"]) == (2, "200.00")


def test_a_source_pair_inside_a_pending_group_is_not_deducted_and_counts_two_when_separate(client, make_case, monkeypatch):
    from decimal import Decimal
    from app import funds_projection
    from app.services import trial_pair_comparison
    cid, _ = setup(client, make_case, "Synthetic pending with source pair", ["2026-01-02 10:00:00"], [LATER])
    ids = sorted(int(item["id"]) for item in listing(client, cid)["items"])
    monkeypatch.setattr(trial_pair_comparison, "canvas_ledger_pairs", lambda *args, **kwargs: [
        {"flow_ids": ids, "currency": "CNY", "amount": Decimal("100.00")}])
    two = {"cnt": 2, "amount_totals": [{"currency": "CNY", "amount": "200.00"}]}
    # Pending: like its edge, the ledger summary keeps both records as recorded.
    assert funds_projection.canvas_ledger_summary(cid, set(ids), two, 2) is None
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    # "Two transfers" by the user outranks the source pairing.
    assert funds_projection.canvas_ledger_summary(cid, set(ids), two, 2) is None


def test_adding_a_repeated_original_keeps_the_decision(client, make_case):
    cid, _ = setup(client, make_case, "Synthetic repeated original", ["2026-01-02 10:00:00"], [LATER])
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    assert upper(client, cid)[0] == 2
    # The same payee file again adds a source to the existing record. The
    # verdict is about the two records, which are both still there.
    register(client, cid, payee(LATER))
    assert upper(client, cid) == (2, "200.00", 0)
    assert pending(client, cid)["mirror_pending"] == []


def test_a_zoned_base_format_seven_case_keeps_its_decision(client, make_case):
    cid, _ = setup(client, make_case, "Synthetic zoned decision",
                   ["2026-01-02T10:00:00+08:00"], ["2026-01-07T10:10:00+08:00"])
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    content, restored = export_import(client, cid)
    meta, _ = package_meta(content)
    assert (layered(meta), meta["base_format"]) == (8, 7)
    assert upper(client, restored) == (2, "200.00", 0)


def test_a_case_whose_decision_lost_its_sources_exports_without_it(client, make_case):
    cid, sources = setup(client, make_case, "Synthetic dead decision", ["2026-01-02 10:00:00"], [LATER])
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    assert withdraw(client, cid, sources[1]) == 200
    # The other side is imported anew with different bytes: no record holds the answered row.
    register(client, cid, ("payee-other.csv", payee(LATER)[1].replace(b"501.00", b"501.0")))
    content, restored = export_import(client, cid)
    meta, names = package_meta(content)
    assert layered(meta) != 8 and not any(name.startswith("mirror_") for name in names)
    assert upper(client, restored) == (2, "200.00", 0)


def test_a_decision_found_again_exports_with_its_records_now(client, make_case):
    """The same side's bytes imported again after the withdrawal (review of b57bdd9, low): the package carries
    the answer on the record holding that row now, and the restored case reads it."""
    cid, sources = setup(client, make_case, "Synthetic decision found again", ["2026-01-02 10:00:00"], [LATER])
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    assert withdraw(client, cid, sources[1]) == 200
    register(client, cid, payee(LATER))
    content, restored = export_import(client, cid)
    meta, names = package_meta(content)
    # The package carries the decision (format 8, or a later one when its sources record readings).
    assert meta["format"] >= 8 and "mirror_decisions.parquet" in names
    # From format 10 a package lists its layers: the decision travels as the mirror layer (review of 6561ebd).
    assert meta["format"] < 10 or "mirror" in meta["layers"], meta
    assert upper(client, restored) == (2, "200.00", 0) and pending(client, restored)["mirror_pending"] == []


def test_a_source_pair_reaching_outside_a_pending_group_still_deducts(client, make_case, monkeypatch):
    # Only a pair of two members of one undecided group waits for the judgment.
    from decimal import Decimal
    from app import funds_projection
    from app.services import trial_pair_comparison
    cid, _ = setup(client, make_case, "Synthetic pending with outside pair",
                   ["2026-01-02 10:00:00"], [LATER, "2026-01-20 10:00:00"])
    items = listing(client, cid)["items"]
    ids = {int(item["id"]) for item in items}
    [group] = pending(client, cid)["mirror_pending"]
    members = {int(value) for value in group["member_ids"]}
    payer = next(int(value) for value in group["payer_ids"])
    outside, = ids - members
    monkeypatch.setattr(trial_pair_comparison, "canvas_ledger_pairs", lambda *args, **kwargs: [
        {"flow_ids": [payer, outside], "currency": "CNY", "amount": Decimal("100.00")}])
    three = {"cnt": 3, "amount_totals": [{"currency": "CNY", "amount": "300.00"}]}
    assert funds_projection.canvas_ledger_summary(cid, ids, three, 3) == {
        "policy": "selected-ledger-actions-v1", "count": 2, "observation_count": 3, "folded_pairs": 1,
        "amount_totals": [{"currency": "CNY", "amount": "200.00"}]}
