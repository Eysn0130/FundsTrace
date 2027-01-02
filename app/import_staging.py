"""Lossless, operation-local packing of completed members' flat audit notes.

Only decoded working notes are cached. Original bytes, canonical financial rows
and persisted journal JSON are unchanged; this is not a new source format.
"""
from collections import OrderedDict
from contextlib import contextmanager
from collections.abc import MutableMapping
import json
import os
import tempfile
import weakref
import zlib
import datetime as dt
from decimal import Decimal
from collections.abc import Mapping, Sequence
import sqlite3

from . import native

# The Rust module, or None. The functions below define every result; it only repeats them.
_native = native.module
CACHE_ENTRIES = 256
CACHE_BYTES = 2 * 1024 * 1024
MEMORY_PAYLOAD_BYTES = 64 * 1024 * 1024
MAX_SPOOL_BYTES = 8 * 1024 * 1024 * 1024


def _validate(notes):
    if not isinstance(notes, dict) or any(not isinstance(key, str) or not isinstance(value, str)
                                          for key, value in notes.items()):
        raise ValueError("invalid staged import notes")
    return notes


def _encode_notes(notes):
    if _native is not None:
        try:
            return _native.encode_notes(notes)
        except _native.Declined:
            pass
    return json.dumps(_validate(notes), ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _decode_notes(raw):
    if _native is not None:
        try:
            return _native.decode_notes(raw)
        except _native.Declined:
            pass
    return _validate(json.loads(raw))


def _compress(raw):
    """A level 1 zlib stream. Its bytes depend on the implementation, the text it holds does not."""
    if _native is not None:
        try:
            return _native.compress(raw)
        except _native.Declined:
            pass
    return zlib.compress(raw, 1)


def _decompress(payload, offset, size):
    """The ``size`` bytes of the zlib stream after ``offset``; None where it holds anything else."""
    if _native is not None:
        try:
            return _native.decompress(payload, offset, size)
        except _native.Declined:
            pass
    decoder = zlib.decompressobj()
    raw = decoder.decompress(payload[offset:], size + 1)
    if len(raw) != size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        return None
    return raw


class DetailsPool:
    """One parser operation owns a finite decoded cache, without global state."""
    def __init__(self):
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._memory_bytes = 0
        self._stream = None
        self._spool_bytes = 0
        self._closed = False

    def _store(self, payload):
        if self._closed:
            raise ValueError("staged import notes storage is closed")
        # Count cumulative allocations, including superseded versions. This
        # bounds retained in-memory payloads without tracking every note's life.
        if self._memory_bytes + len(payload) <= MEMORY_PAYLOAD_BYTES:
            self._memory_bytes += len(payload)
            return payload
        if len(payload) >= 1 << 32 or self._spool_bytes + len(payload) > MAX_SPOOL_BYTES:
            raise ValueError("staged import notes exceed temporary storage limit")
        if self._stream is None:
            from . import db
            self._stream = tempfile.TemporaryFile(mode="w+b", buffering=0, prefix="funds-trace-notes-", dir=db.DATA_DIR)
            try:
                if hasattr(os, "fchmod"):
                    os.fchmod(self._stream.fileno(), 0o600)
            except BaseException:
                self._stream.close()
                raise
            weakref.finalize(self, self._stream.close)
        offset = self._spool_bytes
        self._stream.seek(offset)
        if self._stream.write(payload) != len(payload):
            raise OSError("incomplete staged import notes write")
        self._spool_bytes += len(payload)
        # One integer owns offset and compressed length; no per-record index,
        # named source file, or mutable alias is retained. Old versions remain
        # readable for copy.copy until the operation's last note is released.
        return (offset << 32) | len(payload)

    def _load(self, key):
        if isinstance(key, bytes):
            return key
        if type(key) is not int or key < 0 or self._stream is None:
            raise ValueError("invalid staged import notes reference")
        offset, length = key >> 32, key & 0xffffffff
        if not length or offset + length > self._spool_bytes:
            raise ValueError("invalid staged import notes reference")
        self._stream.seek(offset)
        payload = self._stream.read(length)
        if len(payload) != length:
            raise ValueError("incomplete staged import notes")
        return payload

    def close(self):
        self._closed = True
        if self._stream is not None:
            self._stream.close()
        self._cache.clear()
        self._cache_bytes = 0

    def _remember(self, payload, size, notes):
        if payload in self._cache:
            self._cache.move_to_end(payload)
            return
        if size > CACHE_BYTES:
            return
        while self._cache and (len(self._cache) >= CACHE_ENTRIES or self._cache_bytes + size > CACHE_BYTES):
            _key, (old_size, _notes) = self._cache.popitem(last=False)
            self._cache_bytes -= old_size
        self._cache[payload] = (size, notes)
        self._cache_bytes += size

    def _encode(self, notes):
        raw = _encode_notes(notes)
        # Stored DEFLATE blocks keep the existing checksum/decoder contract
        # without compressing short-lived memory notes. Charge actual bytes,
        # including the wrapper; spill keeps the original compression level.
        if self._memory_bytes + len(raw) <= MEMORY_PAYLOAD_BYTES:
            payload = zlib.compress(raw, level=0)
            if self._memory_bytes + len(payload) > MEMORY_PAYLOAD_BYTES:
                del payload
                payload = _compress(raw)
        else:
            payload = _compress(raw)
        key = self._store(payload)
        self._remember(key, len(raw), notes)
        return key, len(raw)

    def _decode(self, payload, size):
        if self._closed:
            raise ValueError("staged import notes storage is closed")
        if not isinstance(size, int) or size < 0:
            raise ValueError("invalid staged import notes length")
        cached = self._cache.get(payload)
        if cached is not None:
            if cached[0] != size:
                raise ValueError("incomplete staged import notes")
            self._cache.move_to_end(payload)
            return cached[1]
        raw = _decompress(self._load(payload), 0, size)
        if raw is None:
            raise ValueError("incomplete staged import notes")
        notes = _decode_notes(raw)
        self._remember(payload, size, notes)
        return notes

    def pack(self, notes):
        return PackedDetails(self, dict(notes))


class PackedDetails(MutableMapping):
    """Copy-on-write notes: shared cache entries never become mutable aliases."""
    __slots__ = ("_pool", "_payload", "_size")

    def __init__(self, pool, notes):
        self._pool = pool
        self._payload, self._size = pool._encode(notes)

    def _read(self):
        return self._pool._decode(self._payload, self._size)

    def __getitem__(self, key):
        return self._read()[key]

    def __iter__(self):
        return iter(self._read())

    def __len__(self):
        return len(self._read())

    def __setitem__(self, key, value):
        self.update({key: value})

    def __delitem__(self, key):
        notes = self.copy()
        del notes[key]
        self._payload, self._size = self._pool._encode(notes)

    def update(self, *args, **kwargs):
        previous = self._read()
        notes = dict(previous)
        notes.update(*args, **kwargs)
        if notes == previous:
            # Rebinding may restate the same declaration. Keep validation even
            # for unusual equal-valued inputs, but allocate no new disk version.
            _validate(notes)
            return
        self._payload, self._size = self._pool._encode(notes)

    def copy(self):
        return dict(self._read())

    def __deepcopy__(self, memo):
        notes = self.copy()
        memo[id(self)] = notes
        return notes


def json_default(value):
    if isinstance(value, (PackedDetails, _TrackedChild)):
        return value.copy()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


# This database is an operation-owned scratch file, never a product database.
# SQLite's small fixed page cache and batched writes avoid a second analytical
# engine/cache beside the application's DuckDB connection.
PLAN_CHUNK = 128
PLAN_CHUNK_BYTES = 2 * 1024 * 1024
_SHORT_BINDING = 256
# Only a small set of case-dependent edits may keep SQLite before-images in memory.
PREVIEW_EDIT_LIMIT = 8192


def _wire(value):
    if value is None or type(value) in (str, int, bool, float):
        return ["v", value]
    # Snapshot a packed note once, rather than invoking its decoder for every
    # key through MutableMapping.items(). Encoding never mutates tracked data.
    if isinstance(value, (PackedDetails, _TrackedChild)):
        value = value.copy()
    if isinstance(value, Mapping):
        items = dict.items(value) if isinstance(value, dict) else value.items()
        return ["d", [[key, _wire(item)] for key, item in items]]
    if isinstance(value, tuple):
        return ["t", [_wire(item) for item in value]]
    if isinstance(value, list):
        return ["l", [_wire(item) for item in value]]
    if isinstance(value, set):
        return ["s", sorted((_wire(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True))]
    if isinstance(value, Decimal):
        return ["m", str(value)]
    if isinstance(value, dt.datetime):
        return ["z", value.isoformat()]
    if isinstance(value, bytes):
        return ["b", value.hex()]
    raise ValueError("unsupported staged value")


def _unwire(value):
    tag, item = value
    if tag == "v":
        return item
    if tag == "d":
        return {key: _unwire(child) for key, child in item}
    if tag in ("t", "l", "s"):
        return {"t": tuple, "l": list, "s": set}[tag](_unwire(child) for child in item)
    if tag == "m":
        return Decimal(item)
    if tag == "z":
        return dt.datetime.fromisoformat(item)
    if tag == "b":
        return bytes.fromhex(item)
    raise ValueError("invalid staged value")


def _encode_value(value):
    if _native is not None:
        try:
            return _native.encode_value(value)
        except _native.Declined:
            pass
    return json.dumps(_wire(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _decode_value(value, *, tried_native=False):
    if _native is not None and not tried_native:
        try:
            return _native.decode_value(value)
        except _native.Declined:
            pass
    return _unwire(json.loads(value))


def _pack_value(value, writer=None):
    raw = _encode_value(value)
    if writer is not None:
        try:
            return writer.pack(raw)
        except _native.Declined:
            pass
    return len(raw).to_bytes(8, "big") + _compress(raw)


def _unpack_value(payload):
    if len(payload) < 9:
        raise ValueError("incomplete staged plan value")
    size = int.from_bytes(payload[:8], "big")
    if size > MAX_SPOOL_BYTES:
        raise ValueError("invalid staged plan value length")
    raw = _decompress(payload, 8, size)
    if raw is None:
        raise ValueError("incomplete staged plan value")
    return raw


def _occurrence_fields(kind, fields):
    """A derived overlay cannot supply financial facts or arbitrary notes."""
    _validate(fields)
    if kind == "records":
        valid = fields.keys() == {"occurrence_scope"}
    else:
        valid = "_occurrence_scope" in fields and fields.keys() <= {"_occurrence_key", "_occurrence_scope"}
    if not valid:
        raise ValueError("invalid staged occurrence binding")
    return fields


def _read_binding(kind, text):
    # Use the flat string codec without interning unchecked overlay keys.
    # On a refusal, json.loads must see the original SQLite value and type.
    if _native is not None and type(text) is str and len(text) <= _SHORT_BINDING:
        try:
            raw = text.encode("utf-8")
            fields = _native.decode_notes(raw, False)
        except (_native.Declined, UnicodeEncodeError):
            pass
        else:
            return _occurrence_fields(kind, fields), len(raw)
    return _occurrence_fields(kind, json.loads(text)), len(text.encode("utf-8"))


class _TrackedDict(dict):
    """Ordinary mutable parser facts with bounded, write-back dirty tracking."""
    __slots__ = ("_identity", "_staged_store", "_staged_size", "_staged_binding",
                 "_staged_binding_size", "_staged_details_version", "__weakref__")

    @property
    def _staged_identity(self):
        return self._identity

    def _ensure(self):
        store = self._staged_store()
        if store is None or store._live.get(self._identity) is not self:
            raise ValueError("staged import plan is closed")
        store._check()
        return store

    def _changed(self):
        store = self._ensure()
        store._edited(*self._identity)
        if self._identity not in store._dirty:
            store._dirty_bytes += self._staged_size
        store._dirty[self._identity] = self
        store.peak_dirty_records = max(store.peak_dirty_records, len(store._dirty))
        store.peak_dirty_input_bytes = max(store.peak_dirty_input_bytes, store._dirty_bytes)
        if len(store._dirty) >= PLAN_CHUNK or store._dirty_bytes >= PLAN_CHUNK_BYTES:
            store.flush()

    def __getitem__(self, key):
        value = dict.__getitem__(self, key)
        return _TrackedChild(self, value) if isinstance(value, dict) else value

    def __iter__(self):
        # With the inherited dict iterator, CPython copies the raw value
        # table directly in dict(item), unpacking, update and union. Route
        # those shallow copies through __getitem__ so their nested writes
        # still dirty the one live record.
        return dict.__iter__(self)

    def get(self, key, default=None):
        value = dict.get(self, key, default)
        return _TrackedChild(self, value) if isinstance(value, dict) and key in self else value

    def items(self):
        return ((key, self[key]) for key in self)

    def values(self):
        return (self[key] for key in self)

    def copy(self):
        return {key: self[key] for key in self}

    def __copy__(self):
        return self.copy()

    def __setitem__(self, key, value):
        self._ensure()
        super().__setitem__(key, value)
        self._changed()

    def __delitem__(self, key):
        self._ensure()
        super().__delitem__(key)
        self._changed()

    def update(self, *args, **kwargs):
        for key, value in dict(*args, **kwargs).items():
            self[key] = value

    def __ior__(self, other):
        self.update(other)
        return self

    def popitem(self):
        self._ensure()
        item = dict.popitem(self)
        self._changed()
        return item

    def pop(self, key, *default):
        self._ensure()
        if key not in self:
            if default:
                return default[0]
            raise KeyError(key)
        value = super().pop(key)
        self._changed()
        return value

    def clear(self):
        self._ensure()
        super().clear()
        self._changed()

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = default
        return self[key]

    def __deepcopy__(self, memo):
        value = _decode_value(_encode_value(self))
        memo[id(self)] = value
        return value


class _TrackedChild(MutableMapping):
    """A retained notes alias keeps its root alive without a root/child cycle."""
    __slots__ = "_owner", "_value"

    def __init__(self, owner, value):
        self._owner, self._value = owner, value
    def __getitem__(self, key):
        value = self._value[key]
        return _TrackedChild(self._owner, value) if isinstance(value, dict) else value
    def __iter__(self):
        return iter(self._value)
    def __len__(self):
        return len(self._value)
    def __setitem__(self, key, value):
        self._owner._ensure()
        self._value[key] = value
        self._owner._changed()
    def __delitem__(self, key):
        self._owner._ensure()
        del self._value[key]
        self._owner._changed()
    def copy(self):
        return dict(self._value)
    def __deepcopy__(self, memo):
        value = _decode_value(_encode_value(self))
        memo[id(self)] = value
        return value


if _native is not None:
    _native.configure_staged([PackedDetails, _TrackedChild])


def _dispose_plan(connection, directory, readers):
    # sqlite3_close_v2 defers closing the file until all stepped statements
    # are finalized. A caller can pause a generator across cancellation.
    # Release the cursors first, while their connection is still valid.
    try:
        try:
            while readers:
                readers.pop().close()
        finally:
            connection.close()
    finally:
        directory.cleanup()
        _in_use.discard(os.path.basename(directory.name))


# The scratch of this process, and what each kind of scratch directory holds.
_in_use = set()
_SCRATCH = {"funds-trace-plan-": "plan.sqlite", "funds-trace-binding-": "lookup.sqlite"}


def _scratch_directory(prefix):
    from . import db
    directory = tempfile.TemporaryDirectory(prefix=prefix, dir=db.DATA_DIR)
    _in_use.add(os.path.basename(directory.name))
    return directory


def remove_left_scratch():
    """Remove the scratch a process that ended without cleaning up left in the data folder.

    For the one owner of the data folder, at its start. Only a directory of the exact name and content of such scratch
    goes; anything else stays, and so does what cannot be removed.
    """
    from . import db, diagnostics
    try:
        entries = list(os.scandir(db.DATA_DIR))
    except OSError as error:
        diagnostics.record("import_scratch_left", error=error)
        return
    for entry in entries:
        name = next((held for prefix, held in _SCRATCH.items() if entry.name.startswith(prefix)), None)
        if name is None or entry.name in _in_use:
            continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
            held = list(os.scandir(entry.path))
            if all(item.name in (name, name + "-journal") and item.is_file(follow_symlinks=False) for item in held):
                for item in held:
                    os.unlink(item.path)
                os.rmdir(entry.path)
        except OSError as error:
            diagnostics.record("import_scratch_left", error=error)


class _Scan:
    """The last delivered positions, without retaining a generator or its rows."""
    def __init__(self, kind, partner):
        self.kind, self.partner = kind, partner
        self.position = self.other = None
        self.restart = False


class PlanStore:
    """Complete replayable plan; Python residency is limited to working chunks.

    Record order and source record numbers are separate: removing a financial
    row never renumbers the journal. Mutable dictionaries remain write-through
    even if a caller holds one beyond the read cache's lifetime.
    """
    def __init__(self):
        directory = _scratch_directory("funds-trace-plan-")
        connection = None
        try:
            path = os.path.join(directory.name, "plan.sqlite")
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            os.close(descriptor)
            self._con = connection = sqlite3.connect(path, check_same_thread=False)
            self._con.executescript("""pragma journal_mode=off; pragma synchronous=off;
                pragma cache_size=-4096; pragma temp_store=file; pragma mmap_size=0;
                create table items(kind text not null,position integer not null,number integer,member text,disposition text,
                                   details_version integer,payload blob,binding text,
                                   primary key(kind,position));
                create index item_numbers on items(kind,number);
                create index item_members on items(kind,member,position);
                create index item_auxiliary on items(kind,position) where disposition='auxiliary';
                create table lookup(namespace text,key blob,value blob,
                                    primary key(namespace,key)) without rowid;""")
            self._con.execute(f"pragma max_page_count={MAX_SPOOL_BYTES // 4096}")
        except BaseException:
            if connection is not None:
                connection.close()
            directory.cleanup()
            raise
        self._readers = set()
        self._finalizer = weakref.finalize(self, _dispose_plan, self._con, directory, self._readers)
        self._closed = False
        self._dirty = OrderedDict()
        self._bindings = OrderedDict()
        self._binding_bytes = 0
        self._cache = OrderedDict()
        self._live = weakref.WeakValueDictionary()
        self._owner = weakref.ref(self)
        self._scans = set()
        self._reader = None
        self._record_binding = None
        self._counts = {}
        self._read_bytes = 0
        self._sizes = {}
        self._dirty_bytes = 0
        self._ends = {}
        self._namespace = 0
        self._working_store = None
        self._preview_left = None
        self._member_details = {}
        self._member_details_sizes = {}
        self._details_version = 0
        self.edits = 0  # Moves with every change of an item: what was read at one count still stands at the same.
        self.seal = None  # What import_preview_cache sealed this plan with, once it gave it back.
        self.met_nothing = False  # A preview compared this plan with an empty case, and no two of its rows met.
        self.encoded_bytes = 0
        self.update_encoded_bytes = 0
        self.decoded_bytes = 0
        self.decode_calls = 0
        self.index_encoded_bytes = 0
        self.member_note_encoded_bytes = 0
        self.peak_dirty_records = 0
        self.peak_read_records = 0
        self.peak_read_bytes = 0
        self.peak_dirty_input_bytes = 0
        self.read_queries = 0
        self.write_batches = 0

    def _check(self):
        if self._closed:
            raise ValueError("staged import plan is closed")

    def _edited(self, kind, position=None):
        self.edits += 1
        # SQLite may already have stepped to the next row. Discard that
        # lookahead if an edit could affect an unread position or its join.
        for scan in self._scans:
            if kind == scan.kind and (position is None or position > scan.position):
                scan.restart = True
            elif kind == scan.partner and (kind != "records" or position is None or position != scan.other):
                scan.restart = True

    def sequence(self, kind):
        return StagedSequence(self, kind)

    def mapping(self):
        if self._working_store is not None:
            return self._working_store.mapping()
        self._namespace += 1
        return StagedMap(self, str(self._namespace))

    @contextmanager
    def working_maps(self):
        """Case-dependent indexes never become part of the reusable plan."""
        self._check()
        if self._working_store is not None:
            raise ValueError("staged working maps already active")
        limit = self._con.execute("pragma max_page_count").fetchone()[0]
        scratch = _WorkingMaps(self)
        self._working_store = scratch
        try:
            yield
        finally:
            self._working_store = None
            scratch.close()
            if not self._closed and scratch.plan_limit_changed:
                self._con.execute(f"pragma max_page_count={limit}")

    def _prepare_write(self):
        self._check()
        if self._working_store is not None:
            scratch = self._working_store
            limit = min(self._con.execute("pragma max_page_count").fetchone()[0],
                        MAX_SPOOL_BYTES // 4096 - scratch.pages())
            _limit_pages(self._con, limit)
            scratch.plan_limit_changed = True

    @contextmanager
    def preview_holds(self, plan, stats):
        """Discard what the preview's overlap check wrote, after its response has detached.

        Holds, notes and the postings a row joins are one binding's answers: the
        commit compares the rows with the case again and writes its own.

        Prior history changes stay in the file and fail the original seal. The
        rollback journal is memory-only. Avoid spilling modified pages: even
        SQLite's unused page bytes are part of the file digest.
        """
        self.flush()
        self._con.commit()
        if self._con.execute("pragma journal_mode=memory").fetchone()[0] != "memory":
            yield
            return
        self._con.execute("pragma cache_spill=off")
        self._preview_left = PREVIEW_EDIT_LIMIT, MEMORY_PAYLOAD_BYTES
        before, counts, original_stats = plan.copy(), self._counts.copy(), stats.copy()
        try:
            yield
            self.flush()
        finally:
            if not self._closed and self._preview_left is not None:
                self._con.rollback()
                # A failing consumer can leave changes in the Python buffers too.
                self._dirty.clear()
                self._dirty_bytes = 0
                self._bindings.clear()
                self._binding_bytes = 0
                self.edits += 1
                # Replacing the registry invalidates suspended scans and compact
                # snapshots as well as any retained row or nested alias.
                self._live = weakref.WeakValueDictionary()
                self._clear_reads()
                self._counts = counts
                plan.clear()
                plan.update(before)
                stats.clear()
                stats.update(original_stats)
                self._finish_preview()

    def _finish_preview(self):
        if self._preview_left is not None:
            self._preview_left = None
            self._con.commit()
            self._con.execute("pragma cache_spill=on")
            self._con.execute("pragma journal_mode=off")

    def _preview_edit(self, count, size):
        if self._preview_left is not None:
            remaining, budget = self._preview_left
            if count > remaining or size > budget:
                # Keep the normal bound preview; the changed plan cannot pass the seal.
                self._finish_preview()
            else:
                self._preview_left = remaining - count, budget - size

    def set_member_details(self, values):
        """Present member-constant notes without rewriting every source record.

        The version belongs only to this disposable store. A later ordinary
        mutation writes its complete effective notes and current version, so
        explicit edits/deletions survive replay until the next family binding.
        """
        self._check()
        values = {member: dict(_validate(notes)) for member, notes in values.items()}
        self.flush()
        self.read_queries += 1
        for (member,) in self._con.execute("select distinct member from items where kind='records'"):
            if member not in values:
                raise KeyError(member)
        self._member_details = values
        self._member_details_sizes = {member: len(_encode_value(notes)) for member, notes in values.items()}
        self._details_version += 1
        self.edits += 1
        for (kind, _position), item in self._live.items():
            if kind == "records":
                self._apply_member_details(item)
                # As in _track, a record-specific occurrence binding has
                # priority over the member default. Keep the same mapping
                # so a caller holding a notes alias sees the same result.
                if item._staged_binding:
                    dict.__getitem__(item, "details").update(item._staged_binding)
        # Existing external aliases remain live; do not retain their newly
        # materialized notes under the old, smaller cache-byte accounting.
        self._clear_reads()

    def _clear_reads(self):
        self._reader = None
        self._record_binding = None
        self._cache.clear()
        self._sizes.clear()
        self._read_bytes = 0

    def _apply_member_details(self, item):
        # Bypass tracked mutation only for this explicit derived binding. Held
        # nested aliases share this dictionary and immediately see the change.
        dict.__getitem__(item, "details").update(self._member_details[dict.__getitem__(item, "member_path")])
        item._staged_details_version = self._details_version

    def _plain_reader(self, details_version, binding, *payloads):
        """The module's reader for an item that is all in its payload: no note of its member or its own lies over it."""
        if (_native is None or binding or details_version < self._details_version
                or any(type(payload) is not bytes for payload in payloads)):
            return None
        if self._reader is None:
            try:
                self._reader = _native.StagedReader()
            except _native.Declined:
                return None
        return self._reader

    def _counted(self, size, calls):
        self.decoded_bytes += size
        self.decode_calls += calls

    def _track(self, kind, position, payload, details_version=0, binding=None):
        identity = kind, position
        cached = self._live.get(identity)
        if cached is not None:
            return cached
        decoded = None
        if _native is not None and type(payload) is bytes:
            try:
                # Don't allocate a reader just to discard it for a large item.
                if self._reader is None and int.from_bytes(payload[:8], "big") <= _native.StagedReader.MAX_SIZE:
                    self._reader = _native.StagedReader()
                if self._reader is not None:
                    decoded = self._reader.read(payload, MAX_SPOOL_BYTES, kind == "records")
            except _native.Declined:
                self._reader = None
        if decoded is None:
            # Recheck the entire envelope on a refusal. For small values the
            # fused reader already tried the same native tagged-value decoder.
            raw = _unpack_value(payload)
            size = len(raw)
            attempted = _native is not None and type(payload) is bytes and size <= _native.StagedReader.MAX_SIZE
        else:
            size, value = decoded
        self.decoded_bytes += size
        self.decode_calls += 1
        result = _TrackedDict(_decode_value(raw, tried_native=attempted) if decoded is None else value)
        result._identity = identity
        result._staged_store = self._owner
        result._staged_details_version = details_version
        result._staged_binding = None
        result._staged_binding_size = 0
        if binding:
            # A journal overlay has exactly one text field. Retain one short
            # validated spelling and its immutable value, never a mutable alias.
            journal = kind == "records" and type(binding) is str
            previous = self._record_binding
            if journal and previous is not None and binding == previous[0]:
                result._staged_binding = {"occurrence_scope": previous[1]}
                result._staged_binding_size = previous[2]
            else:
                fields, length = _read_binding(kind, binding)
                result._staged_binding, result._staged_binding_size = fields, length
                if journal and length <= _SHORT_BINDING:
                    self._record_binding = binding, fields["occurrence_scope"], length
        if kind == "records" and details_version < self._details_version:
            self._apply_member_details(result)
            size += self._member_details_sizes[dict.__getitem__(result, "member_path")]
        if binding:
            target = dict.__getitem__(result, "details") if kind == "records" else result
            dict.update(target, result._staged_binding)
            size += result._staged_binding_size
        result._staged_size = size
        self._live[identity] = result
        self._cache[identity] = result
        self._sizes[identity] = size
        self._read_bytes += size
        while len(self._cache) > 1 and (len(self._cache) > PLAN_CHUNK or self._read_bytes > PLAN_CHUNK_BYTES):
            key, _value = self._cache.popitem(last=False)
            self._read_bytes -= self._sizes.pop(key)
        if len(self._cache) > self.peak_read_records:
            self.peak_read_records = len(self._cache)
        if self._read_bytes > self.peak_read_bytes:
            self.peak_read_bytes = self._read_bytes
        return result

    def _resize(self, item, size):
        # Another edit must be charged for its actual input, including growth
        # since the initial decode. An evicted alias still has a dirty budget.
        identity = item._staged_identity
        item._staged_size = size
        if identity in self._cache:
            self._read_bytes += size - self._sizes[identity]
            self._sizes[identity] = size
            while len(self._cache) > 1 and self._read_bytes > PLAN_CHUNK_BYTES:
                key, _value = self._cache.popitem(last=False)
                self._read_bytes -= self._sizes.pop(key)
            self.peak_read_bytes = max(self.peak_read_bytes, self._read_bytes)

    def bind_occurrence_fields(self, item, fields):
        """Store small derived bindings separately from immutable source payloads.

        Ordinary mutations still flush the complete effective object, consuming
        its overlay. Thus retained aliases, explicit deletion and rebinding have
        the same behavior as an ordinary list plan.
        """
        self._check()
        if item._ensure() is not self:
            raise ValueError("item belongs to another staged plan")
        identity = item._staged_identity
        _occurrence_fields(identity[0], fields)
        if identity in self._dirty:
            self.flush()
        target = dict.__getitem__(item, "details") if identity[0] == "records" else item
        # Finish encoding before changing either the live alias or its overlay.
        binding = dict(item._staged_binding or {})
        binding.update(fields)
        encoded = json.dumps(binding, ensure_ascii=False, separators=(",", ":"))
        encoded_size = len(encoded.encode("utf-8"))
        dict.update(target, fields)
        item._staged_binding = binding
        self._edited(*identity)
        self._resize(item, item._staged_size + encoded_size - item._staged_binding_size)
        item._staged_binding_size = encoded_size
        previous = self._bindings.get(identity, "")
        self._binding_bytes += encoded_size - len(previous.encode("utf-8"))
        self._bindings[identity] = encoded
        if len(self._bindings) >= PLAN_CHUNK or self._binding_bytes >= PLAN_CHUNK_BYTES:
            self.flush()

    def flush(self):
        self._check()
        if self._bindings:
            self._finish_preview()
            self._prepare_write()
            self._con.executemany("update items set binding=? where kind=? and position=?",
                ((value, kind, position) for (kind, position), value in self._bindings.items()))
            self.update_encoded_bytes += self._binding_bytes
            self.write_batches += 1
            self._bindings.clear()
            self._binding_bytes = 0
        if not self._dirty:
            return
        self._prepare_write()
        values = []
        writer = _native.StagedWriter() if _native is not None else None
        for (kind, position), item in self._dirty.items():
            payload = _pack_value(item, writer)
            self.update_encoded_bytes += len(payload)
            values.append((payload, item.get("member_path", ""), item.get("disposition", ""),
                           item.get("record_no", item.get("_source_row", position)),
                           item._staged_details_version, kind, position))
        if self._preview_left is not None:
            self._preview_edit(len(values), max(self._dirty_bytes, sum(len(row[0]) for row in values)))
        self._con.executemany("update items set payload=?,member=?,disposition=?,number=?,details_version=?,binding=null where kind=? and position=?", values)
        self.write_batches += 1
        for item, row in zip(self._dirty.values(), values, strict=True):
            item._staged_binding = None
            item._staged_binding_size = 0
            self._resize(item, int.from_bytes(row[0][:8], "big"))
        self._dirty.clear()
        self._dirty_bytes = 0

    def close(self):
        if self._closed:
            return
        # A closed owner is never readable, including through a cached object.
        self._closed = True
        if self._working_store is not None:
            self._working_store.close()
        self._bindings.clear()
        self._binding_bytes = 0
        self._dirty.clear()
        self._clear_reads()
        self._live.clear()
        self._member_details.clear()
        self._member_details_sizes.clear()
        self._finalizer()

    def metrics(self):
        self._check()
        return {"records": dict(self._counts), "encoded_bytes": self.encoded_bytes,
                "update_encoded_bytes": self.update_encoded_bytes,
                "decoded_bytes": self.decoded_bytes, "decode_calls": self.decode_calls,
                "index_encoded_bytes": self.index_encoded_bytes,
                "member_note_encoded_bytes": self.member_note_encoded_bytes,
                "file_bytes": self._con.execute("pragma page_count").fetchone()[0] * 4096,
                "peak_dirty_records": self.peak_dirty_records,
                "peak_read_records": self.peak_read_records,
                "peak_read_encoded_bytes": self.peak_read_bytes,
                "peak_dirty_input_encoded_bytes": self.peak_dirty_input_bytes,
                "read_queries": self.read_queries, "write_batches": self.write_batches}


class RowFacts(Mapping):
    """One staged row to compare, at a fifth of the memory of the live record.

    An upload's comparison needs every row at once. The rows of one table share
    their field names, and rows near one another their accounts and names.
    ``update`` writes the plan's own row and is the only way to change one.
    """
    __slots__ = "_at", "_position", "_places", "_values"

    def __init__(self, at, position, places, values):
        self._at, self._position, self._places, self._values = at, position, places, values

    def update(self, values):
        row = self._at(self._position)
        row.update(values)
        self._places = {name: place for place, name in enumerate(row)}
        self._values = tuple(dict.values(row))

    def __getitem__(self, key):
        return self._values[self._places[key]]

    def get(self, key, default=None):
        place = self._places.get(key)
        return default if place is None else self._values[place]

    def __contains__(self, key):
        return key in self._places

    def __iter__(self):
        return iter(self._places)

    def __len__(self):
        return len(self._places)


def row_facts(rows):
    """Every staged row as ``RowFacts``; a plan held in memory stays as it is."""
    if not isinstance(rows, StagedSequence):
        return rows
    live, kind = rows.store._live, rows.kind

    def at(position):
        if rows.store._live is not live or rows.kind != kind:
            raise ValueError("staged import value is unavailable")
        return rows.at(position)

    shapes, met, facts = {}, {}, []
    for row in rows:
        names = tuple(row)
        places = shapes.get(names)
        if places is None:
            places = shapes[names] = {name: place for place, name in enumerate(names)}
        if len(met) > 4096:
            met.clear()
        facts.append(RowFacts(at, row._staged_identity[1], places, tuple([met.setdefault(value, value) if type(value) is str else value
                                                             for value in dict.values(row)])))
    return facts


class StagedSequence(Sequence):
    """A scan and every row it publishes belong to one fixed store and kind."""
    def __init__(self, store, kind):
        self._store, self._kind = store, kind
        self._last_record = -1

    @property
    def store(self):
        return self._store

    @property
    def kind(self):
        return self._kind

    def __len__(self):
        self.store._check()
        return self.store._counts.get(self.kind, 0)

    def _scan(self, query, args, *, order="position", partner=None):
        store = self.store
        store.flush()
        live = store._live
        scan = _Scan(self.kind, partner)
        store._scans.add(scan)
        try:
            while True:
                store.read_queries += 1
                if scan.position is None:
                    cursor = store._con.execute(f"{query} order by {order}", args)
                else:
                    cursor = store._con.execute(f"{query} and {order}>? order by {order}", (*args, scan.position))
                scan.restart = False
                store._readers.add(cursor)
                try:
                    for row in cursor:
                        scan.position = row[0]
                        if partner:
                            scan.other = row[4]
                        yield row
                        if store._closed or store._live is not live:
                            raise ValueError("staged import plan is closed")
                        if scan.restart:
                            break
                    else:
                        return
                finally:
                    if cursor in store._readers:
                        store._readers.remove(cursor)
                        cursor.close()
                store.flush()
        finally:
            store._scans.discard(scan)

    def __iter__(self):
        store, kind = self.store, self.kind
        query = "select position,payload,details_version,binding from items where kind=?"
        for position, payload, version, binding in self._scan(query, (kind,)):
            yield store._track(kind, position, payload, version, binding)

    def __getitem__(self, index):
        if isinstance(index, slice):
            from itertools import islice
            start, stop, step = index.indices(len(self))
            return list(islice(self, start, stop, step))
        count = len(self)
        if index < 0:
            index += count
        if index < 0 or index >= count:
            raise IndexError(index)
        store = self.store
        # Ordinal and stable position agree only until a deletion leaves holes.
        dense = store._ends.get(self.kind) == count
        if self.kind == "records" and dense:
            previous, self._last_record = self._last_record, index
            identity = self.kind, index + 1
            if identity in store._dirty:
                return store._dirty[identity]
            if identity in store._cache:
                return store._cache[identity]
            store.flush()
            store.read_queries += 1
            # Collision partners can alternate between distant members.
            # Prefetch a page for local scans, just the requested row on a jump.
            if abs(index - previous) > PLAN_CHUNK:
                start, stop = index + 1, index + 2
            else:
                start = index // PLAN_CHUNK * PLAN_CHUNK + 1
                stop = start + PLAN_CHUNK
                # The last page may have hit its byte limit before this
                # position. A forward lookup must not decode its prefix again.
                if index == previous + 1:
                    start = index + 1
            result, read = None, 0
            for position, payload, version, binding in store._con.execute(
                    "select position,payload,details_version,binding from items where kind=? and position>=? and position<? order by position",
                    (self.kind, start, stop)):
                item = store._track(self.kind, position, payload, version, binding)
                if position == index + 1:
                    result = item
                # Resident bytes fall on eviction. Charge this fetch cumulatively.
                read += item._staged_size
                if read >= PLAN_CHUNK_BYTES:
                    break
            if result is not None:
                return result
            position, payload, version, binding = store._con.execute("select position,payload,details_version,binding from items where kind=? and position=?", identity).fetchone()
            return store._track(self.kind, position, payload, version, binding)
        store.flush()
        if dense and type(index) is int:
            return self.at(index + 1)
        store.read_queries += 1
        position, payload, version, binding = store._con.execute(
            "select position,payload,details_version,binding from items where kind=? order by position limit 1 offset ?",
            (self.kind, index)).fetchone()
        return store._track(self.kind, position, payload, version, binding)

    def at(self, position):
        """The live row stored at a position, whatever was removed before it."""
        store, identity = self.store, (self.kind, position)
        store._check()
        if type(position) is not int or position < 1:
            raise KeyError(position)
        if (live := store._live.get(identity)) is not None:
            return live
        store.flush()
        store.read_queries += 1
        found = store._con.execute("select payload,details_version,binding from items where kind=? and position=?", identity).fetchone()
        if found is None:
            raise KeyError(position)
        return store._track(self.kind, position, *found)

    def select(self, *, member=None, lower=None, upper=None, disposition=None):
        store = self.store
        clause, args = "kind=?", [self.kind]
        if member is not None:
            clause += " and member=?"
            args.append(member)
        if lower is not None:
            clause += " and number>=? and number<=?"
            args.extend((lower, upper))
        if disposition is not None:
            clause += " and disposition=?"
            args.append(disposition)
        query = f"select position,payload,details_version,binding from items where {clause}"
        for position, payload, version, binding in self._scan(query, args):
            yield store._track(self.kind, position, payload, version, binding)

    def with_records(self, records, *, missing_scope_only=False):
        """Pair financial rows with their exact journal positions in one scan."""
        store = self.store
        if records.store is not store or records.kind != "records":
            raise ValueError("source records belong to another staged plan")
        # This overlay is written only by the closed occurrence-binding helper.
        # Ordinary edits consume it during flush, so late changes take the full
        # decoding path. Keep broken row/journal references on that path too.
        scope_filter = """and (coalesce(json_extract(r.binding,'$._occurrence_scope'),'')=''
            or j.position is null or j.number is null or j.number!=r.number or r.number<=0)""" if missing_scope_only else ""
        query = f"""select r.position,r.payload,r.details_version,r.binding,
                j.position,j.payload,j.details_version,j.binding from items r left join items j
                on j.kind='records' and j.position=r.number
                where r.kind=? {scope_filter}"""
        cursor = self._scan(query, (self.kind,), order="r.position", partner="records")
        try:
            for position, payload, version, binding, record_position, record_payload, record_version, record_binding in cursor:
                row = store._track(self.kind, position, payload, version, binding)
                number = row["_source_row"]
                if type(number) is not int or number <= 0 or number > len(records) or record_position is None:
                    raise KeyError(number)
                record = store._track("records", record_position, record_payload, record_version, record_binding)
                if record["record_no"] != number:
                    raise ValueError("non-consecutive staged source records")
                yield row, record
        finally:
            cursor.close()

    def journal_texts(self, columns, taken, added):
        """Every journal entry as it is stored: ``(values of columns, notes as JSON text, its bytes, the note taken)``.

        The module writes the text from the staged one; where it declines, the record itself is read, and the notes
        are written here. ``added``: a note the caller may add, which no text may hold already."""
        store = self.store
        if self.kind != "records":
            raise ValueError("only journal entries have notes")
        query = "select position,payload,details_version,binding from items where kind=?"
        for position, payload, version, binding in self._scan(query, (self.kind,)):
            reader = store._plain_reader(version, binding, payload)
            if reader is not None:
                try:
                    size, *entry = reader.journal(payload, MAX_SPOOL_BYTES, columns, taken, added)
                except _native.Declined:
                    pass
                else:
                    store._counted(size, 1)
                    yield entry
                    continue
            record = store._track(self.kind, position, payload, version, binding)
            notes = dict(record["details"])
            cells = notes.pop(taken, None)
            text = json.dumps(notes, ensure_ascii=False, separators=(",", ":"), default=json_default)
            yield [record[name] for name in columns], text, len(text.encode("utf-8")), cells

    def journal_with_rows(self, rows, *, agreed=None, proofs=()):
        """Read every journal entry and its possibly absent financial row.

        ``agreed``: asked first, with the position and what the module found of a pair it can tell alike
        (``StagedReader.agreed``); what it accepts is not read here. Entries with a note of ``proofs`` are."""
        store = self.store
        if self.kind != "records" or rows.store is not store or rows.kind != "rows":
            raise ValueError("financial rows belong to another staged plan")
        query = """select j.position,j.payload,j.details_version,j.binding,
                r.position,r.payload,r.details_version,r.binding
            from items j left join items r on r.kind='rows' and r.number=j.position
            where j.kind='records'"""
        cursor = self._scan(query, (), order="j.position", partner="rows")
        matched_rows = 0
        try:
            for position, payload, version, binding, row_position, row_payload, row_version, row_binding in cursor:
                if agreed is not None and not row_binding and (reader := store._plain_reader(
                        version if row_position is None else min(version, row_version), binding,
                        *((payload,) if row_position is None else (payload, row_payload)))) is not None:
                    try:
                        size, found = reader.agreed(position, payload, row_payload, MAX_SPOOL_BYTES, proofs)
                    except _native.Declined:
                        pass
                    else:
                        if (found is None) == (row_position is None) and agreed(position, found):
                            store._counted(size, 1 + (row_position is not None))
                            matched_rows += row_position is not None
                            continue
                record = store._track("records", position, payload, version, binding)
                if record["record_no"] != position:
                    raise ValueError("non-consecutive staged source records")
                row = None
                if row_position is not None:
                    matched_rows += 1
                    row = store._track("rows", row_position, row_payload, row_version, row_binding)
                    number = row["_source_row"]
                    if type(number) is not int or number != position:
                        raise ValueError("invalid staged source position")
                yield record, row
        finally:
            cursor.close()
        # The left join cannot see stray financial positions. Check the
        # actual index count without reopening any of the staged payloads.
        if matched_rows != store._con.execute("select count(*) from items where kind='rows'").fetchone()[0]:
            raise ValueError("unlinked staged financial rows")

    def extend(self, values):
        store = self.store
        store._finish_preview()
        store.flush()
        position = store._ends.get(self.kind, 0)
        pending, size = [], 0
        def write():
            store._prepare_write()
            store._con.executemany("insert into items(kind,position,number,member,disposition,details_version,payload) values (?,?,?,?,?,?,?)", pending)
            store.write_batches += 1
            store._edited(self.kind)
            store._counts[self.kind] = store._counts.get(self.kind, 0) + len(pending)
            pending.clear()
        # Reuse only compression state. A generator can mutate the same object
        # between yields, so finish its complete snapshot before asking for more.
        writer = _native.StagedWriter() if _native is not None else None
        for item in values:
            payload = _pack_value(item, writer)
            if pending and (len(pending) >= PLAN_CHUNK or size + len(payload) > PLAN_CHUNK_BYTES):
                write()
                size = 0
            position += 1
            # Binding is a snapshot of the records already in the plan, as for
            # a plain list. Later appends keep their exact notes until rebinding,
            # including explicit edits/deletions copied from a tracked record.
            pending.append((self.kind, position, item.get("record_no", item.get("_source_row", position)),
                            item.get("member_path", ""), item.get("disposition", ""),
                            store._details_version, payload))
            size += len(payload)
            store.encoded_bytes += len(payload)
        if pending:
            write()
        store._ends[self.kind] = position

    def append(self, value):
        self.extend((value,))

    def clear(self):
        store = self.store
        store._finish_preview()
        store.flush()
        store._con.execute("delete from items where kind=?", (self.kind,))
        store._counts[self.kind] = 0
        self._forget_removed()

    def _forget_removed(self):
        # External aliases can outlive the cache. Revoke only positions that
        # disappeared, keeping held aliases of the survivors authoritative.
        store = self.store
        store._edited(self.kind)
        store._clear_reads()
        held = [position for kind, position in store._live if kind == self.kind]
        for start in range(0, len(held), PLAN_CHUNK):
            positions = held[start:start + PLAN_CHUNK]
            if store._counts[self.kind]:
                store.read_queries += 1
                positions = (p for p, in store._con.execute("""
                    select h.value from json_each(?) h where not exists
                        (select 1 from items where kind=? and position=h.value)
                    """, (json.dumps(positions), self.kind)))
            for position in positions:
                store._live.pop((self.kind, position), None)

    def _remove(self, query, values):
        store = self.store
        try:
            store._con.executemany(query, ((self.kind, value) for value in values))
        finally:
            # An iterable can raise after SQLite has already deleted a prefix.
            if not store._closed:
                store._counts[self.kind] = store._con.execute(
                    "select count(*) from items where kind=?", (self.kind,)).fetchone()[0]
                self._forget_removed()

    def remove_numbers(self, numbers):
        store = self.store
        store.flush()
        if store._preview_left is not None:
            if self.kind != "rows" or not isinstance(numbers, set) or len(numbers) > store._preview_left[0]:
                store._finish_preview()
            else:
                count, size = store._con.execute("""select count(*),coalesce(sum(length(payload)),0)
                    from items where kind='rows' and number in (select value from json_each(?))""",
                    (json.dumps(list(numbers)),)).fetchone()
                store._preview_edit(count, size)
        self._remove("delete from items where kind=? and number=?", numbers)

    def remove_positions(self, positions):
        store = self.store
        store._finish_preview()
        store.flush()
        self._remove("delete from items where kind=? and position=?", positions)


def _limit_pages(connection, limit):
    if limit < connection.execute("pragma page_count").fetchone()[0] or limit < 1:
        raise sqlite3.OperationalError("staged import disk budget exhausted")
    connection.execute(f"pragma max_page_count={limit}")


class _WorkingMaps:
    """One binding owns its scratch; both SQLite files share the plan budget."""
    def __init__(self, plan):
        self.plan = plan
        self._closed = False
        self._namespace = 0
        self.plan_limit_changed = False
        self.read_queries = self.write_batches = self.index_encoded_bytes = 0
        directory = _scratch_directory("funds-trace-binding-")
        connection = None
        try:
            path = os.path.join(directory.name, "lookup.sqlite")
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            os.close(descriptor)
            self._con = connection = sqlite3.connect(path, check_same_thread=False)
            self._con.executescript("""pragma journal_mode=off; pragma synchronous=off;
                pragma cache_size=-4096; pragma temp_store=file; pragma mmap_size=0;""")
            self._prepare_write()
            self._con.execute("create table lookup(namespace text,key blob,value blob,primary key(namespace,key)) without rowid")
        except BaseException:
            if connection is not None:
                connection.close()
            directory.cleanup()
            raise
        self._readers = set()
        self._finalizer = weakref.finalize(self, _dispose_plan, self._con, directory, self._readers)

    def _check(self):
        self.plan._check()
        if self._closed:
            raise ValueError("staged working maps are closed")

    def pages(self):
        return self._con.execute("pragma page_count").fetchone()[0]

    def _prepare_write(self):
        self._check()
        _limit_pages(self._con, MAX_SPOOL_BYTES // 4096 - self.plan._con.execute("pragma page_count").fetchone()[0])

    def mapping(self):
        self._check()
        self._namespace += 1
        return StagedMap(self, str(self._namespace))

    def close(self):
        if not self._closed:
            self._closed = True
            self._finalizer()


class StagedMap(MutableMapping):
    """Disk index with a bounded write buffer, for facts and dedup identities."""
    def __init__(self, store, namespace):
        self.store, self.namespace = store, namespace
        self._pending = OrderedDict()

    def flush(self):
        self.store._check()
        if self._pending:
            self.store._prepare_write()
            self.store._con.executemany("insert or replace into lookup values (?,?,?)",
                ((self.namespace, key, value) for key, value in self._pending.items()))
            self.store.write_batches += 1
            self._pending.clear()

    def __setitem__(self, key, value):
        self.store._check()
        encoded_key, encoded_value = _encode_value(key), _encode_value(value)
        self.store.index_encoded_bytes += len(encoded_key) + len(encoded_value)
        self._pending[encoded_key] = encoded_value
        if len(self._pending) >= PLAN_CHUNK:
            self.flush()

    def __getitem__(self, key):
        self.store._check()
        encoded = _encode_value(key)
        value = self._pending.get(encoded)
        if value is None:
            self.store.read_queries += 1
            row = self.store._con.execute("select value from lookup where namespace=? and key=?", (self.namespace, encoded)).fetchone()
            if row is None:
                raise KeyError(key)
            value = row[0]
        return _decode_value(value)

    def __delitem__(self, key):
        self.flush()
        result = self.store._con.execute("delete from lookup where namespace=? and key=?", (self.namespace, _encode_value(key)))
        if not result.rowcount:
            raise KeyError(key)

    def __iter__(self):
        self.flush()
        store = self.store
        cursor = store._con.execute("select key from lookup where namespace=?", (self.namespace,))
        store._readers.add(cursor)
        try:
            for (key,) in cursor:
                yield _decode_value(key)
                store._check()
        finally:
            if cursor in store._readers:
                store._readers.remove(cursor)
                cursor.close()

    def __len__(self):
        self.flush()
        return self.store._con.execute("select count(*) from lookup where namespace=?", (self.namespace,)).fetchone()[0]

    def add(self, key):
        self[key] = True


class _RecordMap(Mapping):
    def __init__(self, records):
        self.records = records
    def __getitem__(self, number):
        if type(number) is not int or number <= 0:
            raise KeyError(number)
        try:
            value = self.records[number - 1]
        except IndexError:
            raise KeyError(number) from None
        if value["record_no"] != number:
            raise ValueError("non-consecutive staged source records")
        return value
    def __iter__(self):
        return iter(range(1, len(self.records) + 1))
    def __len__(self):
        return len(self.records)


def record_map(plan):
    records = plan["records"]
    return _RecordMap(records) if isinstance(records, StagedSequence) else {item["record_no"]: item for item in records}


def auxiliary_records(plan):
    records = plan["records"]
    return (records.select(disposition="auxiliary") if isinstance(records, StagedSequence)
            else (record for record in records if record["disposition"] == "auxiliary"))


def bind_occurrence_fields(row, record, key, scope):
    # Check both aliases before either receives the derived binding.
    owner = row._ensure() if isinstance(row, _TrackedDict) else None
    journal = record._ensure() if isinstance(record, _TrackedDict) else None
    if owner is not None and journal is not None and owner is not journal:
        raise ValueError("source records belong to another staged plan")
    if journal is not None and (record._staged_identity[0] != "records"
                                or not isinstance(dict.__getitem__(record, "details"), dict)):
        raise ValueError("invalid staged occurrence binding")
    fields = {"_occurrence_key": key} if key is not None else {}
    fields["_occurrence_scope"] = scope
    if owner is None:
        row.update(fields)
    else:
        owner.bind_occurrence_fields(row, fields)
    notes = {"occurrence_scope": scope}
    if journal is None:
        record["details"].update(notes)
    else:
        journal.bind_occurrence_fields(record, notes)


def row_records(plan, *, kinds=("rows", "cancelled_rows"), missing_scope_only=False):
    records, indexed = plan["records"], None
    for kind in kinds:
        rows = plan.get(kind, ())
        if isinstance(rows, StagedSequence) and isinstance(records, StagedSequence):
            yield from rows.with_records(records, missing_scope_only=missing_scope_only)
        else:
            if indexed is None:
                indexed = record_map(plan)
            for row in rows:
                yield row, indexed[row["_source_row"]]


def stage_plan(plan):
    store = PlanStore()
    try:
        for kind in ("records", "rows", "cancelled_rows", "cancellations"):
            if kind in plan:
                values = plan[kind]
                staged = store.sequence(kind)
                staged.extend(values)
                plan[kind] = staged
        plan["_plan_store"] = store
        return plan
    except BaseException:
        store.close()
        raise
