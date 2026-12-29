from itertools import product
import json

from app.services.decisions import trace_route
from . import cards, oracle, tracing, windows, wire


def test_windows():
    cases = windows.sample()
    assert set(cases) == set(oracle.TRACE)
    for name, window in cases.items():
        result = tracing.trace(window)
        assert result["shares"] == oracle.TRACE[name], name
        if name in {"t01", "t11", "t14"}:
            assert result["draw"] == ["000082", "000083"]
        else:
            assert not result["draw"]
    assert tracing.trace(cases["t10"])["status"] == "open_peer"


def test_small_joint_witnesses():
    from dataclasses import replace
    for opening, credit, first, second in product(range(6), range(1, 7), range(1, 7), range(1, 7)):
        possible = oracle.feasible(opening, credit, [first, second])
        rows = [replace(row, amount=value, post=None)
                for row, value in zip(windows.BASE.rows, [credit, first, second], strict=True)]
        actual = tracing.allocate(opening, rows)
        if not possible:
            assert actual["status"] == "inconsistency"
            continue
        assert actual["status"] == "ok"
        for i, item in enumerate(actual["targets"]):
            for key, extreme in (("min", min), ("max", max)):
                assert item[key] == extreme(p[i] for p in possible)
                entries = item[key+"_witness"]["entries"]
                assert [entry["id"] for entry in entries] == list(windows.BASE.manifest)
                allocation = tuple(entry["source_amount"] for entry in entries[1:])
                assert allocation in possible and allocation[i] == item[key]
    joint = oracle.feasible(3, 3, [3, 3])
    assert (3, 3) not in joint and {(0, 3), (3, 0)} <= joint


def test_trace_card():
    assert trace_route.MODEL_PATH is False
    packet, inquiry = cards.destination(windows.sample()["t02"])
    report = wire.probe(packet, (("R1", .91), ("R2", .92)), "RANGE")
    assert set(inquiry.dossier.rivals) == {"row:R1", "row:R2", "opening:balance"}
    assert report["blind_choice"] == "RANGE" and not report["review_gate"]["passed"]
    state = json.loads(json.loads(report["wire"])["state"])
    assert state["全部候选出账"] == ["R1", "R2"]
    assert state["记录"]["R0"]["按列顺序的原值"][4:6] == ["0.05", "0.08"]
    assert state["记录"]["R2"]["按列顺序的原值"][7] == "000083"


def test_masked_endpoint():
    from dataclasses import replace
    for name in ["000-000", "?", "未知", "SYN-***-12", "N/A", "   ", "甲"]:
        window = replace(windows.BASE, rows=(windows.X, replace(windows.Y, peer=name), windows.Z))
        result = tracing.trace(window)
        assert not result["draw"] and result["status"] == "open_peer", name
