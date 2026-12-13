"""Import 2+1 after a ready preview, end to end through the model runtime's stub
(loopback answer servers, no model process). Synthetic originals only."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

import pytest

from app import db
from app.services.decisions import import_agreement, import_columns, import_queue, queue as decision_queue, registry
from test_automatic_table_import import preview

model_runtime = pytest.importorskip("app.services.model_runtime")

NO_DIRECTION = ("交易时间,交易金额,标记,账号,对方\n"
                "2026-01-01 10:00:00,100.25,J,SYN-A,SYN-B\n"
                "\n"
                "2026-01-01 10:05:00,22.50,D,SYN-A,SYN-C\n"
                "2026-01-01 10:07:00,3.00,J,SYN-A,\n"
                "2026-01-01 10:09:00,4.00,D,SYN-A,SYN-D\n").encode()
COMPLETE = ("交易时间,交易金额,借贷标志,账号,户名,对方账号,对方户名,余额\n"
            "2026-01-01 10:00:00,100.25,借,SYN-A,甲,SYN-B,乙,900.00\n"
            "2026-01-01 10:05:00,22.50,贷,SYN-A,甲,SYN-C,丙,922.50\n").encode()
DIRECTION = "收支或借贷方向"
COUNTER_ACCOUNT = "对方账号或卡号"


def serve(answer, seen):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text = json.dumps(body, ensure_ascii=False)
            seen.append((self.server.server_port, text))
            choice, confidence = answer(self.server.server_port, text)
            data = json.dumps({"answers": {"choice": {"choice": choice, "confidence": confidence}},
                               "usage": {"input_tokens": 9, "output_tokens": 0}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def models(client):
    """Install a stub runtime whose first models answer by question; yields (ports, seen, set_answer)."""
    seen, rule = [], {}
    servers = [serve(lambda port, text: rule["answer"](ports.index(port), text), seen) for _ in range(3)]
    ports = [server.server_port for server in servers]
    rule["answer"] = lambda role, text: ("NONE", 0.99)
    runtime = model_runtime.StubRuntime(dict(zip(model_runtime.ROLES, (("127.0.0.1", port) for port in ports))))
    client.app.state.model_runtime = runtime
    try:
        yield seen, rule
    finally:
        import_queue.settle(client.app, 10)
        queue = getattr(client.app.state, "decision_queue", None)
        if queue is not None:
            queue.close()
            del client.app.state.decision_queue
        del client.app.state.model_runtime
        runtime.close()
        for server in servers:
            server.shutdown()


def by_field(choices):
    def answer(role, text):
        for marker, choice in choices.items():
            if marker in text:
                return choice[role] if isinstance(choice, list) else choice
        return "NONE", 0.99
    return answer


def attempts(case):
    return {row["position"].split(":", 3)[3]: (row["outcome"], row["reason"])
            for row in db.q_raw("select position, outcome, reason from model_attempts where case_id=?", [case])}


def staged(client, case, view):
    response = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions",
                          params={"revision": view["ready_evidence"]["revision"]})
    assert response.status_code != 200 or response.headers["cache-control"] == "no-store"
    return response


def test_an_open_direction_column_named_by_both_first_models_is_staged_for_confirmation(client, make_case, models):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    # Direction is missing on rows; no rule names a counterparty column. The own
    # account is decided and no row lacks the owner, so own identity is not asked.
    assert attempts(case) == {"direction": ("adopted", None), "counter_account": ("undecided", "first_abstained"),
                              "counter_name": ("undecided", "first_abstained")}
    # Only the two first models answer, each once per question, on the original values.
    assert len({port for port, _ in seen}) == 2 and len(seen) == 6
    sent = next(text for _, text in seen if DIRECTION in text)
    assert "SYN-A" in sent and "100.25" in sent and "4.00" not in sent
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert decision["field"] == "direction" and decision["column"] == 3
    assert decision["admission"] == "confirm_required" and decision["proof"] == {"kind": "none"}
    assert decision["basis"] == "model_header_choice" and decision["review"] is None
    assert decision["scope"]["preview_revision"] == view["ready_evidence"]["revision"]
    assert decision["material_counts"]["sampled_rows"] == [2, 4, 5]
    assert decision["material_counts"]["sample_rows"] == 3
    assert [first["confidence_bucket"] for first in decision["first"]] == ["0_90_0_95", "0_90_0_95"]
    assert "标记" not in json.dumps(decision, ensure_ascii=False)
    # The staged answer is not a mapping: nothing was imported.
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


def test_first_models_that_disagree_stage_nothing(client, make_case, models):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: [("C3", 0.9), ("C5", 0.9), ("C3", 0.9)]})
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["direction"] == ("undecided", "first_disagree")
    assert staged(client, case, view).json()["decisions"] == []


def test_a_rule_column_is_never_the_answer(client, make_case, models):
    _, rule = models
    # Column 4 is the own account by rule.
    rule["answer"] = by_field({DIRECTION: ("C4", 0.99)})
    case = make_case()
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["direction"] == ("undecided", "column_already_decided")


def test_a_complete_preview_asks_nothing(client, make_case, models):
    seen, _ = models
    case = make_case()
    preview(client, case, COMPLETE)
    assert import_queue.settle(client.app, 10)
    assert seen == [] and attempts(case) == {}


def test_a_new_preview_makes_the_old_answer_unreadable(client, make_case, models):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    case = make_case()
    first = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    asked = len(seen)
    # The user maps by hand: the new preview is not asked about and the old answer goes.
    response = client.post(f"/api/v1/cases/{case}/imports/{first['import_id']}/preview",
                           json={"mode": first["mode"], "mapping": {**first["mapping"], "direction": "标记"}})
    second = response.raise_for_status().json()
    assert import_queue.settle(client.app, 10)
    assert staged(client, case, first).status_code == 409
    assert len(seen) == asked
    assert db.q_raw("select count(*) as n from import_column_decisions where case_id=?", [case])[0]["n"] == 0
    if second.get("ready_evidence"):
        assert staged(client, case, second).json()["decisions"] == []


def test_the_mapping_cell_asks_again_first(client, make_case, models):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    body = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv", "header_row": 1}
    # Settled for this preview: not asked again.
    assert client.post(url, json={**body, "field": "direction"}).raise_for_status().json() == {"queued": False}
    assert client.post(url, json={**body, "field": "self_account"}).status_code == 404
    assert client.post(url, json={**body, "revision": "0" * 32, "field": "direction"}).status_code == 409


def test_a_failed_question_is_asked_again_only_from_the_mapping_cell(client, make_case, models, monkeypatch):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    real = import_columns.answer
    calls = []

    def flaky(provider, asked):
        calls.append(asked.field)
        if len(calls) == 1:
            raise RuntimeError("synthetic")
        return real(provider, asked)

    monkeypatch.setattr(import_columns, "answer", flaky)
    case = make_case()
    view = preview(client, case, NO_DIRECTION.replace(b",\xe5\xaf\xb9\xe6\x96\xb9", b",\xe5\xaf\xb9\xe6\x96\xb9\xe6\x88\xb7\xe5\x90\x8d"))
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["direction"] == ("failed", "decision_error")
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    body = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv", "header_row": 1}
    assert client.post(url, json={**body, "field": "direction"}).json() == {"queued": True}
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["direction"] == ("adopted", None)


def test_without_a_runtime_nothing_is_asked(client, make_case):
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert getattr(client.app.state, "decision_queue", None) is None
    assert db.q_raw("select count(*) as n from model_attempts where case_id=?", [case])[0]["n"] == 0
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    assert client.post(url, json={"revision": view["ready_evidence"]["revision"], "member_path": "table.csv",
                                  "header_row": 1, "field": "direction"}).status_code == 404


def test_deleting_the_case_removes_staged_answers(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    case = make_case()
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert db.q_raw("select count(*) as n from import_column_decisions where case_id=?", [case])[0]["n"] == 1
    client.delete(f"/api/cases/{case}").raise_for_status()
    assert db.q_raw("select count(*) as n from import_column_decisions where case_id=?", [case])[0]["n"] == 0


def test_tied_rule_candidates_leave_the_column_and_the_field_open():
    summary = {"mapping_evidence": [
        {"field": "trade_time", "column_index": "1", "candidate_count": "1", "member_path": "t", "header_row": "1"},
        {"field": "amount", "column_index": "2", "candidate_count": 1, "member_path": "t", "header_row": "1"},
        {"field": "counter_account", "column_index": "4", "candidate_count": "2", "member_path": "t", "header_row": "1"},
        {"field": "counter_account", "column_index": "5", "candidate_count": "2", "member_path": "t", "header_row": "1"},
        {"field": "payer_name", "column_index": "6", "candidate_count": "1", "member_path": "t", "header_row": "1"},
    ]}
    unique = import_queue._unique_fields(summary)[("t", 1)]
    assert unique == {1: ["trade_time"], 2: ["amount"], 6: ["payer_name"]}
    assert import_queue._open_fields(unique, set()) == ["counter_account"]
    # A payer or payee column gives the direction; own identity is asked where rows lack it.
    assert import_queue._open_fields(unique, {"missing_direction", "missing_identity"}) == [
        "self_account", "counter_account", "self_name"]
    # Not a ledger region: nothing is asked.
    assert import_queue._open_fields({1: ["reported_account"]}, {"missing_identity"}) == []


def test_row_reasons_belong_to_their_own_region():
    regions = {("t", 1): None, ("t", 10): None}
    summary = {"unresolved_examples": [{"member_path": "t", "source_row": 12, "reason_code": "missing_direction"}],
               "reason_counts": {"missing_direction": 1, "missing_identity": 4}}
    assert import_queue._region_reasons(summary, regions, False) == {("t", 1): set(), ("t", 10): {"missing_direction"}}
    assert import_queue._region_reasons(summary, {("t", 1): None}, True) == {("t", 1): {"missing_direction", "missing_identity"}}
    # A region not known to be the file's only one gets no whole-file counts.
    assert import_queue._region_reasons(summary, {("t", 1): None}, False) == {("t", 1): {"missing_direction"}}
    assert import_queue._region_reasons({**summary, "unresolved_examples": []}, {("t", 1): None}, False) == {("t", 1): set()}


def test_a_committed_preview_has_no_readable_answers(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert len(staged(client, case, view).json()["decisions"]) == 1
    from test_api_v1 import poll
    client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit",
                json={"mode": view["mode"], "mapping": view["mapping"]}).raise_for_status()
    poll(client, case, view["import_id"])
    assert staged(client, case, view).status_code == 409
    assert client.get(f"/api/v1/cases/{make_case('Synthetic other')}/imports/{view['import_id']}/column-decisions",
                      params={"revision": view["ready_evidence"]["revision"]}).status_code == 404


def test_questions_past_the_limit_keep_a_receipt_and_read_nothing(client, make_case, models, monkeypatch):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    monkeypatch.setattr(import_queue, "MAX_ITEMS", 2)
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    # One region with three open fields does not fit in two: all three are left out.
    assert attempts(case) == {field: ("undecided", "question_limit")
                              for field in ("direction", "counter_account", "counter_name")}
    # Their cells show the reason too.
    assert {(item["field"], item["state"], item["reason"], item["reason_class"])
            for item in staged(client, case, view).json()["questions"]} == {
        (field, "undecided", "question_limit", "unfinished") for field in ("direction", "counter_account", "counter_name")}


def test_each_planned_question_shows_where_it_stands_with_its_reason_class(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    questions = staged(client, case, view).raise_for_status().json()["questions"]
    shown = {item["field"]: (item["state"], item["reason"], item["reason_class"]) for item in questions}
    assert shown == {"direction": ("decided", None, None),
                     "counter_account": ("undecided", "first_abstained", "unfinished"),
                     "counter_name": ("undecided", "first_abstained", "unfinished")}
    assert {(item["member_path"], item["header_row"]) for item in questions} == {("table.csv", 1)}
    # The positions are the ones the receipts and the ask route use.
    assert {item["position"] for item in questions} == {
        row["position"] for row in db.q_raw("select position from model_attempts where case_id=?", [case])}


def test_a_question_not_yet_answered_is_still_deciding(client, make_case, models, monkeypatch):
    _, rule = models
    case = make_case()
    hold = threading.Event()
    real = import_columns.answer

    def slow(provider, asked):
        hold.wait(10)
        return real(provider, asked)

    monkeypatch.setattr(import_columns, "answer", slow)
    view = preview(client, case, NO_DIRECTION)
    try:
        # The plan is laid out in the background after the preview returns.
        for _ in range(200):
            questions = staged(client, case, view).json()["questions"]
            if questions:
                break
            time.sleep(0.05)
        assert {item["state"] for item in questions} == {"deciding"}
    finally:
        hold.set()
    assert import_queue.settle(client.app, 10)
    assert {item["state"] for item in staged(client, case, view).json()["questions"]} == {"undecided"}


def test_without_a_runtime_there_are_no_questions(client, make_case):
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    assert client.get(url, params={"revision": view["ready_evidence"]["revision"]}).json()["questions"] == []



def test_a_stale_ending_and_a_failure_show_undecided_until_the_cell_asks_again(client, make_case, models, monkeypatch):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    real = import_columns.answer
    calls = []

    def flaky(provider, asked):
        calls.append(asked.field)
        if asked.field == "direction" and len([field for field in calls if field == "direction"]) == 1:
            raise RuntimeError("synthetic")
        return real(provider, asked)

    monkeypatch.setattr(import_columns, "answer", flaky)
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)

    def shown():
        return {item["field"]: (item["state"], item["reason"], item["reason_class"])
                for item in staged(client, case, view).json()["questions"]}
    assert shown()["direction"] == ("undecided", "decision_error", "unfinished")
    # A later binding whose evidence changed while queued ends stale: still the user's ask.
    [position] = [item["position"] for item in staged(client, case, view).json()["questions"]
                  if item["field"] == "counter_name"]
    registry.record(case, "import", position, binding_sha256="f" * 64, outcome="stale", reason="evidence_changed")
    assert shown()["counter_name"] == ("undecided", "evidence_changed", "unfinished")
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    body = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv", "header_row": 1}
    assert client.post(url, json={**body, "field": "direction"}).json() == {"queued": True}
    assert import_queue.settle(client.app, 10)
    assert shown()["direction"] == ("decided", None, None)


def test_import_reasons_keep_their_classes():
    assert registry.reason_class("heading_not_single_line") == "improvable"
    assert registry.reason_class("too_many_columns") == "improvable"
    assert registry.reason_class("no_open_columns") == "undecidable"
    assert registry.reason_class(import_queue.QUESTION_LIMIT) == "unfinished"
    assert registry.reason_class("column_already_decided") == "unfinished"
    assert import_columns.REASONS <= {"heading_not_single_line", "too_many_columns", "no_open_columns",
                                      "column_already_decided"}


def test_another_case_or_revision_has_no_questions(client, make_case, models):
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert import_queue.cells(client.app, case, view["import_id"], "0" * 64) == []
    assert import_queue.cells(client.app, make_case("Synthetic other"), view["import_id"],
                              view["ready_evidence"]["revision"]) == []


def test_an_account_answer_whose_column_does_not_look_like_an_account_is_not_offered(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9), COUNTER_ACCOUNT: ("C5", 0.95)})
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    # Three written rows cannot tell the shape: the answer is not staged.
    assert attempts(case)["counter_account"] == ("undecided", import_queue.SHAPE_UNTOLD)
    assert attempts(case)["direction"] == ("adopted", None)
    assert {item["field"] for item in staged(client, case, view).json()["decisions"]} == {"direction"}
    shown = {item["field"]: (item["state"], item["reason"], item["reason_class"])
             for item in staged(client, case, view).json()["questions"]}
    assert shown["counter_account"] == ("undecided", "answer_shape_undecidable", "undecidable")


def test_an_account_answer_whose_column_has_another_shape_is_not_offered_and_can_be_improved(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.95)})
    rows = "".join(f"2026-01-01 10:{n:02d}:00,{n}.00,J,SYN-A,SYN-{n}\n" for n in range(1, 9))
    case = make_case()
    view = preview(client, case, ("交易时间,交易金额,标记,账号,对方\n" + rows).encode())
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["counter_account"] == ("undecided", import_queue.SHAPE_VETO)
    shown = {item["field"]: (item["state"], item["reason"], item["reason_class"])
             for item in staged(client, case, view).json()["questions"]}
    assert shown["counter_account"] == ("undecided", "answer_shape_mismatch", "improvable")


def test_an_account_answer_is_judged_on_the_whole_column_and_stays_a_suggestion(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.95)})
    rows = "".join(f"2026-01-01 10:{n:02d}:00,{n}.00,J,SYN-A,62220000111{n:05d}\n" for n in range(1, 9))
    case = make_case()
    view = preview(client, case, ("交易时间,交易金额,标记,账号,对方\n" + rows).encode())
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["counter_account"] == ("adopted", None)
    [decision] = [item for item in staged(client, case, view).json()["decisions"]
                  if item["field"] == "counter_account"]
    # Fewer rows were sampled than the five the shape needs: the whole column was read back.
    assert len(decision["material_counts"]["sampled_rows"]) < import_agreement.SHAPE_ROWS
    assert decision["column"] == 5 and decision["admission"] == "confirm_required"


ACCOUNTS = ("交易时间,交易金额,标记,账号,对方\n" + "".join(
    f"2026-01-01 10:{n:02d}:00,{n}.00,J,SYN-A,62220000111{n:05d}\n" for n in range(1, 9))).encode()


def test_the_whole_column_is_read_back_outside_the_adoption_lock(client, make_case, models, monkeypatch):
    from app.services.decisions import evidence_import

    _, rule = models
    rule["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.95)})
    depths, read = [], evidence_import._read

    def watched(binding):
        depths.append(getattr(db._transaction_state, "depth", 0))
        return read(binding)

    monkeypatch.setattr(evidence_import, "_read", watched)
    case = make_case()
    preview(client, case, ACCOUNTS)
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["counter_account"] == ("adopted", None)
    assert depths == [0]


@pytest.mark.parametrize("refusal, outcome", [("outside_limits", ("undecided", "answer_shape_undecidable")),
                                              ("source_unreadable", ("undecided", "answer_shape_undecidable")),
                                              ("stale", ("stale", "stale"))])
def test_a_column_that_cannot_be_read_whole_is_not_offered(client, make_case, models, monkeypatch, refusal, outcome):
    from app.services.decisions import evidence_import

    _, rule = models
    rule["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.95)})

    def refused(binding):
        raise evidence_import.Unavailable(refusal)

    monkeypatch.setattr(evidence_import, "_read", refused)
    case = make_case()
    view = preview(client, case, ACCOUNTS)
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["counter_account"][0] == outcome[0]
    if outcome[0] == "undecided":
        assert attempts(case)["counter_account"] == outcome
    assert not [item for item in staged(client, case, view).json()["decisions"] if item["field"] == "counter_account"]


def test_a_region_without_a_known_last_row_is_not_offered():
    assert import_queue._whole_column(1, "x", {"region_last_row": None}, 5) == ()


def test_physical_headers_bound_columns_even_when_the_second_region_is_beyond_preview(client, make_case):
    cid = make_case("SYN second ledger below the sample")
    header = "本方账号,查询对象名称,交易时间,对方账号,未判姓名,交易金额,余额,借贷标志,币种,备注"
    def line(i):
        return f"00110010001,合成甲,2040-02-01 09:{i:02}:00,00999123881,合成乙,1.00,567.99,借,CNY,合成"
    data = "\n".join([header, *map(line, range(8)), header, *map(line, range(20, 25))])
    view = preview(client, cid, data.encode())
    [document] = view["table_summary"]["documents"]
    assert document["header_rows"] == [1, 10]
    assert document["region_columns"] == {"10": "same_as_first"}
    asks, _ = import_queue.plan(cid, view["import_id"], view)
    scopes = [scope for _, (_, _, field), _, scope, _ in asks if field == "counter_name"]
    assert [(s["header_row"], s["region_last_row"]) for s in scopes] == [(1, 9), (10, 15)]
    for scope, expected in zip(scopes, (8, 5)):
        cells = import_queue._whole_column(cid, view["import_id"], scope, 5)
        assert len(cells) == expected and set(cells) == {"合成乙"}
