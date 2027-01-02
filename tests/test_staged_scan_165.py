"""Ordered replay of packed records, alternating live aliases and edited evidence."""
from contextlib import closing
from decimal import Decimal
import json
import random
import zlib

import pytest

from app import import_staging as staging


@pytest.mark.parametrize("journal_first", [False, True])
def test_paired_reads_reuse_exact_text_without_sharing_mutable_children(database, monkeypatch, journal_first):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 1)
    with closing(staging.PlanStore()) as store:
        rows, records = store.sequence("rows"), store.sequence("records")
        rows.extend({"_source_row": i, "label": "合成流水", "amount": Decimal("-0.00")} for i in (1, 2, 3))
        records.extend({"record_no": i, "member_path": "合成原件", "details": {"note": '引号"\n'}}
                       for i in (1, 2, 3))
        pairs = records.journal_with_rows(rows) if journal_first else rows.with_records(records)
        first, second = next(pairs), next(pairs)
        r1, a = first[::-1] if journal_first else first
        r2, b = second[::-1] if journal_first else second
        assert rows.at(1) is r1 and records.at(2) is b
        assert r1["label"] == r2["label"] == "合成流水"
        assert a["member_path"] == b["member_path"] == "合成原件"
        assert r1["amount"].as_tuple() == Decimal("-0.00").as_tuple()
        if staging._native is not None:
            # Alternating the two shapes should no longer evict each other's short strings.
            assert r1["label"] is r2["label"]
            assert a["member_path"] is b["member_path"]
        a["details"]["note"] = "只改第一笔"
        assert b["details"]["note"] == '引号"\n'
        records.at(3)["details"]["note"] = "改未读记录"
        store.flush()
        rows.at(3)  # Evict the changed record while the joined scan is paused.
        last = next(pairs)
        assert (last[0] if journal_first else last[1])["details"]["note"] == "改未读记录"
        assert list(pairs) == [] and not store._readers
        assert [r["details"]["note"] for r in records] == ["只改第一笔", '引号"\n', "改未读记录"]


def test_equal_occurrence_bindings_do_not_authorize_other_records_or_survive_rollback(database, monkeypatch):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 1)
    scopes = ['同一"范围', '同一"范围', '同一"範围', "另一个范围" * 250]
    with closing(staging.PlanStore()) as store:
        records = store.sequence("records")
        records.extend({"record_no": i, "member_path": "合成", "details": {"note": str(i)}}
                       for i in range(1, 5))
        for rec, scope in zip(records, scopes, strict=True):
            store.bind_occurrence_fields(rec, {"occurrence_scope": scope})
        del rec
        store.flush()
        store.set_member_details({"合成": {"occurrence_scope": "家族范围", "family": "合成"}})
        with store.preview_holds({}, {}):
            first, second = records.at(1), records.at(2)
            assert first._staged_binding is not second._staged_binding
            del first["details"]["occurrence_scope"]
            assert second["details"]["occurrence_scope"] == scopes[1]
            store.flush()
        assert store._record_binding is None
        with pytest.raises(ValueError, match="closed"):
            second["details"]["note"] = "过期"
        assert [r["details"].copy() for r in records] == [
            {"note": str(i), "occurrence_scope": scope, "family": "合成"}
            for i, scope in enumerate(scopes, 1)]
        assert store._record_binding[2] <= 256
    assert store._record_binding is None


def test_extend_takes_each_snapshot_before_advancing_the_input(database, monkeypatch):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 2)
    with closing(staging.PlanStore()) as store:
        records = store.sequence("records")
        sizes, raw = [], []

        def changing():
            item = {"details": {}}
            for i in range(1, 7):
                item["record_no"] = i
                item["details"]["note"] = str(i) + '\t"合成\\' * (i * 5)
                raw.append(json.dumps(staging._wire(item), ensure_ascii=False, separators=(",", ":")).encode())
                yield item
                sizes.append(len(records))
            item["details"].clear()

        records.extend(changing())
        assert sizes == [0, 0, 2, 2, 4, 4] and store.write_batches == 3
        payloads = [p for p, in store._con.execute("select payload from items order by position")]
        assert [int.from_bytes(p[:8], "big") for p in payloads] == list(map(len, raw))
        assert [zlib.decompress(p[8:]) for p in payloads] == raw
        assert [staging._encode_value(r) for r in records] == raw


def test_each_packed_stream_is_independent_through_fallback_and_dirty_flush(database, monkeypatch):
    monkeypatch.setattr(staging, "MEMORY_PAYLOAD_BYTES", 0)
    rng = random.Random(165)
    with closing(staging.DetailsPool()) as pool, closing(staging.PlanStore()) as store:
        items = store.sequence("records")
        notes = ["", "常量" * 30000, rng.randbytes(32768).hex(), "本行", "常量" * 30000, "末行"]
        data = [{"record_no": i, "details": pool.pack({"note": note}), "tag": b"\x00\xff" if i == 3 else None}
                for i, note in enumerate(notes, 1)]
        expected = [staging._wire(item) for item in data]
        items.extend(data)
        assert pool._spool_bytes > 0
        pool.close()

        def check_streams():
            cursor = store._con.execute("select payload from items order by position")
            for (payload,), value in zip(cursor, expected, strict=True):
                raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
                assert int.from_bytes(payload[:8], "big") == len(raw)
                reader = zlib.decompressobj()
                assert reader.decompress(payload[8:]) == raw
                assert reader.eof and not reader.unused_data and not reader.unconsumed_tail

        check_streams()
        for i, rec in enumerate(items, 1):
            rec["details"]["note"] += f"修订{i}"
            expected[i - 1] = staging._wire({"record_no": i, "details": {"note": notes[i - 1] + f"修订{i}"},
                                             "tag": b"\x00\xff" if i == 3 else None})
        store.flush()
        assert store.write_batches == 2
        check_streams()


def test_a_refused_item_does_not_publish_the_preceding_pending_chunk(database, monkeypatch):
    monkeypatch.setattr(staging, "PLAN_CHUNK", 2)
    with closing(staging.PlanStore()) as store:
        rows = store.sequence("rows")
        with pytest.raises(ValueError, match="unsupported staged value"):
            rows.extend([{"_source_row": 1}, {"_source_row": 2}, {"unsupported": object()}])
        assert not len(rows) and store.write_batches == 0 and list(rows) == []
        rows.extend([{"_source_row": 1}, {"_source_row": 2}])
        assert [r["_source_row"] for r in rows] == [1, 2]


@pytest.mark.parametrize("kind", ["records", "rows"])
def test_overlay_rejection_is_local_to_the_requested_item(database, kind):
    name = "occurrence_scope" if kind == "records" else "_occurrence_scope"
    other = "_occurrence_scope" if kind == "records" else "occurrence_scope"
    good = json.dumps({name: "有效"}, ensure_ascii=False, separators=(",", ":"))
    with closing(staging.PlanStore()) as store:
        items = store.sequence(kind)
        items.extend({"details": {}} for _ in range(3))
        store._con.execute("update items set binding=?", [good])
        for damaged in (good + "!", good[:-1], good.replace(name, other),
                        good.replace('"有效"', "false"), good[:-1] + ',"amount":"0.01"}',
                        "\ufeff" + good, good.replace("有效", "\x1f"), good.encode()):
            store._con.execute("update items set binding=? where position=2", [damaged])
            stream = iter(items)
            assert next(stream)._staged_binding == {name: "有效"}
            with pytest.raises((ValueError, AttributeError)) as actual:
                next(stream)
            with pytest.raises(type(actual.value)) as expected:
                staging._occurrence_fields(kind, json.loads(damaged))
                damaged.encode("utf-8")
            assert type(actual.value) is type(expected.value) and str(actual.value) == str(expected.value)
            assert not store._readers and (kind, 2) not in store._live
        assert items.at(3)._staged_binding == {name: "有效"}


def test_binding_sizes_and_key_order_follow_the_original_json():
    for text in ['{"_occurrence_scope":"范围","_occurrence_key":"键"}',
                 '{"_occurrence_key":"键","_occurrence_scope":"范围"}',
                 '{"_occurrence_scope":"前","_occurrence_scope":"后"}',
                 r'{"_occurrence_scope":"\u4e2d\n\"\\\u001f"}',
                 ' {"_occurrence_scope" : "值"} ',
                 '{"_occurrence_scope":"' + "文" * 300 + '"}']:
        fields, size = staging._read_binding("rows", text)
        assert list(fields.items()) == list(json.loads(text).items())
        assert size == len(text.encode("utf-8"))


def test_intersecting_token_slots_match_complete_keys_and_values(database):
    def notes(n):
        return {f"键{k}": f'等长{n % 2}"\\\n{k}' for k in range(105)}

    with closing(staging.PlanStore()) as store:
        rows, records = store.sequence("rows"), store.sequence("records")
        rows.extend({"_source_row": i, "data": notes(i)} for i in range(1, 6))
        records.extend({"record_no": i, "details": notes(i + 1)} for i in range(1, 6))
        for i, (rec, row) in enumerate(records.journal_with_rows(rows), 1):
            assert list(rec["details"].items()) == list(notes(i + 1).items())
            assert list(row["data"].items()) == list(notes(i).items())
        assert i == 5


def test_long_strings_preserve_escapes_and_reject_unescaped_controls_and_missing_quotes():
    for size in (4095, 4096, 4097, 65537):
        prefix = "文" * (size // 3) + "x" * (size % 3)
        for suffix in ('"引号', "\\末尾", "\n换行", "\x00\x1f", "😀", ""):
            notes = {prefix + "键": prefix + suffix}
            raw = json.dumps(notes, ensure_ascii=False, separators=(",", ":")).encode()
            assert staging._encode_notes(notes) == raw
            assert staging._decode_notes(raw) == notes
            tagged = json.dumps(staging._wire(notes), ensure_ascii=False, separators=(",", ":")).encode()
            assert staging._encode_value(notes) == tagged
            assert staging._decode_value(tagged) == notes
        for tail in (b'\x1f"}', b'\x00\\"end"}', b'\\', b''):
            broken = b'{"key":"' + prefix.encode() + tail
            with pytest.raises(json.JSONDecodeError) as expected:
                json.loads(broken)
            with pytest.raises(json.JSONDecodeError) as actual:
                staging._decode_notes(broken)
            assert str(actual.value) == str(expected.value)


def test_native_refusals_reuse_neither_a_mutable_input_nor_a_failed_decoding(database, monkeypatch):
    native = staging._native
    if native is None:
        pytest.skip("requires the native staging codec")
    encode, decode = native.encode_value, native.decode_value
    writes, reads, refused = [], [], []

    class RefuseCompression:
        def pack(self, raw):
            refused.append(raw)
            raise native.Declined

    def writing(item):
        writes.append(item["_source_row"])
        return encode(item)

    def reading(raw):
        reads.append(len(raw))
        return decode(raw)

    monkeypatch.setattr(native, "StagedWriter", RefuseCompression)
    monkeypatch.setattr(native, "encode_value", writing)
    monkeypatch.setattr(native, "decode_value", reading)
    data = [{"_source_row": 1, "unsupported": {1, 2}}, {"_source_row": 2, "wide": "大" * 23000},
            {"_source_row": 3, "amount": Decimal("9007199254740993.01")}]
    with closing(staging.PlanStore()) as store:
        rows = store.sequence("rows")
        rows.extend(data)
        assert writes == [1, 2, 3] and len(refused) == 3
        assert list(rows) == data
        assert len(refused[1]) > 65536 and reads == [len(refused[1])]
        assert store.decode_calls == 3 and store.decoded_bytes == sum(map(len, refused))
