"""Synthetic differential check of the ordered payload overlay, with no live database."""
from decimal import Decimal

from app import funds_projection as projection, native


def test_edge_overlay(monkeypatch):
    cols = ("fact_pending_reference fact_time_pending fact_pair_pending fact_single_posting fact_status "
            "fact_event_id observation_count observation_ids observation_amount observation_currency "
            "observation_balance amount currency balance fact_rep_id mirror_role mirror_peer_id "
            "same_side_role same_side_kept_id").split()
    monkeypatch.setattr(projection.db, "q_raw", lambda sql, params: payload)
    calls = []
    if getattr(native.module, "edge_overlay", None):
        real = native.module.edge_overlay

        def counted(*args):
            result = real(*args)
            calls.append(len(result))
            return result

        monkeypatch.setattr(native.module, "edge_overlay", counted)

    def run(flag):
        monkeypatch.setenv("FUNDS_TRACE_EDGE_OVERLAY", flag)
        try:
            return [list(row.items()) for row in projection._page_rows(
                "", [], facts, False, ("synthetic", []), edge_page=True)]
        except (ValueError, KeyError, TypeError) as exc:
            return type(exc), exc.args

    for count in (499, 500, 501, 1001):
        for start in range(0, count, 500):
            ids = range(2**53 + start, 2**53 + min(start + 500, count))
            facts = [dict(dict.fromkeys(cols), case_id=7, id=i, amount=Decimal("9007199254740993.07"),
                          currency="001", observation_ids=[str(i)]) for i in ids]
            payload = [dict(id=i, amount=None, currency=None, balance=None, case_id=7, summary="<文本>") for i in reversed(ids)]
            expected = run("0")
            assert expected == run("1")
            assert [dict(row)["id"] for row in expected] == list(ids)
            assert payload[0]["amount"] is None
    if getattr(native.module, "edge_overlay", None):
        assert calls == [499, 500, 500, 1, 500, 500, 1]

    payload[0]["summary"] = "changed"
    assert run("0") == run("1")
    payload[0]["case_id"] = 8
    assert run("0") == run("1") and run("1")[0] is ValueError
    payload[0]["case_id"] = 7
    facts *= 2
    payload.append(dict(payload[0], summary="last"))
    assert run("0") == run("1")
    del payload[0]["id"]
    assert run("0") == run("1") and run("1")[0] is KeyError
    payload.pop(0)
    facts.pop()
    del facts[0]["amount"]
    assert run("0") == run("1") and run("1")[0] is KeyError


def test_complete_ordered_edge_reads_use_the_native_primitive_only_after_scope_checks(client, make_case, flow_row, monkeypatch):
    from app import db, importer

    case = make_case("SYN ordered membership")
    other = make_case("SYN independent canvas")
    rows = [flow_row(trade_no=f"M-{i}", amount=Decimal("11.07"), currency="USD" if i % 3 else "CNY",
                     trade_time=f"2030-04-{1 + i // 60:02} 09:{i % 60:02}:00") for i in range(501)]
    importer.commit_rows("synthetic.csv", "A", rows, case_id=case)
    ids = [str(row["id"]) for row in db.q_raw("select id from flows where case_id=? order by trade_time,id", [case])]
    assert len(ids) == 501
    client.post("/api/track", json={"case_id": case, "flow_ids": ids}).raise_for_status()
    actual = getattr(native.module, "edge_overlay", None)
    calls = []

    def counted(*args):
        response = actual(*args)
        calls.append(len(response))
        return response

    if actual:
        monkeypatch.setattr(native.module, "edge_overlay", counted)

    def request(bound, page, mode, *, ordered=True):
        monkeypatch.setenv("FUNDS_TRACE_EDGE_OVERLAY", mode)
        return client.get("/api/flows", params={"case_id": bound, "canvas_id": 0, "ids": ",".join(reversed(ids)),
                                                   "tracked": 1, "size": 500, "edge_order": ordered, "page": page,
                                                   "granularity": "events"}).raise_for_status().json()

    for page in (1, 2, 1):
        reference = request(case, page, "0")
        before = len(calls)
        result = request(case, page, "1")
        assert reference == result and result["total"] == 501
        assert [str(row["id"]) for row in result["rows"]] == ids[(page - 1) * 500:page * 500]
        assert all(row["amount"] == "11.07" for row in result["rows"])
        if actual:
            assert calls[before:] == [len(result["rows"])]
    before = len(calls)
    assert not request(other, 1, "1")["rows"]
    assert request(case, 1, "1", ordered=False) == request(case, 1, "0", ordered=False)
    assert len(calls) == before
