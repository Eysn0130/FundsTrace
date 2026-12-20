"""Versioned source events, separate from observations and balances.

The explicit reference contract below and the separately registered bank
posting-pair contract authorize projections. An ordinary transaction/voucher
number alone is not an event key. Neither contract authenticates a statement.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, localcontext
import hashlib
import json
import re
import unicodedata

from . import db, transaction_time
from .table_import import MAX_COLUMNS, ORDER_KEY, ORDER_READING, POSTING_ORDER_PROFILES, TRIAL_MEMBER_ARCHIVE_PROFILE

POLICY = "scoped-event-reference-v1"
BANK_SUMMARY_POLICY = "scoped-source-postings-v5"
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
CACHE_VERSION = "event-observation-cache-v3"
_CACHE_COLUMNS = ("case_id", "source_id", "record_no", "reference_key", "flow_id", "effective",
                  "payer_account", "payee_account", "self_account", "currency", "amount", "trade_time",
                  "source_typed", "typed_accounts", "evidence", "trade_time_utc")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _text(value):
    return (isinstance(value, str) and bool(value) and value == value.strip()
            and len(value) <= _MAX_FIELD and value.casefold() not in {"null", "none", "nan", "n/a"}
            and any(char.isalnum() for char in value)
            and not any(unicodedata.category(char) in {"Cc", "Cf"} for char in value))


def parse_fields(headers, cells, *, accepted, posting_scope=None, order_only=False, physical_order=True):
    """Read only exact source declarations, never infer from generic fields.

    Incomplete or duplicate reference headers confer no event authority. A
    complete declaration on an unresolved financial row is retained so it can
    invalidate a formerly compatible event instead of silently disappearing.
    """
    result = {}
    if not order_only and all(headers.count(header) == 1 for header in HEADERS.values()):
        values = {key: cells[headers.index(header)] for key, header in HEADERS.items()}
        if all(_text(value) for value in values.values()):
            result[DETAIL_FIELD] = _json({"policy": POLICY, **values})
    if not accepted:
        return result
    # The explicit declaration only; ledger_metadata adds what a closed balance
    # chain proves for ordinary running balances, without rewriting this field.
    balance_kind = ("post_book" if not order_only and sum(header in POST_BALANCE_HEADERS for header in headers) == 1
                    else "unknown")
    positions = []
    if type(posting_scope) is int and 0 < posting_scope <= 10 ** 38 - 1:
        for column, name in enumerate(headers, 1):
            if name == "记账顺序号":
                raw = cells[column - 1]
                positions.append([column, raw if _order_number(raw) else ""])
    # The original event reader and v1 ordinary tables accepted only
    # a single unpadded sequence declaration. Keep frozen requests exact.
    if not physical_order and (len(positions) != 1 or positions[0][1].startswith("0")):
        positions = []
    numbers = {_order_number(raw) for _, raw in positions if raw}
    if balance_kind != "unknown" or numbers:
        # A repeated heading is several physical columns. Preserve their
        # locations even on rows where only one of them carries a number.
        order = str(next(iter(numbers))) if len(numbers) == 1 else ""
        details = {"policy": LEDGER_POLICY, "balance_kind": balance_kind,
                   "posting_order": order, "posting_scope": str(posting_scope) if numbers else ""}
        if numbers and (len(positions) > 1 or positions[0][1] != order):
            details["posting_cells"] = positions
        result[LEDGER_FIELD] = _json(details)
    return result


# Physical column index and up to 38 digits for each cell, plus the existing fields.
MAX_LEDGER_BYTES = 512 + 48 * MAX_COLUMNS


def _order_number(value):
    return int(value) if isinstance(value, str) and re.fullmatch(r"[0-9]{1,38}", value) else 0


def posting_numbers(note):
    """Independent number streams in one table area. Single columns include old registrations."""
    cells = note.get("posting_cells", ())
    if len(cells) > 1:
        return {column: int(raw) for column, raw in cells if raw}
    return {0: int(note["posting_order"])} if note["posting_order"] else {}


def scoped_orders(note):
    if "scoped_orders" in note:
        return note["scoped_orders"]
    return {scope: int(note["posting_order"]) for scope in note.get("order_scopes", ())}


def common_order(notes, *, consecutive=False):
    """Return positions only when a whole scope orders the rows and all copies agree."""
    if not notes:
        return None
    if any(note.get("conflict") or note.get("disputed_books") for note in notes):
        return None
    ranks = [scoped_orders(note) for note in notes]
    common = set.intersection(*(set(row) for row in ranks))
    if not common:
        return None
    # One complete declaration must place the tie. Every other copy,
    # including a partial one, must agree on all comparisons it makes.
    scope = next(iter(common))
    order = sorted(range(len(notes)), key=lambda i: ranks[i][scope])
    previous = {}
    for i in order:
        for key, value in ranks[i].items():
            if key in previous and previous[key] >= value:
                return None
            previous[key] = value
    if consecutive and any(ranks[order[-1]][key] - ranks[order[0]][key] != len(notes) - 1 for key in common):
        return None
    return order


def validate_reference(value):
    if not isinstance(value, str) or len(value.encode()) > 2048:
        raise ValueError("invalid event reference evidence")
    data = json.loads(value)
    if (not isinstance(data, dict) or set(data) != {"policy", *HEADERS}
            or data.get("policy") != POLICY or not all(_text(data.get(key)) for key in HEADERS)):
        raise ValueError("invalid scoped event reference")
    return data


def validate_ledger(value):
    if not isinstance(value, str) or len(value.encode()) > MAX_LEDGER_BYTES:
        raise ValueError("invalid ledger evidence")
    data = json.loads(value)
    if (not isinstance(data, dict) or set(data) - {"posting_cells"} != {"policy", "balance_kind", "posting_order", "posting_scope"}
            or data.get("policy") != LEDGER_POLICY or data.get("balance_kind") not in {"unknown", "post_book"}
            or not isinstance(data.get("posting_order"), str) or not isinstance(data.get("posting_scope"), str)):
        raise ValueError("invalid explicit ledger fields")
    if "posting_cells" not in data and len(value.encode()) > 512:
        raise ValueError("invalid ledger evidence")
    if "posting_cells" in data:
        cells = data["posting_cells"]
        if (not isinstance(cells, list) or not 1 <= len(cells) <= MAX_COLUMNS
                or any(not isinstance(pair, list) or len(pair) != 2 or type(pair[0]) is not int
                       or not 1 <= pair[0] <= MAX_COLUMNS or pair[1] != "" and not _order_number(pair[1])
                       for pair in cells)
                or any(a[0] >= b[0] for a, b in zip(cells, cells[1:]))):
            raise ValueError("invalid posting columns")
        numbers = {int(raw) for _, raw in cells if raw}
        if not numbers or data["posting_order"] != (str(next(iter(numbers))) if len(numbers) == 1 else ""):
            raise ValueError("inconsistent posting columns")
    if (bool(data["posting_order"] or data.get("posting_cells")) != bool(data["posting_scope"])
            or any(v and not re.fullmatch(r"[1-9][0-9]{0,37}", v)
                   for v in (data["posting_order"], data["posting_scope"]))):
        raise ValueError("invalid posting scope")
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
        reason = ""
        for row in rows:
            flow_id = row.get("flow_id")
            if flow_id is None or not row.get("effective"):
                reason = "unresolved_or_excluded_observation"
                continue
            flow_id = str(flow_id)
            facts = tuple(row.get(field) for field in ("payer_account", "payee_account", "currency", "amount", "trade_time"))
            if row.get("trade_time_utc") is not None:
                facts = (*facts[:4], ("utc", transaction_time.clock(row)))
            own = row.get("self_account")
            if (not all(facts) or facts[0] == facts[1] or not isinstance(facts[3], Decimal)
                    or facts[3] <= 0 or own not in facts[:2] or not row.get("typed_accounts")):
                reason = "incomplete_ledger_identity"
            if len(flow_keys[flow_id]) != 1:
                reason = "conflicting_reference_declarations"
            previous = unique.get(flow_id)
            if previous is not None and previous != (facts, own):
                reason = "conflicting_observation_facts"
            unique[flow_id] = facts, own
        if not reason and len(unique) == 2:
            values = list(unique.values())
            facts, own = values[0]
            other = values[1][0]
            if facts[:4] == other[:4] and isinstance(facts[4], tuple) != isinstance(other[4], tuple):
                reason = "time_basis_incomparable"
            elif facts != other:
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


def _observations(case_id, source_ids=None):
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
          and contains(r.details_json, '"{DETAIL_FIELD}"') limit 1""", params)
    if not present:
        return []
    # Only the two explicit-contract profiles can supply event declarations.
    # All other bank fields remain ordinary observations, without JSON replay.
    query = f"""select r.source_id,r.record_no,fs.flow_id, f.id is not null effective,
        f.payer_account,f.payee_account,f.self_account,f.currency,f.amount,f.trade_time,f.trade_time_utc,
        (select count(*)=3 and bool_and(ep.state='resolved' and entity.kind in ('account','subaccount') and entity.bank<>'')
         from resolved_endpoints ep join resolution_entities entity on entity.case_id=ep.case_id and entity.entity_id=ep.entity_id
         where ep.case_id=fs.case_id and ep.flow_id=fs.flow_id) scoped_accounts,
        json_extract_string(r.details_json,'$.{DETAIL_FIELD}') evidence,
        json_extract_string(r.details_json,'$.resolution_evidence') identity_evidence
        from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join evidence_sources b on b.case_id=r.case_id and b.source_id=r.source_id and b.active
        left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        left join effective_flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        where r.case_id=? and s.parser_version in ({placeholders}) and r.disposition<>'removed'{selected}
          and json_extract_string(r.details_json,'$.{DETAIL_FIELD}') is not null
        order by r.source_id,r.record_no"""
    rows = db.q_raw(query, params)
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
    rows = db.q_raw(f"""select fs.flow_id,json_extract_string(r.details_json,'$.{DETAIL_FIELD}') evidence
        from flow_sources fs
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join evidence_sources b on b.case_id=fs.case_id and b.source_id=fs.source_id and b.active
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))
          and s.parser_version in ({",".join("?" for _ in profiles)}) and r.disposition<>'removed'
          and contains(r.details_json, '"{DETAIL_FIELD}"')""", [case_id, sorted(flow_ids), *profiles])
    for row in rows:
        try:
            evidence = validate_reference(row["evidence"])
        except (ValueError, TypeError):
            continue
        found[row["flow_id"]][tuple(evidence[key] for key in ("issuer", "channel", "business_scope"))].add(evidence["reference"])
    return found


def _independent_mirrors(case_id, affected, decisions):
    """Reproject the original answers onto the split books. No rule search at startup."""
    from . import mirror_pairs
    if not decisions:
        return [], []
    # A split changes neither source admission nor original amounts.
    # Use the narrow keys of the original observations (including
    # rebound sources) and their current classes. Source admission cannot
    # change on a split. Only a matched cancellation can suppress an
    # otherwise financial posting; avoid planning that join for every case.
    classes = mirror_pairs._Classes(case_id)
    members = {member for answer in decisions.values() for flow in answer["sides"] for member in classes.of(flow)}
    keys = {r["id"]: r for r in db.q_raw("""
        select * from retiring_ledger_keys(?,?) where id in (select unnest(?::bigint[]))""",
        [case_id, sorted(members), sorted(members)])}
    cancelled = db.q_raw("""select 1 from import_records where case_id=? and disposition='cancelled'
                            and reason_code='matched_cancellation' limit 1""", [case_id])
    if cancelled:
        active = db.q_raw(f"""select id from {db.case_source_flows(case_id)}
                              where id in (select unnest(?::bigint[]))""", [sorted(keys)])
        keys = {r["id"]: keys[r["id"]] for r in active}
    rows = {}
    for row in db.q_raw(f"""
            select f.id,f.amount,f.currency,f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
                f.payer_account raw_payer_account,f.payee_account raw_payee_account,
                f.amount>0 and f.currency in {mirror_pairs._CURRENCIES_SQL} and f.trade_time is not null valid,
                exists(select 1 from event_members e where e.case_id=f.case_id and e.flow_id=f.id
                       and e.status='confirmed') confirmed
            from flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))""",
            [case_id, sorted(keys)]):
        row.update(keys[row["id"]])
        payer, payee = row["payer_account"], row["payee_account"]
        row["shaped"] = bool(row["valid"] and payer and payee and payer != payee
                             and row["self_account"] in (payer, payee))
        row["basis"] = "utc" if row["trade_time_utc"] is not None else "unqualified"
        rows[row["id"]] = row
    facts = {pair: fact for pair, fact in mirror_pairs.pair_facts(case_id, decisions, rows).items()
             if pair <= rows.keys() and all(set(classes.of(flow)) <= rows.keys() for flow in pair)}
    facts, rows, decisions = mirror_pairs._onto_representatives(case_id, facts, rows, decisions, classes)
    changed = {classes.rep(flow) for flow in affected}
    facts = {pair: fact for pair, fact in facts.items() if not changed.isdisjoint(pair)
             and decisions[fact[1]]["actor"] == "user"}
    groups, judged, _, _ = mirror_pairs._judged_pairs(case_id, classes, facts, rows, decisions)
    return groups, mirror_pairs._keeping(judged, classes)


def retire_ledger_folds(case_id, *, recheck_mirrors=False):
    """Detach dependent representatives without running the case-wide
    comparison on the startup connection. Keep the original judgments.
    The worker replays the split books before publishing new identities.
    """
    # Only an endpoint previously translated from another member or
    # supplied by a folded posting changes on the split. A payment on the
    # surviving key can have its own, independent two-sided proof.
    from . import mirror_pairs
    decisions = mirror_pairs._decisions(case_id)
    originals = sorted({flow for item in decisions.values() for flow in item["sides"]})
    affected = {row["id"] for row in db.q_raw("""
        with displaced as (select member from ledger_identities where case_id=$cid)
        select id from retiring_ledger_keys($cid,$originals) k where
            k.self_account in (select member from displaced)
            or k.payer_account in (select member from displaced)
            or k.payee_account in (select member from displaced)
            or k.id in (select flow_id from ledger_leg_folds where case_id=$cid and held is null)""",
        {"cid": case_id, "originals": originals})}
    # A same-side class can include a second, independently judged
    # equivalence. Replay that reader only for overlapping classes. Pure
    # ledger copies can be detached directly.
    removed = db.q_raw("""delete from same_side_folds where case_id=? and kept_id in (
            select s.kept_id from same_side_folds s join ledger_leg_folds l
              on l.case_id=s.case_id and l.flow_id=s.flow_id
            where s.case_id=? and l.held is null) returning flow_id""", [case_id, case_id])
    affected.update(row["flow_id"] for row in removed)
    ids = sorted(affected)
    if ids and db.q_raw("""select 1 from event_members where case_id=? and flow_id in
            (select unnest(?::bigint[])) limit 1""", [case_id, ids]):
        _rebuild_events(case_id, force_full=True)
    if removed and db.q_raw("""select 1 from same_side_group_members where case_id=?
            and flow_id in (select unnest(?::bigint[])) limit 1""", [case_id, [r["flow_id"] for r in removed]]):
        from . import same_side_pairs
        same_side_pairs.rebuild(case_id)
    if recheck_mirrors:
        # Retire obsolete automatic proofs before the first read. Reapply
        # only independent user answers here. Complete competition belongs
        # on the per-case worker, even when no identities were joined.
        mirror_pairs.defer_rebuild(case_id)
        affected.update(originals)
    if not affected:
        return
    # Touching a displaced number does not necessarily depend on its alias.
    # Recheck after the same-side split, before retiring the rest as whole pairs.
    restored, pairs = _independent_mirrors(case_id, affected, decisions)
    affected.update(flow for a, b, _ in pairs for flow in (a, b))
    affected.update(flow for group in restored for flow in group["members"])
    ids = sorted(affected)
    db.x("""delete from mirror_pairs where case_id=$cid and
          (flow_id in (select unnest($ids::bigint[])) or peer_id in (select unnest($ids::bigint[])))""",
         {"cid": case_id, "ids": ids})
    groups = [row["group_key"] for row in db.q_raw("""select distinct group_key from mirror_group_members
        where case_id=? and flow_id in (select unnest(?::bigint[]))""", [case_id, ids])]
    if groups:
        for table in ("mirror_group_members", "mirror_groups"):
            db.x(f"delete from {table} where case_id=? and group_key in (select unnest(?::varchar[]))",
                 [case_id, groups])
    mirror_pairs._insert_groups(case_id, restored)
    mirror_pairs._insert_pairs(case_id, pairs)


def rebuild(case_id, *, changed_sources=None, force_full=False, pair_decision=None, ledgers_read=False):
    """Maintain events, then same-side and two-ledger mirror folds, in the caller's transaction.

    Mirror pairs depend on the final event membership (confirmed and conflict
    members never fold), so they are recomputed after every return path.
    ``ledgers_read``: the caller is ``account_identity``, deriving the case
    again under the identities it has just read.
    """
    from . import account_identity, account_keys, mirror_pairs, same_side_pairs
    # Spellings of one account number are one account (F15) for every reader below.
    account_keys.refresh(case_id)
    # Which keys are one ledger is read from the whole case after this transaction, which it cannot
    # fail: until then no identity stands and everything below counts each record as written. An
    # answer about a pair changes no record, and the identities stand through it.
    if not ledgers_read and pair_decision is None:
        account_identity.read_later(case_id)
    result = _rebuild_events(case_id, changed_sources=changed_sources, force_full=force_full,
                             pair_decision=pair_decision)
    # Same-side folds read event membership and come before the two-ledger
    # rule, which pairs one record of each same-side payment.
    same_side_pairs.rebuild(case_id)
    mirror_pairs.rebuild(case_id)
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
    if pair_decision is not None:
        return _full_rebuild(case_id, pair_decision=pair_decision)
    # A new or withdrawn competing posting can invalidate a bank reference
    # outside an explicit-reference cache closure. Reassess that policy fully.
    if (bank_posting_pairs.has_sources(case_id) or trial_delayed_pair.has_sources(case_id)
            or trial_delayed_pair.has_projection(case_id)):
        return _full_rebuild(case_id)
    if (not force_full and isinstance(changed_sources, (list, tuple, set, frozenset))
            and all(isinstance(source, str) and source for source in changed_sources)
            and _cache_usable(case_id, set(changed_sources))):
        return _incremental(case_id, sorted(set(changed_sources)))
    return _full_rebuild(case_id)


def _full_rebuild(case_id, *, pair_decision=None):
    observations = _observations(case_id)
    cacheable = all(all(key in row for key in ("source_id", "record_no", "source_typed")) for row in observations)
    _replace_cache(case_id, observations if cacheable else None)
    # Without a registered contract there is no event projection to maintain.
    from . import bank_posting_pairs
    from .services import trial_delayed_pair, trial_pair_decision
    bank_sources = bank_posting_pairs.has_sources(case_id)
    bridge_sources = trial_delayed_pair.has_sources(case_id, trial_delayed_pair.DELAYED_ROLES)
    if not observations and not bank_sources and not bridge_sources and not db.q_raw("select 1 from event_state where case_id=?", [case_id]):
        return None
    restrictions = trial_delayed_pair.same_instant_counterevidence(case_id) if observations else ()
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
    clause = "" if source_ids is None else " and source_id in (select unnest(?::varchar[]))"
    db.x("delete from event_observation_cache where case_id=?" + clause,
         [case_id, *([] if source_ids is None else [source_ids])])
    if observations is None:
        db.x("delete from event_projection_cache_state where case_id=?", [case_id])
        return
    from .evidence_resolution import _insert_projection
    def values():
        for row in observations:
            evidence = _json(validate_reference(row["evidence"]))
            data = {**row, "case_id": case_id, "evidence": evidence,
                    "reference_key": hashlib.sha256(evidence.encode()).hexdigest()}
            # Nullable integer columns otherwise become pandas float64 before
            # the database sees them, losing odd BIGINT IDs above 2**53.
            data["flow_id"] = str(row["flow_id"]) if row["flow_id"] is not None else None
            yield [data.get(key) for key in _CACHE_COLUMNS]
    _insert_projection("event_observation_cache", list(_CACHE_COLUMNS), values())
    db.x("insert into event_projection_cache_state(case_id,version,sources_json) values (?,?,?) "
         "on conflict(case_id) do update set version=excluded.version,sources_json=excluded.sources_json",
         [case_id, CACHE_VERSION, _json(_source_manifest(case_id))])


def _source_manifest(case_id):
    # Registered originals are immutable; removal/activation and profile
    # upgrades are the permitted source changes. A missing caller hint for
    # any such change must never silently leave its declarations unobserved.
    return {row["source_id"]: [row["parser_version"], row["sha256"], row["active"]]
            for row in db.q_raw("select s.source_id,s.parser_version,s.sha256,coalesce(b.active,false) active "
                                "from import_sources s left join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id "
                                "where s.case_id=?", [case_id])}


def _cache_usable(case_id, changed_sources):
    state = db.q_raw("select version,sources_json from event_projection_cache_state where case_id=?", [case_id])
    if not state or state[0]["version"] != CACHE_VERSION:
        return False
    try:
        previous_sources = json.loads(state[0]["sources_json"])
        if not isinstance(previous_sources, dict):
            return False
    except (ValueError, TypeError):
        return False
    current_sources = _source_manifest(case_id)
    changed = {source for source in previous_sources.keys() | current_sources.keys()
               if previous_sources.get(source) != current_sources.get(source)}
    if not changed <= changed_sources:
        return False
    previous = summary(case_id)
    count = db.q_raw("select count(*) n from event_observation_cache where case_id=?", [case_id])[0]["n"]
    return count == (previous["reference_observations"] if previous else 0)


def _closure(case_id, references=(), flow_ids=()):
    rows = db.q_raw("""with recursive refs(reference_key) as (
        select unnest(?::varchar[])
        union
        select reference_key from event_observation_cache where case_id=? and flow_id in (select unnest(?::bigint[]))
        union
        select other.reference_key from refs
        join event_observation_cache linked on linked.case_id=? and linked.reference_key=refs.reference_key
        join event_observation_cache other on other.case_id=linked.case_id and other.flow_id=linked.flow_id
    ) select distinct reference_key,flow_id from event_observation_cache
        where case_id=? and reference_key in (select reference_key from refs)""",
        [list(references), case_id, list(flow_ids), case_id, case_id])
    return ({*references, *(row["reference_key"] for row in rows)},
            {*flow_ids, *(row["flow_id"] for row in rows if row["flow_id"] is not None)})


def _cache_inputs_stable(case_id):
    # Identity revisions also count new observations. Compare actual cached
    # endpoints/types instead, so an unrelated append does not force replay.
    profiles = ",".join("?" for _ in PROFILES)
    changed = db.q_raw(f"""select 1 from event_observation_cache c
        left join effective_flows f on f.case_id=c.case_id and f.id=c.flow_id
        left join flow_sources fs on fs.case_id=c.case_id and fs.source_id=c.source_id and fs.source_row=c.record_no
        left join import_records r on r.case_id=c.case_id and r.source_id=c.source_id and r.record_no=c.record_no
        left join import_sources s on s.case_id=c.case_id and s.source_id=c.source_id
        left join evidence_sources b on b.case_id=c.case_id and b.source_id=c.source_id
        where c.case_id=? and (
            r.record_no is null or r.disposition='removed' or s.parser_version not in ({profiles}) or b.active is distinct from true
            or fs.flow_id is distinct from c.flow_id
            or sha256(c.evidence)<>c.reference_key
            or c.effective is distinct from (f.id is not null)
            or (c.payer_account,c.payee_account,c.self_account,c.currency,c.amount,c.trade_time,c.trade_time_utc)
               is distinct from (f.payer_account,f.payee_account,f.self_account,f.currency,f.amount,f.trade_time,f.trade_time_utc)
            or c.typed_accounts is distinct from (c.source_typed and
                (select count(*)=3 and bool_and(ep.state='resolved' and entity.kind in ('account','subaccount') and entity.bank<>'')
                 from resolved_endpoints ep join resolution_entities entity on entity.case_id=ep.case_id and entity.entity_id=ep.entity_id
                 where ep.case_id=c.case_id and ep.flow_id=c.flow_id))) limit 1""", [case_id, *sorted(PROFILES)])
    return not changed


def _incremental(case_id, source_ids):
    old = db.q_raw("select distinct reference_key,flow_id from event_observation_cache "
                   "where case_id=? and source_id in (select unnest(?::varchar[]))", [case_id, source_ids])
    references, flow_ids = _closure(case_id, {row["reference_key"] for row in old},
                                   {row["flow_id"] for row in old if row["flow_id"] is not None})
    incoming = _observations(case_id, source_ids)
    _replace_cache(case_id, incoming, source_ids)
    if not _cache_inputs_stable(case_id):
        return _full_rebuild(case_id)
    references.update(hashlib.sha256(_json(validate_reference(row["evidence"])).encode()).hexdigest() for row in incoming)
    flow_ids.update(row["flow_id"] for row in incoming if row["flow_id"] is not None)
    references, flow_ids = _closure(case_id, references, flow_ids)
    observations = db.q_raw("select * from event_observation_cache where case_id=? "
                            "and reference_key in (select unnest(?::varchar[])) order by source_id,record_no",
                            [case_id, sorted(references)])
    events, memberships = resolve(observations)
    db.x("delete from resolved_events where case_id=? and event_id in (select event_id from event_members "
         "where case_id=? and flow_id in (select unnest(?::bigint[])))", [case_id, case_id, sorted(flow_ids)])
    db.x("delete from event_members where case_id=? and flow_id in (select unnest(?::bigint[]))", [case_id, sorted(flow_ids)])
    _write_projection(case_id, events, memberships)
    if not db.q_raw("select 1 from event_observation_cache where case_id=? limit 1", [case_id]) and summary(case_id) is None:
        return None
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


def ensure_bank_projection():
    """Refresh only stale derived bank decisions when an earlier draft opens."""
    from . import bank_posting_pairs, analysis_snapshot
    stale = db.q_raw("""select distinct s.case_id from import_sources s
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id
        left join event_state e on e.case_id=s.case_id
        where s.parser_version in (select unnest(?::varchar[])) and contains(r.details_json,?)
          and coalesce(json_extract_string(e.summary_json,'$.policy'),'')<>?""",
        [sorted(bank_posting_pairs.PROFILES), '"' + bank_posting_pairs.FIELD + '"', BANK_SUMMARY_POLICY])
    if stale:
        # One case per transaction: a startup stopped midway keeps the cases
        # already done (their policy mark commits with them).
        for row in stale:
            with db.case_headroom("bank_projection_policy", row["case_id"]), db.transaction():
                rebuild(row["case_id"], force_full=True)
                analysis_snapshot.invalidate(row["case_id"])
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
      and regexp_matches(k.voucher,'[\p{L}\p{N}]') and lower(k.voucher) not in ('0','null','none','nan','n/a')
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
    if not selected or not db.q_raw("select 1 from event_state where case_id=?", [case_id]):
        return edges
    ids, by_id = list(selected), {}
    for offset in range(0, len(ids), 4096):
        batch = ids[offset:offset + 4096]
        rows = db.q_raw("""select f.id,m.status,e.event_id,e.payer_account,e.payee_account,e.currency,e.amount
            from flows f left join event_members m on m.case_id=f.case_id and m.flow_id=f.id
            left join resolved_events e on e.case_id=m.case_id and e.event_id=m.event_id
            where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, batch])
        by_id.update((str(row["id"]), row) for row in rows)
    with localcontext() as context:
        context.prec = 50
        for edge in edges:
            rows = [by_id[flow_id] for flow_id in set(map(str, edge.get("ids", []))) if flow_id in by_id]
            if not any(row["status"] is not None for row in rows):
                continue
            events, confirmed, conflicted = {}, 0, 0
            for row in rows:
                if (row["status"] == "confirmed" and row["event_id"] is not None
                        and (row["payer_account"], row["payee_account"]) == (edge["source"], edge["target"])):
                    events[row["event_id"]] = row
                    confirmed += 1
                elif row["status"] == "conflict":
                    conflicted += 1
            totals = defaultdict(lambda: Decimal(0))
            for event in events.values():
                totals[event["currency"]] += event["amount"]
            edge["event_summary"] = {"confirmed_events": len(events), "confirmed_entries": confirmed,
                "conflict_entries": conflicted, "unknown_entries": len(rows) - confirmed - conflicted,
                "confirmed_amount_totals": [{"currency": currency, "amount": format(amount, ".2f")}
                                            for currency, amount in sorted(totals.items())]}
    return edges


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
        if not scoped_orders(declared) and chain["posting_order"]:
            declared.update(posting_order=chain["posting_order"], order_scopes=chain["order_scopes"],
                            order_basis=balance_chain.BASIS)
        declared["source_ids"] = sorted({*declared["source_ids"], *chain["source_ids"]})
    return result


def _single_record_members(case_id, sources):
    """A validated package retains a member journal even without its old preview.

    Use all registered records, never the selection, live flow links or a
    filtered view. One original record cannot order a pair in that member.
    Missing registration, inconsistent counts and unresolved siblings do
    not establish this exception. No order value is reconstructed here.
    """
    if not sources:
        return set()
    return {(r["source_id"], r["member_path"]) for r in db.q_raw("""
        select m.source_id,m.member_path from import_members m
        join import_sources s using(case_id,source_id)
        join import_records r using(case_id,source_id,member_path)
        where m.case_id=? and s.origin='package' and s.row_kind='table_record'
          and m.source_id in (select unnest(?::varchar[]))
          and m.role='table' and m.row_count=1 and length(m.sha256)=64
          and length(s.sha256)=64 and s.size_bytes>0
        group by m.source_id,m.member_path having count(*)=1""", [case_id, list(sources)])}


def _unread_order_regions(case_id, sources):
    """Old receipts can disprove the absence of an order column, never supply its values.

    Until a reread, keep an unverified declaration out of time-only proofs.
    No manifest (for instance, a restored legacy package) cannot clear the veto.
    """
    ids = [source for source, links in sources.items()
           if next(iter(links.values()))["parser_version"] in POSTING_ORDER_PROFILES]
    if not ids:
        return {}
    found = {}
    for row in db.q_raw("""select s.source_id,i.result_json from import_sources s
            left join import_sessions i on i.case_id=s.case_id and i.import_id=s.source_id
            where s.case_id=? and s.source_id in (select unnest(?::varchar[]))
            and json_extract_string(s.readings_json, ?) is distinct from ?""",
            [case_id, ids, "$." + ORDER_KEY, ORDER_READING]):
        regions = found[row["source_id"]] = {}
        result = json.loads(row["result_json"] or "{}")
        for doc in (result.get("table_summary") or {}).get("documents", ()):
            member = doc["member_path"]
            headers = doc.get("header_rows") or [doc.get("header_row")]
            for header in headers:
                if type(header) is not int:
                    continue
                labels = (doc.get("region_columns") or {}).get(str(header))
                if labels is None and len(headers) == 1:
                    labels = doc.get("columns")
                regions.setdefault(member, {})[header] = (sum(
                    str(label).strip() == "记账顺序号" for label in labels) if labels else None)
    return found


def _explicit_metadata(case_id, flow_ids):
    """Keep absolute numbers local to their retained physical declarations.

    A sequence is local to its source, member, header region, currency and own
    ledger. The opaque scopes only authorize comparison; their lexical order
    has no meaning. Replays preserve common scopes without adding authority.
    A flow none of whose sources declares anything is marked ``undeclared``.
    """
    if len(flow_ids) > 4096:
        result = {}
        for offset in range(0, len(flow_ids), 4096):
            result.update(_explicit_metadata(case_id, flow_ids[offset:offset + 4096]))
        return result
    profiles, values = sorted(PROFILES | POSTING_ORDER_PROFILES), defaultdict(list)
    # Even an empty list of matched registrations can make the planner
    # hash the whole journal, including its JSON. Resolve the keys first,
    # then read just those record numbers within each source.
    marks = ",".join("?" for _ in flow_ids)
    query = f"""
        select fs.case_id,fs.source_id,fs.source_row,fs.flow_id,s.parser_version,
               coalesce(o.entity_id,f.self_account) own_account,f.currency
        from flow_sources fs
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id and b.active
        join (select case_id,id,self_account,currency from flows where case_id=? and id in ({marks})) f
          on f.case_id=fs.case_id and f.id=fs.flow_id
        left join (select case_id,flow_id,entity_id from resolved_endpoints
                   where case_id=? and role='self' and flow_id in ({marks})) o
          on o.case_id=f.case_id and o.flow_id=f.id
        where fs.case_id=? and fs.flow_id in ({marks})
          and s.parser_version in ({','.join('?' for _ in profiles)})"""
    sources = defaultdict(dict)
    for link in db.q_raw(query, [case_id, *flow_ids] * 3 + profiles):
        sources[link["source_id"]][link["source_row"]] = link
    unread = _unread_order_regions(case_id, sources)
    singletons = _single_record_members(case_id, unread)
    waiting = set()
    for source, links in sources.items():
        # A flow can have several registrations. source_row here is the
        # journal's record_no, not the row within a member of an archive.
        numbers = sorted(links)
        for offset in range(0, len(numbers), 4096):
            page = numbers[offset:offset + 4096]
            records = db.q_raw(f"""select record_no,member_path,source_row,
                    json_extract_string(details_json,'$.{LEDGER_FIELD}') evidence
                from import_records where case_id=? and source_id=?
                  and record_no between ?::bigint and ?::bigint
                  and record_no in (select unnest(?::bigint[]))""", [case_id, source, page[0], page[-1], page])
            for record in records:
                row = links[record["record_no"]]
                evidence = validate_ledger(record["evidence"]) if record["evidence"] else None
                if source in unread and (source, record["member_path"]) not in singletons:
                    regions = unread[source].get(record["member_path"], {})
                    header = max((h for h in regions if h < record["source_row"]), default=None)
                    # A single already registered number remains evidence.
                    # A missing column list cannot establish that it was unique.
                    count = regions.get(header)
                    if count != 0 and not (count == 1 and evidence and evidence["posting_order"]
                                           and evidence["posting_scope"] == str(header)):
                        waiting.add(str(row["flow_id"]))
                ranks = {}
                if evidence and row["own_account"]:
                    area = [source, record["member_path"], evidence["posting_scope"], row["own_account"], row["currency"]]
                    for column, number in posting_numbers(evidence).items():
                        scope = hashlib.sha256(_json([*area, column] if column else area).encode()).hexdigest()
                        ranks[scope] = number
                values[str(row["flow_id"])].append((source, evidence, ranks))
    result = {}
    for flow_id, declarations in values.items():
        # A copy can start at a different number. Only rows that co-occur
        # in one scope may constrain one another, never their absolute ranks.
        ranks = {}
        conflict = False
        # An ordinary copy registers positions only. Its unknown balance
        # kind neither certifies nor contradicts an explicit book balance.
        kind = "unknown"
        for _, value, scope_ranks in declarations:
            if value and value["balance_kind"] != "unknown":
                kind = value["balance_kind"]
            for scope, number in scope_ranks.items():
                if ranks.setdefault(scope, number) != number:
                    conflict = True
        numbers = set(ranks.values())
        entry = {"policy": LEDGER_POLICY, "balance_kind": kind,
                 "source_ids": sorted({source for source, _, _ in declarations}),
                 "posting_order": str(next(iter(numbers))) if len(numbers) == 1 else "",
                 "order_scopes": sorted(ranks) if len(numbers) == 1 else []}
        if len(numbers) > 1:
            entry["scoped_orders"] = ranks
        if not any(value for _, value, _ in declarations):
            entry["undeclared"] = True
        elif conflict:
            entry["conflict"] = True
        result[flow_id] = entry
    for flow_id in waiting:
        result[flow_id] = {"policy": LEDGER_POLICY, "balance_kind": "unknown", "posting_order": "",
                           "source_ids": [], "order_scopes": [], "conflict": True}
    return result
