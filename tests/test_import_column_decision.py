"""The import write-back entry: a staged 2+1 column choice frozen into the
session and replayed with no model call. Synthetic originals only."""
import json

import pytest

from app import db
from app.services.decisions import import_proofs, import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import DIRECTION, asked_column, attempts, by_field, models, staged, historical_identity_questions  # noqa: F401
from test_folder_evidence import complete

# The direction column's heading is not a rule alias; its values are.
OPEN_DIRECTION = ("交易时间,交易金额,标记,账号,对方\n"
                  "2026-01-01 10:00:00,100.25,收,SYN-A,SYN-B\n"
                  "2026-01-01 10:05:00,22.50,付,SYN-A,SYN-C\n"
                  "2026-01-01 10:07:00,3.00,收,SYN-A,SYN-D\n").encode()
# The same with a counterparty column that has the shape of accounts (five written rows, all digits, distinct).
OPEN_ACCOUNTS = ("交易时间,交易金额,标记,账号,往来方编号\n" + "".join(
    f"2026-01-01 10:0{n}:00,{n}.00,{'收付'[n % 2]},SYN-A,622200001111000{n}\n" for n in range(1, 6))).encode()


def ready(client, case, rule, content=OPEN_DIRECTION):
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, case, content)
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c3"] == ("suggested", None)
    [decision] = [item for item in staged(client, case, view).json()["decisions"] if item["field"] == "direction"]
    assert decision["status"] == "suggested"
    return view, decision


def repreview(client, case, view, **extra):
    return client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                       json={"mode": view["mode"], "mapping": view["mapping"],
                             "ready_revision": view["ready_evidence"]["revision"], **extra})


def prove(decision):
    """Stand in for the whole-column proof (import_proofs, pending)."""
    row = db.q_raw("select decision_json from import_column_decisions where position=?", [decision["position"]])[0]
    staged_decision = json.loads(row["decision_json"])
    staged_decision.update(proof={"kind": "synthetic_whole_column"}, admission="auto")
    db.x("update import_column_decisions set decision_json=? where position=?",
         [json.dumps(staged_decision), decision["position"]])


def direction_evidence(view):
    return [(int(item["column_index"]), item["basis"]) for item in view["table_summary"]["mapping_evidence"]
            if item["field"] == "direction"]


def test_an_unproved_choice_enters_only_when_the_user_confirms_it(client, make_case, models):
    seen, rule = models
    case = make_case()
    view, decision = ready(client, case, rule)
    assert view["table_summary"]["accepted"] == 0
    refused = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"]}])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status().json()
    # The user's confirmation is a manual choice that a model suggested.
    assert direction_evidence(second) == [(3, "manual_override")]
    assert second["automatic"] is False and second["table_summary"]["accepted"] == 3
    assert import_queue.settle(client.app, 10)
    [frozen] = [item for item in staged(client, case, second).json()["decisions"] if item["status"] == "frozen"]
    assert frozen["position"] == decision["position"]
    asked = len(seen)
    job = complete(client, case, second, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    # The frozen field is never asked again, and the import task asks nothing.
    assert len(seen) == asked and sum(asked_column(text) == "C3" for _, text in seen) == 2
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted(row["payer_account"] == "SYN-A" for row in flows) == [False, False, True]
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])
    [entry] = request["_column_decision_v1"]["decisions"]
    assert (entry["basis"], entry["model_suggested"], entry["decided_by"]) == ("manual_override", True, "two_plus_one")


def test_a_proved_choice_enters_as_model_verified(client, make_case, models, monkeypatch):
    _, rule = models
    monkeypatch.setattr(import_proofs, "WHOLE_COLUMN_KINDS", frozenset({"synthetic_whole_column"}))
    case = make_case()
    view, decision = ready(client, case, rule)
    prove(decision)
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"]}]).raise_for_status().json()
    assert direction_evidence(second) == [(3, "model_verified")]
    assert second["automatic"] is False
    # An echo of the same mapping keeps the frozen choice and its basis.
    third = repreview(client, case, second).raise_for_status().json()
    assert direction_evidence(third) == [(3, "model_verified")]
    job = complete(client, case, third, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    # The source's receipt names the frozen use, codes only.
    stored = db.q_raw("select result_json from import_sessions where import_id=?", [view["import_id"]])[0]
    [used] = json.loads(stored["result_json"])["model_mapping"]
    assert used == {"field": "direction", "member_path": "table.csv", "header_row": 1, "column": 3,
                    "basis": "model_verified", "model_suggested": False, "decided_by": "two_plus_one",
                    "proof_kind": "synthetic_whole_column"}


def test_the_user_remapping_supersedes_the_frozen_choice(client, make_case, models):
    _, rule = models
    case = make_case()
    view, decision = ready(client, case, rule)
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status().json()
    mapping = {field: column for field, column in second["mapping"].items() if field != "direction"}
    third = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                        json={"mode": second["mode"], "mapping": mapping,
                              "ready_revision": second["ready_evidence"]["revision"]}).raise_for_status().json()
    assert direction_evidence(third) == []
    assert import_queue.settle(client.app, 10)
    statuses = [item["status"] for item in staged(client, case, third).json()["decisions"]
                if item["position"] == decision["position"]]
    assert statuses == ["superseded"]


def test_a_stale_or_foreign_choice_is_refused(client, make_case, models):
    _, rule = models
    case, other = make_case(), make_case("Synthetic other case")
    view, decision = ready(client, case, rule)
    other_view = preview(client, other, OPEN_DIRECTION)
    assert other_view.get("ready_evidence")
    choice = {"receipt_id": decision["position"], "confirmed_by_user": True}
    # Another case's import has no such staged choice.
    response = client.post(f"/api/v1/cases/{other}/imports/{other_view['import_id']}/preview",
                           json={"mode": other_view["mode"], "mapping": other_view["mapping"],
                                 "ready_revision": other_view["ready_evidence"]["revision"],
                                 "column_decisions": [choice]})
    assert response.status_code == 422 and response.json()["error"]["code"] == "column_decision_invalid"
    assert "模型" not in response.json()["error"]["message"]
    second = repreview(client, case, view, column_decisions=[choice]).raise_for_status().json()
    # The old preview's revision is gone.
    stale = repreview(client, case, view, column_decisions=[choice])
    assert stale.status_code == 409
    # A commit never takes a choice itself.
    commit = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit",
                         json={"mode": second["mode"], "mapping": second["mapping"], "mark_accounts": [],
                               "ready_revision": second["ready_evidence"]["revision"], "column_decisions": [choice]})
    assert commit.status_code == 422
    # Without the current revision the frozen choice is not committed.
    commit = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit",
                         json={"mode": second["mode"], "mapping": second["mapping"], "mark_accounts": []})
    assert commit.status_code == 409


def test_a_choice_that_meets_a_rule_column_is_refused(client, make_case, models, monkeypatch):
    _, rule = models
    case = make_case()
    view, decision = ready(client, case, rule)
    # The staged column is now the own account's, which the rules decided.
    row = db.q_raw("select decision_json from import_column_decisions where position=?", [decision["position"]])[0]
    changed = {**json.loads(row["decision_json"]), "column": 4}
    db.x("update import_column_decisions set decision_json=? where position=?",
         [json.dumps(changed), decision["position"]])
    response = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"], "confirmed_by_user": True}])
    assert response.status_code == 422 and response.json()["error"]["code"] == "column_decision_invalid"
    assert "模型" not in response.json()["error"]["message"]
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])
    assert "_column_decision_v1" not in request



def test_the_parser_leaves_identity_to_the_rules():
    import io
    from app import table_import

    content = ("交易时间,交易金额,查询卡号,标记,对方\n"
               "2026-01-01 10:00:00,100.25,6222000011112222,收,SYN-B\n").encode()

    def read(chosen, text=content):
        with table_import.model_columns({("table.csv", 1): chosen}):
            return table_import.parse(io.BytesIO(text), suffix=".csv", _source_name="synthetic.csv")

    def refused(chosen, text=content):
        try:
            read(chosen, text)
        except table_import.ModelColumnError:
            return True
        return False

    # A query card is never made the own account; the amount column keeps its use.
    assert refused({"self_account": (3, "model_verified")})
    assert refused({"counter_account": (2, "model_verified")})
    assert refused({"self_account": (5, "model_verified")})
    # Query, role-less and other-side headings never become the own side.
    for heading, field in (("查询账户", "self_account"), ("被查询账号", "self_account"), ("查询对象名称", "self_name"),
                           ("银行账号", "self_account"), ("账户号", "self_account"), ("主体账户", "self_account"),
                           ("本方卡片编号", "self_account"), ("付款方户名", "self_name"),
                           ("非本方账户", "self_account"), ("本人转入账户", "self_account"), ("本方余额", "self_account"),
                           ("本方开户行", "self_account"), ("本方交易流水号", "self_account"),
                           ("本方证件号码", "self_account"), ("本方开户机构", "self_name"),
                           ("本方账户余额", "self_account"), ("本方账户开户行", "self_account"),
                           ("本方账户持有人证件号码", "self_account"), ("本方账户交易流水号", "self_account"),
                           ("不是本方账户", "self_account"), ("本方及他行账号", "self_account"),
                           ("本方开户行名称", "self_name"), ("本方开户机构名称", "self_name"),
                           ("本方证件名称", "self_name"), ("本方经办人姓名", "self_name")):
        text = (f"交易时间,交易金额,{heading},标记\n2026-01-01 10:00:00,100.25,SYN-A,收\n").encode()
        assert refused({field: (3, "model_verified")}, text), heading
    # A heading that names the own side's account or name is the model's to propose.
    for heading, field in (("本方主体账户", "self_account"), ("本方主体名称", "self_name"),
                           ("本端客户帐号", "self_account"), ("我方户名", "self_name")):
        text = (f"交易时间,交易金额,{heading},标记\n2026-01-01 10:00:00,100.25,SYN-A,收\n").encode()
        assert not refused({field: (3, "model_verified")}, text), heading
    # Nor in a two-ended table, where the rules read no own side.
    two_ended = ("交易时间,交易金额,付款账号,收款账号,本方主体\n"
                 "2026-01-01 10:00:00,100.25,SYN-A,SYN-B,SYN-A\n").encode()
    assert refused({"self_account": (5, "model_verified")}, two_ended)
    # A direction the payer and payee columns already give is the rules'.
    assert refused({"direction": (5, "model_verified")}, two_ended)
    # A counterparty account where the rules read a counterparty card is the rules'.
    with_card = ("交易时间,交易金额,对方卡号,对方编号\n2026-01-01 10:00:00,100.25,6222,SYN-B\n").encode()
    assert refused({"counter_account": (4, "model_verified")}, with_card)
    plan = read({"direction": (4, "model_verified")})
    assert ("direction", 4, "model_verified") in {(item["field"], item["column_index"], item["basis"])
                                                    for item in plan["mapping_evidence"]}


def test_a_program_update_never_replays_a_proved_choice():
    from app.services import import_column_decision, imports

    session = {"surface": "v1", "filename": "synthetic.csv"}
    assert imports._fresh_upload_reproduces(session, {"mode": "B"})
    entry = {"member_path": "table.csv", "header_row": 1, "field": "direction", "column": 3}
    proved = {import_column_decision.KEY: {"decisions": [{**entry, "basis": "model_verified"}]}}
    confirmed = {import_column_decision.KEY: {"decisions": [{**entry, "basis": "manual_override"}]}}
    assert not imports._fresh_upload_reproduces(session, {"mode": "B", **proved})
    # The user's confirmation is the user's decision, kept as a manual mapping is.
    assert imports._fresh_upload_reproduces(session, {"mode": "B", **confirmed})


def frozen_commit(client, case, rule, monkeypatch):
    """A confirmed choice committed by a worker that never ran, as a stopped process leaves it."""
    from app.services import imports

    view, decision = ready(client, case, rule)
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert import_queue.settle(client.app, 10)
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", lambda **kwargs: type("Idle", (), {"start": lambda self: None})())
        client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit",
                    json={"mode": second["mode"], "mapping": second["mapping"], "mark_accounts": [],
                          "ready_revision": second["ready_evidence"]["revision"]}).raise_for_status()
    db.x("update import_sessions set owner_token='previous-process' where import_id=?", [view["import_id"]])
    return view["import_id"]


def finished(client, case, import_id):
    import time

    for _ in range(3000):
        job = client.get(f"/api/v1/cases/{case}/imports/{import_id}").raise_for_status().json()
        if job["stage"] in {"done", "error"}:
            return job
        time.sleep(.005)
    raise AssertionError("synthetic task timed out")


def test_a_redo_on_the_same_version_replays_the_frozen_choice(client, make_case, models, monkeypatch):
    from app.services import imports

    seen, rule = models
    case = make_case()
    import_id = frozen_commit(client, case, rule, monkeypatch)
    asked = len(seen)
    assert imports.recover_interrupted()["resumed"] == 1
    job = finished(client, case, import_id)
    assert (job["stage"], job["result"]["ok"]) == ("done", 3)
    assert [item["basis"] for item in job["result"]["model_mapping"]] == ["manual_override"]
    assert len(seen) == asked


def test_a_redo_after_a_program_update_waits_with_nothing_written(client, make_case, models, monkeypatch):
    from app.services import imports

    seen, rule = models
    case = make_case()
    import_id = frozen_commit(client, case, rule, monkeypatch)
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?", [import_id])[0]["request_json"])
    request[imports._CODE_IDENTITY_KEY] = "0" * 32
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), import_id])
    asked = len(seen)
    imports.recover_interrupted()
    job = finished(client, case, import_id)
    assert job["stage"] == "error"
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0
    assert len(seen) == asked


def test_one_batch_confirms_every_cell_or_none(client, make_case, models, historical_identity_questions):
    from test_decisions_import_queue import COUNTER_ACCOUNT

    _, rule = models
    case = make_case()
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9), COUNTER_ACCOUNT: ("C5", 0.9)})
    view = preview(client, case, OPEN_ACCOUNTS)
    assert import_queue.settle(client.app, 10)
    decisions = {item["field"]: item for item in staged(client, case, view).json()["decisions"]}
    assert {"direction", "counter_account"} <= decisions.keys()
    batch = [{"receipt_id": decisions[field]["position"], "confirmed_by_user": True}
             for field in ("direction", "counter_account")]
    # One choice that does not hold refuses the whole batch, with nothing frozen.
    refused = repreview(client, case, view, column_decisions=[*batch, {"receipt_id": "0" * 12 + ":0:1:self_name",
                                                                      "confirmed_by_user": True}])
    assert refused.status_code == 422
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])
    assert "_column_decision_v1" not in request
    second = repreview(client, case, view, column_decisions=batch).raise_for_status().json()
    used = {(item["field"], int(item["column_index"]), item["basis"])
            for item in second["table_summary"]["mapping_evidence"]}
    assert {("direction", 3, "manual_override"), ("counter_account", 5, "manual_override")} <= used
    job = complete(client, case, second, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 5
    assert sorted(item["field"] for item in job["result"]["model_mapping"]) == ["counter_account", "direction"]


def test_a_confirmed_column_is_offered_again_under_the_same_heading_row(client, make_case, models):
    seen, rule = models
    case = make_case()
    view, decision = ready(client, case, rule)
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"],
                                                               "confirmed_by_user": True}]).raise_for_status().json()
    assert complete(client, case, second, ready=True)["stage"] == "done"
    [remembered] = client.get("/api/v1/import-column-memory").raise_for_status().json()["entries"]
    assert (remembered["field"], remembered["column"]) == ("direction", 3)
    assert remembered["header_sha256"] == decision["header_sha256"]
    # The same heading row in another case: offered from memory, the models are not asked about it.
    other = make_case("Synthetic same heading")
    asked = sum(asked_column(text) == "C3" for _, text in seen)
    rule["answer"] = by_field({DIRECTION: ("C5", 0.9)})
    later = preview(client, other, OPEN_DIRECTION.replace("100.25".encode(), "7.00".encode()))
    assert import_queue.settle(client.app, 10)
    assert sum(asked_column(text) == "C3" for _, text in seen) == asked
    [offered] = [item for item in staged(client, other, later).json()["decisions"] if item["field"] == "direction"]
    assert (offered["basis"], offered["column"], offered["first"]) == ("remembered_confirmation", 3, [])
    # Still one click: confirmed, it is the user's own decision again.
    confirmed = repreview(client, other, later, column_decisions=[{"receipt_id": offered["position"],
                                                                    "confirmed_by_user": True}]).raise_for_status().json()
    job = complete(client, other, confirmed, ready=True)
    [used] = job["result"]["model_mapping"]
    assert (used["decided_by"], used["model_suggested"], used["basis"]) == ("user_memory", False, "manual_override")
    # Forgotten, the next preview asks the models again.
    url = f"/api/v1/import-column-memory/{remembered['header_sha256']}/direction"
    assert client.delete(url).status_code == 204 and client.delete(url).status_code == 404
    third = make_case("Synthetic forgotten heading")
    preview(client, third, OPEN_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert sum(asked_column(text) == "C3" for _, text in seen) == asked + 2


def test_a_different_heading_row_is_not_remembered(client, make_case, models):
    seen, rule = models
    case = make_case()
    view, decision = ready(client, case, rule)
    repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"],
                                                      "confirmed_by_user": True}]).raise_for_status()
    other = make_case("Synthetic other heading")
    asked = sum(asked_column(text) == "C3" for _, text in seen)
    preview(client, other, OPEN_DIRECTION.replace("对方".encode(), "对方名".encode()))
    assert import_queue.settle(client.app, 10)
    assert sum(asked_column(text) == "C3" for _, text in seen) == asked + 2


def test_an_answer_after_the_import_is_still_offered(client, make_case, models):
    import threading

    _, rule = models
    case = make_case()
    gate = threading.Event()
    answer = by_field({DIRECTION: ("C3", 0.9)})

    def late(role, text):
        gate.wait(10)
        return answer(role, text)

    rule["answer"] = late
    view = preview(client, case, OPEN_DIRECTION)
    # The region has two open fields; 对方 is read by its rule.
    assert view["column_questions"] == 2
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    params = {"revision": view["ready_evidence"]["revision"]}
    for _ in range(1000):
        waiting = client.get(url, params=params).raise_for_status().json()
        if waiting["pending"] == 1:
            break
    assert waiting["pending"] == 1 and waiting["decisions"] == []
    # The rules' result is imported without waiting for the models.
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done"
    gate.set()
    assert import_queue.settle(client.app, 10)
    after = client.get(url, params=params).raise_for_status().json()
    assert after["pending"] == 0
    assert [(item["field"], item["status"]) for item in after["decisions"]] == [("direction", "suggested")]


def test_no_questions_are_counted_without_a_ready_runtime(client, make_case, models, monkeypatch):
    runtime = client.app.state.model_runtime
    monkeypatch.setattr(runtime, "status", lambda: {"state": "unavailable", "reason": "insufficient_memory",
                                                     "review": {"state": "unavailable", "reason": None}})
    view = preview(client, make_case(), OPEN_DIRECTION)
    assert "column_questions" not in view
    assert view["column_review_positions"] == 2  # 对方 is read by its rule


def test_a_batch_that_changes_the_mapping_or_repeats_a_cell_is_refused(client, make_case, models):
    _, rule = models
    case = make_case()
    view, decision = ready(client, case, rule)
    choice = {"receipt_id": decision["position"], "confirmed_by_user": True}
    changed = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                          json={"mode": view["mode"], "mapping": {**view["mapping"], "summary": "标记"},
                                "ready_revision": view["ready_evidence"]["revision"], "column_decisions": [choice]})
    assert changed.status_code == 422 and changed.json()["error"]["code"] == "column_decision_invalid"
    twice = repreview(client, case, view, column_decisions=[choice, choice])
    assert twice.status_code == 422 and twice.json()["error"]["code"] == "column_decision_invalid"
    # Nothing was frozen and nothing remembered.
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])
    assert "_column_decision_v1" not in request
    assert db.q_raw("select count(*) as n from import_column_memory")[0]["n"] == 0


def test_going_back_on_a_confirmation_forgets_it(client, make_case, models):
    _, rule = models
    case = make_case()
    view, decision = ready(client, case, rule)
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"],
                                                               "confirmed_by_user": True}]).raise_for_status().json()
    assert db.q_raw("select count(*) as n from import_column_memory")[0]["n"] == 1
    mapping = {field: column for field, column in second["mapping"].items() if field != "direction"}
    client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                json={"mode": second["mode"], "mapping": mapping,
                      "ready_revision": second["ready_evidence"]["revision"]}).raise_for_status()
    assert db.q_raw("select count(*) as n from import_column_memory")[0]["n"] == 0


def test_an_expired_preview_shows_no_answers(client, make_case, models):
    _, rule = models
    case = make_case()
    view, _decision = ready(client, case, rule)
    db.x("update import_sessions set expires_at=timestamp '2000-01-01 00:00:00' where import_id=?", [view["import_id"]])
    assert staged(client, case, view).status_code == 409


@pytest.mark.parametrize("extra,open_columns", [("附加内容", 1), ("附带内容", 2)])
def test_a_remembered_field_can_finish_a_plan_before_any_model_call(client, make_case, models, monkeypatch, extra, open_columns):
    import threading

    seen, rule = models
    data = (f"交易时间,交易金额,标记,账号,对方账号,对方户名,{extra}\n"
            "2026-01-01 10:00:00,100.25,收,SYN-A,SYN-B,合成乙,额外项\n"
            "2026-01-01 10:05:00,22.50,付,SYN-A,SYN-C,合成丙,额外项\n").encode()
    cid = make_case()
    view, direction = ready(client, cid, rule, data)
    assert view["column_questions"] == open_columns
    assert any(item["field"] == "summary" for item in view["table_summary"]["mapping_evidence"]) == (extra == "附加内容")
    repreview(client, cid, view, column_decisions=[
        {"receipt_id": direction["position"], "confirmed_by_user": True}]).raise_for_status()
    assert import_queue.settle(client.app, 10)
    seen.clear()
    recorded, release = threading.Event(), threading.Event()
    remember = import_queue._remembered

    def slow(*args):
        column = remember(*args)
        if column is not None:
            recorded.set()
            assert release.wait(10)
        return column

    monkeypatch.setattr(import_queue, "_remembered", slow)
    other = make_case("Synthetic memory")
    try:
        second = preview(client, other, data)
        assert second["column_questions"] == open_columns and recorded.wait(5)
        early = staged(client, other, second).raise_for_status().json()
        assert early["planned"] is False
        assert [d["basis"] for d in early["decisions"]] == ["remembered_confirmation"]
    finally:
        release.set()
    assert import_queue.settle(client.app, 10)
    current = staged(client, other, second).raise_for_status().json()
    assert current["planned"] is True and current["pending"] == 0 and current["questions"] == []
    assert [(d["field"], d["column"]) for d in current["decisions"]] == [("direction", 3)]
    assert seen == []


def test_remembered_direction_is_checked_against_the_new_original(client, make_case, models):
    seen, rule = models
    case = make_case()
    view, decision = ready(client, case, rule)
    repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status()
    assert import_queue.settle(client.app, 10)
    seen.clear()
    other = make_case("SYN different column under same title")
    changed = OPEN_DIRECTION + "2026-01-01 10:09:00,4.00,20260821,SYN-A,SYN-E\n".encode()
    later = preview(client, other, changed)
    assert import_queue.settle(client.app, 10)
    assert not [item for item in staged(client, other, later).json()["decisions"] if item["field"] == "direction"]
    assert attempts(other)["c3"] == ("undecided", "answer_shape_mismatch")
    assert any(asked_column(text) == "C3" for _, text in seen)
    assert "direction" not in later["mapping"]


def test_stale_ready_history_cannot_undo_another_windows_confirmation(client, make_case, models):
    case = make_case()
    view, decision = ready(client, case, models[1])
    url = f"/api/v1/cases/{case}/imports"
    memory = "/api/v1/import-column-memory"

    def history():
        [item] = client.get(url).raise_for_status().json()["items"]
        return item["request"] or item

    first = history()
    second = repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert import_queue.settle(client.app, 10)
    assert second["table_summary"]["accepted"] == 3 and direction_evidence(second) == [(3, "manual_override")]
    before = client.get(memory).raise_for_status().json()["entries"]
    assert [(row["field"], row["column"]) for row in before] == [("direction", 3)]
    body = {key: first[key] for key in ("mode", "mapping", "ready_revision") if key in first}
    stale = client.post(f"{url}/{view['import_id']}/preview", json=body)
    after = client.get(memory).raise_for_status().json()["entries"]
    assert (stale.status_code, after == before, first.get("ready_revision")) == (
        409, True, view["ready_evidence"]["revision"])
    assert history()["ready_revision"] == second["ready_evidence"]["revision"]
    assert history()["mapping"] == second["mapping"]
    assert staged(client, case, second).raise_for_status().json()["decisions"][0]["status"] == "frozen"
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0


def test_expired_ready_history_renews_only_its_unchanged_preview(client, make_case, database):
    from test_import_tasks import expire

    case = make_case()
    view = preview(client, case, OPEN_DIRECTION)
    source = view["import_id"]
    base = f"/api/v1/cases/{case}/imports"
    expire(database, source)
    database.x("""insert into import_file_gc(import_id,suffix,sha256,delete_after)
                  select import_id,suffix,sha256,expires_at from import_sessions where import_id=?""", [source])
    [history] = client.get(base).raise_for_status().json()["items"]
    body = {key: history["request"][key] for key in ("ready_revision", "mode", "mapping")}
    assert staged(client, case, view).status_code == 409
    assert client.post(f"{base}/{source}/commit", json=body).status_code == 409
    assert repreview(client, case, view, mapping={}).status_code == 409
    renewed = client.post(f"{base}/{source}/preview", json=body).raise_for_status().json()
    assert renewed["ready_evidence"]["revision"] != body["ready_revision"]
    assert renewed["mapping"] == view["mapping"]
    assert staged(client, case, renewed).status_code == 200
    assert repreview(client, case, view).status_code == 409
    assert not database.q_raw("select 1 from import_file_gc where import_id=?", [source])
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0
    expire(database, source)
    upload = database.DATA_DIR / "uploads" / f"{source}.csv"
    upload.write_bytes(OPEN_DIRECTION.replace(b"SYN-A", b"SYN-X"))
    assert repreview(client, case, renewed).status_code == 409
    upload.write_bytes(OPEN_DIRECTION)
    client.post(base + "/cleanup", json={"dry_run": False}).raise_for_status()
    assert not upload.exists()
    assert repreview(client, case, renewed).status_code == 409


def test_retry_without_revision_cannot_replace_a_new_manual_mapping(client, make_case):
    case = make_case()
    view = preview(client, case, OPEN_DIRECTION)
    changed = repreview(client, case, view, mapping={**view["mapping"], "direction": "标记"}).raise_for_status().json()
    assert changed["table_summary"]["accepted"] == 3
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/preview"
    assert repreview(client, case, view).status_code == 409
    assert client.post(url, json={"mode": view["mode"], "mapping": view["mapping"]}).status_code == 409
    assert staged(client, case, changed).status_code == 200
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0
