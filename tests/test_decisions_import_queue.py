"""Import 2+1 after a ready preview, end to end through the model runtime's stub
(loopback answer servers, no model process). Synthetic originals only."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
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
            choice, confidence, *stated = answer(self.server.server_port, text)
            # A model server states every option's probability; by default nearly all of it is the chosen one's.
            options = list(body["questions"]["choice"]["criteria"])
            stated = stated[0] if stated else {code: .95 if code == choice else .01 for code in options} if choice in options else None
            data = json.dumps({"answers": {"choice": {"choice": choice, "confidence": confidence,
                                                      **({"probabilities": stated} if stated else {})}},
                               "usage": {"input_tokens": 9, "output_tokens": 0}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@contextmanager
def first_endpoints(choose):
    """Exercise the real native transport on both sides of a scripted review."""
    def answer(port, text):
        body = json.loads(text)
        question = body["questions"]["choice"]
        return choose(roles[port], body["state"], question["instructions"], question["criteria"])

    roles, servers, seen = {}, [], []
    try:
        for tag in ("d1-2b", "d3-nano"):
            server = serve(answer, seen)
            servers.append(server)
            roles[server.server_port] = tag
        yield {tag: ("127.0.0.1", port) for port, tag in roles.items()}
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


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


@pytest.fixture
def historical_identity_questions(monkeypatch):
    """Exercise the closed proposal path, including historical shape and withdrawal checks."""
    monkeypatch.setattr(import_queue, "RULE_ONLY_FIELDS", frozenset())


def asked_column(text):
    question = json.loads(text)["questions"]["choice"]["instructions"]
    return "C" + re.match(r"第(\d+)列", question)[1]


def by_field(choices):
    """Translate each expected field/column pair into a single per-column reply."""
    fields = {DIRECTION: "direction", COUNTER_ACCOUNT: "counter_account"}

    def answer(role, text):
        asked = asked_column(text)
        options = json.loads(text)["questions"]["choice"]["criteria"]
        for marker, choice in choices.items():
            column, confidence = choice[role] if isinstance(choice, list) else choice
            if column == asked and fields[marker] in options:
                assert marker in options[fields[marker]]
                return fields[marker], confidence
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
    # 对方 is read by rule from what its cells write, here names (ruling of 2026-12-28); the account is left to the user.
    assert attempts(case) == {"c3": ("suggested", None), "counter_account": ("undecided", "field_rule_only")}
    assert len({port for port, _ in seen}) == 2 and len(seen) == 2
    assert [asked_column(text) for _, text in seen] == ["C3", "C3"]
    sent = seen[0][1]
    assert set(json.loads(sent)["questions"]["choice"]["criteria"]) == {"direction", "NEW", "NONE"}
    assert "SYN-A" not in sent and "SYN-B" not in sent and "100.25" in sent and 'R6C2="4.00"' in json.loads(sent)["state"]
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert decision["field"] == "direction" and decision["column"] == 3
    assert decision["admission"] == "confirm_required" and decision["proof"] == {"kind": "none"}
    assert decision["basis"] == "model_header_choice" and decision["review"] is None
    assert decision["scope"]["preview_revision"] == view["ready_evidence"]["revision"]
    assert decision["material_counts"]["sampled_rows"] == [2, 4, 5, 6]
    assert decision["material_counts"]["sample_rows"] == 4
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
    assert attempts(case)["c3"] == ("undecided", "first_disagree")
    assert staged(client, case, view).json()["decisions"] == []


def test_a_rule_column_is_never_the_answer(client, make_case, models):
    _, rule = models
    # Column 4 is the own account by rule.
    rule["answer"] = by_field({DIRECTION: ("C4", 0.99)})
    case = make_case()
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert attempts(case) == {"c3": ("undecided", "first_abstained"), "counter_account": ("undecided", "field_rule_only")}  # 对方 is read by rule.
    assert db.q_raw("select position from import_column_decisions where case_id=?", [case]) == []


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


@pytest.mark.parametrize("before,change", [(0, "case"), (1, "preview")])
def test_first_answer_rechecks_the_question_after_connect(client, make_case, models, monkeypatch, before, change):
    from app.services import desktop_model_trial as trial

    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    connected, resume = threading.Event(), threading.Event()

    class Paused(trial.HTTPConnection):
        def connect(self):
            super().connect()
            if len(seen) == before and not connected.is_set():
                connected.set()
                assert resume.wait(10)

    monkeypatch.setattr(trial, "HTTPConnection", Paused)
    case = make_case()
    try:
        view = preview(client, case, NO_DIRECTION)
        assert connected.wait(5)
        if change == "case":
            decision_queue.for_app(client.app).drop_case(case)
        else:
            client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
                "mode": view["mode"], "mapping": {**view["mapping"], "direction": "标记"}}).raise_for_status()
    finally:
        resume.set()
    assert import_queue.settle(client.app, 10)
    assert len(seen) == before and attempts(case)["c3"][0] == "stale"
    assert not db.q_raw("select 1 from import_column_decisions where case_id=?", [case])
    assert not db.q_raw("select 1 from flows where case_id=?", [case])
    other = make_case("SYN next question")
    preview(client, other, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert len(seen) == before + 2 and attempts(other)["c3"] == ("suggested", None)


@pytest.mark.parametrize("domain", ["import", "trace"])
def test_withdrawal_while_waiting_for_the_live_source_blocks_the_first_send(
        client, make_case, models, monkeypatch, domain):
    from app.services import desktop_model_trial as trial
    from app.services.decisions import card_queue

    seen, rule = models
    case = make_case()
    service = decision_queue.for_app(client.app)
    connected, resume, checking = threading.Event(), threading.Event(), threading.Event()
    worker = []

    class Paused(trial.HTTPConnection):
        def connect(self):
            super().connect()
            worker.append(threading.current_thread())
            connected.set()
            assert resume.wait(10)

    live = import_queue._live

    def validate(*args):
        if threading.current_thread() in worker:
            checking.set()
        with db._lock:
            return live(*args) if args else True

    monkeypatch.setattr(trial, "HTTPConnection", Paused)
    try:
        if domain == "import":
            monkeypatch.setattr(import_queue, "_live", validate)
            preview(client, case, NO_DIRECTION)
        else:
            rule["answer"] = lambda *_: ("C7", .99)
            card_queue._schedule(client.app, domain, "sample:7", None, "1", "syn", "SYN", {"row": 7}, "SYN",
                                 {"C7": "SYN"}, {}, {}, {"case_id": case}, lambda _: "supported",
                                 lambda _: pytest.fail("revoked card"), check_only=False,
                                 review_owner=object(), validate=validate)
        assert connected.wait(5)
        with db._lock:
            resume.set()
            assert checking.wait(5)
            # The original stays valid. Only the queue grant changes while the reader waits.
            if domain == "import":
                service.drop_case(case)
            else:
                service.close()
    finally:
        resume.set()
    assert service.wait_idle(10)
    assert not seen
    assert db.q_raw("select 1 from model_attempts where case_id=? and outcome='stale'", [case])
    assert not db.q_raw("select 1 from import_column_decisions where case_id=?", [case])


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
    assert client.post(url, json={**body, "field": "C3"}).raise_for_status().json() == {"queued": False}
    assert client.post(url, json={**body, "field": "C4"}).status_code == 404
    assert client.post(url, json={**body, "field": "self_account"}).status_code == 404
    assert client.post(url, json={**body, "revision": "0" * 32, "field": "direction"}).status_code == 409


def test_a_failed_question_is_asked_again_only_from_the_mapping_cell(client, make_case, models, monkeypatch):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    real = import_columns.answer
    calls = []

    def flaky(provider, asked, **kwargs):
        calls.append(asked.column)
        if len(calls) == 1:
            raise RuntimeError("synthetic")
        return real(provider, asked, **kwargs)

    monkeypatch.setattr(import_columns, "answer", flaky)
    case = make_case()
    view = preview(client, case, NO_DIRECTION.replace(b",\xe5\xaf\xb9\xe6\x96\xb9", b",\xe5\xaf\xb9\xe6\x96\xb9\xe6\x88\xb7\xe5\x90\x8d"))
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c3"] == ("failed", "decision_error")
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    body = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv", "header_row": 1}
    assert client.post(url, json={**body, "field": "direction"}).json() == {"queued": True}
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c3"] == ("suggested", None)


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


# Keep two pending physical questions even when identity questions are off.
TWO_COLUMNS = NO_DIRECTION.replace("账号,对方".encode(), "账号,另列,对方账号,对方户名".encode())
# Both open columns hold what a direction may look like: each is asked about.
for _party, _flag in ((b"SYN-B", "收"), (b"SYN-C", "付"), (b"SYN-D", "收")):
    TWO_COLUMNS = TWO_COLUMNS.replace(_party, _flag.encode())
TWO_COLUMNS = b"\n".join(line + b",SYN-C,SYN-N" if line and i else line
                         for i, line in enumerate(TWO_COLUMNS.split(b"\n")))


def test_questions_past_the_limit_keep_a_receipt_and_read_nothing(client, make_case, models, monkeypatch):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    monkeypatch.setattr(import_queue, "MAX_ITEMS", 0)
    case = make_case()
    view = preview(client, case, TWO_COLUMNS)
    assert import_queue.settle(client.app, 10)
    # With no remaining budget neither physical question is sent.
    assert not models[0]
    assert attempts(case) == {field: ("undecided", "question_limit") for field in ("c3", "c5")}
    assert {(item["field"], item["state"], item["reason"], item["reason_class"])
            for item in staged(client, case, view).json()["questions"]} == {
        (field, "undecided", "question_limit", "unfinished") for field in ("C3", "C5")}


def test_each_planned_question_shows_where_it_stands_with_its_reason_class(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    case = make_case()
    view = preview(client, case, TWO_COLUMNS)
    assert import_queue.settle(client.app, 10)
    questions = staged(client, case, view).raise_for_status().json()["questions"]
    shown = {item["field"]: (item["state"], item["reason"], item["reason_class"]) for item in questions}
    assert shown == {"C3": ("decided", None, None), "C5": ("undecided", "first_abstained", "unfinished")}
    assert {(item["field"], item["column"]) for item in questions} == {("C3", 3), ("C5", 5)}
    assert {(item["member_path"], item["header_row"]) for item in questions} == {("table.csv", 1)}
    # The positions are the ones the receipts and the ask route use.
    assert {item["position"] for item in questions} == {
        row["position"] for row in db.q_raw("select position from model_attempts where case_id=?", [case])}


def test_a_question_not_yet_answered_is_still_deciding(client, make_case, models, monkeypatch):
    _, rule = models
    case = make_case()
    hold = threading.Event()
    real = import_columns.answer

    def slow(provider, asked, **kwargs):
        hold.wait(10)
        return real(provider, asked, **kwargs)

    monkeypatch.setattr(import_columns, "answer", slow)
    view = preview(client, case, TWO_COLUMNS)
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

    def flaky(provider, asked, **kwargs):
        calls.append(asked.column)
        if asked.column == 3 and calls.count(3) == 1:
            raise RuntimeError("synthetic")
        return real(provider, asked, **kwargs)

    monkeypatch.setattr(import_columns, "answer", flaky)
    case = make_case()
    view = preview(client, case, TWO_COLUMNS)
    assert import_queue.settle(client.app, 10)

    def shown():
        return {item["field"]: (item["state"], item["reason"], item["reason_class"])
                for item in staged(client, case, view).json()["questions"]}
    assert shown()["C3"] == ("undecided", "decision_error", "unfinished")
    # A later binding whose evidence changed while queued ends stale: still the user's ask.
    [position] = [item["position"] for item in staged(client, case, view).json()["questions"]
                  if item["field"] == "C5"]
    registry.record(case, "import", position, binding_sha256="f" * 64, outcome="stale", reason="evidence_changed")
    assert shown()["C5"] == ("undecided", "evidence_changed", "unfinished")
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    body = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv", "header_row": 1}
    assert client.post(url, json={**body, "field": "direction"}).json() == {"queued": True}
    assert import_queue.settle(client.app, 10)
    assert shown()["C3"] == ("decided", None, None)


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


@pytest.mark.usefixtures("historical_identity_questions")
def test_an_account_answer_whose_column_does_not_look_like_an_account_is_not_offered(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9), COUNTER_ACCOUNT: ("C5", 0.95)})
    case = make_case()
    view = preview(client, case, NO_DIRECTION.replace("账号,对方".encode(), "账号,往来方编号".encode()))
    assert import_queue.settle(client.app, 10)
    # None of the written cells is an account: that use is not offered.
    assert attempts(case)["c5"] == ("undecided", "first_abstained")
    assert attempts(case)["c3"] == ("suggested", None)
    assert {item["field"] for item in staged(client, case, view).json()["decisions"]} == {"direction"}
    shown = {item["field"]: (item["state"], item["reason"], item["reason_class"])
             for item in staged(client, case, view).json()["questions"]}
    assert shown["C5"] == ("undecided", "first_abstained", "unfinished")
    assert not [text for _, text in models[0] if asked_column(text) == "C5" and COUNTER_ACCOUNT in text]


@pytest.mark.usefixtures("historical_identity_questions")
def test_an_account_answer_whose_column_has_another_shape_was_never_an_option(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.95)})
    rows = "".join(f"2026-01-01 10:{n:02d}:00,{n}.00,J,SYN-A,SYN-{n}\n" for n in range(1, 9))
    case = make_case()
    view = preview(client, case, ("交易时间,交易金额,标记,账号,往来方编号\n" + rows).encode())
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c5"] == ("undecided", "first_abstained")
    assert not [text for _, text in models[0] if asked_column(text) == "C5" and COUNTER_ACCOUNT in text]
    assert not staged(client, case, view).json()["decisions"]


@pytest.mark.usefixtures("historical_identity_questions")
def test_an_account_answer_is_judged_on_the_whole_column_and_stays_a_suggestion(client, make_case, models):
    _, rule = models
    rule["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.95)})
    rows = "".join(f"2026-01-01 10:{n:02d}:00,{n}.00,J,SYN-A,62220000111{n:05d}\n" for n in range(1, 9))
    case = make_case()
    view = preview(client, case, ("交易时间,交易金额,标记,账号,往来方编号\n" + rows).encode())
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c5"] == ("suggested", None)
    [decision] = [item for item in staged(client, case, view).json()["decisions"]
                  if item["field"] == "counter_account"]
    # Fewer rows were sampled than the five the shape needs: the whole column was read back.
    assert len(decision["material_counts"]["sampled_rows"]) < import_agreement.SHAPE_ROWS
    assert decision["column"] == 5 and decision["admission"] == "confirm_required"


ACCOUNTS = ("交易时间,交易金额,标记,账号,对方\n" + "".join(
    f"2026-01-01 10:{n:02d}:00,{n}.00,J,SYN-A,62220000111{n:05d}\n" for n in range(1, 9))).encode()
# The other party's account is asked only of a column whose heading speaks of its number.
PARTY_ACCOUNTS = ACCOUNTS.replace("账号,对方".encode(), "账号,往来方编号".encode())


@pytest.mark.usefixtures("historical_identity_questions")
def test_the_whole_column_is_read_back_outside_the_adoption_lock(client, make_case, models, monkeypatch):
    from app.services.decisions import evidence_import

    _, rule = models
    rule["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.95)})
    depths, read = [], evidence_import._read

    def watched(binding, **options):
        depths.append(getattr(db._transaction_state, "depth", 0))
        return read(binding, **options)

    monkeypatch.setattr(evidence_import, "_read", watched)
    case = make_case()
    preview(client, case, PARTY_ACCOUNTS)
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c5"] == ("suggested", None)
    assert depths == [0]


@pytest.mark.parametrize("refusal, outcome", [("outside_limits", ("undecided", "answer_shape_undecidable")),
                                              ("source_unreadable", ("undecided", "answer_shape_undecidable")),
                                              ("stale", ("stale", "stale"))])
@pytest.mark.usefixtures("historical_identity_questions")
def test_a_column_that_cannot_be_read_whole_is_not_offered(client, make_case, models, monkeypatch, refusal, outcome):
    from app.services.decisions import evidence_import

    _, rule = models
    rule["answer"] = by_field({COUNTER_ACCOUNT: ("C5", 0.95)})

    def refused(binding, **options):
        raise evidence_import.Unavailable(refusal)

    monkeypatch.setattr(evidence_import, "_read", refused)
    case = make_case()
    view = preview(client, case, PARTY_ACCOUNTS)
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c5"][0] == outcome[0]
    if outcome[0] == "undecided":
        assert attempts(case)["c5"] == outcome
    assert not [item for item in staged(client, case, view).json()["decisions"] if item["field"] == "counter_account"]


def test_a_region_without_a_known_last_row_is_not_offered():
    assert import_queue._whole_column(1, "x", {"region_last_row": None}, 5) == ()


@pytest.mark.usefixtures("historical_identity_questions")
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
    scopes = [scope for _, (_, _, code), _, scope, _ in asks if code == "C5" and "counter_name" in scope["fields"]]
    assert [(s["header_row"], s["region_last_row"]) for s in scopes] == [(1, 9), (10, 15)]
    for scope, expected in zip(scopes, (8, 5)):
        cells = import_queue._whole_column(cid, view["import_id"], scope, 5)
        assert len(cells) == expected and set(cells) == {"合成乙"}


def test_wide_preview_asks_every_open_column_and_never_adopts_new(client, make_case, models):
    seen, rule = models
    rule["answer"] = lambda role, text: ("direction" if asked_column(text) == "C48" else "NEW", 0.98)
    headers = ["交易时间", "交易金额", "账号", *[f"附项{i}" for i in range(4, 48)], " 标记 "]
    lines = [",".join(headers)]
    for n, marker in enumerate(("收", "付", "收"), 1):
        lines.append(",".join([f"2026-01-01 10:00:0{n}", "11.00", "SYN-A", *[" 收 "] * 44, marker]))
    cid = make_case()
    view = preview(client, cid, ("\n".join(lines) + "\n").encode())
    assert import_queue.settle(client.app, 25)
    assert view["column_questions"] == 47
    assert len(seen) == 90
    for port in {port for port, _ in seen}:
        assert sorted(int(asked_column(text)[1:]) for other, text in seen if port == other) == list(range(4, 49))
    last = [json.loads(text) for _, text in seen if asked_column(text) == "C48"]
    assert len(last) == 2 and last[0] == last[1]
    assert '待判 R1C48表头=" 标记 " 样值 R2C48="收"' in last[0]["state"]
    assert 'R2C47=" 收 "' in last[0]["state"]
    assert attempts(cid) == {**{f"c{n}": ("undecided", "new_column_suggested") for n in range(4, 48)},
                             "c48": ("suggested", None), "counter_account": ("undecided", "field_rule_only"),
                             "counter_name": ("undecided", "field_rule_only")}
    # Both first answers passed the routing gate on each original column,
    # even where the proposal to preserve it remains for human confirmation.
    assert db.q_raw("select count(*) as n from model_attempts where case_id=? and gate_passed", [cid]) == [{"n": 45}]
    [suggestion] = staged(client, cid, view).raise_for_status().json()["decisions"]
    assert (suggestion["column"], suggestion["field"], suggestion["admission"]) == (48, "direction", "confirm_required")
    assert suggestion["gate"]["threshold_basis"] == "suggestion_only_unmeasured"
    assert client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()["total"] == 0


def test_rule_only_fields_never_reach_choices_or_retry(client, make_case, models):
    seen, rule = models
    assert import_queue.RULE_ONLY_FIELDS == import_agreement.SHAPED
    rule["answer"] = by_field({DIRECTION: ("C3", 0.97), COUNTER_ACCOUNT: ("C5", 0.99)})
    cid = make_case()
    view = preview(client, cid, ACCOUNTS)
    assert import_queue.settle(client.app, 10)
    assert len(seen) == 2 and all(asked_column(text) == "C3" for _, text in seen)
    assert all("62220000111" not in text and "SYN-A" not in text for _, text in seen)
    assert seen and all(set(json.loads(text)["questions"]["choice"]["criteria"]) == {"direction", "NEW", "NONE"}
                        for _, text in seen)
    result = staged(client, cid, view).raise_for_status().json()
    assert [(d["column"], d["field"]) for d in result["decisions"]] == [(3, "direction")]
    # 对方 holds account numbers and is read by rule (ruling of 2026-12-28): the name alone is open.
    assert {q["field"] for q in result["questions"] if q["reason"] == "field_rule_only"} == {"counter_name"}
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}/column-decisions"
    body = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv", "header_row": 1}
    assert client.post(url, json={**body, "field": "counter_account"}).status_code == 404
    seen.clear()
    # No other field is open. A manual question is not sent to the runtime.
    another = make_case("Synthetic rule-only")
    other = preview(client, another, ACCOUNTS.replace("标记".encode(), "借贷标志".encode()))
    assert import_queue.settle(client.app, 10)
    assert not seen
    # Nothing is left to ask here: 借贷标志 is the direction and 对方 the account, both by rule.
    assert "column_questions" not in other
    assert attempts(another) == {}
    assert staged(client, another, other).raise_for_status().json()["decisions"] == []

@pytest.mark.parametrize("stop", ["switch", "expired"])
def test_first_answer_cannot_authorize_another_call_after_a_preview_ends(client, make_case, models, stop):
    seen, rule = models
    started, release = threading.Event(), threading.Event()

    def wait(role, text):
        started.set()
        assert release.wait(15)
        return "direction", 0.98

    rule["answer"] = wait
    cid = make_case()
    try:
        view = preview(client, cid, ACCOUNTS)
        assert started.wait(10)
        if stop == "switch":
            decision_queue.for_app(client.app).drop_case(cid)
        else:
            db.x("update import_sessions set expires_at=timestamp '2000-01-01' where case_id=? and import_id=?",
                 [cid, view["import_id"]])
    finally:
        release.set()
    assert import_queue.settle(client.app, 10)
    assert len(seen) == 1
    # Switching cases cuts the running call at once and says so; an expired preview is found stale by the domain.
    reason = "case_changed" if stop == "switch" else "stale"
    assert db.q_raw("select outcome,reason from model_attempts where case_id=? and outcome='stale'", [cid]) == [
        {"outcome": "stale", "reason": reason}]
    assert not db.q_raw("select 1 from model_attempts where case_id=? and outcome='adopted'", [cid])
    assert not db.q_raw("select 1 from flows where case_id=?", [cid])

@pytest.mark.parametrize("heading", ["查询涉及账（卡）号", "查询对象名称", "企业名称(查询条件)", "对方客户名备注", "账/卡号",
                                     "商户编号", "商户号", "商户名称", "Merchant ID"])
def test_unresolved_identity_is_neither_target_nor_context(client, make_case, models, heading):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", 0.98)})
    cid = make_case()
    view = preview(client, cid, ACCOUNTS.replace("对方".encode(), heading.encode()))
    assert import_queue.settle(client.app, 10)
    assert len(seen) == 2
    for _, text in seen:
        assert asked_column(text) == "C3"
        assert heading not in text and "62220000111" not in text
    assert [d["column"] for d in staged(client, cid, view).raise_for_status().json()["decisions"]] == [3]


def test_full_ledger_refutes_a_serial_before_asking_about_direction(client, make_case, models):
    seen, rule = models
    rule["answer"] = lambda role, text: ("direction", 0.99)
    raw = ["交易时间,交易金额,识别项,标记,账号"]
    for i, marker in enumerate(("入", "出", "入", "出")):
        raw.append(f"2026-01-01 09:10:0{i},12.00,SYN-{i},{marker},SYN-A")
    cid = make_case()
    view = preview(client, cid, ("\n".join(raw) + "\n").encode())
    assert import_queue.settle(client.app, 10)
    payload = staged(client, cid, view).raise_for_status().json()
    assert [asked_column(text) for _, text in seen] == ["C4", "C4"]
    assert payload["pending"] == 0 and len(payload["questions"]) == view["column_questions"]
    [excluded] = [q for q in payload["questions"] if q.get("column") == 3]
    assert excluded["reason"] == import_queue.SHAPE_VETO
    assert attempts(cid)["c3"] == ("undecided", import_queue.SHAPE_VETO)
    assert [(d["column"], d["field"], d["admission"]) for d in payload["decisions"]] == [
        (4, "direction", "confirm_required")]
    assert not db.q_raw("select 1 from flows")


@pytest.mark.parametrize("markers", [("入", "出", "入", "出", "入", "出", "入", "出", "入", "出", "未知"),
                                      ("入", "出", "入", "出")])
def test_partial_scan_and_paired_markers_keep_the_original_question(client, make_case, models, markers):
    seen, rule = models
    rule["answer"] = lambda role, text: ("direction", 0.99)
    raw = ["交易时间,交易金额,标记,账号"]
    for i, marker in enumerate(markers):
        raw.append(f"2026-01-01 09:10:{i:02d},12.00,{marker},SYN-A")
    cid = make_case()
    view = preview(client, cid, ("\n".join(raw) + "\n").encode())
    assert import_queue.settle(client.app, 10)
    assert [asked_column(text) for _, text in seen] == ["C3", "C3"]
    payload = staged(client, cid, view).raise_for_status().json()
    assert len(payload["decisions"]) == int(len(markers) == 4)
    if len(markers) > 10:
        assert attempts(cid)["c3"] == ("undecided", import_queue.SHAPE_VETO)
    assert not db.q_raw("select 1 from flows")


def test_formulas_with_distinct_references_are_not_three_different_markers(client, make_case, models):
    from test_formula_results import _workbook

    seen, rule = models
    rule["answer"] = lambda role, text: ("direction", 0.99)
    rows = [["交易时间", "交易金额", "标记", "本方账号", "对方账号", "对方户名"]]
    stored = {}
    for r in range(2, 6):
        rows.append([f"2026-01-01 09:00:0{r}", 20 if r % 2 else 10, f'=IF(B{r}=10,"入","出")',
                     "SYN-A", "SYN-B", "合成乙"])
        stored[f"C{r}"] = ("str", "出" if r % 2 else "入")
    cid = make_case()
    view = preview(client, cid, _workbook(rows, stored), "SYN-formula.xlsx")
    assert import_queue.settle(client.app, 10)
    assert [asked_column(text) for _, text in seen] == ["C3", "C3"]
    [hint] = staged(client, cid, view).raise_for_status().json()["decisions"]
    assert (hint["field"], hint["column"], hint["admission"]) == ("direction", 3, "confirm_required")
    assert not db.q_raw("select 1 from flows")
