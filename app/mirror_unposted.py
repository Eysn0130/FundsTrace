"""Active journal rows that can compete with a posting without having a flow ID."""
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, time
from decimal import Decimal
import json
from zipfile import BadZipFile

from . import (account_keys, balance_chain, db, table_contracts, table_import, table_movement_units,
               time_precision, transaction_time, unit_statement_reading)


def competition_key(account):
    """Recall possible rivals only. A spelling never establishes a ledger identity."""
    return account_keys.spelling_key(account) or account


def journal_clock(raw, issues, record):
    """A conflict or an unreadable cell cannot bound a rival's time."""
    if "conflicting_time" in issues:
        return None, False
    if raw:
        return transaction_time.clock(raw), raw.get("trade_time_utc") is not None
    if not record["time_evidence_limited"]:
        clocks = {(item.get("wall_clock"), item.get("utc"))
                  for item in json.loads(record["time_evidence"] or "{}").get("values", ())
                  if item["role"] in {"transaction", "unspecified"}}
        if len(clocks) == 1:
            wall, utc = clocks.pop()
            parsed = table_import._time(wall) if wall else None
            return transaction_time.clock({"trade_time_utc": utc, "trade_time": parsed}), bool(utc)
    return None, False


def reach(raw, issues, record):
    stamp, zoned = journal_clock(raw, issues, record)
    if stamp is None:
        return False, datetime.min, datetime.max
    if not zoned and stamp.time() == time.min:
        end = datetime.combine(stamp.date(), time.max)
    elif not stamp.second and not stamp.microsecond and not time_precision.writes_seconds(record, stamp=stamp):
        end = stamp.replace(second=59, microsecond=999999)
    else:
        end = stamp if stamp.microsecond else stamp.replace(microsecond=999999)
    return zoned, stamp, end


def _money(row, columns, claims, header, number):
    """Only an unambiguous, correctly scaled movement can exclude a competing amount."""
    resolved, error, _ = table_movement_units.apply(claims, header, number, row, columns)
    if error:
        return None, ""
    resolved, issues = table_import._financial_candidates(row, resolved)
    units = {table_import._source_currency(text) for item in resolved.get("currency", ())
             if (text := table_import._text(table_import._value(row, item)))}
    currency = next(iter(units)) if len(units) == 1 and units <= table_import._ISO_CURRENCIES else ""
    values = [table_import._amount_field(row, resolved, field, issues)
              for field in ("amount", "income_amt", "expense_amt")]
    amounts = {v.copy_abs() for v in values if v is not None}
    if len(amounts) > 1:
        amounts.discard(Decimal(0))
    return (amounts.pop() if len(amounts) == 1 and not issues else None), currency


def _read_sheet(sheet, profile, headers, wanted, single):
    """Match physical regions to the contract sealed on each row, even before the receipt exists."""
    rows = sheet["rows"]
    if not headers or not 1 <= headers[0] <= headers[-1] <= len(rows):
        return
    layouts = {}
    for header in headers:
        head = rows[header - 1]
        columns = table_import._region(head, None, None, strict=True, profile=profile, region_rows=(rows, header))[0]
        layouts[header] = columns, table_contracts.compile_contract(columns).digest
    claims = table_movement_units.collect(rows, headers[0] - 1, layouts[headers[0]][0], profile, headers[1:], None,
                                          single_sheet=single, signed_contract=None, endpoint_notes={})
    for record in wanted:
        number = record["source_row"]
        if not headers[0] < number <= len(rows):
            continue
        header = headers[bisect_right(headers, number) - 1]
        columns, digest = layouts[header]
        row = rows[number - 1]
        if (number == header or len(row) != len(rows[header - 1]) or digest != record["contract"]
                or record["record_key"] != table_import.record_key(record["member_path"], sheet["sha256"], number)):
            continue
        owners = columns.get("self_account", ())
        if len(owners) != 1 or record["own_column"] not in (None, owners[0]["index"] + 1):
            continue
        own = table_import._text(table_import._value(row, owners[0]))
        if not own or record["own"] and record["own"] != own:
            continue
        # Older journals can predate the identity index. Only a unique
        # original role under this row's registered contract can fill it.
        record["own"] = own
        others = columns.get("counter_account", ())
        if not record["peer"] and len(others) == 1:
            record["peer"] = table_import._text(table_import._value(row, others[0]))
        names = columns.get("counter_name", ())
        if len(names) == 1:
            record["peer_name"] = table_import._text(table_import._value(row, names[0]))
        if any(table_import._norm(table_import._text(cell)) in table_import.BOOKED_AMOUNT_HEADINGS
               for cell in rows[header - 1]):
            continue
        # A missing identity may have suppressed the typed posting. Only
        # use a single explicit flag in its verified original role, never
        # infer the direction from a sign, a split column or a name.
        if len(columns.get("direction", ())) == 1:
            record["written_direction"] = table_import._written_direction(row, columns)
        yield record, _money(row, columns, claims, header, number)


def _supplement(case_id, source_id, wanted):
    """Read a verified snapshot once per source. Never open a package's purported upload."""
    from .services import import_posting_overlap, imports
    from .services.cases import ServiceError

    sources = db.q_raw("""select s.parser_version,s.readings_json,s.filename,t.suffix,t.request_json
        from import_sources s join import_sessions t on t.case_id=s.case_id and t.import_id=s.source_id
        where s.case_id=? and s.source_id=? and s.origin='upload' and t.source_state='retained'
          and t.sha256=s.sha256 and t.size_bytes=s.size_bytes""", [case_id, source_id])
    if not sources or sources[0]["suffix"] not in import_posting_overlap.SUFFIXES:
        return
    source = sources[0]
    # The first header is omitted from the journal. Later headers occupy
    # their own physical rows. Record numbers need not be sheet positions.
    members = db.q_raw("""with places as (
            select member_path,source_row,reason_code,
                row_number() over (partition by member_path order by source_row) n
            from import_records where case_id=? and source_id=?)
        select m.member_path,m.sha256,min(n) filter(where source_row>n) head,
            list(source_row order by source_row) filter(where reason_code='repeated_header') repeated
        from import_members m join places using(member_path)
        where m.case_id=? and m.source_id=? and m.role='table' group by m.member_path,m.sha256""",
        [case_id, source_id, case_id, source_id])
    by_path = {m["member_path"]: m for m in members if m["head"] and m["member_path"] in wanted}
    if not by_path:
        return
    profile = source["parser_version"]
    structure = table_import.table_structure_reading
    try:
        readings = json.loads(source["readings_json"] or "{}")
        options = imports._reading_options(source, json.loads(source["request_json"] or "{}"))
        stream, _ = imports.get_source_file(case_id, source_id)
        with (stream, structure.reading(options["structure_reading"], source["filename"]),
              table_import.historical_cell_reading(not table_import.cell_read(readings)),
              unit_statement_reading.reading(options["unit_statement"])):
            for path, sheet in import_posting_overlap._registered_sheets(
                    stream, source["suffix"], profile, by_path, readings=readings, unreadable=set()):
                member = by_path.get(path)
                if not member or member["sha256"] != sheet["sha256"]:
                    continue
                headers = [member["head"], *(member["repeated"] or ())]
                for record, money in _read_sheet(sheet, profile, headers, wanted[path], len(members) == 1):
                    record["money"] = money
    except (ServiceError, OSError, ValueError, KeyError, IndexError, TypeError, BadZipFile):
        # A missing or unverifiable original never removes the journal's competing row.
        return


def journal_movements(case_id, *, batch_id=None):
    """Yield (book key, endpoints, typed row, issues, amount, record).

    By default only active rows compete. A changed batch also includes rows
    just withdrawn, so its endpoints can invalidate dependent proofs.
    """
    scope = "o.active is distinct from false" if batch_id is None else "o.batch_id=?"
    missing = defaultdict(lambda: defaultdict(list))
    with db.raw_rows(f"""select r.source_id,r.member_path,r.source_row,r.record_no,r.record_key,r.reason_code,
            json_extract_string(r.details_json,'$.source_ledger_evidence') evidence,
            json_extract_string(r.details_json,'$.balance_chain_row') facts,
            json_extract_string(r.details_json,'$.contract_sha256') contract,
            json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
            json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited,
            json_extract_string(r.details_json,'$.validation_issues') validation_issues,
            a.account_value own,a.account_column own_column,a.card_value own_card,a.joined_value own_joined,
            a.others_json own_others,b.account_value peer,b.card_value peer_card,b.joined_value peer_joined,
            b.others_json peer_others
        from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
        left join import_identity_cells a on a.case_id=r.case_id and a.source_id=r.source_id
            and a.record_no=r.record_no and a.side='self'
        left join import_identity_cells b on b.case_id=r.case_id and b.source_id=r.source_id
            and b.record_no=r.record_no and b.side='counter'
        where r.case_id=? and r.disposition in ('unresolved','review') and {scope}""",
            [case_id] if batch_id is None else [case_id, batch_id]) as records:
        for record in records:
            if not record["evidence"] and not record["facts"] and record["contract"]:
                missing[record["source_id"]][record["member_path"]].append(record)
            else:
                yield _movement(record)
    # Release the journal cursor before reading any source on this connection.
    for source_id, wanted in missing.items():
        _supplement(case_id, source_id, wanted)
        for rows in wanted.values():
            for record in rows:
                yield _movement(record)


def _numbers(record, side):
    """All original cells on one side, including alternate account/card columns."""
    return {record[side], record[side + "_card"], record[side + "_joined"],
            *(item["value"] for item in json.loads(record[side + "_others"] or "[]"))} - {"", None}


def _movement(record):
    data = json.loads(record["evidence"] or "{}")
    raw = data.get("row") or {}
    issues = {record["reason_code"], *data.get("issues", ())}
    if record["validation_issues"]:
        issues.update(record["validation_issues"].split(","))
    key, entry = balance_chain.pending_entry(record["facts"])
    value = raw.get("amount")
    if raw.get("self_account"):
        key = balance_chain.account_key(raw["self_account"]), raw.get("currency") or ""
    elif key is None and record["own"]:
        value, unit = record.get("money", (None, ""))
        key = balance_chain.account_key(record["own"]), unit
    if value is None and entry.movements:
        value = entry.movements[0]
    if key and issues.intersection({"invalid_currency", "currency_unit_conflict", "conflicting_currency"}):
        key = key[0], ""
    direction = data.get("direction")
    if not raw and issues <= {"missing_identity", "unknown_status"}:
        direction = record.get("written_direction")
    if issues.intersection({"conflicting_direction", "balance_direction_conflict", "sign_direction_conflict"}):
        direction = None
    other = data.get("counterparty") or {}
    peer = "payee" if data.get("direction") == "out" else "payer"
    owners = _numbers(record, "own") | ({raw.get("self_account"), data.get("own_card")} - {"", None})
    peers = _numbers(record, "peer") | ({raw.get(peer + "_account"), other.get("account")} - {"", None})
    record["owners"], record["peers"] = owners, peers
    record["direction"] = direction
    record["peer_name"] = raw.get(peer + "_name") or other.get("name") or record.get("peer_name")
    endpoints = owners | peers | ({raw.get("payer_account"), raw.get("payee_account")} - {"", None})
    return key, endpoints, raw, issues, value, record


def _aliases(case_id):
    """One-hop possibilities, including every claim on a disputed card, never a transitive merge."""
    links = defaultdict(set)
    for row in db.q_raw("""select own_card card,own_account account from flow_source_cards where case_id=?
            union select card,account from mirror_card_aliases where case_id=?
            union select raw,account from account_partial_matches where case_id=?""", [case_id] * 3):
        card, account = competition_key(row["card"]), competition_key(row["account"])
        if card and account and card != account:
            links[card].add(account)
            links[account].add(card)
    return links


class Index:
    """A single rebuild's journal, indexed for both the balance and the wider rival checks."""

    def __init__(self, case_id):
        from .mirror_pairs import _movement_counts

        self.case_id = case_id
        self.rivals = defaultdict(list)
        spans = defaultdict(list)
        for index, (key, endpoints, raw, issues, value, record) in enumerate(journal_movements(case_id)):
            if not key and not endpoints:
                continue
            currency = key[1] if key else ""
            zoned, low, high = reach(raw, issues, record)
            amount = None if value is None or "conflicting_amount" in issues else Decimal(value).copy_abs()
            entry = (("journal", index), "utc" if zoned else "unqualified", low, high)
            owners = {competition_key(a) for a in record["owners"]}
            peers = {competition_key(a) for a in record["peers"]}
            direction = record["direction"]
            reverse = {"in": "out", "out": "in"}.get(direction)
            own_keys = {balance_chain.account_key(a) for a in owners}
            if key and key[0] not in {balance_chain.account_key(a) for a in record["owners"]}:
                own_keys.add(key[0])  # a legacy digest may be the only surviving book coordinate
            for digest in own_keys:
                spans[digest, currency, zoned].append((low, high))
                rival = (*entry, direction, peers - owners, record["peer_name"])
                self.rivals[digest].append((currency, amount, rival))
            for account in peers - owners:
                digest = balance_chain.account_key(account)
                spans[digest, currency, zoned].append((low, high))
                # A pending row from the opposite ledger is tested there
                # for compatible direction and amount. It is not also an
                # independent third book witnessing a gap on this side.
                # Only an exact original can justify that exclusion.
                if len(record["owners"]) == 1:
                    original, = record["owners"]
                    spans[(digest, original), currency, zoned].append((low, high))
                rival = (*entry, reverse, owners, raw.get("self_name"))
                self.rivals[digest].append((currency, amount, rival))
        self._count = _movement_counts(spans, key=lambda digest: digest)
        self._links = _aliases(case_id) if spans else {}

    def _keys(self, account):
        name = competition_key(account)
        return {balance_chain.account_key(a) for a in (account, name, *self._links.get(name, ()))}

    def rivals_for(self, account):
        for digest in self._keys(account):
            for unit, amount, rival in self.rivals.get(digest, ()):
                *entry, peers, name = rival
                for peer in peers or (None,):
                    yield unit, amount, (*entry, peer, name)
                    for alias in self._links.get(peer, ()):
                        yield unit, amount, (*entry, alias, name)

    def __call__(self, account, currency, zoned, low, high, *, peer=None):
        if not self.rivals:
            return 0
        window = currency, zoned, low, high
        return sum(self._count(digest, *window) - (self._count((digest, peer), *window) if peer else 0)
                   for digest in self._keys(account))
