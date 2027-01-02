"""The ordinary reading of a held own-ledger row, bound to both original positions.

A reversal_posting is a small comparison key. It is deliberately insufficient to
create a flow. Keep the validated ledger reading before exclusion, including the
printed sign and the distinction between blank status and a status question.
No retained reading, no new observation.
"""
from contextvars import ContextVar
from datetime import datetime
from decimal import Decimal
import hashlib
import json

from . import db, import_validation, source_ledger, table_amount_sign as sign, table_time_formats
from . import transaction_time, two_ended_reversals as endpoints

FIELD = "reversal_support"
POLICY = "reversal-support-v1"
_READBACK = ContextVar("held_return_readback", default=None)


def collecting():
    return _READBACK.get() is not None


def _json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(data):
    return hashlib.sha256(_json(data).encode()).hexdigest()


def reserve(plan, overrides):
    """Take only reciprocal D6 rows from the first pass, before its plan is released."""
    directions = overrides["direction"]
    marks = overrides.get("marks", {})
    wanted = {key for key, value in directions.items() if value[0] == "pair"
              and directions.get((key[0], value[1])) == ("pair", key[1])
              and marks.get(key, {}).get("posting")}
    if not wanted:
        return
    for record in plan["records"]:
        key = record["member_path"], record["source_row"]
        if key not in wanted:
            continue
        details = record["details"]
        snapshot = details.get(source_ledger.FIELD)
        if not snapshot or record["reason_code"] not in ("transaction_valid", "negative_amount"):
            continue
        if any(name in details for name in (sign.PARTY_FIELD, sign.ANSWER, "source_field_evidence_limited",
                                             "source_time_evidence_limited", "resolution_evidence",
                                             "event_reference_evidence", "analysis_evidence")):
            continue
        question = details.get(sign.QUESTION)
        if question and json.loads(question)["field"] != "status":
            if record["reason_code"] != "negative_amount":
                continue
            question = None
        marks[key]["retained"] = (snapshot, question)


def capture(mark, cells, read_direction):
    """Only the original reader can supply a different orientation (signed or balance-proven return)."""
    text, question = mark["retained"]
    source = json.loads(text)
    posting = sign.read_posting(mark["posting"])
    if not posting or not posting["flag"] or posting["offset"] and not posting.get("by_number") or posting["owed"]:
        return
    movement = mark.get("movement")
    way = movement or sign._read(dict(posting, column=None), {})
    alternative = None
    if way != source["direction"] or source["kind"] != "financial":
        if mark["role"] != "reversal":
            return
        flow, disposition, _, details = read_direction(way, sign.RUNNING_BASIS if movement else "explicit_direction")
        if disposition != "accepted" or not flow or details.get(sign.PARTY_FIELD):
            return
        alternative = endpoints._printed(flow)
    mark["support"] = dict(ledger=source, question=question, movement=movement, alternative=alternative,
                           labels=[cell for cell in cells if cell["role"] in ("flag", "status", "amount")])


def _typed(fields):
    row = dict(fields)
    if row.keys() != set(source_ledger.FLOW_FIELDS):
        raise ValueError("incomplete retained posting")
    for key in ("trade_time", "trade_time_utc"):
        if row[key] is not None:
            row[key] = datetime.fromisoformat(row[key])
    for key in ("amount", "balance"):
        if row[key] is not None:
            row[key] = Decimal(row[key])
    import_validation._facts(row)
    if endpoints._printed(row) != fields:
        raise ValueError("noncanonical retained posting")
    return row


def _decode(details, position, data):
    """Cross-check the ordinary row with the immutable posting and the printed clock and account."""
    from . import balance_chain, table_import, time_precision
    if data.keys() != {"ledger", "question", "movement", "alternative", "labels"}:
        raise ValueError("invalid retained evidence")
    ledger = source_ledger.validate(_json(data["ledger"]))
    posting = sign.read_posting(details[sign.POSTING_FIELD])
    if (not posting or posting["flag"] not in ("in", "out") or posting["offset"] and not posting.get("by_number") or posting["owed"]
            or details.get("source_row") != str(position) or details.get("financial_effect") != "not_a_flow"
            or sign.ENDS_FIELD in details or "source_field_evidence_limited" in details or "source_time_evidence_limited" in details
            or ledger["header_scope"] >= position or ledger["direction"] != posting["flag"]
            or source_ledger.FIELD in details or sign.QUESTION in details
            or ledger["reported_status"] != details.get("reported_status", "unknown")
            or ledger["reported_status"] not in ("unknown", "source_reported_success")
            or ledger["kind"] != "financial" and not (
                ledger["kind"] == "ledger" and ledger["issues"] == ["negative_amount"] and posting["held"])
            or ledger["signed_amount"] != ("-" if posting["sign"] == "-" else "") + posting["amount"]):
        raise ValueError("inconsistent retained evidence")
    labels, question = data["labels"], data["question"]
    if (not isinstance(labels, list) or any(
            cell.keys() != {"role", "column", "heading", "raw"} or cell["role"] not in ("flag", "status", "amount")
            or type(cell["column"]) is not int or not 0 < cell["column"] <= table_import.MAX_COLUMNS
            or not isinstance(cell["heading"], str) or not isinstance(cell["raw"], str) for cell in labels)
            or not any(c["role"] == "flag" and c["raw"] == ledger["source_direction"] for c in labels)):
        raise ValueError("missing printed direction")
    if question is not None:
        if (not sign.valid_question(question) or json.loads(question)["field"] != "status"
                or not any(cell["role"] == "status" and cell["raw"] and cell in labels
                           for cell in json.loads(question)["cells"])):
            raise ValueError("invalid retained status question")
    source, movement = ledger["row"], data["movement"]
    way = movement or sign._read(dict(posting, column=None), {})
    if movement is not None and (movement not in ("in", "out") or details[sign.ROLE_FIELD] != "reversal"
                                 or posting["balance"] is None or not posting["chain_balance"]):
        raise ValueError("invalid balance movement")
    if (data["alternative"] is not None) != (way != ledger["direction"] or ledger["kind"] != "financial"):
        raise ValueError("inconsistent alternative retained direction")
    if data["alternative"] is not None and details[sign.ROLE_FIELD] != "reversal":
        raise ValueError("only a return can reverse the printed direction")
    row = _typed(data["alternative"] or source)
    own, other = ("payer", "payee") if way == "out" else ("payee", "payer")
    prior, peer = ("payer", "payee") if ledger["direction"] == "out" else ("payee", "payer")
    canonical = endpoints._printed(row)
    if (row["self_account"] != posting["own"] or row[own + "_account"] != posting["own"]
            or not posting["counter"] or row[other + "_account"] != posting["counter"]
            or row["self_account"] == row[other + "_account"] or row["currency"] != posting["currency"]
            or row["trade_no"] != posting["number"] or row["amount"] != Decimal(posting["amount"])
            or row["balance"] != (None if posting["balance"] is None else Decimal(posting["balance"]))
            or row["trade_time"].isoformat(sep=" ") != posting["time"]
            or any(row[side + part] != source[old + part] for side, old in ((own, prior), (other, peer))
                   for part in ("_account", "_bank", "_name"))
            or any(canonical[k] != source[k] for k in (
                "trade_time", "trade_time_utc", "trade_time_offset", "trade_time_original", "self_name", "self_account",
                "summary", "channel", "currency", "balance", "trade_no"))
            or row["trade_no"] and row["trade_no"] not in import_validation.stated_trade_numbers(details)):
        raise ValueError("retained transaction disagrees")
    clock = details.get("source_time_evidence")
    if (not table_time_formats.validate_source_time_evidence(clock) or not endpoints.precise(row, details)
            or not any(cell["wall_clock"] == posting["time"] and cell["offset"] == row["trade_time_offset"]
                       and (not row["trade_time_utc"] or cell["raw"] == row["trade_time_original"])
                       for cell in time_precision.transaction_cells(json.loads(clock)))):
        raise ValueError("unverified retained clock")
    if raw := details.get(balance_chain.PENDING_FIELD):
        basis = json.loads(raw)
        if (basis.get("account") != balance_chain.account_key(row["self_account"])
                or basis.get("currency") != row["currency"]
                or any(basis.get(k) != posting[k] for k in ("amount", "balance"))):
            raise ValueError("inconsistent retained balance")
    return row


def _leg(details, position, data):
    return [position, details[sign.ROLE_FIELD], details[sign.PAIR_ROW_FIELD], details[sign.POSTING_FIELD],
            details.get("source_time_evidence"), details.get("source_field_evidence"), details.get("reported_status"), data]


def retain(plan, marks, pool):
    """Write both proofs or neither. Incomplete, unverified and oversized readings remain journal-only."""
    wanted = {key for key, mark in marks.items() if mark.get("support")}
    if not wanted:
        return
    records = {(r["member_path"], r["source_row"]): r for r in plan["records"]
               if (r["member_path"], r["source_row"]) in wanted and r["reason_code"] == sign.PAIRED}
    digests = {m["member_path"]: m["sha256"] for m in plan["members"]}
    for (path, position), first in records.items():
        details = first["details"]
        if details.get(sign.ROLE_FIELD) != "reversed":
            continue
        other = int(details[sign.PAIR_ROW_FIELD])
        second = records.get((path, other))
        if not second or second["details"].get(sign.PAIR_ROW_FIELD) != str(position):
            continue
        legs = []
        for record in (first, second):
            at, info = record["source_row"], record["details"]
            data = marks[path, at]["support"]
            try:
                _decode(info, at, data)
            except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
                break
            legs.append(_leg(info, at, data))
        if len(legs) != 2:
            continue
        digest = _digest([POLICY, digests[path], legs])
        texts = [_json({"pair": digest, "data": leg[-1]}) for leg in legs]
        if any(len(text.encode()) > sign.POSTING_LIMIT for text in texts):
            continue
        for record, text in zip((first, second), texts):
            if collecting():
                _READBACK.get()[record["record_key"]] = text
                continue
            updated = {**record["details"], FIELD: text}
            record["details"] = pool.pack(updated) if pool is not None else updated


class Pairs:
    """Recheck both ends against their own member, even after package record renumbering."""

    def __init__(self):
        self.pending = {}

    def add(self, source, path, member, position, number, disposition, reason, details, *, link=None, stored=None, header=None):
        text = details[FIELD]
        proof = json.loads(text)
        role = details.get(sign.ROLE_FIELD)
        partner = int(details[sign.PAIR_ROW_FIELD])
        if (disposition != "non_transaction" or reason != sign.PAIRED or role not in ("reversal", "reversed")
                or position == partner or partner < 1 or str(partner) != details[sign.PAIR_ROW_FIELD]
                or proof.keys() != {"pair", "data"} or text != _json(proof) or len(text.encode()) > sign.POSTING_LIMIT):
            raise ValueError("invalid retained reversal position")
        row = _decode(details, position, proof["data"])
        if header is not None and proof["data"]["ledger"]["header_scope"] != header:
            raise ValueError("retained ledger header changed")
        if link is not None and (not stored or endpoints.print_identity(stored) != endpoints.print_identity(row)):
            raise ValueError("retained reversal link disagrees")
        row.update(source_id=source, record_no=number, member_path=path, position=position, member_sha256=member,
                   role=role, partner=partner, id=link, proof=text, stamp=proof["pair"],
                   pending=bool(proof["data"]["question"]), card=proof["data"]["ledger"]["own_card"],
                   binding=_leg(details, position, proof["data"]),
                   print_key=_print_key(row, proof["data"]["ledger"], details, bool(proof["data"]["question"])))
        mate = self.pending.pop((source, path, partner), None)
        if mate is None:
            self.pending[source, path, position] = row
            return
        paid, back = (row, mate) if role == "reversed" else (mate, row)
        if (mate["partner"] != position or mate["role"] == role or mate["member_sha256"] != member
                or mate["stamp"] != row["stamp"] or mate["record_no"] == number
                or row["stamp"] != _digest([POLICY, member, [paid["binding"], back["binding"]]])
                or any(paid[key] != back[key] for key in ("amount", "currency", "self_account"))
                or (link is None) != (mate["id"] is None) or link is not None and link == mate["id"]):
            raise ValueError("retained reversal pair disagrees")
        return paid, back

    def finish(self):
        if self.pending:
            raise ValueError("missing retained reversal partner")


def _version(reading, name):
    """The number of a reading version, 0 where it is none of ``name``. A later reading keeps what an earlier one recorded."""
    number = reading.removeprefix(name) if isinstance(reading, str) and reading.startswith(name) else ""
    return int(number) if number.isascii() and number.isdigit() else 0


def registered(readings, profile):
    from . import table_import
    return (profile in table_import.SOURCE_LEDGER_PROFILES
            and _version(readings.get(sign.RECEIPT_KEY), "amount-sign-reading-v") >= 33
            and _version(readings.get("table_structure"), "table-structure-reading-v") >= 37)


def former(readings, profile):
    from . import table_import
    return (profile in table_import.READING_PROFILES and readings.get(sign.RECEIPT_KEY) == "amount-sign-reading-v32"
            and readings.get("table_structure") == "table-structure-reading-v36")


def _replay(session):
    """Read a verified source under its own frozen request. No new reading enters the old journal."""
    from . import import_progress
    from .services import imports
    request = json.loads(session["request_json"])
    if (request.get(imports._CONFIRMED_LAYOUT) or request.get(imports._INTAKE_KEY)
            or imports._table_profile(session) != session["parser_version"]
            or not former(json.loads(session["readings_json"]), session["parser_version"])
            or imports.replacement_binding(session)["revoked"]):
        return {}
    options = imports._run_options(session, request, is_table=True, layout=None, financial_scope=None)
    options.update(imports._reading_options(session, request))
    if (options["amount_sign"], options["structure_reading"]) != (32, 36):
        return {}
    mode, mapping = (request["mode"], request["mapping"]) if request.get("_table_overrides") else (None, None)
    captured = {}
    with imports._source(session, snapshot=True) as original, import_progress.reporting(None):
        token = _READBACK.set(captured)
        try:
            parsed = imports._parse(original, mode, mapping, **options)
        finally:
            _READBACK.reset(token)
        try:
            plan = parsed[0].attrs["table_plan"]
            if plan["profile"] != session["parser_version"]:
                return {}
            # Discard anything a discarded pass of the parser may have seen.
            return {r["record_no"]: (r["record_key"], dict(r["details"]), captured[r["record_key"]])
                    for r in plan["records"] if r["record_key"] in captured
                    and r["disposition"] == "non_transaction" and r["reason_code"] == sign.PAIRED}
        finally:
            imports._close_staging(parsed)


def read_originals(case_id, sources):
    """The old selector has no lossless receipt. Recheck only active, retained, unrevoked originals."""
    from .services.cases import ServiceError
    if not sources:
        return
    for session in db.q_raw("""select u.*,p.parser_version,p.readings_json,o.batch_id active_batch_id
            from import_sessions u join import_sources p on p.case_id=u.case_id and p.source_id=u.import_id
              and p.sha256=u.sha256 and p.size_bytes=u.size_bytes and p.filename=u.filename
            join import_source_operations o on o.case_id=p.case_id and o.source_id=p.source_id and o.active
            join batches b on b.case_id=o.case_id and b.id=o.batch_id
            where p.case_id=? and p.source_id in (select unnest(?::varchar[])) and p.origin='upload'
              and p.row_kind='table_record' and u.stage='done' and u.source_state='retained'
              and json_extract_string(u.result_json,'$.source_id')=p.source_id
              and json_extract_string(u.result_json,'$.batch_id')=cast(o.batch_id as varchar)
              and not exists(select 1 from reversal_readbacks v where v.case_id=p.case_id and v.source_id=p.source_id)
            """, [case_id, sorted(sources)]):
        source = session["import_id"]
        try:
            read = _replay(session)
        except (ServiceError, OSError, ValueError, KeyError, TypeError):
            continue  # No claim on absent, changed or unreplayable originals.
        if not read:
            continue
        pending, pairs = [], Pairs()
        for r in db.q_raw("""select r.*,m.sha256 from import_records r join import_members m using(case_id,source_id,member_path)
                where r.case_id=? and r.source_id=? and r.record_no in (select unnest(?::bigint[])) order by r.record_no""",
                [case_id, source, sorted(read)]):
            no = r["record_no"]
            key, expected, text = read[no]
            details = json.loads(r["details_json"])
            if r["record_key"] != key or details != expected or FIELD in details:
                break
            pairs.add(source, r["member_path"], r["sha256"], r["source_row"], no, r["disposition"], r["reason_code"],
                      {**details, FIELD: text})
            pending.append((case_id, source, no, key, _digest(details), text))
        if len(pending) != len(read):
            continue
        pairs.finish()
        db.con().executemany("insert into reversal_readbacks values (?,?,?,?,?,?)", pending)


def saved_pairs(case_id, source_id=None):
    """Consume live operations only. A missing operation cannot create or resurrect money."""
    from . import table_import
    pairs = Pairs()
    extra = "and r.source_id=?" if source_id is not None else ""
    with db.raw_rows(f"""select r.source_id,r.record_no,r.member_path,r.source_row,r.record_key,r.disposition,
                r.reason_code,r.details_json,m.sha256,m.row_count,m.role,p.parser_version,p.readings_json,
                o.batch_id,s.flow_id,s.disposition link_kind,f.batch_id owner_batch,
                v.record_key read_key,v.journal_sha256,v.proof,
                {','.join('f.' + k for k in source_ledger.FLOW_FIELDS)}
            from import_records r join import_sources p using(case_id,source_id)
            join import_members m using(case_id,source_id,member_path)
            join import_source_operations o using(case_id,source_id)
            join batches b on b.case_id=r.case_id and b.id=o.batch_id
            left join reversal_readbacks v on v.case_id=r.case_id and v.source_id=r.source_id and v.record_no=r.record_no
            left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            left join flows f on f.case_id=s.case_id and f.id=s.flow_id
            where r.case_id=? {extra} and o.active and (v.proof is not null or contains(r.details_json,'"{FIELD}"'))
            order by r.source_id,r.record_no""", [case_id, source_id] if source_id is not None else [case_id]) as rows:
        for r in rows:
            path, member, position = r["member_path"], r["sha256"], r["source_row"]
            details = json.loads(r["details_json"])
            readings = json.loads(r["readings_json"] or "{}")
            if r["proof"] is not None:
                if not former(readings, r["parser_version"]):
                    raise ValueError("historical proof does not belong to this reading")
                details = with_readback(details, r["record_key"], (r["read_key"], r["journal_sha256"], r["proof"]))
            elif not registered(readings, r["parser_version"]):
                raise ValueError("unregistered retained reading")
            if (r["record_no"] < 1
                    or r["role"] != "table" or not 1 < position <= r["row_count"] + 1
                    or r["record_key"] != table_import.record_key(path, member, position)
                    or r["flow_id"] is not None and (r["link_kind"] not in ("imported", "duplicate")
                        or r["owner_batch"] is None or r["link_kind"] == "imported" and r["owner_batch"] != r["batch_id"])):
                raise ValueError("unregistered retained reversal")
            pair = pairs.add(r["source_id"], path, member, position, r["record_no"], r["disposition"], r["reason_code"],
                             details, link=r["flow_id"], stored=r)
            if pair:
                yield pair
    pairs.finish()


# Only the written form of an established instant and a missing balance
# can differ. Keep the complete row unchanged for the storage digest.
_PRINT_FIELDS = tuple(k for k in source_ledger.FLOW_FIELDS if k not in
                      ("balance", "trade_time", *transaction_time.FIELDS))


def _print_key(row, ledger, details, pending):
    """Evidence for counting a numbered print. Never a storage or source identity."""
    from . import time_precision
    number = row["trade_no"]
    card = ledger["own_card"]
    if (not sign._serial(number) or sign.placeholder_number(number) or not endpoints.whole(number)
            or {s.strip() for s in import_validation.stated_trade_numbers(details)} != {number}
            or not all(endpoints.whole(row[k]) for k in ("self_account", "payer_account", "payee_account"))
            or (card and not endpoints.whole(card))
            or not row["currency"] or ledger["source_currency"] != row["currency"]):
        return None
    clock = details.get("source_time_evidence")
    if not table_time_formats.validate_source_time_evidence(clock) or not endpoints.precise(row, details):
        return None
    cells = time_precision.transaction_cells(json.loads(clock))
    if row["trade_time_utc"] is not None:
        if {cell["utc"] for cell in cells} != {row["trade_time_utc"].isoformat(timespec="microseconds") + "Z"}:
            return None
    elif {(cell["basis"], cell["wall_clock"]) for cell in cells} != {
            ("source_wall_clock", transaction_time.text(row["trade_time"]))}:
        return None
    posting = sign.read_posting(details[sign.POSTING_FIELD]) if sign.POSTING_FIELD in details else None
    if sign.POSTING_FIELD in details and not posting:
        return None
    sub = posting["sub"] if posting else sign.subaccount(card)
    reference = posting["original_number"] if posting else ""
    return (transaction_time.basis(row), transaction_time.clock(row), tuple(row[k] for k in _PRINT_FIELDS),
            details.get(sign.ROLE_FIELD) or "reversed", card, sub, reference, ledger["direction"],
            ledger["signed_amount"], ledger["reported_status"], pending, ledger["balance_before"])


def _ordinary_print(row, details):
    """An existing link alone cannot attest to a missing field on a shorter statement."""
    raw = details.get(source_ledger.FIELD)
    if (not raw or details.get("source_field_evidence_limited")
            or any(key in details for key in (sign.PARTY_FIELD, sign.ANSWER, "event_reference_evidence",
                                              "resolution_evidence", "analysis_evidence"))):
        return None
    ledger = source_ledger.validate(raw)
    question = details.get(sign.QUESTION)
    if (ledger["kind"] != "financial" or ledger["row"] != endpoints._printed(row)
            or question and json.loads(question)["field"] != "status"):
        return None
    return _print_key(row, ledger, details, bool(question))


def _linked_print(row, link):
    """Every active position on an ID must attest to the same print, including a previously held link."""
    details = json.loads(link["details_json"])
    if link["disposition"] in ("imported", "duplicate"):
        return _ordinary_print(row, details), None
    if link["disposition"] == "non_transaction" and (text := link["proof"] or details.get(FIELD)):
        # saved_pairs verified the reciprocal physical proofs. Links added
        # in this rebuild have also passed the writer's exact identity check.
        data = json.loads(text)["data"]
        return _print_key(row, data["ledger"], details, bool(data["question"])), text
    return None, None


def separate_print(case_id, leg, other):
    """An ordinary print with a different clock spelling or missing balance keeps its own observation."""
    if None not in (leg["balance"], other["balance"]) and leg["balance"] != other["balance"]:
        return False
    key = leg["print_key"]
    if not key:
        return False
    rows = db.q_raw("""select r.details_json,r.disposition,v.proof from flow_sources s
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id
        join batches b on b.case_id=o.case_id and b.id=o.batch_id
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        left join reversal_readbacks v on v.case_id=r.case_id and v.source_id=r.source_id and v.record_no=r.record_no
        where s.case_id=? and s.flow_id=? and o.active""", [case_id, other["id"]])
    return bool(rows) and all(_linked_print(other, link)[0] == key for link in rows)


def disputed_copies(case_id):
    """Verified separate observations of a disputed payment, never a reassignment of storage or evidence."""
    from collections import defaultdict
    ids = [r["flow_id"] for r in db.q_raw("""select distinct flow_id from case_reversals
        where case_id=? and role='cited_rival' and not paired and flow_id is not null""", [case_id])]
    if len(ids) < 2:
        return []
    rows = db.q_raw(f"""select s.flow_id,s.source_id,r.record_no,r.member_path,m.sha256,r.source_row,
            r.details_json,r.disposition,x.role,v.proof,{','.join('f.' + k for k in source_ledger.FLOW_FIELDS)}
        from flow_sources s join flows f on f.case_id=s.case_id and f.id=s.flow_id
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id
        join batches b on b.case_id=o.case_id and b.id=o.batch_id
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join case_reversals x on x.case_id=r.case_id and x.source_id=r.source_id and x.record_no=r.record_no
        left join reversal_readbacks v on v.case_id=r.case_id and v.source_id=r.source_id and v.record_no=r.record_no
        where s.case_id=? and o.active and s.flow_id in (select unnest(?::bigint[]))""", [case_id, ids])
    groups, keys, held = defaultdict(list), defaultdict(set), set()
    for row in rows:
        key = None
        if row["role"] == "cited_rival":
            key, text = _linked_print(row, row)
            if text:
                held.add(row["flow_id"])
                if not key:
                    key = row["sha256"], row["member_path"], row["source_row"], text
        keys[row["flow_id"]].add(key)
        if key:
            groups[key].append(row)
    copies = []
    for key, group in groups.items():
        members = {r["flow_id"] for r in group}
        if (len(members) < 2 or members.isdisjoint(held) or any(keys[fid] != {key} for fid in members)
                or len({r["balance"] for r in group if r["balance"] is not None}) > 1
                or len({(r["source_id"], r["member_path"]) for r in group}) != len(group)):
            continue
        # Keep the balance-bearing observation for display when only one print has it.
        kept = min(group, key=lambda r: (r["balance"] is None, r["sha256"], r["source_row"],
                                          r["member_path"], r["flow_id"]))["flow_id"]
        copies.extend((fid, kept) for fid in sorted(members - {kept}))
    return copies


META = "verified_reversal_readbacks"


def packaged(case_id, budget):
    """Only active legacy proofs travel. Omit nothing when the case exceeds the metadata budget."""
    from fastapi import HTTPException
    found, size = [], 0
    with db.raw_rows("""select v.source_id,v.record_no,v.record_key,v.journal_sha256,v.proof
            from reversal_readbacks v join import_source_operations o using(case_id,source_id)
            join batches b on b.case_id=o.case_id and b.id=o.batch_id
            where v.case_id=? and o.active order by v.source_id,v.record_no""", [case_id]) as records:
        for record in records:
            item = list(record.values())
            size += len(_json(item).encode())
            if size > budget:
                raise HTTPException(409, "冲正原件回读依据超出案件包元数据范围，无法生成完整案件包。")
            found.append(item)
    return found


def package_entries(meta, paths, seal):
    if META not in meta:
        return {}
    items = meta[META]
    if (seal not in meta or not isinstance(items, list) or not items
            or not {"import_sources", "import_source_operations", "import_records", "flow_sources"} <= paths.keys()):
        raise ValueError("unbound historical reversal readbacks")
    keys = {}
    for item in items:
        if (not isinstance(item, list) or len(item) != 5 or type(item[1]) is not int or item[1] < 1
                or any(not isinstance(value, str) for value in (item[0], *item[2:])) or tuple(item[:2]) in keys):
            raise ValueError("invalid historical reversal readback")
        keys[tuple(item[:2])] = item[2:]
    return keys


def with_readback(details, key, replay):
    read_key, digest, text = replay
    if key != read_key or FIELD in details or _digest(details) != digest:
        raise ValueError("historical proof does not belong to this journal")
    return {**details, FIELD: text}
