"""The Rust staging codec returns what the Python code returns, or leaves the input to it."""
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from enum import IntEnum
import json
import os
import random
import subprocess
import sys
import zlib

import pytest

from app import code_identity, import_staging as staging, native
from app.import_staging import DetailsPool, PackedDetails, PlanStore

try:
    from app import _native as rust
except ImportError:
    if os.environ.get(native.SETTING) == "1":
        raise
    rust = None
needs_rust = pytest.mark.skipif(rust is None, reason="run scripts/build_native.py first")


@pytest.fixture
def python(monkeypatch):
    """Run one call with the Python code alone."""
    def run(call, *arguments):
        with monkeypatch.context() as patch:
            patch.setattr(staging, "_native", None)
            return call(*arguments)
    return run


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    if rust is not None:
        rust.configure_staged([PackedDetails, staging._TrackedChild])
        monkeypatch.setattr(staging, "_native", rust)


def outcome(call, *arguments):
    try:
        return "value", call(*arguments)
    except Exception as error:
        return type(error), str(error)


def exactly(value):
    """Equal only for the same types, key order and signs, all the way down."""
    if isinstance(value, dict):
        return type(value), [(exactly(key), exactly(item)) for key, item in value.items()]
    if isinstance(value, (list, tuple)):
        return type(value), [exactly(item) for item in value]
    return type(value), repr(value)


TEXTS = ("", "合成户名", "a\"b\\c/d", "\n\r\t\f\b", "\x00\x01\x1f\x7f", "\u2028\u2029\ufeff", "𠮷😀é", "null", "0010", " ")
SCALARS = (None, True, False, 0, -1, 2**63 - 1, -2**63, 0.0, -0.0, 0.1, 1e16, 1e-7, 1.7976931348623157e308, 5e-324, *TEXTS,
           Decimal("0.01"), Decimal("-0.00"), Decimal("1E+5"), Decimal("9999999999999999.99"), Decimal("NaN"), Decimal("sNaN"),
           Decimal("-Infinity"), datetime(2026, 1, 1), datetime(2026, 12, 31, 23, 59, 59, 999999),
           datetime(2026, 1, 1, 8, tzinfo=timezone.utc), datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=5, minutes=30))))


class Number(IntEnum):
    ONE = 1


class Text(str):
    pass


# Written or refused by the Python code alone.
UNUSUAL = (2**63, -2**63 - 1, float("nan"), float("inf"), "\ud800", {"\ud800": 1}, {1: "integer key"}, {None: 1}, Text("subclass"),
           {Text("subclass"): 1}, Number.ONE, b"", b"\x00\xff", {"b", "a"}, {1, ("x", 2)}, OrderedDict(a=1), datetime(2026, 1, 1).date(),
           object(), [object()], {"key": [1, {"inner": 3j}]}, frozenset({1}))


def deep(levels):
    value = "leaf"
    for level in range(levels):
        value = [value] if level % 2 else {"key": value}
    return value


def random_value(source, depth=0):
    kind = source.random()
    if depth > 4 or kind < .7:
        return source.choice(SCALARS)
    size = source.randrange(5)
    if kind < .85:
        return {source.choice(TEXTS) + str(index): random_value(source, depth + 1) for index in range(size)}
    items = [random_value(source, depth + 1) for _ in range(size)]
    return tuple(items) if kind < .92 else items


def values():
    source = random.Random(20261224)
    return [*SCALARS, *UNUSUAL, [], (), {}, [[]], ((),), {"": {}}, deep(60), deep(64), deep(70),
            *(random_value(source) for _ in range(3000))]


@needs_rust
def test_every_value_is_written_and_read_as_python_does(python):
    for value in values():
        written = outcome(staging._encode_value, value)
        assert written == python(outcome, staging._encode_value, value)
        if written[0] != "value":
            continue
        read = outcome(staging._decode_value, written[1])
        assert exactly(read) == exactly(python(outcome, staging._decode_value, written[1]))
        for packed in (staging._pack_value(value), python(staging._pack_value, value)):
            assert staging._unpack_value(packed) == python(staging._unpack_value, packed) == written[1]


@needs_rust
def test_ordinary_values_are_handled_without_python():
    for value in (*SCALARS, {"details": {"合成": "x"}, "values": ["a", None], "pair": (1, Decimal("0.10"))}):
        assert exactly(rust.decode_value(rust.encode_value(value))) == exactly(value)
    assert rust.decode_notes(rust.encode_notes({"合成": "a\"b"})) == {"合成": "a\"b"}
    for value in (2**63, float("nan"), "\ud800", {1: 2}, {"a", "b"}, object(), deep(70)):
        with pytest.raises(rust.Declined):
            rust.encode_value(value)


@needs_rust
def test_damaged_text_is_read_or_refused_as_python_does(python):
    texts = [staging._encode_value(value) for value in ({"键": ["值", 1, 1.5, None, True], "x": (Decimal("1.0"),)}, "a\nb", -12, 0.5)]
    source = random.Random(7)
    damaged = [b"", b"[]", b"null", b'["v"]', b'["q",1]', b'["v",01]', b'["v",+1]', b'["v",1.]', b'["v",.5]', b'["v",-]', b'["v",1e5]',
               b'["v",1E400]', b'["v",NaN]', b'["v",-0]', b'["v", 1]', b' ["v",1]', b'["v",1] ', b'["v",1]x', b'["v","\\u0041"]',
               b'["v","\\ud83d\\ude00"]', b'["v","\\/"]', b'["v","\\x"]', b'["v","\t"]', b'["v","a', b'["v","\\', b'["v","\\u00',
               b'["m","abc"]', b'["m",1]', b'["z","2026-13-01"]', b'["z","2026-13-01"', b'["m","abc"', b'["z","2026-01-01"]',
               b'["d",[["a"]]]', b'["d",[[1,["v",1]]]]',
               b'["d",[["a",["v",1]],["a",["v",2]]]]', b'["l",[["v",1],]]', b'["b","0g"]', b'["b","00 ff"]', b'["s",[["v",1]]]',
               b'\xef\xbb\xbf["v",1]', b'["v","\xff"]', b'["v","\xed\xa0\x80"]', b'["v",9223372036854775808]', "[\"值\",1]".encode()]
    for text in texts:
        damaged += [text[:end] for end in range(len(text))]
        for _ in range(400):
            changed = bytearray(text)
            for _ in range(source.randrange(1, 3)):
                at = source.randrange(len(changed))
                match source.randrange(3):
                    case 0: changed[at] = source.randrange(256)
                    case 1: del changed[at]
                    case 2: changed.insert(at, source.choice(b'"\\[],0.e-u'))
                if not changed:
                    break
            damaged.append(bytes(changed))
    for text in damaged:
        for read in (staging._decode_value, staging._decode_notes):
            assert exactly(outcome(read, text)) == exactly(python(outcome, read, text)), text


@needs_rust
def test_damaged_payloads_are_refused_as_python_does(python):
    raw = staging._encode_value({"key": "合成" * 200, "n": list(range(50))})
    packed, source = staging._pack_value({"key": "合成" * 200, "n": list(range(50))}), random.Random(11)
    size = len(raw).to_bytes(8, "big")
    payloads = [b"", packed[:8], packed[:-1], packed[:-4], packed + b"x", size + zlib.compress(raw, 0), size + zlib.compress(raw, 9),
                size + raw, (len(raw) + 1).to_bytes(8, "big") + packed[8:], (len(raw) - 1).to_bytes(8, "big") + packed[8:],
                (2**33).to_bytes(8, "big") + packed[8:], (2**32).to_bytes(8, "big") + packed[8:], (0).to_bytes(8, "big") + zlib.compress(b""),
                size + zlib.compress(raw, 1)[2:-4], size + zlib.compress(raw) + zlib.compress(raw)]
    for _ in range(300):
        changed = bytearray(packed)
        changed[source.randrange(len(changed))] ^= 1 << source.randrange(8)
        payloads.append(bytes(changed))
    assert staging._unpack_value(size + zlib.compress(raw, 0)) == raw
    for payload in payloads:
        assert outcome(staging._unpack_value, payload) == python(outcome, staging._unpack_value, payload)


def plan(records):
    """The rows a plan gives back after edits, and the notes of its pool, forced to disk."""
    pool = DetailsPool()
    with closing(PlanStore()) as store:
        items = store.sequence("records")
        items.extend({**record, "details": pool.pack(record["details"])} for record in records)
        for item in items[::3]:
            item["details"]["later"] = "补记"
            item["amount"] = Decimal("0.02")
        store.flush()
        result = [{**item, "details": dict(item["details"])} for item in items]
        bound = store._con.execute("select kind,position,number,member,disposition from items order by kind,position").fetchall()
    pool.close()
    return exactly(result), bound


@needs_rust
def test_a_plan_reads_back_the_same_records(python, monkeypatch, database):
    monkeypatch.setattr(staging, "MEMORY_PAYLOAD_BYTES", 4096)
    records = [{"record_no": number, "member_path": f"合成/{number % 3}.csv", "disposition": "ready", "amount": Decimal(number) / 100,
                "at": datetime(2026, 1, 1) + timedelta(seconds=number), "values": [TEXTS[number % len(TEXTS)], None],
                "details": {"note": TEXTS[number % len(TEXTS)], "row": str(number)}} for number in range(400)]
    assert plan(records) == python(plan, records)


@needs_rust
def test_a_value_changed_while_it_is_written_is_refused_as_python_does(python):
    def changing():
        class Changing(tzinfo):
            def utcoffset(self, moment):
                value[f"new{len(value)}"] = 1
                return timedelta(0)
        value = {}
        value.update(at=datetime(2026, 1, 1, tzinfo=Changing()), after=1)
        return value
    assert outcome(staging._encode_value, changing()) == python(outcome, staging._encode_value, changing())


@needs_rust
@pytest.mark.skipif(sys.platform != "linux", reason="limits the address space of a child process")
@pytest.mark.parametrize("work,spare", [*((work, spare) for work in ("encode", "decode", "unpack") for spare in (8, 40)),
                                        *(("pack", spare) for spare in (45, 85, 95))])
def test_a_lack_of_memory_is_reported_and_never_ends_the_process(work, spare):
    code = """
import random, resource, sys
from app import import_staging as staging
work, spare = sys.argv[1], int(sys.argv[2]) << 20
if work == "encode":
    call, value = staging._encode_value, {"rows": ["x" * 1000] * 60000}
elif work == "decode":
    call, value = staging._decode_value, staging._encode_value({"rows": [f"{number:010}" for number in range(600000)]})
elif work == "unpack":
    call, value = staging._unpack_value, staging._pack_value({"text": "a" * (80 << 20)})
else:
    call, value = staging._pack_value, random.Random(1).randbytes(20 << 20).hex()
used = int(open("/proc/self/statm").read().split()[0]) * resource.getpagesize()
resource.setrlimit(resource.RLIMIT_AS, (used + spare, used + spare))
try:
    call(value)
except MemoryError:
    pass
"""
    result = subprocess.run([sys.executable, "-c", code, work, str(spare)], env={**os.environ, native.SETTING: "1"},
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


@needs_rust
def test_the_module_was_built_from_these_sources():
    assert rust.SOURCES == code_identity.native_sources()


def test_the_native_sources_belong_to_the_program_identity(tmp_path):
    root = tmp_path / "tree"
    for name in ("app/a.py", "native/src/lib.rs", "native/Cargo.toml", "native/Cargo.lock", "native/build.rs", "native/rust-toolchain.toml"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("synthetic")
    (root / "desktop").mkdir()
    (root / "desktop/package.json").write_text(json.dumps({"version": "0.0.0"}))
    before, native_before = code_identity.build_manifest(root), code_identity.native_sources(root)
    (root / "native/src/lib.rs").write_text("synthetic change")
    assert code_identity.build_manifest(root) != before and code_identity.native_sources(root) != native_before


@pytest.mark.parametrize("setting,expected", [("0", "None"), (None, "None" if not native.ENABLED or rust is None else "_native"),
                                              ("1", "ImportError" if rust is None else "_native"), ("yes", "ValueError")])
def test_the_switch_selects_the_implementation(setting, expected):
    code = """
try:
    from app import native
    print(native.module and native.module.__name__.rpartition(".")[2])
except Exception as error:
    print(type(error).__name__)
"""
    environment = {key: value for key, value in os.environ.items() if key != native.SETTING}
    if setting is not None:
        environment[native.SETTING] = setting
    result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True, timeout=60)
    assert result.stdout.strip().startswith(expected) or expected == "ImportError" and result.stdout.strip() == "ModuleNotFoundError"


@needs_rust
def test_a_module_built_from_other_sources_counts_as_missing(monkeypatch):
    monkeypatch.setattr(code_identity, "native_sources", lambda: "0" * 64)
    assert native._load(None) is None
    with pytest.raises(ImportError, match="build_native"):
        native._load("1")
