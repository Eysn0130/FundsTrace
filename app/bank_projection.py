"""Bounded bridge to the native posting index.

All source-record admission happens before a result is used. A source write
owns a private index of its closed set of journals. Only original values are
reused between the raw-role and projected-event passes: each pass reads the
current case view and the final one checks all competing primary references.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
import hashlib
import threading

from . import bank_posting_pairs as pairs, bank_single_postings as singles
from . import db, native, source_ledger
from .money import money_cents

_EPOCH = datetime(1970, 1, 1)
_US = timedelta(microseconds=1)
_BLOCK = 4096
_ACTIVE = ContextVar("source_projection", default=None)


@contextmanager
def reuse(case_id, *, first_ledger=False):
    """Only around two adjacent rebuilds with no source writes between them."""
    scope = None
    if native.core and getattr(db._transaction_state, "depth", 0):
        scope = (threading.get_ident(), int(case_id), {"read_again": first_ledger})
    token = _ACTIVE.set(scope)
    from . import financial_membership
    try:
        with financial_membership.fixed(case_id):
            yield
    finally:
        if scope:
            scope[2].clear()
        _ACTIVE.reset(token)


def _cents(value):
    return None if value is None else money_cents(value)


def _money(value):
    with localcontext() as context:
        context.prec = 50
        return format(Decimal(value).scaleb(-2), ".2f")


def _clock(value):
    return (datetime.fromisoformat(value) - _EPOCH) // _US if value else None


def _checked(fetched):
    """Unusual inputs still go through the exact original validators, errors included."""
    pair, ledger = fetched["pair_evidence"], fetched["ledger_evidence"]
    contract = pairs.validate(pair) if pair is not None else None
    e = source_ledger.validate(ledger) if ledger is not None else None
    authority = contract is not None and fetched["parser_version"] in pairs.PROFILES
    reference = bank = ""
    if authority:
        reference, bank = contract["source_primary_reference"], contract["source_counterparty_bank"]
    elif e:
        if fetched["trade_no_basis"] == "source_transaction_id":
            reference = pairs._identifier(e["row"]["trade_no"])
        bank = pairs._identifier(e["row"]["payee_bank" if e["direction"] == "out" else "payer_bank"])
    proof = None
    if e is not None:
        row = e["row"]
        proof = (tuple(row[k] for k in ("trade_no", "payer_account", "payee_account", "self_account", "currency",
                                        "amount", "balance", "trade_time", "trade_time_utc")),
                 (e["header_scope"], e["source_currency"], e["own_card"], e["source_direction"], e["direction"],
                  e["kind"], e["balance_before"] is not None),
                 (_cents(e["signed_amount"]), _cents(row["amount"]), _cents(row["balance"]),
                  _clock(row["trade_time"]), _clock(row["trade_time_utc"])),
                 tuple(pairs._identifier(v) for v in (row["payer_account"], row["payee_account"],
                                                       row["self_account"], e["own_card"])))
    return authority, bool(contract and contract["independent_references"]), reference, bank, proof


def _source_members(cid, source):
    """One immutable source header, with the original per-member authority.

    Do not repeat the path, filename, profile, hash and bank scope of a
    large sheet in every Python row. Only members actually visited are
    registered in the native journal.
    """
    from . import table_import
    from .table_cancellation_links import ordinary_csv_member, active_support_sql
    result = {}
    for info in db.q_raw(f"""select m.member_path,m.sha256,m.role,m.encoding,
            s.parser_version,s.filename,s.sheet,s.row_kind,s.sha256 original
        from import_sources s join import_members m using(case_id,source_id)
        where s.case_id=? and s.source_id=? and s.parser_version in (select unnest(?::varchar[]))
          and {active_support_sql("s")}""", [cid, source, sorted(table_import.SOURCE_LEDGER_PROFILES)]):
        scope = dict(info, sha256=info["original"])
        version, path = info["parser_version"], info["member_path"]
        result[path] = (version, (source, path, info["sha256"], version in pairs.PROFILES,
                                  version in table_import.NATIVE31_PROFILES,
                                  bool(ordinary_csv_member(version, scope, info))))
    return result


def _page(connection, cid, source, keys):
    """Visit only these unique registration keys. Dense, consecutive PKs
    need no second list in either predicate. A sparse selection keeps it."""
    if not 1 <= len(keys) <= 4096 or any(a >= b for a, b in zip(keys, keys[1:])):
        raise ValueError("Invalid posting page")
    start, end = keys[0], keys[-1]
    sparse = end - start + 1 != len(keys)
    params = dict(cid=cid, source=source, low=start, high=end)
    if sparse:
        params["selected"] = keys
    extra = "in (select unnest($selected::bigint[]))"
    return connection.execute(f"""with registered as materialized (
        select r.record_no,r.source_row,r.member_path,r.disposition,
            json_extract_string(r.details_json,
            ['$.{source_ledger.FIELD}','$.{pairs.FIELD}','$.trade_no_basis','$.source_field_evidence']) fields
        from import_records r where r.case_id=$cid and r.source_id=$source
          and r.disposition<>'removed' and r.record_no between $low and $high
          {"and r.record_no " + extra if sparse else ""}
          and exists (select 1 from import_members m where m.case_id=r.case_id
            and m.source_id=r.source_id and m.member_path=r.member_path)
        ), linked as materialized (
        select source_row,flow_id from flow_sources where case_id=$cid and source_id=$source
          and source_row between $low and $high {"and source_row " + extra if sparse else ""})
        select r.member_path,r.record_no,r.source_row,l.flow_id,r.disposition,
               r.fields[1],r.fields[2],r.fields[3],r.fields[4]
          from registered r left join linked l on l.source_row=r.record_no""", params).fetchall()


def _read(case_id):
    journal = native.core.Journal()
    with db.read_lock():
        reader = getattr(db._read_state, "connection", None) or db.con()
        previous = None
        for cid, source, keys in source_ledger._source_record_pages(reader, case_id):
            if (cid, source) != previous:
                previous = cid, source
                info, members = _source_members(cid, source), {}
            if not info:
                continue
            page = _page(reader, cid, source, keys)
            if len(page) > len(keys):
                raise ValueError("More than one support at a source position")
            for offset in range(0, len(page), 1024):
                batch = []
                for path, number, line, flow, status, ledger, pair, basis, fields in page[offset:offset+1024]:
                    if path not in members:
                        members[path] = journal.register(*info[path][1])
                    location = (members[path], number, line, flow, status in ("imported", "duplicate"),
                                basis == "source_transaction_id", status == "unresolved")
                    batch.append((location, ledger, pair, fields))
                check = journal.ingest(batch)
                if check:
                    admitted = []
                    for slot, i in check:
                        path, _, _, _, _, ledger, pair, basis, _ = page[offset + i]
                        verified = _checked(dict(ledger_evidence=ledger, pair_evidence=pair,
                                                 trade_no_basis=basis, parser_version=info[path][0]))
                        admitted.append((slot, verified))
                    journal.admit(admitted)
            del page
    return journal if journal.finish() else None


def _journal(case_id):
    scope = _ACTIVE.get()
    if scope is None or scope[:2] != (threading.get_ident(), int(case_id)):
        return _read(case_id)
    if "source" not in scope[2]:
        scope[2]["source"] = _read(case_id)
    return scope[2]["source"]


def _live(case_id, journal, *, roles):
    # Keep DuckDB's wide projection out of the Python heap and out of a
    # retained temporary table. Scan each current record only once per pass.
    with db.raw_rows("""select id,trade_no,payer_account,payee_account,self_account,currency,
            cast(amount::decimal(20,2)*100 as bigint),cast(balance::decimal(20,2)*100 as bigint),
            epoch_us(trade_time),epoch_us(trade_time_utc)
            from flows where case_id=?""", [case_id], batches=True) as stream:
        for batch in stream:
            journal.current(batch)
    # The pre-identity proof asks only about the existence of each effective
    # record. The final proof also verifies the projected endpoints.
    fields = "null,null,null" if roles else "payer_account,payee_account,self_account"
    selected = db.case_source_flows(case_id) if roles else db.case_flows(case_id)
    with db.raw_rows(f"select id,{fields} from {selected} where case_id=?",
                     [case_id], batches=True) as stream:
        for batch in stream:
            journal.set_effective(batch)


def source_roles(case_id):
    """Prove original reciprocal roles with no projected account assumption."""
    journal = _journal(case_id)
    if journal is None:
        return []
    journal.begin([])
    try:
        _live(case_id, journal, roles=True)
        count, _, _ = journal.project(True)
        return [{"flow_ids": list(map(str, ids)), "source_id": source, "member_path": path, "bank_code": bank,
                 "own_accounts": {a, b}}
                for start in range(0, count, _BLOCK)
                for ids, source, path, bank, a, b in journal.roles(start, _BLOCK) if len(ids) == 2]
    finally:
        journal.release_view()


def _hash(value):
    return hashlib.sha256(pairs._json(value).encode()).hexdigest()


def _event(parts):
    ids, (payer, payee, unit, amount, stamp), header, extra, rows = parts
    source, path, digest, region, reference, bank, direct = header
    card, currency, wall, utc = extra
    if len(rows) == 2:
        sides = [{"source_row": line, "own_account": account, "source_direction": direction, "amount": _money(value),
                  "before": before, "after": after, "difference": _money(diff), "previous_source_row": prior}
                 for line, account, direction, value, before, after, diff, prior in rows]
        proof = {"source_id": source, "member_path": path, "member_sha256": digest, "header_scope": region,
                 "sides": sorted(sides, key=lambda side: side["own_account"]), "independent_references_absent": True,
                 "meaning": "paired_source_postings_only; settlement_and_ultimate_ownership_unproved",
                 "policy": pairs.POLICY, "source_counterparty_bank": bank, "source_primary_reference": reference}
        identity = {k: v for k, v in proof.items() if k not in {"source_id", "member_path"}}
    else:
        [(line, account, _, value, before, after, diff, prior)] = rows
        proof = {"policy": singles.POLICY, "source_id": source, "member_path": path, "member_sha256": digest,
                 "source_rows": [line], "source_primary_reference": reference, "own_account": account, "own_card": card,
                 "currency": currency, "amount": _money(value), "source_time": wall, "source_time_utc": utc,
                 "balance_change": {"before": before, "after": after, "difference": _money(diff),
                                    "previous_source_row": prior, "basis": "unique_preceding_source_time"},
                 "meaning": "local_booked_movement_only; external_settlement_unproved"}
        identity = singles.POLICY, (None if direct else path, digest, line), reference
    return {"event_id": "ftev_" + _hash(identity), "payer_account": payer, "payee_account": payee,
            "currency": unit, "amount": Decimal(_money(amount)), "trade_time": _EPOCH + timedelta(microseconds=stamp),
            "evidence_json": pairs._json(proof).encode(), "flow_ids": list(map(str, ids))}


def _projected_members(journal, count, events):
    for start in range(0, count, _BLOCK):
        for flow, event, reason, pending in journal.members(start, _BLOCK):
            pending_group = None
            if pending is not None:
                bank, ref = pending
                pending_group = ("single_" + hashlib.sha256(ref.encode()).hexdigest() if bank is None else
                                 _hash({"policy": pairs.POLICY, "source_counterparty_bank": bank,
                                        "source_primary_reference": ref}))
            yield {"flow_id": str(flow), "event_id": events[event]["event_id"] if event is not None else None,
                   "status": "confirmed" if event is not None else "unknown", "reason": reason,
                   "pending_group": pending_group}


class Memberships:
    """Restartable, bounded projection. Do not turn a million plain
    verdicts into a million simultaneous Python dictionaries."""
    def __init__(self, rows, size, events, confirmed, index):
        self.rows, self.size, self.events, self.confirmed = rows, size, events, confirmed
        self.index = index

    def __iter__(self):
        return _projected_members(self.rows, self.size, self.events)

    def __len__(self):
        return self.size


def project(case_id, excluded, interests):
    """Return canonical event proof text, member rows and narrow observation counts."""
    journal = _journal(case_id)
    if journal is None:
        return [], [], (0, 0, [], [])
    journal.begin(list(map(int, excluded)))
    try:
        _live(case_id, journal, roles=False)
        count, size, confirmed = singles.project(case_id, journal)
        events = [_event(item) for start in range(0, count, _BLOCK) for item in journal.events(start, _BLOCK)]
        overview = journal.overview(list(map(int, interests)))
        from . import journal_delta
        rows = journal.take_members()
        index = journal.competition() if overview[0] >= journal_delta._MIN_RECORDS else None
        return events, Memberships(rows, size, events, confirmed, index), overview
    finally:
        journal.release_view()
        scope = _ACTIVE.get()
        if scope and scope[2].get("source") is journal and not scope[2].pop("read_again", False):
            del scope[2]["source"]
