"""Writers tell the 2+1 queue a case's sources changed only after their transaction has committed."""
import csv
import io
import time

import pytest

from app import account_identity, db
from app.services.decisions import queue as decision_queue


def _csv(rows):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(("流水号", "交易时间", "付款人账号", "付款人名称", "收款人账号", "收款人名称", "交易金额", "币种"))
    for index, (payer, payee, amount) in enumerate(rows):
        writer.writerow((f"SYN-{index}", f"2026-01-01 10:{index:02d}:00", payer, "合成甲", payee, "合成乙", amount, "CNY"))
    return buffer.getvalue().encode()


def _import(client, case_id):
    preview = client.post(f"/api/v1/cases/{case_id}/imports/preview",
                          files={"file": ("source-changed-synthetic.csv", _csv([("6200001", "6200002", "10.00")]))})
    assert preview.status_code == 200, preview.text
    preview = preview.json()
    base = f"/api/v1/cases/{case_id}/imports/{preview['import_id']}"
    response = client.post(base + "/commit", json={"mode": preview["mode"], "mapping": preview["mapping"],
                                                   "mark_accounts": []})
    assert response.status_code == 200, response.text
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        job = client.get(base).json()
        if job["stage"] in ("done", "error"):
            assert job["stage"] == "done", job
            return job
        time.sleep(.01)
    raise AssertionError("Synthetic import timed out")


@pytest.fixture
def told():
    """Every notification a queue receives, with whether a transaction was still open and how many flows
    the case had then."""
    calls = []

    class Queue:
        def source_changed(self, case_id):
            open_now = getattr(db._transaction_state, "depth", 0)
            with db._lock:
                flows = db.q_raw("select count(*) n from flows where case_id=?", [int(case_id)])[0]["n"]
            calls.append((int(case_id), open_now, flows))

    queue = Queue()
    decision_queue._queues.add(queue)
    yield calls
    decision_queue._queues.discard(queue)


def test_an_import_and_its_withdrawal_tell_the_queue_after_they_committed(client, make_case, told):
    case = make_case()
    job = _import(client, case)
    # The import is reported done a moment before the queues are told: of the write, and that its books are compared,
    # for nothing was asked about them until then.
    deadline = time.monotonic() + 10
    while len(told) < 2 and time.monotonic() < deadline:
        time.sleep(.01)
    assert account_identity.wait_idle(60) and told == [(case, 0, 1)] * 2
    assert client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": case}).status_code == 200
    assert account_identity.wait_idle(60) and told == [(case, 0, 1)] * 2 + [(case, 0, 0)] * 2


def test_a_withdrawal_that_fails_tells_nothing(client, make_case, told):
    case = make_case()
    assert client.delete("/api/batches/987654", params={"case_id": case}).status_code == 404
    assert told == []


def test_inside_an_open_transaction_the_queue_is_not_told(make_case):
    class Queue:
        changed = []

        def source_changed(self, case_id):
            self.changed.append(case_id)

    queue = Queue()
    decision_queue._queues.add(queue)
    try:
        case = make_case()
        with db.transaction():
            decision_queue.source_changed(case)
            assert Queue.changed == []
        decision_queue.source_changed(case)
        assert Queue.changed == [case]
    finally:
        decision_queue._queues.discard(queue)
