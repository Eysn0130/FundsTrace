"""A time playback reads its window once and counts each frame in memory (app/canvas_playback.py).

Every frame must equal the same moment read from the database (playback_frames), whatever the records are:
both ledgers of a payment, three records of one, one-sided records, dates without a time of day, other clocks,
several currencies, amounts nobody can read. Those readings are held to an independent sum of the rows by
test_canvas_money_reference and to figures worked by hand by test_time_playback_*.
"""
from decimal import Decimal
import random

import pytest

import playback_frames
from app import account_identity, canvas_playback, main, posting_days
from test_canvas_investigation import seed as insert
from test_canvas_money_reference import effective, generate, track
from test_cross_source_support import register
from test_same_side_split_edges import KEPT, _build, _judge
from test_time_playback_date_only import source_postings


def opened(client, case_id, **window):
    response = client.post("/api/canvas/investigation/playback", json={"case_id": case_id, "include_undated": False, **window})
    assert response.status_code == 200, response.text
    return response.json()


def frame(client, case_id, until, **more):
    response = client.post("/api/canvas/investigation/frame", json={"case_id": case_id, "include_undated": False, "until": until, **more})
    assert response.status_code == 200, response.text
    return response.json()


def assert_playback(client, case_id, *, only=None, rng=None, **window):
    """Its points are the window's own, and its frames equal the moments read one by one; returns those frames."""
    body = {"case_id": case_id, "include_undated": False, **window}
    start, whole = opened(client, case_id, **window), playback_frames.read(client, body).json()
    assert [point["time"] for point in start["timeline"]] == [point["time"] for point in whole["timeline"]]
    assert (start["funds"], start["undrawn"], start["analysis_revision"]) == (whole["funds"], whole["undrawn"], whole["analysis_revision"])
    points = [point["time"] for point in start["timeline"]]
    if only and len(points) > only:
        # Forward, then back: a frame does not depend on the one before it.
        points = [*sorted(rng.sample(points[:-1], only - 1)), points[-1]]
        points.append(points[0])
    shown = []
    for point in points:
        moment = playback_frames.read(client, {**body, "until": point}).json()
        shown.append(moment)
        if rng is not None and moment["edges"] and len(shown) % 2:
            kept = rng.sample(moment["edges"], (len(moment["edges"]) + 1) // 2)
            playback_frames.view(client, {**body, "until": point, "visible_accounts": sorted(
                {edge[side] for edge in kept for side in ("source", "target")} | {moment["nodes"][0]["account"]}),
                "visible_edges": [{"source": edge["source"], "target": edge["target"]} for edge in kept]})
    return shown


@pytest.fixture(autouse=True)
def counted_in_memory(monkeypatch):
    """No frame here may fall back to the database: that would compare a reading with itself."""
    answers = []
    monkeypatch.setattr(canvas_playback, "frame", lambda *args, _frame=canvas_playback.frame: answers.append(_frame(*args)) or answers[-1])
    yield answers
    assert None not in answers


@pytest.mark.parametrize("seed,proof,product", [(11, True, True), (12, False, False), (13, True, False)])
def test_every_frame_of_a_mixed_canvas_equals_that_moment_read_from_the_database(
        client, database, make_case, monkeypatch, seed, proof, product):
    if product:
        monkeypatch.setattr(main.decisions, "product_cards", lambda state: True)  # adds what the source journals say
    rng, files = generate(seed, proof=proof, size=20)
    case_id = make_case(f"SYN playback {seed}")
    for name, content in files:
        head, *lines = content.decode().splitlines()
        # Some records state only their date.
        lines = [line[:10] + line[19:] if rng.random() < .2 else line for line in lines]
        register(client, case_id, (name, ("\n".join([head, *lines]) + "\n").encode()))
    flows = effective(database, case_id)
    track(database, case_id, flows if seed != 13 else rng.sample(flows, len(flows) * 2 // 3))
    frames = assert_playback(client, case_id, only=4, rng=rng)
    assert any(node.get("terminal_subtotals") for node in frames[-2]["nodes"])
    # A window from noon to noon of days with a record that states no time: each frame lists it apart.
    days = [point["time"][:10] for point in opened(client, case_id)["timeline"] if point["time"].endswith("23:59:59.999999")]
    window = {"start": days[0] + " 12:00:00", **({"end": days[-1] + " 12:00:00"} if len(days) > 1 else {})}
    for moment in assert_playback(client, case_id, only=3, rng=rng, **window):
        assert moment["summary"]["time_of_day_unknown"]["dates"][0] == days[0]


@pytest.mark.parametrize("kept", sorted(KEPT))
def test_a_payment_of_three_records_moves_with_the_records_a_point_has_reached(client, make_case, kept):
    """Which record stands for the payment, and so which relation counts it, changes from frame to frame."""
    case_id = _build(client, make_case, "EPQC", "playback", kept)
    before = assert_playback(client, case_id, rng=random.Random(1))
    _judge(client, case_id, "same")
    after = assert_playback(client, case_id, rng=random.Random(1))
    assert [moment["transaction_count"] for moment in before][-1] > after[-1]["transaction_count"]
    assert any(edge.get("counted_elsewhere") for edge in after[-1]["edges"])


def test_a_subtotal_keeps_the_mark_of_the_undecided_step_that_stands_on_it(client, database, make_case):
    """Two one-sided records judged one payment, the later one its cash record: a frame between them shows the
    earlier alone, on another line. Its undecided trace marks that line, also when it became undecided during playback."""
    case_id = make_case("SYN playback mark")
    nobody = {"payee_account": "", "payee_name": ""}
    kept, other = insert(database, case_id, [{"trade_time": "2026-01-01 11:00:00", "channel": "取现", **nobody},
                                             {"trade_time": "2026-01-01 10:00:00", **nobody}])
    database.x("insert into same_side_folds select ?,unnest(?::bigint[]),?", [case_id, [kept, other], kept])

    def lines(until):
        moment = playback_frames.read(client, {"case_id": case_id, "include_undated": False, "until": until}).json()
        return [(line["label"], line["cnt"], line.get("trace_anchors")) for line in moment["nodes"][0]["terminal_subtotals"]]
    opened(client, case_id)
    assert lines("2026-01-01 10:00:00") == [("无对手方支出", 1, None)]
    # The case's revision and the canvas's records stay as they are.
    database.x("""insert into trace_pending(case_id,canvas_id,anchor_id,direction,reason,candidate_ids)
        values (?,0,?,'source','SYN','[]')""", [case_id, other])
    assert lines("2026-01-01 10:00:00") == [("无对手方支出", 1, [str(other)])]
    assert lines("2026-01-01 11:00:00") == [("取现", 1, None)]
    database.x("delete from trace_pending where case_id=?", [case_id])
    assert lines("2026-01-01 10:00:00") == [("无对手方支出", 1, None)]


def test_a_subtotal_names_the_open_pair_records_a_frame_has_reached(client, make_case):
    from test_mirror_recheck_fixes import track_all
    from test_mirror_same_number import AFTER, BEFORE, GOT, PAID, SPENT, _case
    from test_mirror_unnamed_pending import _blank, _waiting
    case_id = _case(client, make_case, [BEFORE, _blank(PAID), AFTER], [_blank(GOT, **{"_0": GOT[0][:-2] + "50"}), SPENT])
    track_all(client, case_id)
    opened(client, case_id)
    # playback_frames compares the frame with the window read from the database.
    counts = [len(_waiting(playback_frames.read(client, {"case_id": case_id, "include_undated": False, "until": until}).json()["nodes"]))
              for until in (BEFORE[0], PAID[0], GOT[0][:-2] + "50")]
    assert counts == [0, 1, 2]


def test_a_relation_waits_for_a_comparable_clock_once_both_records_are_reached(client, database, make_case):
    """Two records of one reference on two relations: the second changes what the first relation says of its own."""
    case_id = make_case("SYN playback reference")
    ids = insert(database, case_id, [{}, {"trade_time": "2026-01-01 11:00:00", "payee_account": "SYN-C"}])
    for flow_id in ids:
        database.x("insert into event_members values (?,?,null,'unknown','time_basis_incomparable',null)", [case_id, flow_id])
        database.x("""insert into event_observation_cache(case_id,source_id,record_no,reference_key,flow_id,effective,payer_account,
                payee_account,self_account,currency,amount,trade_time,source_typed,typed_accounts,evidence)
            values (?,'SYN',?,'SYN-R',?,true,'','','','CNY',1,null,true,true,'')""", [case_id, flow_id, flow_id])
    first, last = assert_playback(client, case_id, rng=random.Random(6))
    assert [[edge.get("time_basis_pending") for edge in moment["edges"]] for moment in (first, last)] == [[None], [True, True]]


def test_clocks_currencies_and_amounts_that_cannot_be_added_stay_apart(client, database, make_case):
    case_id = make_case("SYN playback clocks")
    nobody = {"payee_account": "", "payee_name": ""}
    insert(database, case_id, [
        {}, {"trade_time": "2026-01-01 10:00:00.120000", "amount": None}, {"trade_time": "2026-01-01 11:00:00", "currency": "点"},
        {"trade_time": "2026-01-01 11:00:00", "currency": "USD", "payee_account": "SYN-C"},
        {"trade_time": "2026-01-02 09:00:00", "currency": None, "payee_account": "SYN-A"},
        {"trade_time": "2026-01-02 10:00:00", "summary": "取现", **nobody}, {"trade_time": "2026-01-02 10:00:01", "amount": None, **nobody},
        {"trade_time": None}, {"trade_time": "2026-01-03 00:00:00", "payee_account": "", "payee_name": "外一"},
        # One zoned record of a name-only party: in the window's sum, in no frame.
        {"trade_time": "2026-01-02 08:00:00", "trade_time_utc": "2026-01-02 00:00:00", "payee_account": "", "payee_name": "外二"},
        {"trade_time": "2026-01-02 12:00:00", "payer_account": "", "payee_account": "", "payer_name": "", "payee_name": "", "amount": None}])
    assert opened(client, case_id)["summary"]["other_clock_count"] == 1
    frames = assert_playback(client, case_id, rng=random.Random(2))
    assert len(frames) == 8
    assert_playback(client, case_id, only=3, rng=random.Random(3), include_undated=True)
    zoned = make_case("SYN playback zones")
    insert(database, zoned, [{"trade_time": f"2026-01-0{day} 08:00:00", "trade_time_utc": f"2026-01-0{day} 0{hour}:00:00.5"}
                             for day, hour in ((3, 1), (2, 3), (2, 2))])
    [first, *_] = assert_playback(client, zoned, rng=random.Random(4), start="2026-01-02 00:00:00")
    assert first["edges"][0]["tmin"].endswith("Z")
    # A point on the other clock is refused by both.
    assert playback_frames.read(client, {"case_id": zoned, "until": "2026-01-03 00:00:00"}).status_code == 422
    # The record that stands for a payment states no time, its other one does: only an undated reading holds both.
    undated = make_case("SYN playback undated")
    kept, other = insert(database, undated, [{"trade_time": None}, {}])
    database.x("insert into same_side_folds select ?,unnest(?::bigint[]),?", [undated, [kept, other], kept])
    moment = playback_frames.read(client, {"case_id": undated, "until": "2026-01-01 10:00:00"}).json()
    assert (moment["transaction_count"], moment["funds"]["observation_count"]) == (1, 2)
    mixed = make_case("SYN playback mixed clocks")
    insert(database, mixed, [{}, {"trade_time_utc": "2026-01-01 02:00:00"}])
    assert (opened(client, mixed)["summary"]["time_basis"], opened(client, mixed)["timeline"]) == ("mixed", [])


@pytest.mark.usefixtures("former_amount_sign_reading")  # Source observations of negatives (cases before 2026-12-04).
def test_source_postings_join_a_filtered_frame_as_they_join_the_filtered_canvas(client, make_case):
    case_id = source_postings(client, make_case, timed=2)
    [moment, *_] = assert_playback(client, case_id, rng=random.Random(5))
    assert moment["summary"]["time_of_day_unknown"]["source_ledger_count"] == 1
    body = {"case_id": case_id, "include_undated": False, "until": "2037-02-03 10:00:02", "visible_accounts": ["000A", "000B"],
            "visible_edges": [{"source": "000A", "target": "000B"}, {"source": "000B", "target": "000A"}]}
    assert playback_frames.view(client, body).json()["source_ledger"]["count"] == 2


def test_a_filter_that_leaves_nothing_comparable_is_answered_as_the_canvas_answers_it(client, database, make_case, counted_in_memory):
    case_id = make_case("SYN playback filter")
    nobody = {"payer_account": "", "payee_account": "", "payer_name": "", "payee_name": ""}
    insert(database, case_id, [{"trade_time_utc": "2026-01-01 02:00:00"}, {"payee_account": "", "payee_name": "外一"}])
    body = {"case_id": case_id, "start": "2026-01-01T00:00:00Z", "until": "2026-01-02T00:00:00Z", "visible_edges": []}
    leaf, = [node["account"] for node in client.get("/api/graph", params={"case_id": case_id}).json()["nodes"] if node.get("name_leaf")]
    assert playback_frames.view(client, {**body, "visible_accounts": [leaf]}).status_code == 422
    assert playback_frames.view(client, {**body, "visible_accounts": ["SYN-A", "SYN-B"], "visible_edges": [
        {"source": "SYN-A", "target": "SYN-B"}]}).json()["transaction_count"] == 1
    assert counted_in_memory[0] is None and counted_in_memory[1]
    counted_in_memory.clear()
    # A record without an account and without a time of day waits for its day's end, filtered or not.
    case_id = make_case("SYN playback undrawn")
    insert(database, case_id, [{}, {"trade_time": "2026-01-01 00:00:00", **nobody}])
    body = {"case_id": case_id, "until": "2026-01-01 10:00:00"}
    assert playback_frames.read(client, body).json()["undrawn"]["count"] == 0
    assert playback_frames.view(client, {**body, "visible_accounts": ["SYN-A"], "visible_edges": []}).json()["undrawn"]["count"] == 0


def test_a_change_to_the_case_or_the_canvas_retires_what_a_playback_has_read(client, database, make_case):
    case_id = make_case("SYN playback changes")
    ids = insert(database, case_id, [{}, {"trade_time": "2026-01-01 11:00:00"}, {"trade_time": "2026-01-01 12:00:00"}])
    end = opened(client, case_id)["timeline"][-1]["time"]
    assert frame(client, case_id, end)["transaction_count"] == 3
    assert client.request("DELETE", "/api/track", json={"case_id": case_id, "flow_ids": ids[1:2]}).status_code == 200
    assert frame(client, case_id, end)["transaction_count"] == 2
    # The other canvas and another window have their own.
    insert(database, case_id, [{"trade_time": "2026-01-01 11:30:00"}], canvas_id=7)
    assert_playback(client, case_id, start="2026-01-01 11:00:00")
    assert any(key[0] == case_id for key in canvas_playback._open)
    assert client.delete(f"/api/cases/{case_id}").status_code == 200
    assert not any(key[0] == case_id for key in canvas_playback._open)


def test_a_frame_draws_nothing_again_and_counts_only_what_its_point_changed(client, database, make_case, monkeypatch):
    case_id = make_case("SYN playback steps")
    insert(database, case_id, [{"payer_account": f"SYN-{index % 7}", "payee_account": f"SYN-{index % 5 + 10}", "self_account": "",
                                "trade_time": f"2026-01-01 10:{index:02}:00"} for index in range(40)])
    points = [point["time"] for point in opened(client, case_id)["timeline"]]
    whole = frame(client, case_id, points[-2])
    counted = []
    for name in ("_account", "_relation"):
        monkeypatch.setattr(canvas_playback._View, name, lambda self, key, *args, _count=getattr(canvas_playback._View, name): (
            counted.append(key), _count(self, key, *args))[1])
    monkeypatch.setattr(main, "_graph", lambda *args, **options: pytest.fail("a frame was drawn"))
    after = frame(client, case_id, points[-1])
    assert sorted(map(str, counted)) == sorted(map(str, ["SYN-4", "SYN-14", ("SYN-4", "SYN-14")]))
    assert after["transaction_count"] == whole["transaction_count"] + 1 == 40


def test_a_window_counted_differently_from_its_drawing_is_read_frame_by_frame(client, database, make_case, monkeypatch, counted_in_memory):
    case_id = make_case("SYN playback fallback")
    insert(database, case_id, [{}, {"trade_time": "2026-01-01 11:00:00", "amount": Decimal("0.20")}])
    monkeypatch.setattr(canvas_playback._Tally, "add", lambda *args: None)
    moment = playback_frames.read(client, {"case_id": case_id, "until": "2026-01-01 10:30:00"}).json()
    playback_frames.view(client, {"case_id": case_id, "until": "2026-01-01 10:30:00", "visible_accounts": ["SYN-A"], "visible_edges": []})
    assert moment["summary"]["amount_totals"] == [{"currency": "CNY", "amount": "0.10"}]
    assert counted_in_memory == [None, None]
    counted_in_memory.clear()


def test_a_frame_names_its_point(client, make_case):
    response = client.post("/api/canvas/investigation/frame", json={"case_id": make_case("SYN playback point")})
    assert response.status_code == 422


@pytest.mark.parametrize("named", [True, False], ids=["on a relation", "on a subtotal"])
def test_an_open_question_keeps_its_dot_in_every_frame(client, make_case, named):
    """Two files date one payment on two days and nothing says which: the day is asked, and the frame is still counted in memory."""
    from test_mirror_recheck_fixes import track_all
    from test_posting_days import ACCOUNT, CARD, DAY, _at, _book, _commit, _rows, preview
    at = _at(22, "12:00:00")
    rows = _rows([(at, Decimal("44.40"), "出"), (_at(25, "10:00:00"), Decimal("12.00"), "出")])
    case_id = make_case("SYN playback question")
    for own, late in ((CARD, 0), (ACCOUNT, 1)):
        listed = [(one + late * DAY if one == at else one, *rest) for one, *rest in rows]
        raw = _book(own, listed).decode()
        if not named:
            raw = "\n".join(line.replace("6222000000001044,虚构乙", ",") if ",44.40," in line else line for line in raw.split("\n"))
        _commit(client, case_id, preview(client, case_id, raw.encode()))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    [asked] = posting_days.questions(case_id)
    track_all(client, case_id)
    opened(client, case_id)
    found = []
    for until in ("2024-03-21 23:59:59", "2024-03-24 23:59:59"):
        moment = playback_frames.read(client, {"case_id": case_id, "include_undated": False, "until": until}).json()
        found.append([name for edge in moment["edges"] for name in edge.get("direction_question", {}).get("ids", ())] if named else
                     [name for node in moment["nodes"] for line in node.get("terminal_subtotals", ()) for name in line.get("trace_anchors", ())])
    assert found == [[], [str(asked["flow_id"])]]
