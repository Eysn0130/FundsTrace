"""Versioned source events, separate from observations and balances.

The explicit reference contract below and the separately registered bank
posting-pair contract authorize projections. An ordinary transaction/voucher
number alone is not an event key. Neither contract authenticates a statement.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import time
from decimal import Decimal, localcontext
import hashlib
import json
import re
import unicodedata

from . import case_book, counterparty, db, transaction_time
from .table_import import TRIAL_MEMBER_ARCHIVE_PROFILE

POLICY = "scoped-event-reference-v1"
# v7: a word or zeros in the number cell join no two postings.
# v8: a single posting whose other end is any number nothing explains is judged again beside its receipt.
# v9 rechecks printed hours in a mixed bank and explicit-reference case.
# v10: recheck memberships after the currency-copy rule stopped suppressing disjoint originals.
BANK_SUMMARY_POLICY = "scoped-source-postings-v10"
LEDGER_POLICY = "explicit-ledger-fields-v1"
DETAIL_FIELD = "event_reference_evidence"
LEDGER_FIELD = "analysis_evidence"
NONUNIQUE_SCOPE = "source_reference_scope_nonunique"
UNAVAILABLE_SCOPE = "source_reference_scope_unavailable"
UNREVIEWED_SCOPE = "source_reference_scope_unreviewed"
PROFILES = frozenset((TRIAL_MEMBER_ARCHIVE_PROFILE, "funds-trace-table-archive-v67", "funds-trace-table-archive-v68", "funds-trace-table-v80", "funds-trace-table-v188",
                     "funds-trace-table-archive-v64", "funds-trace-table-archive-v65", "funds-trace-table-v77",
                     "funds-trace-table-archive-v61", "funds-trace-table-archive-v62", "funds-trace-table-v71", "funds-trace-table-v74", "funds-trace-table-v68", "funds-trace-table-archive-v58", "funds-trace-table-archive-v59", "funds-trace-table-v65","funds-trace-table-v62", "funds-trace-table-archive-v55","funds-trace-table-archive-v52", "funds-trace-table-archive-v56","funds-trace-table-archive-v53", "funds-trace-table-v59", "funds-trace-table-archive-v49", "funds-trace-table-archive-v50", "funds-trace-table-v20", "funds-trace-table-archive-v6", "funds-trace-table-archive-v7", "funds-trace-table-archive-v8", "funds-trace-table-archive-v9", "funds-trace-table-archive-v10", "funds-trace-table-archive-v11", "funds-trace-table-v23", "funds-trace-table-archive-v13", "funds-trace-table-archive-v14", "funds-trace-table-v26", "funds-trace-table-v29", "funds-trace-table-v32", "funds-trace-table-v35", "funds-trace-table-v38", "funds-trace-table-v41", "funds-trace-table-v44", "funds-trace-table-v47", "funds-trace-table-v50", "funds-trace-table-v53", "funds-trace-table-v56", "funds-trace-table-archive-v46", "funds-trace-table-archive-v47", "funds-trace-table-archive-v43", "funds-trace-table-archive-v44", "funds-trace-table-archive-v40", "funds-trace-table-archive-v41", "funds-trace-table-archive-v37", "funds-trace-table-archive-v38", "funds-trace-table-archive-v34", "funds-trace-table-archive-v35", "funds-trace-table-archive-v31", "funds-trace-table-archive-v32", "funds-trace-table-archive-v28", "funds-trace-table-archive-v29", "funds-trace-table-archive-v25", "funds-trace-table-archive-v26", "funds-trace-table-archive-v16", "funds-trace-table-archive-v17", "funds-trace-table-archive-v19", "funds-trace-table-archive-v20", "funds-trace-table-archive-v22", "funds-trace-table-archive-v23"))
HEADERS = {"issuer": "参考号机构", "channel": "参考号渠道", "business_scope": "参考号业务域",
           "reference": "跨账簿事件参考号"}
POST_BALANCE_HEADERS = frozenset(("交易后账面余额", "本笔交易后账面余额"))
_MAX_FIELD = 128
# v6: an earlier currency copy can be a separate observation on reopening.
CACHE_VERSION = "event-observation-cache-v6"
_CACHE_COLUMNS = ("case_id", "source_id", "record_no", "reference_key", "flow_id", "effective",
                  "payer_account", "payee_account", "self_account", "currency", "amount", "trade_time",
                  "source_typed", "typed_accounts", "evidence", "trade_time_utc")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _text(value):
    return (isinstance(value, str) and bool(value) and value == value.strip()
            and len(value) <= _MAX_FIELD and value.casefold() not in {"null", "none", "nan", "n/a"}
            and not counterparty.export_null(value)
            and any(char.isalnum() for char in value)
            and not any(unicodedata.category(char) in {"Cc", "Cf"} for char in value))


def parse_fields(headers, cells, *, accepted, posting_scope=None):
    """Read only exact source declarations, never infer from generic fields.

    Incomplete or duplicate reference headers confer no event authority. A
    complete declaration on an unresolved financial row is retained so it can
    invalidate a formerly compatible event instead of silently disappearing.
    """
    result = {}
    if all(headers.count(header) == 1 for header in HEADERS.values()):
        values = {key: cells[headers.index(header)] for key, header in HEADERS.items()}
        if all(_text(value) for value in values.values()):
            result[DETAIL_FIELD] = _json({"policy": POLICY, **values})
    if not accepted:
        return result
    # The explicit declaration only; ledger_metadata adds what a closed balance
    # chain proves for ordinary running balances, without rewriting this field.
    balance_kind = "post_book" if sum(header in POST_BALANCE_HEADERS for header in headers) == 1 else "unknown"
    order = ""
    if (headers.count("记账顺序号") == 1 and type(posting_scope) is int
            and 0 < posting_scope <= 10 ** 38 - 1):
        value = cells[headers.index("记账顺序号")]
        if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,37}", value):
            order = value
    if balance_kind != "unknown" or order:
        result[LEDGER_FIELD] = _json({"policy": LEDGER_POLICY, "balance_kind": balance_kind,
                                    "posting_order": order, "posting_scope": str(posting_scope) if order else ""})
    return result


def validate_reference(value):
    if not isinstance(value, str) or len(value.encode()) > 2048:
        raise ValueError("invalid event reference evidence")
    data = json.loads(value)
    if (not isinstance(data, dict) or set(data) != {"policy", *HEADERS}
            or data.get("policy") != POLICY or not all(_text(data.get(key)) for key in HEADERS)):
        raise ValueError("invalid scoped event reference")
    return data


def _names_event(evidence):
    """Whether a valid declaration's reference is a number. A word that fills the column, or zeros alone, names no event:
    it is kept as the source states it, and the row then counts like one whose cell is empty."""
    from .services.import_posting_overlap import is_placeholder
    return not is_placeholder(validate_reference(evidence)["reference"])


def validate_ledger(value):
    if not isinstance(value, str) or len(value.encode()) > 512:
        raise ValueError("invalid ledger evidence")
    data = json.loads(value)
    if (not isinstance(data, dict) or set(data) != {"policy", "balance_kind", "posting_order", "posting_scope"}
            or data.get("policy") != LEDGER_POLICY or data.get("balance_kind") not in {"unknown", "post_book"}
            or not isinstance(data.get("posting_order"), str)
            or not isinstance(data.get("posting_scope"), str)
            or bool(data["posting_order"]) != bool(data["posting_scope"])
            or data["posting_order"] and (not re.fullmatch(r"[1-9][0-9]{0,37}", data["posting_order"])
                                          or not re.fullmatch(r"[1-9][0-9]{0,37}", data["posting_scope"]))):
        raise ValueError("invalid explicit ledger fields")
    return data


def resolve(observations, *, scope_restrictions=()):
    """Pure reference-group decision; duplicate links are not new evidence."""
    groups, flow_keys = defaultdict(list), defaultdict(set)
    for row in observations:
        evidence = validate_reference(row["evidence"])
        key = tuple(evidence[field] for field in HEADERS)
        groups[key].append(row)
        if row.get("flow_id") is not None:
            flow_keys[str(row["flow_id"])].add(key)
    events, memberships = [], {}
    for key, rows in sorted(groups.items()):
        unique = {}
        problems = set()
        printed = set()
        for row in rows:
            flow_id = row.get("flow_id")
            if flow_id is None or not row.get("effective"):
                problems.add("unresolved_or_excluded_observation")
                continue
            flow_id = str(flow_id)
            printed.update(row.get("printed_hours", ()))
            facts = tuple(row.get(field) for field in ("payer_account", "payee_account", "currency", "amount", "trade_time"))
            if row.get("trade_time_utc") is not None:
                facts = (*facts[:4], ("utc", transaction_time.clock(row)))
            own = row.get("self_account")
            if (not all(facts) or facts[0] == facts[1] or not isinstance(facts[3], Decimal)
                    or facts[3] <= 0 or own not in facts[:2] or not row.get("typed_accounts")):
                problems.add("incomplete_ledger_identity")
            if len(flow_keys[flow_id]) != 1:
                problems.add("conflicting_reference_declarations")
            previous = unique.get(flow_id)
            if previous is not None and previous != (facts, own):
                problems.add("conflicting_observation_facts")
            unique[flow_id] = facts, own
        # Source IDs are assigned afresh on restore. Their order must never
        # turn a veto into an unknown that is eligible for a mirror fold.
        priority = ("conflicting_observation_facts", "conflicting_reference_declarations",
                    "unresolved_or_excluded_observation", "incomplete_ledger_identity")
        reason = next(issue for issue in priority if issue in problems) if problems else ""
        if not reason and len(unique) == 2:
            values = list(unique.values())
            facts, own = values[0]
            other = values[1][0]
            if facts[:4] == other[:4] and isinstance(facts[4], tuple) != isinstance(other[4], tuple):
                reason = "time_basis_incomparable"
            elif facts != other or len(printed) > 1:
                reason = "conflicting_event_facts"
            elif {own, values[1][1]} != set(facts[:2]):
                reason = "multiple_entries_on_one_side"
        elif not reason:
            reason = "reference_reused" if len(unique) > 2 else "missing_opposite_ledger"
        if not reason:
            if scope_restrictions is None:
                reason = UNAVAILABLE_SCOPE
            elif scope_restrictions:
                reason = scope_restrictions.get(key[:3], "")
        event_id = None
        status = ("unknown" if reason in {"missing_opposite_ledger", "incomplete_ledger_identity",
                                          "time_basis_incomparable", UNAVAILABLE_SCOPE, UNREVIEWED_SCOPE} else "conflict")
        if not reason:
            facts = next(iter(unique.values()))[0]
            evidence = {"policy": POLICY, **dict(zip(HEADERS, key))}
            event_id = "ftev_" + hashlib.sha256(_json([evidence, [str(value) for value in facts]]).encode()).hexdigest()
            events.append({"event_id": event_id, **dict(zip(("payer_account", "payee_account", "currency", "amount", "trade_time"), facts)),
                           "evidence_json": _json(evidence), "flow_ids": sorted(unique)})
            if isinstance(events[-1]["trade_time"], tuple):
                events[-1]["trade_time"] = events[-1]["trade_time"][1]
            status, reason = "confirmed", "scoped_reference_and_opposite_ledgers"
        for flow_id in unique:
            membership = {"flow_id": flow_id, "event_id": event_id, "status": status, "reason": reason}
            previous = memberships.get(flow_id)
            if previous is not None and previous != membership:
                membership = {"flow_id": flow_id, "event_id": None, "status": "conflict", "reason": "conflicting_reference_declarations"}
            memberships[flow_id] = membership
    return events, sorted(memberships.values(), key=lambda row: row["flow_id"])


# A complete reversal was excluded before import. Its scoped declaration
# belongs to the event reader only if that exact record has since acquired
# a verified posting link. An unlinked pair cannot veto another statement.
_REFERENCE = f"""case when r.disposition='non_transaction' and r.reason_code='reversal_pair' and fs.flow_id is not null
    then json_extract_string(try_cast(json_extract_string(r.details_json,'$.reversal_endpoints') as json),'$.reference')
    else json_extract_string(r.details_json,'$.{DETAIL_FIELD}') end"""
_HAS_REFERENCE = f"""(contains(r.details_json, '"{DETAIL_FIELD}"') or (r.reason_code='reversal_pair'
    and r.disposition='non_transaction' and contains(r.details_json,'"reversal_endpoints"')))"""


def _observations(case_id, source_ids=None):
    if source_ids is not None and not source_ids:
        return []
    # An endpoint is resolved only where its row states the institution; the entity's own bank is blank
    # when its rows write the institution in several ways.
    profiles = sorted(PROFILES)
    placeholders = ",".join("?" for _ in profiles)
    selected = "" if source_ids is None else " and s.source_id in (select unnest(?::varchar[]))"
    params = [case_id, *profiles, *([] if source_ids is None else [source_ids])]
    # Avoid the effective-flow joins entirely for ordinary imports. The closed
    # journal key cannot occur unescaped inside a quoted source value.
    present = db.q_raw(f"""select 1 from import_sources s
        join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id and b.active
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id
        where s.case_id=? and s.parser_version in ({placeholders}) and r.disposition<>'removed'{selected}
          and {_HAS_REFERENCE} limit 1""", params)
    if not present:
        return []
    # Only the two explicit-contract profiles can supply event declarations.
    # All other bank fields remain ordinary observations, without JSON replay.
    query = f"""select r.source_id,r.record_no,fs.flow_id, f.id is not null effective,
        f.payer_account,f.payee_account,f.self_account,f.currency,f.amount,f.trade_time,f.trade_time_utc,
        (select count(*)=3 and bool_and(ep.state='resolved' and entity.kind in ('account','subaccount'))
         from resolved_endpoints ep join resolution_entities entity on entity.case_id=ep.case_id and entity.entity_id=ep.entity_id
         where ep.case_id=fs.case_id and ep.flow_id=fs.flow_id) scoped_accounts,
        {_REFERENCE} evidence,
        json_extract_string(r.details_json,'$.resolution_evidence') identity_evidence
        from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join evidence_sources b on b.case_id=r.case_id and b.source_id=r.source_id and b.active
        left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        left join effective_flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        where r.case_id=? and s.parser_version in ({placeholders}) and r.disposition<>'removed'{selected}
          and {_REFERENCE} is not null
        order by r.source_id,r.record_no"""
    rows = [row for row in db.q_raw(query, params) if _names_event(row["evidence"])]
    for row in rows:
        try:
            identity = json.loads(row.pop("identity_evidence") or "{}")
            scoped = bool(row.pop("scoped_accounts"))
            row["source_typed"] = all(
                identity.get("endpoints", {}).get(side, {}).get("identifier_type") == "account"
                and identity["endpoints"][side].get("account") for side in ("payer", "payee", "self"))
            row["typed_accounts"] = scoped and row["source_typed"]
        except (ValueError, TypeError, KeyError):
            row["source_typed"] = row["typed_accounts"] = False
    return rows


def declared_references(case_id, flow_ids):
    """Valid scoped reference declarations per record: {flow_id: {scope: {references}}}.

    A scope is (issuer, channel, business scope), within which a reference is
    unique by the explicit contract. Only active sources of the contract's
    profiles count; ordinary serial numbers and free text never appear here."""
    found = defaultdict(lambda: defaultdict(set))
    if not flow_ids:
        return found
    profiles = sorted(PROFILES)
    # The journal stands on the left: an import holds the right side of a join in memory (tests/test_import_query_memory.py).
    rows = db.q_raw(f"""select fs.flow_id,{_REFERENCE} evidence
        from import_records r
        join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join evidence_sources b on b.case_id=fs.case_id and b.source_id=fs.source_id and b.active
        where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))
          and s.parser_version in ({",".join("?" for _ in profiles)}) and r.disposition<>'removed'
          and {_HAS_REFERENCE}""", [case_id, sorted(flow_ids), *profiles])
    for row in rows:
        try:
            evidence = validate_reference(row["evidence"])
        except (ValueError, TypeError):
            continue
        if not _names_event(row["evidence"]):
            continue
        found[row["flow_id"]][tuple(evidence[key] for key in ("issuer", "channel", "business_scope"))].add(evidence["reference"])
    return found


@case_book.kept_for_rebuild
def rebuild(case_id, *, changed_sources=None, force_full=False, pair_decision=None, ledgers_read=False, _settle=2):
    """Maintain events, then same-side and two-ledger mirror folds, in the caller's transaction.

    Mirror pairs depend on the final event membership (confirmed and conflict
    members never fold), so they are recomputed after every return path.
    ``ledgers_read``: the caller is ``account_identity``, deriving the case
    again under the identities it has just read, or a start
    (``mirror_pairs.derive``), which changes no record.
    """
    from . import (account_identity, account_keys, case_derivation, case_reversals, counterparty_copies, mirror_cards, mirror_pairs,
                   same_side_pairs)
    case_derivation.require(case_id)
    # What the last rebuild read a card as is found again below; nothing before that may rest on it.
    mirror_cards.clear(case_id)
    # A reversal and its original in two files are read again on the rows the case now holds.
    cleared = case_reversals.clear(case_id)
    # The party the active prints of a posting name, then the numbers they are read as.
    counterparty_copies.refresh(case_id)
    # Spellings of one account number are one account (F15) for every reader below.
    account_keys.refresh(case_id)
    # Which keys are one ledger is read from the whole case after this transaction, which it cannot
    # fail: until then no identity stands and everything below counts each record as written. An
    # answer about a pair changes no record, and the identities stand through it.
    if not ledgers_read and pair_decision is None:
        account_identity.read_later(case_id)
    result = _rebuild_events(case_id, changed_sources=changed_sources, force_full=force_full or cleared,
                             pair_decision=pair_decision)
    aliases = mirror_pairs.card_aliases(case_id)
    # Same-side folds read event membership and come before the two-ledger
    # rule, which pairs one record of each same-side payment.
    same_side_pairs.rebuild(case_id)
    # One posting printed in two exports is one before a reversal looks for it; what it takes back then leaves both books.
    if case_reversals.rebuild(case_id):
        result = _rebuild_events(case_id, force_full=True, pair_decision=pair_decision)
        same_side_pairs.rebuild(case_id)
    # Now that it stands which records are one payment, the one counted goes by the party any of them names.
    if counterparty_copies.refresh_folded(case_id):
        account_keys.refresh(case_id)
    mirror_pairs.rebuild(case_id)
    # A card an answer makes an account's is read as that account by the pairs above: where the rows of this
    # very change gave or took such a card, they are found again.
    # So are the parties the prints of a posting name: a card and its account are one.
    if (_settle and mirror_pairs.card_aliases(case_id) != aliases
            and (case_reversals.concerned(case_id) or counterparty_copies.refresh(case_id, folded=True))):
        return rebuild(case_id, force_full=True, pair_decision=pair_decision, ledgers_read=ledgers_read, _settle=_settle - 1)
    return result


def _rebuild_events(case_id, *, changed_sources=None, force_full=False, pair_decision=None):
    """Maintain events inside the caller's transaction, with explicit delta scope.

    changed_sources must include every journal whose rows, links or activation
    changed. Missing hints, incompatible caches or changed existing identity /
    effective-flow inputs select the complete rebuild. Case-wide narrow SQL
    checks and revision hashing remain; only affected reference closures replay.
    """
    from . import bank_posting_pairs
    from .services import trial_delayed_pair
    # A new or withdrawn competing posting can invalidate a bank reference
    # outside an explicit-reference closure. Never reuse that projection as
    # an explicit-only baseline, even on withdrawal of its last source.
    if (pair_decision is not None or bank_posting_pairs.has_sources(case_id) or trial_delayed_pair.has_sources(case_id)
            or trial_delayed_pair.has_projection(case_id)):
        db.x("delete from event_projection_cache_state where case_id=?", [case_id])
        return _full_rebuild(case_id, pair_decision=pair_decision)
    sources = _source_manifest(case_id)
    if (not force_full and isinstance(changed_sources, (list, tuple, set, frozenset))
            and all(isinstance(source, str) and source for source in changed_sources)
            and _cache_usable(case_id, set(changed_sources), sources)):
        result = _incremental(case_id, sorted(set(changed_sources)))
    else:
        result = _full_rebuild(case_id)
    # The marker belongs to the completed writes, inside the same transaction.
    # An observation without a journal position cannot support a later delta.
    projection = _projection_facts([case_id])[int(case_id)]
    if projection.get("observations", (0,))[0] == (result["reference_observations"] if result else 0):
        db.x("insert into event_projection_cache_state(case_id,version,sources_json) values (?,?,?) "
             "on conflict(case_id) do update set version=excluded.version,sources_json=excluded.sources_json",
             [case_id, CACHE_VERSION, _json({"sources": sources, "projection": projection})])
    else:
        db.x("delete from event_projection_cache_state where case_id=?", [case_id])
    return result


def _printed_hours(case_id, observations):
    """A midnight stored for a whole day cannot erase disjoint hours.

    Read the supporting originals again, including repeats without a
    reference. An unknown clock cannot overrule two incompatible ones.
    """
    from . import table_time_formats, time_precision
    from .table_cancellation_links import active_support_sql

    stamps = {row["flow_id"]: row["trade_time"] for row in observations
              if row.get("effective") and row.get("trade_time_utc") is None
              and row.get("trade_time") and row["trade_time"].time() == time.min}
    if not stamps:
        return
    hours = defaultdict(set)
    with db.raw_rows(f"""
            with links as materialized (
                select s.case_id,s.source_id,s.source_row,s.flow_id from flow_sources s
                where s.case_id=? and s.flow_id in (select unnest(?::bigint[])) and {active_support_sql('s')})
            select l.flow_id,json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
                   json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited
            from import_records r join links l
              on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            where r.case_id=? and r.disposition in ('imported','duplicate') and contains(r.details_json,?)""",
            [case_id, sorted(stamps), case_id, table_time_formats.DAY_BOUND_POLICY]) as rows:
        for row in rows:
            flow = row["flow_id"]
            if (hour := time_precision.bounded_hour(stamps[flow], row)) is not None:
                hours[flow].add(hour)
    for row in observations:
        if row["flow_id"] in hours:
            row["printed_hours"] = hours[row["flow_id"]]


def _full_rebuild(case_id, *, pair_decision=None):
    observations = _observations(case_id)
    cacheable = all(all(key in row for key in ("source_id", "record_no", "source_typed")) for row in observations)
    _replace_cache(case_id, observations if cacheable else None)
    # Without a registered contract there is no event projection to maintain.
    from . import bank_posting_pairs
    from .services import trial_delayed_pair, trial_pair_decision
    bank_sources = bank_posting_pairs.has_sources(case_id)
    bridge_sources = trial_delayed_pair.has_sources(case_id, trial_delayed_pair.DELAYED_ROLES)
    if not observations and not bank_sources and not bridge_sources and not db.q_raw("""
            select 1 from event_state where case_id=$cid
            union all select 1 from event_members where case_id=$cid
            union all select 1 from resolved_events where case_id=$cid limit 1""", {"cid": case_id}):
        return None
    restrictions = trial_delayed_pair.same_instant_counterevidence(case_id) if observations else ()
    _printed_hours(case_id, observations)
    if restrictions is None or restrictions:
        events, memberships = resolve(observations, scope_restrictions=restrictions)
    else:
        events, memberships = resolve(observations)
    bank_events, bank_members, bank_observations = (bank_posting_pairs.project(case_id,
        excluded_ids=[member["flow_id"] for member in memberships], single_proof_bytes=True)
        if bank_sources else ([], [], []))
    events.extend(bank_events)
    memberships.extend(bank_members)
    if bridge_sources:
        settled, decisions = trial_delayed_pair.project(case_id, observations, memberships)
        by_flow = {row["flow_id"]: row for row in memberships}
        revoked = {prior["event_id"] for row in decisions if (prior := by_flow.get(row["flow_id"]))
                   and prior["event_id"] is not None and prior["event_id"] != row["event_id"]}
        events = [event for event in events if event["event_id"] not in revoked]
        events.extend(settled)
        by_flow.update((row["flow_id"], row) for row in decisions)
        memberships = list(by_flow.values())
    adopted, adopted_members = (trial_pair_decision.project(case_id, memberships, pair_decision)
                                if pair_decision is not None or trial_delayed_pair.has_projection(case_id) else ([], []))
    if adopted:
        events.extend(adopted)
        by_flow = {row["flow_id"]: row for row in memberships}
        by_flow.update((row["flow_id"], row) for row in adopted_members)
        memberships = list(by_flow.values())
    observations.extend(bank_observations)
    has_bank_observations = bool(bank_observations)
    del bank_events, bank_members, bank_observations
    effective_ids = {str(row["flow_id"]) for row in observations if row.get("effective") and row.get("flow_id") is not None}
    excluded_ids = {str(row["flow_id"]) for row in observations if not row.get("effective") and row.get("flow_id") is not None}
    excluded_ids.difference_update(effective_ids)
    reference_count = len(observations)
    unresolved_count = sum(row.get("flow_id") is None for row in observations)
    # Projection writes need only events and memberships. Release the book
    # evidence before constructing database batches.
    del observations
    # Source exclusions determine membership. Rejoining every account and
    # display projection just to count can exhaust the upgrade transaction.
    counts = db.q_raw("select count(*) n from source_effective_flows where case_id=?", [case_id])[0]["n"]
    confirmed = sum(row["status"] == "confirmed" for row in memberships)
    conflicted = sum(row["status"] == "conflict" and row["flow_id"] in effective_ids for row in memberships)
    del effective_ids
    with localcontext() as context:
        context.prec = 50
        totals = defaultdict(lambda: Decimal(0))
        for event in events:
            totals[event["currency"]] += event["amount"]
        result = {"policy": BANK_SUMMARY_POLICY if bank_sources else POLICY, "confirmed_events": len(events), "confirmed_entries": confirmed,
                  "conflict_entries": conflicted, "unknown_entries": counts - confirmed - conflicted,
                  "observed_entries": counts, "reference_observations": reference_count,
                  "excluded_reference_entries": len(excluded_ids),
                  "unresolved_reference_observations": unresolved_count,
                  "confirmed_amount_totals": [{"currency": currency, "amount": format(amount, ".2f")} for currency, amount in sorted(totals.items())],
                  "complete_event_total": False,
                  "note": ("原始过账及独立清算对应声明共同支持限域同笔。各账簿原始金额、余额和时钟仍保留。确认金额不代表全案经济事件总额或最终权属。"
                           if bridge_sources or adopted else "仅登记的明确作用域合同、完整双侧过账或独立账簿余额证明可确认；未证明记录保留。单笔与配对源过账均不证明外部结算或最终权属，确认金额不是全案经济事件总额。"
                           if has_bank_observations else "仅明确作用域且双边唯一的来源声明可关联；未关联记录仍保留，已关联事件额不是全案经济事件总额。")}
    db.x("delete from event_members where case_id=?", [case_id])
    db.x("delete from resolved_events where case_id=?", [case_id])
    _write_projection(case_id, events, memberships)
    return _store_summary(case_id, result)


def _write_projection(case_id, events, memberships):
    from .evidence_resolution import _insert_projection
    event_columns = ("case_id", "event_id", "payer_account", "payee_account", "currency", "amount", "trade_time", "evidence_json")

    def event_values():
        for event in events:
            amount, proof = event["amount"], event["evidence_json"]
            yield [case_id, event["event_id"], event["payer_account"], event["payee_account"], event["currency"],
                   format(amount, "f") if isinstance(amount, Decimal) else amount, event["trade_time"],
                   proof.decode("utf-8") if type(proof) is bytes else proof]

    _insert_projection("resolved_events", list(event_columns), event_values())
    _insert_projection("event_members", ["case_id", "flow_id", "event_id", "status", "reason", "pending_group"],
                       ([case_id, member["flow_id"], member["event_id"], member["status"], member["reason"], member.get("pending_group")] for member in memberships))


def _query_rows(query, params):
    cursor = db.con().execute(query, params)
    names = [column[0] for column in cursor.description]
    while rows := cursor.fetchmany(4096):
        for row in rows:
            yield dict(zip(names, row))


def _store_summary(case_id, result):
    # Keep the existing canonical revision protocol, but stream the derived
    # projection instead of retaining every event and member in Python again.
    digest = hashlib.sha256()
    digest.update(("[" + _json(result) + ",[").encode())
    query = """select e.event_id,e.payer_account,e.payee_account,e.currency,e.amount,e.trade_time,e.evidence_json,
        (select list(cast(m.flow_id as varchar) order by cast(m.flow_id as varchar)) from event_members m
         where m.case_id=e.case_id and m.event_id=e.event_id and m.status='confirmed') flow_ids
        from resolved_events e where e.case_id=? order by
        json_extract_string(e.evidence_json,'$.issuer'),json_extract_string(e.evidence_json,'$.channel'),
        json_extract_string(e.evidence_json,'$.business_scope'),json_extract_string(e.evidence_json,'$.reference'),e.event_id"""
    separator = ""
    for event in _query_rows(query, [case_id]):
        canonical = {key: str(value) if isinstance(value, Decimal) or hasattr(value, "isoformat") else value for key, value in event.items()}
        digest.update((separator + _json(canonical)).encode())
        separator = ","
    digest.update(b"],[")
    separator = ""
    pending = ",pending_group" if result["policy"] == BANK_SUMMARY_POLICY else ""
    for member in _query_rows("select cast(flow_id as varchar) flow_id,event_id,status,reason" + pending + " from event_members "
                              "where case_id=? order by cast(flow_id as varchar)", [case_id]):
        digest.update((separator + _json(member)).encode())
        separator = ","
    digest.update(b"]]")
    revision = digest.hexdigest()
    result["revision"] = revision
    db.x("insert into event_state values (?,?,?) on conflict(case_id) do update set revision=excluded.revision,summary_json=excluded.summary_json",
         [case_id, revision, _json(result)])
    return result


def _replace_cache(case_id, observations, source_ids=None):
    """Replace the specified registrations and return their new keys for a delta."""
    references = set()
    clause = "" if source_ids is None else " and source_id in (select unnest(?::varchar[]))"
    db.x("delete from event_observation_cache where case_id=?" + clause,
         [case_id, *([] if source_ids is None else [source_ids])])
    if observations is None:
        return references
    from .evidence_resolution import _insert_projection
    def values():
        for row in observations:
            evidence = _json(validate_reference(row["evidence"]))
            data = {**row, "case_id": case_id, "evidence": evidence,
                    "reference_key": hashlib.sha256(evidence.encode()).hexdigest()}
            if source_ids is not None:
                references.add(data["reference_key"])
            # Nullable integer columns otherwise become pandas float64 before
            # the database sees them, losing odd BIGINT IDs above 2**53.
            data["flow_id"] = str(row["flow_id"]) if row["flow_id"] is not None else None
            # As for resolved_events, a sample of smaller postings cannot
            # choose the precision of a later amount in this batch.
            if isinstance(data.get("amount"), Decimal):
                data["amount"] = format(data["amount"], "f")
            yield [data.get(key) for key in _CACHE_COLUMNS]
    _insert_projection("event_observation_cache", list(_CACHE_COLUMNS), values())
    return references


def _source_manifest(case_id):
    return _source_manifests([case_id])[case_id]


def _source_manifests(case_ids):
    """Compare the same evidence on a cold open as on the next write, in batches."""
    sources = {case: {} for case in case_ids}
    if not sources:
        return sources
    ids = sorted(sources)
    for row in db.q_raw("""select s.case_id,s.source_id,s.parser_version,s.sha256,coalesce(b.active,false) active
            from import_sources s left join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id
            where s.case_id in (select unnest(?::int[]))""", [ids]):
        sources[row["case_id"]][row["source_id"]] = [row["parser_version"], row["sha256"], row["active"]]
    # A declaration returning to an existing source has no old cache row
    # to check. Cover those records too, including unlinked vetoes. Only
    # aggregate the journal, never hold its details on the build side.
    active = {key for group in sources.values() for key, (profile, _, live) in group.items()
              if live and profile in PROFILES}
    if active:
        for row in db.q_raw(f"""select case_id,source_id,count(*) n,
                sum(hash(record_no,member_path,source_row,disposition,reason_code,details_json)::hugeint) digest
            from import_records r where case_id in (select unnest(?::int[])) and source_id in (select unnest(?::varchar[]))
              and disposition<>'removed' and {_HAS_REFERENCE} group by case_id,source_id""",
            [ids, sorted(active)]):
            item = sources[row["case_id"]].get(row["source_id"])
            if item and item[2] and item[0] in PROFILES:
                item.extend((row["n"], row["digest"]))
    return sources


def _projection_facts(case_ids):
    """Check the *old* graph before using it to find what a change removes.

    Like source_ledger's index marks, count and sum row hashes without
    sorting or retaining the rows. Include the links and both outputs: a
    reference and its own digest can agree and still be on the wrong row.
    """
    facts = {int(case): {} for case in case_ids}
    if not facts:
        return facts
    # Opening checks all marked cases in one pass. A write checks just its
    # case. A hash sum can exceed BIGINT; keep all its digits through JSON.
    if len(facts) == 1:
        scope, params = "case_id=$cid", {"cid": next(iter(facts))}
    else:
        scope, params = "case_id in (select unnest($ids::integer[]))", {"ids": sorted(facts)}
    tables = (("observations", "event_observation_cache"), ("members", "event_members"),
              ("events", "resolved_events"), ("summary", "event_state"))
    query = " union all ".join(f"""select case_id,'{name}' part,count(*) n,sum(hash(t)::hugeint) digest
        from {table} t where {scope} group by case_id""" for name, table in tables)
    for row in db.q_raw(query, params):
        facts[row["case_id"]][row["part"]] = [row["n"], str(row["digest"])]
    return facts


def _cache_usable(case_id, changed_sources, current_sources):
    state = db.q_raw("select version,sources_json from event_projection_cache_state where case_id=?", [case_id])
    if not state or state[0]["version"] != CACHE_VERSION:
        return False
    try:
        saved = json.loads(state[0]["sources_json"])
        previous_sources = saved["sources"]
        if not isinstance(previous_sources, dict):
            return False
    except (ValueError, TypeError, KeyError):
        return False
    changed = {source for source in previous_sources.keys() | current_sources.keys()
               if previous_sources.get(source) != current_sources.get(source)}
    if not changed <= changed_sources:
        return False
    return saved.get("projection") == _projection_facts([case_id])[int(case_id)]


def _closure(case_id, references=(), flow_ids=()):
    if not references and not flow_ids:
        return set(), set()
    # A repeated source supplies support, not another path. The semi-join
    # avoids crossing all copies of a posting with all its other copies.
    rows = db.q_raw("""with recursive refs(reference_key) as (
        select unnest($keys::varchar[])
        union
        select reference_key from event_observation_cache where case_id=$cid and flow_id in (select unnest($flows::bigint[]))
        union
        select other.reference_key from event_observation_cache other
        where other.case_id=$cid and other.flow_id in (
            select linked.flow_id from event_observation_cache linked
            join refs on linked.reference_key=refs.reference_key where linked.case_id=$cid)
    ) select distinct reference_key,flow_id from event_observation_cache
        where case_id=$cid and reference_key in (select reference_key from refs)""",
        {"keys": sorted(references), "flows": sorted(flow_ids), "cid": case_id})
    return ({*references, *(row["reference_key"] for row in rows)},
            {*flow_ids, *(row["flow_id"] for row in rows if row["flow_id"] is not None)})


def _cache_inputs_stable(case_id):
    if not db.q_raw("select 1 from event_observation_cache where case_id=? limit 1", [case_id]):
        return True
    # Identity revisions also count new observations. Compare actual cached
    # endpoints/types instead, so an unrelated append does not force replay.
    profiles = ",".join("?" for _ in PROFILES)
    changed = db.q_raw(f"""select 1 from event_observation_cache c
        left join flow_sources fs on fs.case_id=c.case_id and fs.source_id=c.source_id and fs.source_row=c.record_no
        left join import_records r on r.case_id=c.case_id and r.source_id=c.source_id and r.record_no=c.record_no
        left join import_sources s on s.case_id=c.case_id and s.source_id=c.source_id
        left join evidence_sources b on b.case_id=c.case_id and b.source_id=c.source_id
        where c.case_id=? and (
            r.record_no is null or r.disposition='removed' or s.parser_version not in ({profiles}) or b.active is distinct from true
            or fs.flow_id is distinct from c.flow_id
            or sha256(c.evidence)<>c.reference_key
            or c.typed_accounts is distinct from (c.source_typed and
                (select count(*)=3 and bool_and(ep.state='resolved' and entity.kind in ('account','subaccount'))
                 from resolved_endpoints ep join resolution_entities entity on entity.case_id=ep.case_id and entity.entity_id=ep.entity_id
                 where ep.case_id=c.case_id and ep.flow_id=c.flow_id))) limit 1""", [case_id, *sorted(PROFILES)])
    # An import joins as written and holds the right side: that is what the cache states, not the case's rows.
    stated = "payer_account,payee_account,self_account,currency,amount,trade_time,trade_time_utc"
    f, c = (",".join(f"{side}.{name}" for name in stated.split(",")) for side in "fc")
    return not changed and not db.q_raw(f"""select 1 from (select id,{stated} from effective_flows where case_id=?) f
        right join (select flow_id,effective,{stated} from event_observation_cache where case_id=?) c on f.id=c.flow_id
        where c.effective is distinct from (f.id is not null) or ({c}) is distinct from ({f}) limit 1""", [case_id, case_id])


def _incremental(case_id, source_ids):
    old = db.q_raw("select distinct reference_key,flow_id from event_observation_cache "
                   "where case_id=? and source_id in (select unnest(?::varchar[]))", [case_id, source_ids]) if source_ids else []
    incoming = _observations(case_id, source_ids)
    # A validated empty projection and no declarations leave only the
    # ordinary ledger work in rebuild (including reversals and mirror folds).
    if not old and not incoming and not db.q_raw("select 1 from event_state where case_id=?", [case_id]):
        return None
    references = _replace_cache(case_id, incoming, source_ids) if old or incoming else set()
    del incoming
    if not _cache_inputs_stable(case_id):
        return _full_rebuild(case_id)
    # Every component split by a removed edge still contains one of its
    # endpoints. Seed *both* ends, even a vanished flow, plus every new
    # reference. One walk over the new graph reaches all the old fragments
    # and every new bridge; the saved flow IDs also retire old memberships.
    references.update(row["reference_key"] for row in old)
    flow_ids = {row["flow_id"] for row in old if row["flow_id"] is not None}
    del old
    if source_ids:
        # The changed print need not itself carry a reference and may have
        # been withdrawn. Include the day markers it could have supported.
        flow_ids.update(row["flow_id"] for row in db.q_raw("""
            select distinct flow_id from event_observation_cache where case_id=? and effective
              and trade_time_utc is null and trade_time=date_trunc('day',trade_time)""", [case_id]))
    references, flow_ids = _closure(case_id, references, flow_ids)
    observations = db.q_raw("select * from event_observation_cache where case_id=? "
                            "and reference_key in (select unnest(?::varchar[])) order by source_id,record_no",
                            [case_id, sorted(references)]) if references else []
    _printed_hours(case_id, observations)
    events, memberships = resolve(observations)
    if flow_ids:
        affected = sorted(flow_ids)
        db.x("delete from resolved_events where case_id=? and event_id in (select event_id from event_members "
             "where case_id=? and flow_id in (select unnest(?::bigint[])))", [case_id, case_id, affected])
        db.x("delete from event_members where case_id=? and flow_id in (select unnest(?::bigint[]))", [case_id, affected])
    _write_projection(case_id, events, memberships)
    counts = db.q_raw("""select
        (select count(*) from source_effective_flows where case_id=$cid) observed,
        (select count(*) from resolved_events where case_id=$cid) events,
        (select count(*) from event_members where case_id=$cid and status='confirmed') confirmed,
        (select count(*) from event_members m where m.case_id=$cid and m.status='conflict'
           and exists(select 1 from event_observation_cache c where c.case_id=m.case_id and c.flow_id=m.flow_id and c.effective)) conflicted,
        (select count(*) from event_observation_cache where case_id=$cid) reference_count,
        (select count(*) from event_observation_cache where case_id=$cid and flow_id is null) unresolved,
        (select count(*) from (select flow_id from event_observation_cache where case_id=$cid and flow_id is not null
           group by flow_id having not bool_or(effective))) excluded""", {"cid": case_id})[0]
    totals = db.q_raw("select currency,sum(amount) amount from resolved_events where case_id=? group by currency order by currency", [case_id])
    result = {"policy": POLICY, "confirmed_events": counts["events"], "confirmed_entries": counts["confirmed"],
              "conflict_entries": counts["conflicted"], "unknown_entries": counts["observed"] - counts["confirmed"] - counts["conflicted"],
              "observed_entries": counts["observed"], "reference_observations": counts["reference_count"],
              "excluded_reference_entries": counts["excluded"], "unresolved_reference_observations": counts["unresolved"],
              "confirmed_amount_totals": [{"currency": row["currency"], "amount": format(row["amount"], ".2f")} for row in totals],
              "complete_event_total": False,
              "note": "仅明确作用域且双边唯一的来源声明可关联；未关联记录仍保留，已关联事件额不是全案经济事件总额。"}
    return _store_summary(case_id, result)


def stale_bank_projections(case_id=None):
    """The cases (or this one) whose stored event decisions need replay."""
    from . import bank_posting_pairs
    stale = db.q_raw("""select distinct s.case_id from import_sources s
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id
        left join event_state e on e.case_id=s.case_id
        where s.parser_version in (select unnest(?::varchar[])) and contains(r.details_json,?)
          and coalesce(json_extract_string(try_cast(e.summary_json as json),'$.policy'),'')<>? and (?::integer is null or s.case_id=?)""",
        [sorted(bank_posting_pairs.PROFILES), '"' + bank_posting_pairs.FIELD + '"', BANK_SUMMARY_POLICY, case_id, case_id])
    # Before v4 an overwritten veto or a retired link could leave a wrong
    # decision on disk. Use the normal case derivation and revision path.
    marks = db.q_raw("""select s.case_id,s.version,s.sources_json
        from event_projection_cache_state s where (?::integer is null or s.case_id=?)
          and (s.version=? or exists(select 1 from event_observation_cache c where c.case_id=s.case_id)
            or exists(select 1 from event_state e where e.case_id=s.case_id
                and json_extract_string(try_cast(e.summary_json as json),'$.policy')=?))""",
        [case_id, case_id, CACHE_VERSION, POLICY])
    facts = _projection_facts(row["case_id"] for row in marks if row["version"] == CACHE_VERSION)
    journals = _source_manifests(facts)
    cases = {row["case_id"] for row in stale}
    for row in marks:
        key = row["case_id"]
        try:
            saved = json.loads(row["sources_json"])
        except (ValueError, TypeError):
            saved = None
        if (row["version"] != CACHE_VERSION or not isinstance(saved, dict)
                or saved.get("projection") != facts[key] or saved.get("sources") != journals[key]):
            cases.add(key)

    # A missing marker is not a clean slate. Bank and delayed-bridge cases
    # deliberately do not use the incremental explicit-reference cache.
    from .services import trial_delayed_pair
    missing = db.q_raw("""with unmarked as materialized (
            select s.case_id,s.source_id from import_sources s
            join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id and b.active
            anti join event_projection_cache_state m on m.case_id=s.case_id
            where (?::integer is null or s.case_id=?) and s.parser_version in (select unnest(?::varchar[]))),
        existing as (
            select case_id from event_state union all select case_id from event_observation_cache
            union all select case_id from event_members union all select case_id from resolved_events)
        select e.case_id from existing e anti join event_projection_cache_state s using(case_id)
        where (?::integer is null or e.case_id=?)
        union
        select r.case_id from unmarked u join import_records r using(case_id,source_id)
        where r.disposition<>'removed' and contains(r.details_json,?)""",
        [case_id, case_id, sorted(PROFILES), case_id, case_id, '"' + DETAIL_FIELD + '"'])
    for row in missing:
        key = row["case_id"]
        if (key not in cases and not bank_posting_pairs.has_sources(key)
                and not trial_delayed_pair.has_sources(key) and not trial_delayed_pair.has_projection(key)):
            cases.add(key)
    # An earlier version let a word or zeros name an event; the cache still holds such a declaration. A rebuild leaves none.
    held = db.q_raw("""select distinct case_id,evidence from event_observation_cache
        where not regexp_matches(coalesce(json_extract_string(try_cast(evidence as json),'$.reference'),''),'[1-9]')
          and (?::integer is null or case_id=?)""", [case_id, case_id])
    for row in held:
        try:
            if _names_event(row["evidence"]):
                continue
        except (ValueError, TypeError):
            pass  # A malformed disposable record must not prevent opening the journal.
        cases.add(row["case_id"])
    return sorted(cases)


def ensure_bank_projection(only=None):
    """Refresh only stale derived bank decisions when an earlier draft opens (``case_derivation``), of the case ``only``
    inside its caller's transaction."""
    from . import analysis_snapshot
    if cases := stale_bank_projections(only):
        # One case per transaction: a startup stopped midway keeps the cases
        # already done (their policy mark commits with them).
        for case_id in cases:
            with db.case_headroom("bank_projection_policy", case_id), db.case_transaction(case_id):
                rebuild(case_id, force_full=True)
                analysis_snapshot.invalidate(case_id)
        if only is None:
            with db._lock:
                db.con().execute("checkpoint")


def summary(case_id):
    rows = db.q_raw("select summary_json from event_state where case_id=?", [case_id])
    return json.loads(rows[0]["summary_json"]) if rows else None


def members(case_id, flow_ids=None):
    if flow_ids is not None and not flow_ids:
        return []
    if flow_ids is not None:
        flow_ids = list(dict.fromkeys(map(str, flow_ids)))
        if len(flow_ids) > 4096:
            result = []
            for offset in range(0, len(flow_ids), 4096):
                result.extend(members(case_id, flow_ids[offset:offset + 4096]))
            return sorted(result, key=lambda row: int(row["flow_id"]))
    clause = "" if flow_ids is None else " and flow_id in (" + ",".join("?" for _ in flow_ids) + ")"
    rows = db.q_raw("select flow_id,event_id,status,reason from event_members where case_id=?" + clause + " order by flow_id",
                    [case_id, *(flow_ids or [])])
    return [{**row, "flow_id": str(row["flow_id"])} for row in rows]


def _voucher_candidates(case_id, flow_id, limit):
    """An explicitly typed voucher can find peers in its own source region."""
    return db.q_raw(r"""with keys as (
        select r.source_id, r.member_path,
            json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.header_scope') region,
            json_extract_string(cell,'$.column_index') column_no,
            regexp_replace(json_extract_string(cell,'$.raw'),'^[\s\p{Zs}]+|[\s\p{Zs}]+$','','g') voucher
        from flow_sources fs join import_records r
          on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join evidence_sources active on active.case_id=r.case_id and active.source_id=r.source_id and active.active
        cross join unnest(try_cast(json_extract_string(r.details_json,'$.source_field_evidence') as json[])) e(cell)
        where fs.case_id=? and fs.flow_id=? and r.disposition in ('imported','duplicate')
          and json_extract_string(cell,'$.role')='independent_voucher_reference'
    )
    select distinct f.id
    from keys k join import_records r on r.case_id=? and r.source_id=k.source_id and r.member_path=k.member_path
    join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
    join effective_visible_flows f on f.case_id=fs.case_id and f.id=fs.flow_id
    cross join unnest(try_cast(json_extract_string(r.details_json,'$.source_field_evidence') as json[])) e(cell)
    where r.disposition in ('imported','duplicate') and f.id<>? and k.region is not null and k.region<>''
      and regexp_matches(k.voucher,'[\p{L}\p{N}]') and lower(k.voucher) not in ('0','null','none','nan','n/a') and k.voucher<>'\N'
      and json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.header_scope')=k.region
      and json_extract_string(cell,'$.role')='independent_voucher_reference'
      and json_extract_string(cell,'$.column_index')=k.column_no
      and regexp_replace(json_extract_string(cell,'$.raw'),'^[\s\p{Zs}]+|[\s\p{Zs}]+$','','g')=k.voucher
    order by f.id limit ?""", [case_id, flow_id, case_id, flow_id, limit])


def review_pair(case_id, anchor, *, limit=64):
    """Read current event proof or bounded competitors for one observation.

    Include registered peers even when their amounts or times disagree. A
    same-time mirror without registered proof only explains an open question.
    """
    from .services import trial_delayed_pair

    seed = members(case_id, [anchor["id"]])
    member = seed[0] if seed else {}
    if member.get("status") == "confirmed":
        from . import bank_posting_pairs

        rows = db.q_raw("""select m.flow_id,f.self_account from event_members m
            join resolved_events e on e.case_id=m.case_id and e.event_id=m.event_id
            join effective_flows f on f.case_id=m.case_id and f.id=m.flow_id
            where m.case_id=? and m.event_id=? and m.status='confirmed'
              and json_extract_string(e.evidence_json,'$.policy') in (?,?,?,?,?)
              and f.self_account in (e.payer_account,e.payee_account) order by m.flow_id""",
            [case_id, member["event_id"], POLICY, bank_posting_pairs.POLICY, trial_delayed_pair.POLICY,
             trial_delayed_pair.SEPARATE_POLICY, trial_delayed_pair.DECISION_POLICY])
        if len({row["self_account"] for row in rows}) == 2:
            result = {"status": "confirmed", "reason": member["reason"],
                    "candidate_ids": [str(row["flow_id"]) for row in rows[:limit]],
                    "more": len(rows) > limit}
            if member["reason"] == trial_delayed_pair.REASON:
                result["proof"] = trial_delayed_pair.review_proof(case_id, anchor["id"])
                if result["proof"] is None:
                    return {"status": "unknown", "reason": "settlement_bridge_original_unavailable",
                            "candidate_ids": [fid for fid in result["candidate_ids"] if fid != str(anchor["id"])],
                            "more": result["more"]}
            return result
    stamp = transaction_time.clock(anchor)
    clock_column = "trade_time_utc" if transaction_time.basis(anchor) == "utc" else "trade_time"
    possible = db.q_raw(f"""with seed as (
            select * from effective_visible_flows where case_id=? and id=?
        ), candidates as (
            select c.flow_id from event_observation_cache c join event_observation_cache a
              on c.case_id=a.case_id and c.reference_key=a.reference_key
              join seed on seed.case_id=a.case_id and seed.id=a.flow_id
            union
            select m.flow_id from event_members m join event_members a
              on m.case_id=a.case_id and m.pending_group=a.pending_group
              join seed on seed.case_id=a.case_id and seed.id=a.flow_id
            union
            select f.id from effective_visible_flows f join seed s on f.case_id=s.case_id
              and f.payer_account=s.payer_account and f.payee_account=s.payee_account
              and f.self_account<>s.self_account and f.currency=s.currency and f.amount=s.amount
              and (f.trade_time_utc is null)=(s.trade_time_utc is null)
              and f.{clock_column}=?
              and s.self_account in (s.payer_account,s.payee_account)
              and f.self_account in (s.payer_account,s.payee_account)
        )
        select f.id from candidates c join effective_visible_flows f on f.id=c.flow_id
        where f.case_id=? and f.id<>? order by f.id limit ?""",
        [case_id, anchor["id"], stamp, case_id, anchor["id"], limit + 1])
    vouchers = {str(row["id"]) for row in _voucher_candidates(case_id, anchor["id"], limit + 1)}
    ids = list(dict.fromkeys([*(str(row["id"]) for row in possible), *sorted(vouchers, key=int)]))
    reason = member.get("reason") or ("voucher_candidate_only" if vouchers else "no_scoped_event_proof")
    if reason in {"conflicting_event_facts", "time_basis_incomparable"}:
        late, more_late = trial_delayed_pair.opposite_candidates(case_id, anchor, limit)
        if late:
            reason = trial_delayed_pair.MISSING_CORRESPONDENCE
    elif reason.startswith("settlement_bridge_"):
        late, more_late = trial_delayed_pair.opposite_candidates(case_id, anchor, limit, ids)
    else:
        late, more_late = [], False
    ids.extend(key for key in late if key not in ids)
    more = more_late or len(ids) > limit
    return {"status": "conflict" if member.get("status") == "conflict" else "unknown",
            "reason": reason,
            "candidate_ids": ids[:limit], "voucher_candidate_ids": [key for key in ids[:limit] if key in vouchers],
            "more": more}


def decorate_edges(case_id, edges):
    """Attach selected confirmed-event totals beside unchanged observations.

    A selected member may refer to a confirmed event whose opposite ledger is
    outside the canvas. That event counts once on its directed edge; unrelated
    events and unknown amounts never enter the selected event totals.
    """
    selected = set()
    for edge in edges:
        edge.pop("event_summary", None)
        selected.update(map(str, edge.get("ids", [])))
    entries = edge_entries(case_id, selected)
    if entries is not None:
        for edge in edges:
            decorate_edge(edge, entries)
    return edges


def edge_entries(case_id, flow_ids):
    """What decorate_edge reads of these records, keyed by ID as text; None where the case has no event state."""
    ids, by_id = list(flow_ids), {}
    if not ids or not db.q_raw("select 1 from event_state where case_id=?", [case_id]):
        return None
    for offset in range(0, len(ids), 4096):
        batch = ids[offset:offset + 4096]
        rows = db.q_raw("""select f.id,m.status,e.event_id,e.payer_account,e.payee_account,e.currency,e.amount
            from flows f left join event_members m on m.case_id=f.case_id and m.flow_id=f.id
            left join resolved_events e on e.case_id=m.case_id and e.event_id=m.event_id
            where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, batch])
        by_id.update((str(row["id"]), row) for row in rows)
    return by_id


def decorate_edge(edge, entries):
    """One edge's confirmed-event totals, from its records in ``entries`` (edge_entries)."""
    rows = [entries[flow_id] for flow_id in set(map(str, edge.get("ids", []))) if flow_id in entries]
    if not any(row["status"] is not None for row in rows):
        return
    events, confirmed, conflicted = {}, 0, 0
    for row in rows:
        if (row["status"] == "confirmed" and row["event_id"] is not None
                and (row["payer_account"], row["payee_account"]) == (edge["source"], edge["target"])):
            events[row["event_id"]] = row
            confirmed += 1
        elif row["status"] == "conflict":
            conflicted += 1
    totals = defaultdict(lambda: Decimal(0))
    with localcontext() as context:
        context.prec = 50
        for event in events.values():
            totals[event["currency"]] += event["amount"]
    edge["event_summary"] = {"confirmed_events": len(events), "confirmed_entries": confirmed,
        "conflict_entries": conflicted, "unknown_entries": len(rows) - confirmed - conflicted,
        "confirmed_amount_totals": [{"currency": currency, "amount": format(amount, ".2f")}
                                    for currency, amount in sorted(totals.items())]}


def ledger_metadata(case_id, flow_ids):
    """Explicit ledger fields, completed by what the balance chain proves.

    A declared balance kind or posting order stays as declared, and retained
    declarations that disagree stay a conflict. Where a source declares none,
    a closed balance chain (balance_chain) supplies the post-transaction book
    balance and a posting order comparable only within its closed segment,
    unless a registered description of that ledger names another balance.
    Every chained flow carries ``chain_break`` for its link to its predecessor.
    """
    from . import balance_chain

    if not flow_ids:
        return {}
    with db.read_lock():
        result = _explicit_metadata(case_id, flow_ids)
        evidence = balance_chain.ledger_evidence(case_id, flow_ids)
    for flow_id, chain in evidence.items():
        declared = result.get(flow_id)
        if declared is None or declared.get("undeclared"):
            # No source declares anything here: the chain's reading replaces
            # the placeholder, with no conflict left over.
            result[flow_id] = {**chain, "source_ids": sorted({*(declared or {}).get("source_ids", ()), *chain["source_ids"]})}
            continue
        declared["chain_break"] = chain["chain_break"]
        if declared.get("conflict"):
            continue
        if chain["balance_kind"] == "post_book" and declared["balance_kind"] != "post_book":
            declared.update(balance_kind="post_book", basis=balance_chain.BASIS)
        if not declared["posting_order"] and chain["posting_order"]:
            declared.update(posting_order=chain["posting_order"], order_scopes=chain["order_scopes"],
                            order_basis=balance_chain.BASIS)
        declared["source_ids"] = sorted({*declared["source_ids"], *chain["source_ids"]})
    return result


# The keys of this many records cost the engine little more than those of a few thousand.
LINK_PAGE = 131_072


def _explicit_metadata(case_id, flow_ids):
    """Return explicit fields only when every retained declaration agrees.

    A sequence is local to its source, member, header region, currency and own
    ledger. The opaque scopes only authorize comparison; their lexical order
    has no meaning. Replays preserve common scopes without adding authority.
    A flow none of whose sources declares anything is marked ``undeclared``.
    """
    if len(flow_ids) > LINK_PAGE:
        # In import order each page reads one stretch of a source's journal, not records from all over it.
        flow_ids, result = sorted(flow_ids, key=int), {}
        for offset in range(0, len(flow_ids), LINK_PAGE):
            result.update(_explicit_metadata(case_id, flow_ids[offset:offset + LINK_PAGE]))
        return result
    profiles, values = sorted(PROFILES), defaultdict(list)
    # Even an empty list of matched registrations can make the planner
    # hash the whole journal, including its JSON. Resolve the keys first,
    # then read just those record numbers within each source.
    from .source_ledger import settled_flows_sql
    marks = "select unnest(?::bigint[])"
    query = f"""
        select fs.case_id,fs.source_id,fs.source_row,fs.flow_id,
               coalesce(o.entity_id,f.self_account) own_account,f.currency
        from flow_sources fs
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id and b.active
        join (select case_id,id,self_account,currency from {settled_flows_sql(case_id, every=True)} where case_id=? and id in ({marks})) f
          on f.case_id=fs.case_id and f.id=fs.flow_id
        left join (select case_id,flow_id,entity_id from resolved_endpoints
                   where case_id=? and role='self' and flow_id in ({marks})) o
          on o.case_id=f.case_id and o.flow_id=f.id
        where fs.case_id=? and fs.flow_id in ({marks})
          and s.parser_version in ({','.join('?' for _ in profiles)})"""
    sources = defaultdict(dict)
    for link in db.q_raw(query, [case_id, list(map(int, flow_ids))] * 3 + profiles):
        sources[link["source_id"]][link["source_row"]] = link
    for source, links in sources.items():
        # A flow can have several registrations. source_row here is the
        # journal's record_no, not the row within a member of an archive.
        numbers = sorted(links)
        for offset in range(0, len(numbers), 4096):
            page = numbers[offset:offset + 4096]
            records = db.q_raw(f"""select record_no,member_path,
                    json_extract_string(details_json,'$.{LEDGER_FIELD}') evidence
                from import_records where case_id=? and source_id=?
                  and record_no between ?::bigint and ?::bigint
                  and record_no in (select unnest(?::bigint[]))""", [case_id, source, page[0], page[-1], page])
            for record in records:
                row = links[record["record_no"]]
                evidence = validate_ledger(record["evidence"]) if record["evidence"] else None
                scope = None
                if evidence:
                    region = evidence.pop("posting_scope")
                    if region and row["own_account"]:
                        scope = hashlib.sha256(_json([source, record["member_path"], region,
                                                     row["own_account"], row["currency"]]).encode()).hexdigest()
                values[str(row["flow_id"])].append((source, evidence, scope))
    result = {}
    for flow_id, declarations in values.items():
        evidence = {_json(value) for _, value, _ in declarations}
        if len(evidence) == 1 and declarations[0][1] is not None:
            result[flow_id] = {**declarations[0][1],
                "source_ids": sorted({source for source, _, _ in declarations}),
                "order_scopes": sorted({scope for _, _, scope in declarations if scope})}
        else:
            result[flow_id] = {"policy": LEDGER_POLICY, "balance_kind": "unknown", "posting_order": "",
                               "source_ids": [], "order_scopes": [], "conflict": True,
                               **({"undeclared": True} if all(value is None for _, value, _ in declarations) else {})}
    return result
