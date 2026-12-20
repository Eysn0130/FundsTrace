"""The same first packet does not make a new investigation equivalent to a failed old one."""
import pytest

from app import db
from app.services.decisions import evidence_import, import_queue, investigate, registry
from test_automatic_table_import import preview
from test_decisions_review import Answers, NO_DIRECTION, runtime  # noqa: F401


@pytest.mark.parametrize("protocol", [investigate, evidence_import], ids=["investigation", "column-tools"])
def test_unchanged_first_packet_retries_a_new_investigation_and_keeps_history(
        client, make_case, runtime, monkeypatch, protocol):
    provider = Answers({"d1-2b": ("direction", .9), "d3-nano": ("NEW", .6)}, {"choice": "NONE"})
    runtime(provider)
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 20)

    def history():
        return db.q_raw("""select position,binding_sha256,material_sha256 from model_attempts
                           where case_id=? and domain='import' and ends_with(position, ':c3')
                           order by recorded_at""", [case])

    [original] = history()
    assert import_queue.enqueue(client.app, case, view["import_id"], view) == 0
    assert len(provider.prompts) == 2
    monkeypatch.setattr(protocol, "VERSION", protocol.VERSION + "-changed")
    assert import_queue.enqueue(client.app, case, view["import_id"], view) >= 1
    assert import_queue.settle(client.app, 20)
    assert len(provider.prompts) == 4
    first, second = history()
    assert first == original
    assert first["binding_sha256"] != second["binding_sha256"]
    assert first["material_sha256"] == second["material_sha256"]
    for record in (first, second):
        receipt = registry.terminal(case, "import", record["position"], record["binding_sha256"])
        assert receipt["reason"] == "review_abstained" and receipt["outcome"] == "undecided"
    assert import_queue.enqueue(client.app, case, view["import_id"], view) == 0
    assert not db.q_raw("select 1 from flows where case_id=?", [case])
