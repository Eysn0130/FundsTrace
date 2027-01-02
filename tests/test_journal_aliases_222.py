"""Changes made through a shallow journal copy survive flushing and reopening the staged record."""
import copy
import gc
from contextlib import closing

import pytest

from app import import_staging as staging
from test_stage_batches_106 import records


def _update(record):
    result = {}
    result.update(record)
    return result


@pytest.mark.parametrize("extract", [
    copy.copy, dict, lambda r: {**r}, lambda r: r | {}, lambda r: {} | r, lambda r: dict(r.items()), _update,
], ids=["copy", "dict", "unpack", "union", "union-right", "items", "update"])
def test_shallow_record_copy_keeps_its_owning_journal(database, monkeypatch, extract):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 1)
    with closing(staging.PlanStore()) as store:
        entries = store.sequence("records")
        entries.extend(records(3))
        item = entries.at(1)
        copied = extract(item)
        copied["record_no"] = 22
        detached = copy.deepcopy(item)
        detached["details"]["reason"] = "独立副本"
        assert item["record_no"] == 1 and item["details"]["reason"] == "合成记录 1"
        notes = copied["details"]
        del item, copied
        store._clear_reads()
        gc.collect()
        notes["reason"] = "改后留待核对"
        assert entries.at(1)["details"]["reason"] == "改后留待核对"
        store.flush()
        store._clear_reads()
        del notes
        gc.collect()
        assert [e["details"]["reason"] for e in entries] == ["改后留待核对", "合成记录 2", "合成记录 3"]
        stale = extract(entries.at(1))["details"]
        entries.remove_positions([1])
        with pytest.raises(ValueError, match="closed"):
            stale["reason"] = "作废"
        assert entries.at(2)["details"]["reason"] == "合成记录 2"


def test_record_scope_wins_over_member_default_on_live_and_evicted_aliases(database):
    with closing(staging.PlanStore()) as store:
        entries = store.sequence("records")
        entries.extend(records(3))
        for i in (1, 2):
            store.bind_occurrence_fields(entries.at(i), {"occurrence_scope": f"行{i}"})
        notes = entries.at(1)["details"]
        store.flush()
        store.set_member_details({"合成.csv": {"occurrence_scope": "表", "family": "第一表组"}})
        assert notes.copy() == {"reason": "合成记录 1", "occurrence_scope": "行1", "family": "第一表组"}
        assert entries.at(2)["details"]["occurrence_scope"] == "行2"
        assert entries.at(3)["details"]["occurrence_scope"] == "表"
        del notes
        gc.collect()
        assert entries.at(1)["details"]["occurrence_scope"] == "行1"
        with store.preview_holds({}, {}):
            alias = {**entries.at(1)}["details"]
            alias["occurrence_scope"] = "另一个账簿"
            store.flush()
        with pytest.raises(ValueError, match="closed"):
            alias["occurrence_scope"] = "已回退"
        assert entries.at(1)["details"]["occurrence_scope"] == "行1"
