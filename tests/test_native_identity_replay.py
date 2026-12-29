"""The snapshot stream is still authoritative when native replay is available."""
import hashlib
import json
from random import Random

import pytest

from app import evidence_resolution as evidence, native

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust identity replay")


def test_occurrences_keep_scope_ordinal_digest_and_null_flow_even_after_sql_spill(database, monkeypatch):
    monkeypatch.setattr(evidence, "_replay_memory", lambda: 3 * 8192)
    seed = hashlib.sha256(b"SYN").digest()
    rows = [("book", 1, None, seed), ("book", 1, 0, seed), ("book", 2, 0, seed),
            ("other", 1, None, seed), ("book", 1, 0, bytes(32)), ("book", 1, -2**63, seed)]
    with evidence._ResolutionStaging() as staging:
        for _ in range(2):
            with staging.seen() as seen:
                for row in rows:
                    assert seen.admit(row)
                assert staging.connection.execute("select count(*) from resolution_seen").fetchone()[0] == 3
                for row in reversed(rows):
                    assert not seen.admit(row)
            assert staging.connection.execute("select count(*) from resolution_seen").fetchone()[0] == 0


def test_identity_tape_preserves_order_unicode_and_fresh_nested_objects():
    tape = native.core.IdentityTape(4 * 1024**2)
    expected = []
    rng = Random(33)
    for index in range(701):
        cells = [("bank", "合成一"), ("name", f"SYN {index}"), ("card", "０1"), ("account", '1e+20"\n\\')]
        rng.shuffle(cells)
        data = {"endpoints": {"payer": dict(cells), "self": dict(cells)}, "role": "transaction",
                "_family": "SYN scope", "_member_path": f"甲{index % 15}"}
        key = "SYN", 2**53 + index + 1, None if index % 9 else index - 50
        assert tape.append(*key, data)
        expected.append(json.dumps([*key, data], ensure_ascii=False))
        data["endpoints"]["payer"].clear()
    for _ in range(2):
        actual = []
        for start in range(0, len(tape), 43):
            for record in tape.page(start, 43):
                actual.append(json.dumps(record, ensure_ascii=False))
                record[-1]["endpoints"]["self"]["bank"] = "changed"
        assert actual == expected
    with pytest.raises(ValueError):
        tape.page(0, 4097)
    assert not tape.append("scope", 0, None, {"extra": 1})
    with pytest.raises(ValueError):
        tape.page(0, 2)


@pytest.mark.parametrize("budget", [1, 1024**3])
def test_every_pass_checks_the_same_original_even_after_the_optional_tape_fills(database, monkeypatch, budget):
    monkeypatch.setattr(evidence, "_replay_memory", lambda: budget)
    value = {"account": "SYN", "bank": "合成"}
    data = {**value, "_member_path": "book", "_family": "group"}
    replay = evidence._EvidenceReplay()
    try:
        replay.append("scope", 3, 99, "book", "group", json.dumps(value), data)
        assert replay.finish(1)
        assert (replay.tape is not None) == (budget > 1)
        assert list(replay) == [("scope", 3, 99, data)]
        replay.stream.truncate(1)
        with pytest.raises((OSError, EOFError, ValueError)):
            list(replay)
    finally:
        replay.close()
