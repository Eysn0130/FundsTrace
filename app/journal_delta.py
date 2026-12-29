"""Disjoint ordinary postings in an existing bank case.

A new transaction can take away an old proof without sharing a transaction
number: the other ledger's amount and endpoints are counterevidence. The
native journal indexes both dependencies, including unattached claimants.
Only a negative lookup is useful. Ambiguity, a changed explanation, a
nonexclusive link or any unsupported source takes the original full path.

This is an index inside the case write transaction, not a second ledger.
The immutable original record is keyed exactly as in source_ledger. No
answers from one case or connection live in a process-level cache.
"""
from dataclasses import dataclass
import hashlib
import json

from . import bank_posting_pairs as pairs, db, native, source_ledger
from .money import money_cents

_MIN_RECORDS = 32768
_MAX_DELTA = 4096
_MAX_BYTES = 16 * 1024**2
_PROGRAM = "source-competition-v2"

_RAW = ("id,trade_no,payer_account,payee_account,self_account,currency,amount,balance,trade_time,trade_time_utc,"
        "trade_time_original,trade_time_offset,payer_name,payee_name,self_name,payer_bank,payee_bank,summary,channel")
_LIVE = "id,payer_account,payee_account,self_account,currency,amount,trade_time,trade_time_utc"


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _seal(cid, stamp, index):
    result = hashlib.sha256(_json([_PROGRAM, int(cid), source_ledger._program(), stamp]).encode())
    result.update(index)
    return result.hexdigest()


def _count(view, fields, cid, ids=None):
    extra, args = ("", []) if ids is None else (" and id in (select unnest(?::bigint[]))", [list(ids)])
    row = db.q_raw(f"""select count(*) n,coalesce(sum(hash({fields})::hugeint),0) h
        from {view} where case_id=?{extra}""", [cid, *args])[0]
    return [row["n"], row["h"]]


def _inputs(cid, ids=None):
    from . import scoped_flows
    # Endpoint projection never adds or removes a financial ID. For a
    # short list, scope the cancellation proof to those very same links.
    view = db.case_source_flows(cid) if ids is None else scoped_flows.among(cid, ids)
    return [_count("flows", _RAW, cid, ids), _count(view, "id", cid, ids)]


def _live(cid, ids=None):
    from . import scoped_flows
    view = db.case_flows(cid) if ids is None else scoped_flows.among(cid, ids)
    return _count(view, _LIVE, cid, ids)


def _manifest(cid):
    from .table_cancellation_links import active_support_sql
    # The full source manifest, including older unlinked claims and retained
    # sources. The only entry allowed to change is the one examined here.
    sources = {}
    records = db.q_raw(f"""select s.source_id,s.sha256,s.filename,s.sheet,s.row_kind,s.parser_version,s.mapping_json,s.readings_json,s.size_bytes,
            s.origin,{active_support_sql('s')} active,coalesce(e.active,false) evidence
        from import_sources s left join evidence_sources e using(case_id,source_id)
        where s.case_id=?""", [cid])
    for item in records:
        sources[item["source_id"]] = {"source": item}
    for table, columns in (
        ("import_records", "record_no,source_row,record_key,member_path,disposition,reason_code,details_json"),
        ("import_members", "member_path,role,sha256,encoding,size_bytes,row_count"),
        ("flow_sources", "source_row,flow_id,disposition"),
        ("source_number_cells", "member_path,source_row,header_row,header_width,column_index,heading,literal,kind"),
        ("source_number_members", "member_path"),
        ("source_number_unnamed", "member_path"),
        ("import_identity_cells", "record_no,side,account_value,card_value,joined_value,joined_shape,key_from,others_json"),
    ):
        for row in db.q_raw(f"""select source_id,count(*) n,sum(hash({columns})::hugeint) h
                from {table} where case_id=? group by source_id""", [cid]):
            sources.setdefault(row["source_id"], {})[table] = [row["n"], row["h"]]
    # Persist no filenames, parties or source lines in this index.
    return {key: hashlib.sha256(_json(item).encode()).hexdigest() for key, item in sources.items()}


def _derived(cid):
    # Guard current display endpoints and both sides of the committed
    # projection, not only the revision names. No journal JSON is needed.
    return [_count(table, columns, cid) for table, columns in (
        ("resolved_endpoints", "flow_id,role,state,entity_id,reason,endpoint_account,endpoint_card,card_state"),
        ("resolution_entities", "entity_id,kind,account_number,display_account,bank,details_json"),
        ("resolution_subject_aliases", "raw_account,account"),
        ("resolved_events", "event_id,payer_account,payee_account,currency,amount,trade_time,evidence_json"),
        ("event_members", "flow_id,event_id,status,reason,pending_group"),
    )]


def clear(cid):
    db.x("delete from bank_projection_scope where case_id=?", [cid])


def _publish(cid, stamp, index):
    db.x("""insert into bank_projection_scope(case_id,inputs,tags,integrity) values (?,?,?,?)
        on conflict(case_id) do update set inputs=excluded.inputs,tags=excluded.tags,integrity=excluded.integrity""",
        [cid, _json(stamp), index, _seal(cid, stamp, index)])


def remember(cid, index, summary):
    from . import evidence_resolution
    identity = evidence_resolution.summary(cid)
    if not identity or source_ledger._program() is None:
        return
    stamp = dict(sources=_manifest(cid), inputs=_inputs(cid), current=_live(cid),
                 accounts=identity, outputs=_derived(cid), events=summary)
    _publish(cid, stamp, index)


def _incoming(cid, sid, batch, index):
    """Every record must be an active financial posting, newly and
    exclusively owned by this batch. Never infer a role from an ID."""
    from . import event_resolution, evidence_resolution, table_import, table_structure_reading
    if not db.q_raw("""select 1 from import_sources s join import_source_operations o using(case_id,source_id)
        join batches b on b.case_id=o.case_id and b.id=o.batch_id
        where s.case_id=? and s.source_id=? and o.active and o.batch_id=?
          and s.parser_version in (select unnest(?::varchar[])) and s.origin='upload'
          and s.row_kind='table_record' and not exists (select 1 from import_source_operations x
            where x.case_id=s.case_id and (x.source_id=s.source_id or x.batch_id=o.batch_id)
              and (x.source_id<>s.source_id or x.batch_id<>o.batch_id))""",
        [cid, sid, batch, sorted(table_import.SOURCE_LEDGER_PROFILES)]):
        return
    if db.q_raw("""select 1 from import_members m where m.case_id=? and m.source_id=? and (
          m.role<>'table' or exists(select 1 from import_members t
            where t.case_id=m.case_id and t.sha256=m.sha256 and t.source_id<>m.source_id)) limit 1""", [cid, sid]):
        return
    count = db.q_raw("""select count(*) n,sum(strlen(details_json)) size_bytes,
                bool_and(disposition='imported') clean
            from import_records where case_id=? and source_id=?""", [cid, sid])[0]
    if not (count["clean"] and 0 < count["n"] <= _MAX_DELTA and count["size_bytes"] <= _MAX_BYTES):
        return
    rows = db.q_raw("""select r.record_no,r.details_json,f.id,f.trade_no,f.payer_account,
            f.payee_account,f.self_account,f.amount,f.balance,f.currency,f.trade_time,f.trade_time_utc
        from import_records r join import_members m using(case_id,source_id,member_path)
        join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
        join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where r.case_id=? and r.source_id=? and f.batch_id=? limit 4097""", [cid, sid, batch])
    ids = sorted({r["id"] for r in rows})
    if (len(rows) != count["n"] or len(ids) != len(rows)
            or len({r["record_no"] for r in rows}) != len(rows)):
        return
    if db.q_raw("""select (select count(*) from flows where case_id=? and batch_id=?) n,
             (select count(*) from flow_sources where case_id=? and
                (source_id=? or flow_id in (select unnest(?::bigint[])))) links""",
             [cid, batch, cid, sid, ids])[0] != {"n": len(ids), "links": len(ids)}:
        return
    refs, movements = set(), set()
    try:
        for row in rows:
            metadata = json.loads(row["details_json"])
            if not isinstance(metadata, dict) or not metadata.keys().isdisjoint({
                    pairs.FIELD, evidence_resolution.DETAIL_FIELD, event_resolution.DETAIL_FIELD,
                    "intake_material_role", "cancellation_role", "reversal", "own_account_direction",
                    "reversal_role", "reversal_pair_row", "possible_reversal_pair", "balance_statement"}):
                return
            explanation = json.loads(metadata.get(table_structure_reading.DETAIL_FIELD, "{}"))
            if not isinstance(explanation, dict) or "wallet" in explanation:
                return
            entry = source_ledger.validate(metadata[source_ledger.FIELD])
            if (entry["kind"] != "financial" or entry["issues"]
                    or not pairs._matches_source(entry["row"], row)):
                return
            # Include even a transaction ID that did not qualify as a
            # primary number. False positives only cause full recomputation.
            refs.add(pairs._identifier(row["trade_no"]))
            fields = json.loads(metadata.get("source_field_evidence", "[]"))
            if not isinstance(fields, list):
                return
            for field in fields:
                if not isinstance(field, dict) or not isinstance(field.get("raw"), str):
                    return
                refs.add(pairs._identifier(field["raw"]))
            payer, payee = (pairs._identifier(row[side + "_account"]) for side in ("payer", "payee"))
            movements.add((payer, payee, row["currency"], money_cents(row["amount"])))
    except (KeyError, TypeError, ValueError, RecursionError):
        return
    if native.core.touches_postings(index, sorted(refs - {""}), list(movements)):
        return
    return ids


def _less(rows, removed):
    return [x - y for x, y in zip(rows, removed)]


@dataclass
class Change:
    cid: int
    source: str
    ids: list
    stamp: dict
    index: bytes
    removed: tuple | None = None
    isolated: bool = False
    keep_folds: bool = False

    def preserved(self):
        """After all source/link mutations, compare the whole complement."""
        from . import event_resolution, evidence_resolution
        current = _manifest(self.cid)
        previous = self.stamp["sources"]
        if ((self.source in previous) != bool(self.removed)
                or self.source not in current
                or any(current.get(sid) != previous.get(sid)
                       for sid in current.keys() | previous.keys() if sid != self.source)):
            return False
        if (self.stamp["accounts"] != evidence_resolution.summary(self.cid)
                or self.stamp["events"] != event_resolution.summary(self.cid)
                or self.stamp["outputs"] != _derived(self.cid)):
            return False
        now = _inputs(self.cid)
        then = self.stamp["inputs"]
        if self.removed:
            if now != [_less(total, part) for total, part in zip(then, self.removed[0])]:
                return False
        else:
            added = _inputs(self.cid, self.ids)
            if then != [_less(total, part) for total, part in zip(now, added)]:
                return False
        self.stamp.update(sources=current, inputs=now)
        return True

    def standing(self, cid):
        """The ledger proof includes every old coinciding movement, both
        raw and resolved keys and every existing support. The fresh single
        owner cannot coincide with itself (unique instants) or any old book
        (no equal sum and currency even nearby on either clock).
        """
        from . import account_identity, independent_postings
        recorded = self.stamp.get("reading")
        return (self.isolated and int(cid) == self.cid and bool(recorded)
                and recorded == independent_postings.reading(cid)
                and recorded[0] == account_identity._print(cid))

    def apply(self, cid):
        """After key and ledger refresh. Other records must retain their
        previous effective IDs, both endpoints, money, currency and clocks."""
        from . import event_resolution
        if int(cid) != self.cid:
            return
        now = _live(cid)
        then = self.stamp["current"]
        if self.removed:
            if now != _less(then, self.removed[1]):
                return
        elif then != _less(now, _live(cid, self.ids)):
            return
        result = self.stamp["events"].copy()
        result.pop("revision")
        result["observed_entries"] = self.stamp["inputs"][1][0]
        result["unknown_entries"] = result["observed_entries"] - result["confirmed_entries"] - result["conflict_entries"]
        if result["unknown_entries"] < 0:
            return
        event_resolution._replace_cache(cid, [])
        after = event_resolution._store_summary(cid, result)
        self.stamp.update(events=after, current=now)
        from . import independent_postings
        if self.isolated and (before := self.stamp.get("folds")):
            self.keep_folds = before == independent_postings.signature(cid)
        if not self.keep_folds:
            self.stamp.pop("folds", None)
            self.stamp.pop("reading", None)
        _publish(cid, self.stamp, self.index)
        return after


def inspect(cid, sid, batch, *, withdrawal=False):
    """Inspect an append after registration, or a withdrawal before unlinking."""
    if not (native.core and sid and source_ledger._program() is not None
            and getattr(db._transaction_state, "depth", 0)):
        return
    cid = int(cid)
    if not (scope := _completed_scope(cid)):
        return
    stamp, index = scope
    ids = _incoming(cid, sid, batch, index)
    if ids:
        old = (_inputs(cid, ids), _live(cid, ids)) if withdrawal else None
        from . import independent_postings
        isolated = bool(stamp.get("folds")) and independent_postings.separate(cid, sid, ids)
        return Change(cid, sid, ids, stamp, index, old, isolated)


def _completed_scope(cid):
    if not native.core or not getattr(db._transaction_state, "depth", 0):
        return
    rows = db.q_raw("select inputs,tags,integrity from bank_projection_scope where case_id=?", [cid])
    if not rows:
        return
    row, = rows
    try:
        stamp, index = json.loads(row["inputs"]), row["tags"]
        if _seal(cid, stamp, index) != row["integrity"]:
            return
    except (ValueError, TypeError, RecursionError):
        return
    return stamp, index


def after_identity_read(cid):
    """Finish an already certified projection, never certify new folds here.

    Initial imports can seal their folds before the ledger worker finishes.
    Even with no joined keys, taking up that reading must leave the same
    index as a rebuild performed after the worker. An old seal, a changed
    domain or a pending reading cannot confer this permission.
    """
    if not (scope := _completed_scope(cid)):
        return
    stamp, index = scope
    if not stamp.get("folds"):
        return
    from . import independent_postings
    reading = independent_postings.reading(cid)
    if not reading or stamp.get("reading") == reading:
        return
    if stamp["folds"] == independent_postings.signature(cid):
        stamp["reading"] = reading
        _publish(cid, stamp, index)


def after_fold_rebuild(cid):
    """Only a completed derivation of both domains can certify the new state."""
    if not (scope := _completed_scope(cid)):
        return
    stamp, index = scope
    from . import independent_postings
    if value := independent_postings.signature(cid):
        stamp["folds"] = value
        stamp["reading"] = independent_postings.reading(cid)
        _publish(cid, stamp, index)
