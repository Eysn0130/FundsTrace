"""The first screen reads one committed view and never waits for a writer.

A background write (reading a case's ledgers, an upgrade re-read, an interrupted import done again)
holds the database for as long as it runs; on a large case that is minutes, longer than the
workbench waits for its first screen. All data is synthetic.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from app import db
from test_cross_source_support import register
from test_mirror_second_review import book

OURS, THEIRS = "11110000222", "33330000444"


def _line(clock, own, peer, sign, amount, balance):
    names = {OURS: "合成甲", THEIRS: "合成乙"}
    return [f"2041-03-02 {clock}", own, names[own], peer, names[peer], sign, f"{amount:.2f}", str(balance), "CNY",
            "", "转账", ""]


def test_the_first_screen_answers_while_a_writer_holds_the_database(client, make_case):
    cid = make_case("SYN first screen")
    register(client, cid, book("ours.csv", [_line("09:00:00", OURS, THEIRS, "贷", 100, 100),
                                            _line("10:00:00", OURS, THEIRS, "借", 40, 60)]))
    first_screen = ["/api/cases", f"/api/stats?case_id={cid}", f"/api/graph?case_id={cid}",
                    f"/api/flows?case_id={cid}&page=1&page_size=50"]
    before = {path: client.get(path) for path in first_screen}  # the case's analysis is set up once
    assert all(response.status_code == 200 for response in before.values())

    held, release = threading.Event(), threading.Event()

    def writer():
        with db.transaction():
            held.set()
            release.wait(60)

    holding = threading.Thread(target=writer)
    holding.start()
    try:
        assert held.wait(10)
        with ThreadPoolExecutor(len(first_screen)) as pool:
            answers = {path: pool.submit(client.get, path) for path in first_screen}
            for path, answer in answers.items():
                response = answer.result(timeout=30)  # waiting for the writer would wait 60 seconds
                assert response.status_code == 200, (path, response.text)
                assert response.json() == before[path].json(), path
    finally:
        release.set()
        holding.join()


def test_statistics_short_of_the_interactive_budget_borrow_the_write_headroom(client, make_case, monkeypatch):
    """A case whose projections outgrow the snapshot's interactive budget is computed in the
    background under the write headroom: the route answers at once (computing), never an error,
    and then answers what a fitting budget would have."""
    from app import funds_projection, stats_cache
    cid = make_case("SYN first screen short")
    register(client, cid, book("ours.csv", [_line("09:00:00", OURS, THEIRS, "贷", 100, 100)]))
    summary, borrowed = funds_projection.summary, []

    def short(*args, **kwargs):
        if db.in_read_snapshot():
            raise db.duckdb.OutOfMemoryException("Out of Memory Error: synthetic")
        borrowed.append(db._active_headroom is not None)
        return summary(*args, **kwargs)
    monkeypatch.setattr(funds_projection, "summary", short)
    response = client.get(f"/api/stats?case_id={cid}")
    assert response.status_code == 200 and response.json() == {"case_id": cid, "stats_status": "computing"}
    assert stats_cache.wait_idle(60) and borrowed == [True]
    borrowed_answer = client.get(f"/api/stats?case_id={cid}").json()
    monkeypatch.setattr(funds_projection, "summary", summary)
    with db.transaction():
        db.x("delete from case_stats_cache where case_id=?", [cid])
    assert borrowed_answer == client.get(f"/api/stats?case_id={cid}").json()
