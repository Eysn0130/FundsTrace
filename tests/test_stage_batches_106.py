"""Lossless staged replay across eviction, rebinding and a failed preview."""
from contextlib import closing
import copy
import datetime as dt
from decimal import Decimal
import gc
import weakref
import zlib

import pytest

from app import import_staging as staging


def records(count):
    for number in range(1, count + 1):
        yield {"record_no": number, "member_path": "合成.csv", "source_row": number + 1,
               "details": {"reason": f"合成记录 {number}"}}


def rows(count):
    for number in range(1, count + 1):
        yield {"_source_row": number, "amount": Decimal("9007199254740993.01"),
               "balance": None if number % 2 else Decimal("-0.00"), "currency": "CNY",
               "trade_time": dt.datetime(2026, 1, 1, microsecond=number)}


@pytest.mark.parametrize("remove", ["remove_positions", "remove_numbers", "clear"])
def test_removed_positions_cannot_be_read_or_edited_through_old_aliases(database, monkeypatch, remove):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 1)
    with closing(staging.PlanStore()) as store:
        items = store.sequence("records")
        items.extend(records(4))
        survivor = items.at(3)
        held = items.at(2)["details"]
        if remove == "clear":
            items.clear()
        else:
            getattr(items, remove)(number for number in (2, 4))
            assert items[1] is survivor and items.at(3) is survivor
            survivor["details"]["reason"] = "仍有效"
            store.flush()
        with pytest.raises(KeyError):
            items.at(2)
        with pytest.raises(ValueError):
            held["reason"] = "已删除"
        items.append({"record_no": 5, "member_path": "合成.csv", "details": {}})
        assert items[-1] is items.at(5)
        assert not store._dirty


def test_ordinary_dictionary_edits_survive_eviction_and_consume_occurrence_binding(database, monkeypatch):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 2)
    with closing(staging.PlanStore()) as store:
        journal, facts = store.sequence("records"), store.sequence("rows")
        journal.extend(records(6))
        facts.extend(rows(6))
        row, record = facts.at(1), journal.at(1)
        staging.bind_occurrence_fields(row, record, "合成编号", "原范围")
        store.flush()
        row |= {"_occurrence_scope": "新范围"}
        assert row.popitem() == ("_occurrence_scope", "新范围")
        alias = record["details"]
        del record
        for _ in facts.with_records(journal):
            pass
        alias["reason"] = "晚改"
        store.flush()
        ref = weakref.ref(row)
        del row, alias
        gc.collect()
        assert ref() is None
        assert "_occurrence_scope" not in facts.at(1)
        assert facts.at(1)["_occurrence_key"] == "合成编号"
        assert journal.at(1)["details"]["reason"] == "晚改"
        assert store._con.execute("select count(*) from items where binding is not null").fetchone() == (0,)


def test_foreign_and_closed_records_cannot_partially_bind_a_live_row(database):
    with closing(staging.PlanStore()) as first, closing(staging.PlanStore()) as second:
        facts, journal = first.sequence("rows"), second.sequence("records")
        facts.extend(rows(2))
        journal.extend(records(2))
        row, record = facts[0], journal[0]
        with pytest.raises(ValueError):
            list(facts.with_records(journal))
        with pytest.raises(ValueError):
            first.bind_occurrence_fields(record, {"occurrence_scope": "其他计划"})
        for close in (False, True):
            if close:
                second.close()
            with pytest.raises(ValueError):
                staging.bind_occurrence_fields(row, record, "编号", "其他计划")
            assert "_occurrence_key" not in row and "occurrence_scope" not in record["details"]
            assert not first._bindings and not second._bindings


def test_interrupted_preview_rolls_back_flushed_and_pending_edits_and_revokes_aliases(database):
    with closing(staging.PlanStore()) as store:
        journal, facts = store.sequence("records"), store.sequence("rows")
        journal.extend(records(4))
        facts.extend(rows(4))
        plan = {"records": journal, "rows": facts}
        stats = {"ok": 4}
        with pytest.raises(RuntimeError, match="synthetic interruption"):
            with store.preview_holds(plan, stats):
                plan["extra"] = True
                stats["ok"] = 3
                alias = journal.at(1)["details"]
                alias["reason"] = "临时变更"
                facts.remove_numbers({2})
                facts.at(3)["amount"] = Decimal("1.00")
                raise RuntimeError("synthetic interruption")
        assert list(journal) == list(records(4))
        assert list(facts) == list(rows(4))
        assert stats == {"ok": 4} and "extra" not in plan
        assert store._con.execute("pragma journal_mode").fetchone() == ("off",)
        with pytest.raises(ValueError):
            alias["reason"] = "过期"


@pytest.mark.parametrize("scan", ["iter", "select", "with_records", "journal_with_rows"])
def test_suspended_scan_does_not_republish_an_edited_or_removed_next_row(database, monkeypatch, scan):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 1)
    with closing(staging.PlanStore()) as store:
        journal, facts = store.sequence("records"), store.sequence("rows")
        journal.extend(records(6))
        facts.extend(rows(6))

        def read():
            if scan == "iter":
                yield from facts
            elif scan == "select":
                yield from facts.select(lower=1, upper=6)
            elif scan == "with_records":
                for row, _ in facts.with_records(journal):
                    yield row
            else:
                for _, row in journal.journal_with_rows(facts):
                    yield row

        stream = read()
        assert next(stream)["_source_row"] == 1
        facts.at(2)["amount"] = Decimal("0.01")
        store.flush()
        facts.at(5)  # Evict the edit before the already open SQLite cursor advances.
        assert next(stream)["amount"] == Decimal("0.01")
        facts.remove_positions([3])
        if scan == "journal_with_rows":
            assert next(stream) is None
        assert [row["_source_row"] for row in stream] == [4, 5, 6]
        with pytest.raises(KeyError):
            facts.at(3)
        stream = read()
        next(stream)
        store.close()
        with pytest.raises(ValueError, match="closed"):
            next(stream)


def packed(raw):
    return len(raw).to_bytes(8, "big") + zlib.compress(raw)


def outcome(read):
    try:
        return ("value", staging._encode_value(read()))
    except Exception as exc:
        return (type(exc), str(exc))


def test_staged_stream_fallback_and_failure_order_match_the_python_codec(database, monkeypatch):
    valid = staging._encode_value(next(rows(1)))
    envelope = packed(valid)
    unusual = staging._encode_value({"bytes": b"\x00\xff", "set": {None, 5}, "large": 1 << 90})
    candidates = [
        envelope, packed(unusual), packed(b' ["d", [["key", ["v", "\\u4e2d"]]]] '),
        envelope[:8], envelope[:-1], envelope + b"!", envelope + zlib.compress(b""),
        envelope[:-1] + bytes([envelope[-1] ^ 1]),
        (len(valid) + 1).to_bytes(8, "big") + envelope[8:],
        (len(valid) - 1).to_bytes(8, "big") + envelope[8:],
        (staging.MAX_SPOOL_BYTES + 1).to_bytes(8, "big") + envelope[8:],
        packed(b'["d",[["key",["z","2026-99"]]]]'),
        packed(b'["d",[["key",["m","invalid"]]]]'),
        packed(b'["d",[["key",["v",00]]]]'), packed(b'["d",[["key",["v","\x1f"]]]]'),
        packed(valid[:-2]), packed(valid + b"x"), packed(b"\x80"), packed(b'["?",3]'), envelope,
    ]
    with monkeypatch.context() as python:
        python.setattr(staging, "_native", None)
        expected = [outcome(lambda: staging._decode_value(staging._unpack_value(p))) for p in candidates]
    with closing(staging.PlanStore()) as store:
        items = store.sequence("rows")
        items.extend(rows(len(candidates)))
        store._con.executemany("update items set payload=? where kind='rows' and position=?",
                               ((p, i) for i, p in enumerate(candidates, 1)))
        stream = iter(items)
        # Read the valid prefix first. Only asking for the next item can raise.
        for index in range(4):
            assert outcome(lambda: next(stream)) == expected[index]
        for index, reference in enumerate(expected, 1):
            assert outcome(lambda: items.at(index)) == reference
        assert not store._dirty


def test_repeated_text_is_compared_in_full_and_never_shares_mutable_children(database, monkeypatch):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 3)
    names = ["等长甲", "等长乙", '引号"', "换行\n", "\\u001f", "\x1f", "中" * 32, "中" * 33]
    values = []
    for number, row in enumerate(rows(33)):
        word = names[number % len(names)]
        notes = {str(k): word for k in range(53)}
        notes[word] = word + "\t" + names[(number + 1) % len(names)]
        values.append({**row, "details": notes, "tuple": (False, 0, -0.0, None), "raw": [word, {"键": word}]})
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(values)
        for expected, actual in zip(values, facts, strict=True):
            assert staging._encode_value(actual) == staging._encode_value(expected)
            assert type(actual["amount"]) is Decimal and type(actual["trade_time"]) is dt.datetime
            assert type(actual["tuple"]) is tuple and type(actual["raw"]) is list
            assert list(actual) == list(expected)
            if actual["balance"] is not None:
                assert actual["balance"].as_tuple() == Decimal("-0.00").as_tuple()
        a, b = facts.at(1), facts.at(9)
        a["details"]["0"] = "局部改动"
        assert b["details"]["0"] == values[8]["details"]["0"]
        assert facts.at(1) is a and facts.at(9) is b
        with pytest.raises(AttributeError):
            a._staged_identity = ("rows", 9)


@pytest.mark.parametrize("chunk,byte_limit", [(1, 128), (3, 512), (8, 2 * 1024 * 1024)])
def test_read_and_write_limits_keep_spilled_copies_and_large_singletons(database, monkeypatch, chunk, byte_limit):
    monkeypatch.setattr(staging, "PLAN_CHUNK", chunk)
    monkeypatch.setattr(staging, "PLAN_CHUNK_BYTES", byte_limit)
    monkeypatch.setattr(staging, "MEMORY_PAYLOAD_BYTES", 0)
    with closing(staging.DetailsPool()) as pool, closing(staging.PlanStore()) as store:
        packed_notes = pool.pack({"reason": "原件"})
        old = copy.copy(packed_notes)
        packed_notes["reason"] = "修订"
        expected = list(records(11))
        expected[0]["details"] = old
        expected[1]["details"] = packed_notes
        expected[5]["details"]["reason"] = "大" * 25000
        assert pool._spool_bytes > 0
        items = store.sequence("records")
        items.extend(expected)
        expected = copy.deepcopy(expected)
        pool.close()
        for index, record in enumerate(items):
            assert record == expected[index]
            assert len(store._cache) <= chunk and (store._read_bytes <= byte_limit or len(store._cache) == 1)
            record["details"]["reason"] += "！"
            expected[index]["details"]["reason"] += "！"
            assert len(store._dirty) < chunk and store._dirty_bytes < byte_limit
        store.flush()
        assert copy.deepcopy(list(items)) == expected
        assert store.peak_dirty_records <= chunk and store.peak_read_records <= chunk


@pytest.mark.parametrize("binding", ['{"amount":"0.01"}', '{"_occurrence_key":"无范围"}',
                                     '{"_occurrence_scope":false}', '{'])
def test_malformed_binding_is_not_swallowed_by_the_fast_path(database, binding):
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(rows(3))
        store._con.execute("update items set binding=? where kind='rows' and position=2", [binding])
        stream = iter(facts)
        assert next(stream)["_source_row"] == 1
        with pytest.raises(ValueError):
            next(stream)
        assert ("rows", 2) not in store._live
        assert facts.at(3)["_source_row"] == 3


def test_forward_lookup_does_not_decode_a_page_over_and_over_when_only_part_fits(database, monkeypatch):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 16)
    monkeypatch.setattr(staging, "PLAN_CHUNK_BYTES", 1300)
    with closing(staging.PlanStore()) as store:
        journal = store.sequence("records")
        journal.extend({"record_no": i, "details": {"a": "x" * 225}} for i in range(1, 201))
        assert [journal[i]["record_no"] for i in range(200)] == list(range(1, 201))
        assert 1 < store.peak_read_records < staging.PLAN_CHUNK
        assert store.peak_read_bytes <= staging.PLAN_CHUNK_BYTES
        assert store.decode_calls == 200
        assert store.read_queries <= 60  # At least four records fit per read, except page tails.


def test_rollback_revokes_paused_reader_and_compact_write_handle(database):
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(rows(5))
        with store.preview_holds({}, {}):
            facts.at(2)["amount"] = Decimal("3.00")
            snapshots = staging.row_facts(facts)
            reader = iter(facts)
            assert next(reader)["_source_row"] == 1
        # Detached facts remain readable. Their old edit authority ended at rollback.
        assert snapshots[1]["amount"] == Decimal("3.00")
        with pytest.raises(ValueError):
            next(reader)
        with pytest.raises(ValueError):
            snapshots[1].update({"amount": Decimal("8.00")})
        assert list(facts) == list(rows(5))


def test_shallow_copy_never_acquires_the_originals_dirty_tracking_identity(database):
    with closing(staging.PlanStore()) as store:
        journal = store.sequence("records")
        journal.extend(records(2))
        item = journal.at(1)
        shallow, deep = copy.copy(item), copy.deepcopy(item)
        shallow["source_row"] = 99
        assert item["source_row"] == 2 and not store._dirty
        shallow["details"]["reason"] = "浅拷贝"
        assert item["details"]["reason"] == "浅拷贝" and deep["details"]["reason"] == "合成记录 1"
        assert list(store._dirty) == [("records", 1)]


def test_held_alias_checks_after_deletion_are_batched_and_survive_interrupted_input(database, monkeypatch):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 8)
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(rows(65))
        held = list(facts)
        selects = []
        store._con.set_trace_callback(lambda sql: selects.append(sql) if sql.lower().startswith("select") else None)
        try:
            facts.remove_numbers({1, 19, 63})
        finally:
            store._con.set_trace_callback(None)
        assert len(selects) <= 1 + 9  # One count and at most nine groups of eight positions.
        assert facts.at(62) is held[61]

        def interrupted():
            yield 62
            raise RuntimeError("synthetic cancellation")

        with pytest.raises(RuntimeError, match="synthetic cancellation"):
            facts.remove_positions(interrupted())
        assert len(facts) == 61 and facts.at(64) is held[63]
        for number in (1, 19, 62, 63):
            with pytest.raises(KeyError):
                facts.at(number)
            with pytest.raises(ValueError):
                held[number - 1]["amount"] = Decimal("2.00")


def test_one_physical_position_cannot_gain_a_second_identity_by_sql_coercion(database):
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(rows(3))
        first = facts.at(1)
        for position in ("1", 1.0, True):
            with pytest.raises(KeyError):
                facts.at(position)
        assert facts[0] is first


def test_larger_edits_reprice_the_read_cache_and_the_next_write(database, monkeypatch):
    monkeypatch.setattr(staging, "PLAN_CHUNK_BYTES", 1024)
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(rows(3))
        a, b = facts.at(1), facts.at(2)
        a["text"] = "甲" * 160
        b["text"] = "乙" * 160
        store.flush()
        assert store._read_bytes == sum(len(staging._encode_value(row)) for row in store._cache.values())
        assert store._read_bytes <= staging.PLAN_CHUNK_BYTES and len(store._cache) == 1
        a["text"] = "改"
        b["text"] = "改"
        assert not store._dirty  # The two input rows now exceed the flush budget.


def test_only_occurrence_text_can_be_overlaid_even_on_a_live_alias(database):
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(rows(2))
        row = facts.at(1)
        for invalid in ({"amount": "0.01"}, {"_occurrence_scope": False}, {"_occurrence_key": "无范围"}):
            with pytest.raises(ValueError):
                store.bind_occurrence_fields(row, invalid)
        assert row == next(rows(1)) and not store._bindings and not store._dirty


def test_native_reader_is_used_through_its_limit_and_returns_larger_items_to_python(database, monkeypatch):
    if staging._native is None:
        pytest.skip("requires the native staging reader")
    unpack, fallback = staging._unpack_value, []

    def observe(payload):
        fallback.append(int.from_bytes(payload[:8], "big"))
        return unpack(payload)

    monkeypatch.setattr(staging, "_unpack_value", observe)
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        sizes = (65535, 65536, 65537, 65536)
        header = len(staging._encode_value({"text": ""}))
        facts.extend({"text": "a" * (size - header)} for size in sizes)
        assert [len(row["text"]) + header for row in facts] == list(sizes)
        assert fallback == [65537]
        assert store.decode_calls == len(sizes) and store.decoded_bytes == sum(sizes)


def test_a_paused_sequence_cannot_be_redirected_to_a_different_store_or_kind(database):
    with closing(staging.PlanStore()) as first, closing(staging.PlanStore()) as second:
        original, other = first.sequence("rows"), second.sequence("rows")
        original.extend(rows(3))
        other.extend(dict(row, amount=Decimal("0.02")) for row in rows(3))
        with closing(iter(original)) as stream:
            assert next(stream)["_source_row"] == 1
            with pytest.raises(AttributeError):
                original.store = second
            with pytest.raises(AttributeError):
                original.kind = "records"
            assert next(stream)["amount"] == Decimal("9007199254740993.01")
        assert other.at(2)["amount"] == Decimal("0.02")


def test_a_binding_rejected_for_the_second_items_role_cannot_modify_the_first(database):
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(rows(3))
        row, wrong = facts.at(1), facts.at(2)
        with pytest.raises(ValueError):
            staging.bind_occurrence_fields(row, wrong, "合成流水", "合成范围")
        assert row == next(rows(1)) and not store._bindings


def test_unencodable_occurrence_text_does_not_change_the_live_or_persisted_binding(database):
    with closing(staging.PlanStore()) as store:
        facts = store.sequence("rows")
        facts.extend(rows(2))
        row = facts.at(1)
        store.bind_occurrence_fields(row, {"_occurrence_scope": "已核"})
        store.flush()
        before = store._read_bytes
        with pytest.raises(UnicodeEncodeError):
            store.bind_occurrence_fields(row, {"_occurrence_scope": "\ud800"})
        assert row["_occurrence_scope"] == "已核" and store._read_bytes == before
        assert not store._bindings
        del row
        store._clear_reads()
        assert facts.at(1)["_occurrence_scope"] == "已核"
