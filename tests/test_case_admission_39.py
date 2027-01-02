from concurrent.futures import ThreadPoolExecutor
from threading import Event

from app import evidence_resolution
from app.services import upgrade_reread
from test_cross_source_support import register, withdraw


def test_case_list_during_registration(client, database, monkeypatch):
    def create(name):
        reply = client.post("/api/v1/cases", json={"name": name})
        assert reply.status_code == 201
        return int(reply.json()["id"])

    def listed():
        reply = client.get("/api/v1/cases?with_counts=true")
        assert reply.status_code == 200
        return {int(item["id"]): item for item in reply.json()["items"]}

    first, second = create("合成甲案"), create("合成乙案")
    before = listed()
    assert before[first]["flow_count"] == before[second]["flow_count"] == 0
    table = ("合成流水.csv", "交易时间,付款账号,收款账号,交易金额,本方账号\n"
             "2026-01-02 09:00:00,10001,10002,10.01,10001\n".encode())
    source = register(client, first, table)
    assert list(source["rows"]) == [2]
    # 仅让一行已登记的流水走大案分支。
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    writing, release = Event(), Event()
    rebuild = evidence_resolution.rebuild

    def hold(case_id, *args, **kwargs):
        if case_id == second:
            writing.set()
            assert release.wait(60)
        return rebuild(case_id, *args, **kwargs)

    monkeypatch.setattr(evidence_resolution, "rebuild", hold)
    with ThreadPoolExecutor(2) as pool:
        other = pool.submit(register, client, second, table)
        try:
            assert writing.wait(60)
            assert database._active_headroom is not None
            during = pool.submit(listed).result(10)
            assert not other.done()
        finally:
            release.set()
        other.result(120)
    assert during.keys() == before.keys()
    assert during[second] == before[second]
    assert during[first] == {k: before[first][k] for k in ("id", "name", "created_at")}
    after = listed()
    assert after[first]["flow_count"] == after[second]["flow_count"] == 1
    assert after[first]["certainty"]["confirmed"]["amount_totals"] == [{"currency": "CNY", "amount": "10.01"}]
    assert withdraw(client, first, source) == 200
    final = listed()
    assert final[first]["flow_count"] == 0 and final[second] == after[second]
