"""Check table write fidelity inside the import transaction.

This does not infer bank semantics. The ephemeral manifest binds accepted
parser facts to their actual stored links; no source cells or second ledger
are persisted. Its encoding deliberately does not use the deduplication key.
"""
from collections.abc import MutableMapping
import datetime as dt
from decimal import Decimal, localcontext
import hashlib
import json
import re

from . import db, table_archive, table_cancellations, table_import


class IntegrityError(ValueError):
    """An internal plan or write disagrees with the accepted facts."""


_TEXT_FIELDS = ("trade_no", "payer_name", "payer_account", "payer_bank",
                "payee_name", "payee_account", "payee_bank", "currency", "summary", "channel")
_STORED_FIELDS = (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name")


def _text(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise IntegrityError("non-text canonical field")
    return value


def _money(value, *, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise IntegrityError("non-decimal canonical amount")
    with localcontext() as context:
        context.prec = 40
        if value != value.quantize(Decimal("0.01")):
            raise IntegrityError("non-cent canonical amount")
    return format(value, ".2f")


def _hash(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False,
                                     separators=(",", ":")).encode()).digest()


_DATE_CLOCK_SEPARATOR = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](?=\d{2}:)")


def time_text_variants(text):
    """An explicit-offset time text under the other date/clock separator (T or one space).

    Only a duplicate link may differ from its flow in this one character,
    whether its row came from an ordinary table or from an archive or folder
    member. Written here, not taken from the importer: this module does not
    use the deduplication key.
    """
    if not isinstance(text, str) or not _DATE_CLOCK_SEPARATOR.match(text):
        return ()
    return tuple(variant for variant in (_DATE_CLOCK_SEPARATOR.sub(r"\g<1>" + separator, text) for separator in "T ")
                 if variant != text)


def duplicate_digest_matches(digest, flow, stated=(), respelled=True):
    """Whether a duplicate record's fact digest names this flow.

    Exact, or equal once the flow's original time text takes another
    separator (``respelled``): the duplicate row was the same reading written
    the other way. Or, F77: the flow's transaction number is blank or a
    placeholder and the record's was another placeholder (``stated``: the
    record's own transaction number texts, e.g. from its field evidence; a
    blank is always one), the facts otherwise equal.
    """
    from .services.import_posting_overlap import is_placeholder
    flows = [flow]
    if is_placeholder(flow.get("trade_no")):
        flows += [{**flow, "trade_no": text} for text in {"", *stated}
                  if isinstance(text, str) and is_placeholder(text) and text != (flow.get("trade_no") or "")]
    for candidate in flows:
        if digest == table_import.flow_digest(candidate):
            return True
        if respelled and any(digest == table_import.flow_digest({**candidate, "trade_time_original": variant})
                             for variant in time_text_variants(candidate.get("trade_time_original"))):
            return True
    return False


def stated_trade_numbers(details):
    """The transaction number texts a record's field evidence states (raw and trimmed), for F77 matching."""
    import json
    try:
        evidence = json.loads(details.get("source_field_evidence") or "[]")
    except (TypeError, ValueError):
        return ()
    if not isinstance(evidence, list):
        return ()
    texts = set()
    for entry in evidence:
        if isinstance(entry, dict) and entry.get("field") == "trade_no" and isinstance(entry.get("raw"), str):
            texts.update((entry["raw"], entry["raw"].strip()))
    return tuple(texts)


def _facts(row):
    timestamp = row["trade_time"]
    if not isinstance(timestamp, dt.datetime) or timestamp.tzinfo is not None:
        raise IntegrityError("invalid canonical time")
    if row["amount"] is None or row["amount"] <= 0:
        raise IntegrityError("non-positive canonical amount")
    from . import transaction_time
    utc = row.get("trade_time_utc")
    extra = []
    if utc is not None:
        if not isinstance(utc, dt.datetime) or utc.tzinfo is not None:
            raise IntegrityError("invalid canonical UTC time")
        from .table_time_formats import source_time_value
        evidence = source_time_value(row.get("trade_time_original") or "")
        if (evidence["basis"] != "explicit_offset" or evidence["offset"] != row.get("trade_time_offset")
                or transaction_time.parsed(evidence["wall_clock"]) != timestamp
                or evidence["utc"] != utc.isoformat(timespec="microseconds") + "Z"):
            raise IntegrityError("explicit time metadata disagrees")
        extra = [utc.isoformat(timespec="microseconds"), row["trade_time_original"], row["trade_time_offset"]]
    elif row.get("trade_time_original") or row.get("trade_time_offset"):
        raise IntegrityError("partial explicit time metadata")
    texts = [_text(row[field]) for field in _TEXT_FIELDS]
    facts = _hash([*extra, timestamp.isoformat(timespec="microseconds"), *texts,
                   _money(row["amount"]), _money(row.get("balance"), nullable=True)])
    from .services.import_posting_overlap import is_placeholder
    # The duplicate decision's reading (F77): a placeholder transaction number
    # is a blank one. Compared only where a duplicate links a stored flow.
    stated = facts if not texts[0] or not is_placeholder(texts[0]) else _hash(
        [*extra, timestamp.isoformat(timespec="microseconds"), "", *texts[1:],
         _money(row["amount"]), _money(row.get("balance"), nullable=True)])
    return facts, _hash([_text(row.get("self_account")), _text(row.get("self_name"))]), stated


def _check_archive_csv_identity(record, members, position, standalone_csv_keys):
    """Verify the physical archive occurrence and optionally collect a bridge key."""
    member = members[record["member_path"]]
    source_row, digest = record["source_row"], member["sha256"]
    if (record["record_no"] != position or record["disposition"] != "accepted"
            or type(source_row) is not int or source_row <= 0
            or member["role"] != "table"
            or member["encoding"] not in ("utf-8-sig", "gb18030", "utf-16")
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or record["record_key"] != table_import.record_key(record["member_path"], digest, source_row)):
        raise IntegrityError("invalid archive CSV identity")
    if standalone_csv_keys is not None:
        standalone_csv_keys[position] = table_import.record_key("table.csv", digest, source_row)


def table_manifest(plan, rows, *, verify_archive_csv=False, standalone_csv_keys=None):
    """Freeze expected facts and optional CSV identities before the writer.

    CSV keys are transient compatibility identities; the journal retains each
    archive member's full path and original record key.
    """
    members = ({member["member_path"]: member for member in plan["members"]}
               if verify_archive_csv or standalone_csv_keys is not None else None)
    if plan.get("_plan_store") is not None:
        return _staged_manifest(plan, rows, members, standalone_csv_keys)
    from . import reversal_support
    accepted, paired = {}, {}
    for number, record in enumerate(plan["records"], 1):
        if record["record_no"] != number:
            raise IntegrityError("non-consecutive source records")
        if record["disposition"] == "accepted":
            accepted[number] = record
        if proof := record["details"].get(table_import.table_amount_sign.ENDS_FIELD) or record["details"].get(reversal_support.FIELD):
            paired[-number] = _hash([record["member_path"], proof])
    manifest = {}
    for row in rows:
        position = row["_source_row"]
        record = accepted.get(position)
        if (record is None or position in manifest or row["_record_key"] != record["record_key"]
                or record["details"].get("flow_sha256") != table_import.flow_digest(row)):
            raise IntegrityError("accepted source facts disagree")
        manifest[position] = _facts(row)
        if members is not None:
            _check_archive_csv_identity(record, members, position, standalone_csv_keys)
    if manifest.keys() != accepted.keys():
        raise IntegrityError("accepted source facts missing")
    if plan["profile"] in table_archive.CANCELLATION_PROFILES:
        try:
            # Reconstruct the complete-member proof before it can exclude a
            # historical original from effective_flows. This reuses the package
            # proof checker; the separate write readback below is independent.
            table_cancellations.validate_evidence(plan["records"])
        except (ValueError, KeyError, TypeError) as error:
            raise IntegrityError("invalid cancellation evidence") from error
    # Record numbers start at one. Keep non-financial proofs separate from
    # the positive keys which must each have a real flow link.
    manifest.update(paired)
    return manifest


class _Manifest(MutableMapping):
    """The three digests of a staged plan's rows by source row, 1 to ``count``, 96 bytes each in memory
    (some 200 MB for the two million records a file may hold): read back once for every link
    written, a disk index took longer than the comparison itself. Proofs of pairs stand under negative numbers."""
    def __init__(self, count):
        self._held, self._digests, self._proofs, self._count = bytearray(count + 1), bytearray(96 * (count + 1)), {}, 0

    def _has(self, key):
        return type(key) is int and 0 < key < len(self._held) and self._held[key]

    def __getitem__(self, key):
        if not self._has(key):
            return self._proofs[key]
        at = 96 * key
        return tuple(bytes(self._digests[at + part:at + part + 32]) for part in (0, 32, 64))

    def __setitem__(self, key, value):
        if type(key) is not int or key >= len(self._held) or key == 0:
            raise IntegrityError("invalid source position")
        if key < 0:
            self._proofs[key] = value
            return
        self._digests[96 * key:96 * (key + 1)] = b"".join(value)
        self._count += not self._held[key]
        self._held[key] = 1

    def __delitem__(self, key):
        if self._has(key):
            self._held[key] = 0
            self._count -= 1
        else:
            del self._proofs[key]

    def __iter__(self):
        yield from (key for key, held in enumerate(self._held) if held)
        yield from self._proofs

    def __len__(self):
        return self._count + len(self._proofs)


def _staged_manifest(plan, rows, members, standalone_csv_keys):
    from . import reversal_support
    from .import_staging import StagedSequence, record_map
    from .services.import_posting_overlap import is_placeholder
    from itertools import groupby
    records = plan["records"]
    joined = isinstance(rows, StagedSequence) and isinstance(records, StagedSequence)
    manifest = _Manifest(len(records)) if joined else plan["_plan_store"].mapping()
    paired = 0

    def keep(row, record):
        position = row["_source_row"]
        if (record is None or record["disposition"] != "accepted" or (not joined and position in manifest)
                or row["_record_key"] != record["record_key"]
                or record["details"].get("flow_sha256") != table_import.flow_digest(row)):
            raise IntegrityError("accepted source facts disagree")
        manifest[position] = _facts(row)
        if members is not None:
            _check_archive_csv_identity(record, members, position, standalone_csv_keys)

    accepted = read = 0
    # An archive's own identity and cancellation evidence are read from the whole record.
    plain = members is None and plan["profile"] not in table_archive.CANCELLATION_PROFILES
    proofs = [table_import.table_amount_sign.ENDS_FIELD, reversal_support.FIELD]

    def agreed(position, found):
        """Keep the facts of a pair the module read, where its fingerprint is the record's own; else Python reads it."""
        nonlocal accepted, read
        if position != read + 1:
            return False
        if found is not None:
            digest, fingerprint, facts, own, number = found
            if hashlib.sha256(fingerprint).hexdigest() != digest or number and is_placeholder(number):
                return False
            facts = hashlib.sha256(facts).digest()
            manifest[position] = facts, hashlib.sha256(own).digest(), facts
            accepted += 1
        read = position
        return True

    def checked_records():
        nonlocal accepted, paired, read
        pairs = (records.journal_with_rows(rows, agreed=agreed if plain else None, proofs=proofs) if joined
                 else ((record, None) for record in records))
        for record, row in pairs:
            read += 1
            if record["record_no"] != read:
                raise IntegrityError("non-consecutive source records")
            is_accepted = record["disposition"] == "accepted"
            accepted += is_accepted
            if proof := record["details"].get(table_import.table_amount_sign.ENDS_FIELD) or record["details"].get(reversal_support.FIELD):
                manifest[-read] = _hash([record["member_path"], proof])
                paired += 1
            if joined:
                if is_accepted != (row is not None):
                    raise IntegrityError("accepted source facts disagree")
                if row is not None:
                    keep(row, record)
            yield record

    try:
        if plan["profile"] in table_archive.CANCELLATION_PROFILES:
            # Cancellation evidence is member-local. Consume the entire
            # journal, including rows that do not publish financial facts.
            seen_members = set()
            for member, values in groupby(checked_records(), key=lambda item: item["member_path"]):
                if member in seen_members:
                    raise IntegrityError("invalid cancellation evidence")
                seen_members.add(member)
                try:
                    table_cancellations.validate_evidence(values)
                except IntegrityError:
                    raise
                except (ValueError, KeyError, TypeError) as error:
                    raise IntegrityError("invalid cancellation evidence") from error
        else:
            for _ in checked_records():
                pass
        if not joined:
            indexed = record_map(plan)
            for row in rows:
                keep(row, indexed.get(row["_source_row"]))
    except IntegrityError:
        raise
    except (KeyError, ValueError) as error:
        # The joined reader rejects broken source positions before yielding.
        raise IntegrityError("accepted source facts disagree") from error
    if len(manifest) != accepted + paired or joined and accepted != len(rows):
        raise IntegrityError("accepted source facts missing")
    return manifest


def verify_table_write(case_id, source_id, profile, manifest, reading_links=None):
    """Within the writer's transaction (``imports``), whose lock covers the shared cursor."""
    with db._lock:
        return _verify_table_write(case_id, source_id, profile, manifest, reading_links)


def _verify_table_write(case_id, source_id, profile, manifest, reading_links=None):
    """Read every new source link, including reused flows, before committing.

    Ordinary tables historically deduplicate thirteen facts, excluding self
    metadata. Preserve that rule for duplicates; inserted rows and all bank
    envelope links must also preserve the supplied self metadata. A duplicate
    link of any carrier may name its flow under the other date/clock separator.
    An F75 link to a registered physical row must preserve the complete
    adopted facts, including the owner and the selected flow.
    """
    reading_links = reading_links or {}
    # Import transactions build the right side of the join. Keep only this
    # source's narrow links there, including any with a missing target.
    cursor = db.con().execute(f"""
        select s.source_row,s.disposition,s.flow_id,{','.join('f.' + name for name in _STORED_FIELDS)}
        from (select * from flows where case_id=?) f
        right join (select case_id,source_row,disposition,flow_id from flow_sources
                    where case_id=? and source_id=?) s on f.case_id=s.case_id and f.id=s.flow_id
        """, [case_id, case_id, source_id])
    while batch := cursor.fetchmany(1024):
        for position, disposition, flow_id, *values in batch:
            expected = manifest.pop(position, None)
            if expected is None or disposition not in {"imported", "duplicate"}:
                raise IntegrityError("unexpected source link")
            stored = dict(zip(_STORED_FIELDS, values))
            actual = _facts(stored)
            if position in reading_links:
                if disposition != "duplicate" or flow_id != reading_links[position] or actual != expected:
                    raise IntegrityError("registered posting support changed")
                continue
            if actual[0] != expected[0] and disposition == "duplicate" and actual[2] == expected[2]:
                # A duplicate linking a flow whose transaction number is
                # blank or another placeholder (F77): one fact otherwise.
                actual = (expected[0], *actual[1:])
            if actual[0] != expected[0] and disposition == "duplicate":
                # A duplicate of an ordinary table, archive or folder member
                # may link the same reading under the other date/clock
                # separator. _facts still checks wall clock, instant and
                # offset, and nothing else may differ.
                for variant in time_text_variants(stored.get("trade_time_original")):
                    try:
                        candidate = _facts({**stored, "trade_time_original": variant})
                    except IntegrityError:
                        continue
                    if candidate[0] == expected[0] or candidate[2] == expected[2]:
                        actual = (expected[0], *candidate[1:])
                        break
            if (actual[0] != expected[0]
                    or (disposition == "imported" or profile in table_archive.SUPPORTED_PROFILES)
                    and actual[1] != expected[1]):
                raise IntegrityError("stored facts disagree")
    if manifest:
        from . import two_ended_reversals
        try:
            for pair in two_ended_reversals.saved_pairs(case_id, source_id):
                for row in pair:
                    if manifest.pop(-row["record_no"], None) != _hash([row["member_path"], row["proof"]]):
                        raise IntegrityError("two-ended reversal evidence changed")
        except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, RecursionError) as error:
            raise IntegrityError("invalid two-ended reversal evidence") from error
    if manifest:
        from . import reversal_support
        try:
            for pair in reversal_support.saved_pairs(case_id, source_id):
                for row in pair:
                    if manifest.pop(-row["record_no"], None) != _hash([row["member_path"], row["proof"]]):
                        raise IntegrityError("held ledger reversal evidence changed")
        except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, RecursionError) as error:
            raise IntegrityError("invalid held ledger reversal evidence") from error
    if manifest:
        raise IntegrityError("missing source link")
