"""A table of many rows under one payer, payee and second reads in linear work.

Rows sharing the guard key (time, amount, currency, accounts) but stating their
own transaction numbers are distinct facts. ``held_rows`` compares each row
with the rows of its own facts (and with rows read in alternate columns or
unreadable in an archive), never with every row of the key: on 5ba4378a a
20,003-row synthetic table took minutes to preview (quadratic pair scans), so
the installed import-recovery smoke timed out. Synthetic data only.
"""
import time

from app import importer
from app.services import import_posting_overlap as overlap

HEAD = "流水号,交易时间,付款账号,收款账号,交易金额,币种,摘要"


def _csv(count):
    rows = [f"SYN-{index:06d},2026-01-01 10:00:00,000SYN-A,000SYN-B,{'123.45' if index % 2 == 0 else '0.55'},CNY,synthetic"
            for index in range(count)]
    # Three exact repeats: the same physical facts twice and three times.
    return "\n".join([HEAD, *rows, rows[0], rows[1], rows[0], ""]).encode("utf-8")


def _counted(monkeypatch):
    calls = {"alternate": 0, "text_only": 0, "posting_key": 0}

    def wrap(owner, name, label):
        original = getattr(owner, name)

        def counting(*args, **kwargs):
            calls[label] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, counting)

    wrap(overlap, "_alternate", "alternate")
    wrap(overlap, "_text_only_difference", "text_only")
    wrap(importer, "_posting_key", "posting_key")
    return calls


def _preview(client, case_id, count):
    response = client.post(f"/api/v1/cases/{case_id}/imports/preview",
                           files={"file": (f"SYN-{count}.csv", _csv(count), "text/csv")})
    assert response.status_code == 200, response.text
    view = response.json()
    assert (view["stats"]["total"], view["stats"]["ok"], view["stats"]["skipped"]) == (count + 3, count + 3, 0)
    return view


def test_rows_of_one_key_are_compared_in_linear_work(client, make_case, monkeypatch):
    calls = _counted(monkeypatch)
    measured = {}
    for count in (2000, 8000):
        for name in calls:
            calls[name] = 0
        _preview(client, make_case(f"SYN cost {count}"), count)
        measured[count] = dict(calls)
    print("synthetic_overlap_cost", measured)
    for count, found in measured.items():
        # Each row meets its own fact class (here one row, or the three
        # repeats); the former all-pairs scans made about count**2 / 2 calls.
        assert found["alternate"] <= 4 * count
        assert found["text_only"] <= 4 * count
        assert found["posting_key"] <= 8 * count
    for name in calls:
        assert measured[8000][name] <= 6 * max(measured[2000][name], 1)


def test_the_repeated_rows_are_still_written_once(client, make_case):
    case_id = make_case("SYN cost receipt")
    view = _preview(client, case_id, 2000)
    started = client.post(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/commit",
                          json={"mode": view["mode"], "mapping": view["mapping"],
                                "self_accounts": [], "mark_accounts": []})
    assert started.status_code == 200 and started.json()["started"] is True
    deadline = time.monotonic() + 120
    while (job := client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}").json())["stage"] not in ("done", "error"):
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert job["stage"] == "done", job
    result = job["result"]
    assert (result["total"], result["ok"], result["rows_dup"], result["skipped"]) == (2003, 2000, 3, 0)
    stats = client.get(f"/api/v1/cases/{case_id}/stats").json()
    assert stats["flows"] == 2000
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "124000.00"}]
