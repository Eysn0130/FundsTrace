"""Source-order balance chains bound to one member and analysis revision.

The SQL reader retains every physical row of every touched member. The
native stream stores fixed-width positions. Only the positions the question
uses and (for balance statements) their complete spans cross back to Python.
"""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from sys import getsizeof
from threading import get_ident
from datetime import datetime, timedelta
from functools import cached_property, lru_cache

from . import balance_chain as proof, db, native

_EPOCH = datetime(1970, 1, 1)
_PAGE = 8192
_GROUP_ROWS = 220_000
_BOOKS = ContextVar("physical_members_in_one_read", default=None)


@contextmanager
def one_read(case, budget):
    """A single read of tied postings may span many result pages.

    Even very short sheets count against the global member limit. Keep
    a byte-bounded set of sealed native books until this one immutable
    read ends. Re-entry on another case or generation gets no old result.
    """
    from .financial_membership import _connection
    with db.read_lock():
        scope = (get_ident(), _connection(), int(case), {})
        token = _BOOKS.set((*scope, [min(budget // 8, 256 * 1024**2)]))
        try:
            yield
        finally:
            scope[-1].clear()
            _BOOKS.reset(token)


def _sealed(case, revision, source, path, compute):
    from .financial_membership import _connection
    part = ("native", source, path)
    pool = _BOOKS.get()
    if (not pool or revision is None or pool[0] != get_ident()
            or pool[1] is not _connection() or pool[2] != int(case)):
        return proof._cached(case, revision, part, compute)
    held, left = pool[3:]
    key = (revision, part)
    if key in held:
        return held[key]
    member = proof._cached(case, revision, part, compute)
    if member is not None and left[0] > 0:
        cost = member.retained_bytes + getsizeof(source) + getsizeof(path)
        if cost <= left[0]:
            held[key] = member
            left[0] -= cost
    return member


class _Exceptional(Exception):
    """A historical pending amount cannot be expressed as signed cents."""


def _cents(amount):
    if amount is None:
        return None
    if not amount.is_finite() or abs(amount.adjusted()) > 30:
        raise _Exceptional
    numerator, denominator = amount.as_integer_ratio()
    result, fraction = divmod(numerator * 100, denominator)
    if fraction or not -(2**63) < result < 2**63:
        raise _Exceptional
    return result


class _Member:
    def __init__(self):
        self.streams = {}
        self.book = native.core.PhysicalBook()

    @cached_property
    def retained_bytes(self):
        # Read only after seal, when both buffers and keys are immutable.
        return (self.book.reserved_bytes() + getsizeof(self.streams) + 512
                + sum(getsizeof(group) + sum(map(getsizeof, group)) for group in self.streams))

    def _group(self, key):
        return self.streams.setdefault(key, len(self.streams)) if key else None

    def entry(self, row, digest):
        (_, disposition, fid, own, unit, direction, amount, balance, wall, utc, pending, kind, *marks) = row
        if (disposition == "cancelled" or kind == proof.LIABILITY_BOOK
                or (any(value is not None for value in marks)
                    and proof.reversal_proven({k: v for k, v in zip(proof.REVERSAL_DETAILS, marks) if v is not None}))):
            key = ((digest(own), unit) if own and unit else None) if fid is not None else proof.pending_entry(pending)[0]
            return (self._group(key), None, None, None, False, None, None)
        if disposition not in proof.DATA_DISPOSITIONS:
            return None
        if fid is None or disposition not in proof.COUNTED_DISPOSITIONS:
            key, item = proof.pending_entry(pending, disposition)
            movement = _cents(item.movements[0]) if item.movements else None
            return (self._group(key), None, _cents(item.balance), movement, len(item.movements) == 2, None, None)
        key = (digest(own), unit) if own and unit else None
        movement = amount * direction if direction and amount is not None else None
        return (self._group(key), fid, balance, movement, False, wall, utc)

    def select(self, source, path, ids, time_spans):
        found, breaks, segments, scopes = defaultdict(set), set(), {}, {}
        for offset in range(0, len(ids), _PAGE):
            for flow, broken, place in self.book.select(ids[offset:offset + _PAGE]):
                key = str(flow)
                if broken:
                    breaks.add(key)
                if not place:
                    found.setdefault(key, set())
                    continue
                stream, forward, number, rank, timeline = place
                identity = stream, number
                if identity not in scopes:
                    account, unit = self.streams[stream]
                    scope = proof._scope(source, path, account, unit, "forward" if forward else "reverse", number)
                    scopes[identity] = scope
                    if time_spans and timeline is not None:
                        segments[scope] = (account, unit, tuple(
                            (_EPOCH + timedelta(microseconds=a), _EPOCH + timedelta(microseconds=b), row)
                            for a, b, row in self.book.timeline(timeline)))
                found[key].add((scopes[identity], rank))
        return {key: tuple(sorted(values)) for key, values in found.items()}, breaks, segments


def _member_rows(case, source, paths):
    # Keep wide evidence out of the joins, and avoid repeating the same
    # mapping JSON once per row. A cancelled or reversed row is still a
    # breakpoint when it is the only thing written for its account.
    reversal = proof.REVERSAL_DETAILS
    marked = " or ".join(f"details_json like '%{field}%'" for field in reversal)
    fields = ",".join(f"""case when details_json like '%{field}%' then
        json_extract_string(details_json,'$.{field}') end {field}""" for field in (proof.BOOK_KIND_FIELD, *reversal))
    return db.raw_rows(f"""with r as materialized (
        select member_path,source_row,record_no,disposition,
            case when details_json like '%{proof.PENDING_FIELD}%'
                then json_extract_string(details_json,'$.{proof.PENDING_FIELD}') end pending,{fields}
        from import_records where case_id=? and source_id=? and member_path in (select unnest(?::varchar[]))
            and (disposition in (select unnest(?::varchar[])) or {marked}))
        select r.member_path,r.disposition,f.id,f.self_account,f.currency,
            case when f.payee_account=f.self_account and f.payer_account is distinct from f.self_account then 1
                 when f.payer_account=f.self_account and f.payee_account is distinct from f.self_account then -1 end,
            cast(f.amount::decimal(20,2)*100 as bigint),cast(f.balance::decimal(20,2)*100 as bigint),
            epoch_us(f.trade_time),epoch_us(f.trade_time_utc),r.pending,r.{proof.BOOK_KIND_FIELD},
            {','.join(f'r.{field}' for field in reversal)}
        from r left join flow_sources fs on fs.case_id=? and fs.source_id=? and fs.source_row=r.record_no
        left join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        order by r.member_path,r.source_row,r.record_no""",
        [case, source, paths, list(proof.DATA_DISPOSITIONS), case, source], batches=True)


def _read(case, source, paths):
    values = {path: _Member() for path in paths}
    metadata = db.q_raw("""select s.mapping_json from import_sources s
        left join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id
        where s.case_id=? and s.source_id=? and s.row_kind in (select unnest(?::varchar[]))
            and op.active is distinct from false""", [case, source, list(proof.SOURCE_ROW_KINDS)])
    if len(metadata) > 1:
        return {path: None for path in paths}
    heading = proof._balance_heading(metadata[0]["mapping_json"]) if metadata else None
    if metadata and (heading is None or proof.eligible_heading(heading)):
        digest = lru_cache(8192)(proof.account_key)
        with _member_rows(case, source, paths) as rows:
            for batch in rows:
                # A single ordinary page can enter the physical stream
                # directly. A declined page has not contributed any rows.
                path = batch[0][0]
                member = values[path]
                if member is not None and member.book.postings(
                        batch, path, lambda own, unit: member._group((digest(own), unit))):
                    continue
                parts = defaultdict(list)
                for row in batch:
                    path = row[0]
                    member = values[path]
                    if member is not None:
                        try:
                            if item := member.entry(row, digest):
                                parts[path].append(item)
                        except _Exceptional:
                            values[path] = None
                for path, items in parts.items():
                    if values[path] is not None:
                        values[path].book.extend(items)
        digest.cache_clear()
    for member in values.values():
        if member is not None:
            member.book.seal()
            member.streams = tuple(member.streams)
    return values


def _parts(case, source, paths):
    if len(paths) < 2:
        yield sorted(paths)
        return
    sizes = db.q_raw("""select member_path,count(*) n from import_records
        where case_id=? and source_id=? and member_path in (select unnest(?::varchar[]))
        group by member_path order by member_path""", [case, source, sorted(paths)])
    portion, count = [], 0
    for row in sizes:
        if portion and count + row["n"] > _GROUP_ROWS:
            yield portion
            portion, count = [], 0
        portion.append(row["member_path"])
        count += row["n"]
    if portion:
        yield portion


def _selected_members(case, revision, ids):
    # The linkage table may have several physical rows per record. Every
    # support contributes its full stream, even if the request names one ID.
    sources = defaultdict(lambda: defaultdict(set))
    query = """select fs.source_id,r.member_path,fs.flow_id from flow_sources fs
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))"""
    with db.raw_rows(query, [case, ids], batches=True) as rows:
        for batch in rows:
            for source, path, flow_id in batch:
                sources[source][path].add(flow_id)
    for source, paths in sorted(sources.items()):
        for part in _parts(case, source, paths):
            staged = {}

            def materialize(name):
                if name not in staged:
                    staged.update(_read(case, source, part))
                return staged[name]

            for path in part:
                member = _sealed(case, revision, source, path, lambda: materialize(path))
                selected_ids = sorted(paths[path])
                yield source, path, member, selected_ids


def analysis_orders(case, ids):
    """A narrow answer for the analysis book after excluding explicit orders."""
    state = db.q_raw("select revision from analysis_state where case_id=?", [case])
    revision = state[0]["revision"] if state else None
    if revision is None or proof._cached(case, revision, "statements", lambda: proof._statements(case)):
        # A balance description can withhold a segment by its full timeline.
        return None
    orders = native.core.PhysicalOrders()
    for source, path, member, selected_ids in _selected_members(case, revision, ids):
        if member is None:
            # Discard the entire page before the ordinary reader retries it.
            return None

        def scope(stream, forward, number):
            account, unit = member.streams[stream]
            return proof._scope(source, path, account, unit, "forward" if forward else "reverse", number)

        orders.include(member.book, selected_ids, scope)
    return orders


def selected(case, revision, ids, *, time_spans=True):
    places, breaks, segments = {}, set(), {}
    for source, path, member, selected_ids in _selected_members(case, revision, ids):
        if member is None:
            found, broken, timelines = proof._cached_member(case, revision, source, path)
            keys = set(map(str, selected_ids))
            found = {key: found[key] for key in keys & found.keys()}
            broken = keys & broken
        else:
            found, broken, timelines = member.select(source, path, selected_ids, time_spans)
        for key, values in found.items():
            pairs, supports = places.get(key, ((), ()))
            places[key] = ((*pairs, *values), (*supports, source))
            if time_spans:
                segments.update((scope, timelines[scope]) for scope, _ in values if scope in timelines)
        breaks.update(broken)
    return revision, places, breaks, segments
