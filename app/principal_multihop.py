"""Join recorded own ledgers through confirmed events and the payments the case counts as one, then allocate globally.

Independent per-account upper bounds are never propagated as fixed inflows.
Unobserved boundary accounts are explicit terminal model boundaries, not a
claim about money's real-world fate or a missing-ledger reconstruction.
"""
from collections import defaultdict
from datetime import datetime
import heapq
from urllib.parse import urlencode

from . import db, event_resolution, ledger_navigation, principal_ledger

MAX_EVENTS = 20_000
_TRANSFER_REVIEW_LIMIT = 12


def calculate(case_id, request, *, trial_originals=False):
    """Allocate the recorded book model with a first-exit accounting boundary.

    Coverage, credit and availability remain unknown. Leaving the selected
    accounts ends this model's source label, not the money's real-world history.
    Request conditions and boundary declarations never establish source facts.
    """
    from . import principal_evidence
    start, end = datetime.fromisoformat(request.start), datetime.fromisoformat(request.end)
    assessments, reasons = [], []
    status = "ready"
    accounts, by_account, rows, opening, ledgers = {}, {}, {}, {}, []
    for item in request.accounts:
        loaded = principal_ledger.read(case_id, item.account, request.currency, start, end)
        conditions, evidence = principal_evidence.assess(case_id, loaded["rows"])
        assessments.append({"account": item.account, "conditions": conditions, "assessment": evidence,
                            "model_scope": principal_evidence.book_scope(evidence)})
        accounts[item.account] = conditions
        by_account[item.account] = loaded["rows"]
        rows.update((row["id"], row) for row in loaded["rows"])
        reasons.extend(loaded["reasons"])
        ledgers.append(loaded)
        if loaded["status"] == "limited":
            status = "limited"
        elif loaded["status"] != "ready" and status != "limited":
            status = "unknown"
        if len(rows) > MAX_EVENTS * 2:
            status = "limited"
            reasons.append("network_interval_resource_limit")
            break
        errors = [entry["reason"] for entry in evidence if entry["status"] == "inconsistency"]
        if errors:
            reasons.extend(errors)
            if status == "ready":
                status = "inconsistency"
        if ("boundary_date_precision_unknown" in loaded["reasons"]
                or principal_ledger.has_day_only_order_conflict(loaded["rows"])):
            reasons.append("boundary_date_precision_unknown")
        elif conditions["opening_balance"] is not None:
            opening[item.account] = principal_ledger.units(conditions["opening_balance"])
        else:
            reasons.append("opening_balance_unknown")
    output = {"policy": "source-evidence-multiledger-v5", "condition_basis": "source_evidence",
            "currency": request.currency, "targets": [], "accounts": assessments,
            "model_scope": {"kind": "recorded_book_network", "boundary": "first_exit",
                "capacity": "nonnegative_book_balance", "real_world_attribution": "unknown",
                "note": "仅追踪已记录账面模型中首次离开所选账户前的份额；再入账不恢复已退出的来源标签。"},
            "limitations": [*principal_ledger.limitations(*ledgers), "external_boundary_returns_unknown"],
            "assessment": [{"condition": "boundary", "status": "unknown", "kind": "missing_evidence", "source_ids": [],
                            "message": "现实外部回流未知；首次退出仅是本次账面模型的归属边界，不证明资金终止"},
                           *principal_evidence.unsettled(case_id)],
            "reasons": [], "interval": {"start": request.start, "end": request.end}}
    if reasons:
        return {**output, "status": status if status != "ready" else "unknown", "reasons": sorted(set(reasons))}
    return _calculate_loaded(case_id, request, accounts, by_account, rows, opening, output,
                             allow_order_inference=False, trial_originals=trial_originals)


def _calculate_conditioned(case_id, request):
    accounts = {item.account: item.conditions.model_dump() for item in request.accounts}
    output = {"policy": "conditional-multiledger-v1", "currency": request.currency, "targets": [],
              "accounts": [item.model_dump() for item in request.accounts], "boundary": request.boundary,
              "condition_basis": "user_declared_not_independently_certified", "reasons": [],
              "interval": {"start": request.start, "end": request.end}}
    def unknown(reason, status="unknown"):
        return {**output, "status": status, "reasons": [reason]}
    if request.boundary != "terminal_no_return_declared":
        return unknown("external_boundary_returns_unknown")
    if any(c["coverage"] != "complete_declared" or not c["no_overdraft"] or not c["funds_available"] or c["opening_balance"] is None for c in accounts.values()):
        return unknown("complete_own_ledgers_and_opening_balances_required")
    start,end = datetime.fromisoformat(request.start),datetime.fromisoformat(request.end)
    by_account, rows, opening = {}, {}, {}
    for account, conditions in accounts.items():
        loaded = principal_ledger.read(case_id,account,request.currency,start,end)
        if loaded["status"] != "ready":
            return {**output,"status":loaded["status"],"reasons":loaded["reasons"],"account":account}
        by_account[account] = loaded["rows"]
        rows.update((row["id"],row) for row in loaded["rows"])
        opening[account] = principal_ledger.units(conditions["opening_balance"])
        if len(rows) > MAX_EVENTS * 2:
            return unknown("network_interval_resource_limit","limited")
    return _calculate_loaded(case_id, request, accounts, by_account, rows, opening, output, allow_order_inference=True)


def _joined(case_id, by_account):
    """{record: (transfer, payer, payee, basis)} of the records of these ledgers that the case counts as one payment, one
    record with one (``mirror_pairs``); None instead where the case sees two of these books in it and the two do not show
    one transfer. ``basis``: the rule that joined them, or "user_judged".

    Not one transfer: records folded by count, where which receipt is whose stays unknown, or still asked about; a pair a
    model's answer joined; other amounts or ways; a record that names another of the chosen accounts; a receipt that stands
    before its payment, or a day without a time, or clocks of two bases: the source would be spent before it arrived."""
    from . import mirror_pairs
    ids = [int(row["id"]) for ledger in by_account.values() for row in ledger]
    found = {row["flow_id"]: (row["peer_id"], row["rule"], row["grouped"]) for row in db.q_raw("""
        select cast(flow_id as varchar) flow_id,cast(peer_id as varchar) peer_id,rule,
            rule=? or exists(select 1 from mirror_fold_groups g where g.case_id=p.case_id and g.flow_id=p.flow_id) grouped
        from mirror_pairs p where case_id=? and flow_id in (select unnest(?::bigint[]))""",
        [ledger_navigation.GROUPED, case_id, ids])}
    asked = defaultdict(set)
    for row in db.q_raw("""select m.group_key,cast(m.flow_id as varchar) flow_id from mirror_group_members m
            join mirror_groups q on q.case_id=m.case_id and q.group_key=m.group_key
            where m.case_id=? and q.verdict is null and m.flow_id in (select unnest(?::bigint[]))""", [case_id, ids]):
        asked[row["group_key"]].add(row["flow_id"])
    books = {row["id"]: (account, row) for account, ledger in by_account.items() for row in ledger}
    judged = {frozenset(map(str, pair)) for pair in mirror_pairs._same_answers(case_id, people_only=True)} if any(
        rule == "decided_same" for _, rule, _ in found.values()) else set()
    joined = {}
    for key, (partner, rule, grouped) in found.items():
        account, row = books[key]
        other, peer = books.get(partner, (None, None))
        if peer is None or other == account:
            continue
        joined[key] = None
        ends = (account, other) if row["direction"] == "out" else (other, account)
        payment, receipt = (row, peer) if row["direction"] == "out" else (peer, row)
        if (not grouped and found.get(partner, ("",))[0] == key and row["direction"] != peer["direction"] and row["amount"] == peer["amount"]
                and (rule != "decided_same" or frozenset((key, partner)) in judged)
                and all(one[field] == end or one[field] not in by_account
                        for one in (row, peer) for field, end in zip(("payer_account", "payee_account"), ends))
                and not payment.get("day_only") and not receipt.get("day_only")
                and (payment["trade_time_utc"] is None) == (receipt["trade_time_utc"] is None)
                and payment["trade_time"] <= receipt["trade_time"]):
            joined[key] = "pair:" + min(key, partner, key=int), *ends, "user_judged" if rule == "decided_same" else rule
    for members in asked.values():
        across = len({books[key][0] for key in members}) > 1
        joined.update(dict.fromkeys(key for key in members if across or key in joined))
    return joined


def _transfer_evidence(case_id, transfer_ids, event_rows, locations, settlements):
    """Attach original positions to a bounded readback of the solved transfers."""
    from .services import trial_delayed_pair

    links = []
    resolved = db.q_raw("""select event_id,evidence_json,json_extract_string(evidence_json,'$.policy') as event_policy
        from resolved_events where case_id=?
        and event_id in (select unnest(?::varchar[])) order by event_id""", [case_id, transfer_ids])
    pairs = [{"event_id": key, "event_policy": None} for key in transfer_ids if key.startswith("pair:")]
    for event in [*resolved, *pairs]:
        key = event["event_id"]
        observations = []
        for flow_id in event_rows[key]:
            row = locations[flow_id]
            source = row["source_id"]
            query = urlencode({"member_path": row["member_path"], "source_row": row["source_row"]})
            observations.append({"flow_id": flow_id, "source_id": source, "sha256": row["sha256"],
                                 "member_path": row["member_path"], "source_row": row["source_row"],
                                 "record_url": f"/api/v1/cases/{case_id}/imports/{source}/records?{query}"})
        link = {"event_id": key, "observations": observations}
        if evidence := settlements.get(key):
            link["clearing_original"] = evidence["witness"]
            if scope := evidence.get("scope_witness"):
                link["scope_statement"] = scope
        elif event["event_policy"] == event_resolution.POLICY:
            reference = event_resolution.validate_reference(event["evidence_json"])
            if scope := trial_delayed_pair.same_instant_scope_witness(case_id, reference):
                link["scope_statement"] = scope
        links.append(link)
    return links


def _calculate_loaded(case_id, request, accounts, by_account, rows, opening, output, *,
                      allow_order_inference, trial_originals=False):
    from . import principal_network

    def unknown(reason, status="unknown"):
        return {**output, "status": status, "reasons": [reason]}

    if request.source_flow_id not in rows or not set(request.target_flow_ids) <= rows.keys():
        return unknown("source_or_target_not_in_own_ledgers")
    if rows[request.source_flow_id]["direction"] != "in":
        return unknown("source_must_be_own_credit")
    metadata = event_resolution.ledger_metadata(case_id,list(rows))
    memberships = {item["flow_id"]:item for item in event_resolution.members(case_id,list(rows))}
    joined = _joined(case_id, by_account)
    keys,events,event_rows,ordered_accounts = {},{},defaultdict(list),{}
    for account, ledger in by_account.items():
        ordered,reason = principal_ledger.ordered(ledger,opening[account],metadata,accounts[account]["balance_kind"],
                                                allow_inference=allow_order_inference)
        if reason:
            return unknown(reason, "inconsistency" if reason in {"inconsistent_order_constraints","negative_book_balance"} else "unknown")
        ordered_accounts[account] = ordered
        for entry in ordered:
            row = rows[entry["id"]]
            member = memberships.get(entry["id"],{})
            if member.get("status") == "conflict":
                return unknown("conflicting_event_evidence")
            confirmed = member.get("status") == "confirmed"
            pair = None if confirmed else joined.get(entry["id"])
            internal = (row["payer_account"] in accounts and row["payee_account"] in accounts
                        or not confirmed and entry["id"] in joined)
            if internal and not confirmed and not pair:
                pending = unknown("internal_transfer_requires_confirmed_opposite_ledgers")
                if trial_originals:
                    other = [key for key, entry in rows.items() if row["direction"] != entry["direction"]
                             and all(row[field] == entry[field]
                                     for field in ("payer_account", "payee_account", "amount"))]
                    pending["internal_transfer_review"] = {
                        "anchor_flow_id": row["id"], "opposite_flow_ids": other[:_TRANSFER_REVIEW_LIMIT],
                        "more_opposite_rows": len(other) > _TRANSFER_REVIEW_LIMIT,
                        "reason": "opposite_rows_unlinked" if other else "opposite_row_not_found",
                    }
                return pending
            key = member.get("event_id") if confirmed else pair[0] if pair else "flow:" + entry["id"]
            payer, payee = pair[1:3] if pair else (row["payer_account"], row["payee_account"])
            keys[entry["id"]] = key
            if key not in events:
                events[key] = {"id":key,"payer":payer if payer in accounts else None,
                               "payee":payee if payee in accounts else None,
                               "amount":row["amount"],"time":row["trade_time"]}
            event_rows[key].append(entry["id"])
            field = "payee_post_balance" if entry["direction"] == "in" else "payer_post_balance"
            events[key][field] = entry["post_balance"]
    for key,event in events.items():
        if event["payer"] is not None and event["payee"] is not None and len(event_rows[key]) != 2:
            return unknown("internal_event_missing_own_entry")
    if len(events) > MAX_EVENTS:
        return unknown("network_event_resource_limit","limited")
    transfers = [key for key, event in events.items() if event["payer"] is not None and event["payee"] is not None]
    if trial_originals and transfers:
        from .services import assistance, trace_review, trial_delayed_pair

        locations = {str(row["flow_id"]): row for row in trace_review._locators(case_id, map(int, rows))}
        registered = {row["source_id"]: row["sha256"] for row in locations.values()}
        if locations.keys() != rows.keys() or assistance.verified_product_originals(case_id, registered) != registered.keys():
            return unknown("network_originals_unavailable")
        settlements = {}
        for key in transfers:
            first = event_rows[key][0]
            if memberships.get(first, {}).get("reason") == trial_delayed_pair.REASON:
                settlement = trial_delayed_pair.review_proof(case_id, int(first))
                if settlement is None:
                    return unknown("network_originals_unavailable")
                settlements[key] = settlement
    # Merge proved local orders. Tie-breaking is only between independent ready
    # events; shared-account ties have already been proved or rejected above.
    successors,indegree = defaultdict(set),dict.fromkeys(events,0)
    for entries in ordered_accounts.values():
        for left,right in zip(entries,entries[1:]):
            a,b=keys[left["id"]],keys[right["id"]]
            if a != b and b not in successors[a]:
                successors[a].add(b); indegree[b] += 1
    ready=[(events[key]["time"],key) for key,n in indegree.items() if n == 0]
    heapq.heapify(ready)
    sequence=[]
    while ready:
        _,key=heapq.heappop(ready)
        sequence.append({name:value for name,value in events[key].items() if name != "time"})
        for child in successors[key]:
            indegree[child] -= 1
            if not indegree[child]:
                heapq.heappush(ready,(events[child]["time"],child))
    if len(sequence) != len(events):
        return unknown("contradictory_cross_ledger_order","inconsistency")
    targets=list(dict.fromkeys(keys[item] for item in request.target_flow_ids))
    try:
        result=principal_network.allocate_network(opening,sequence,keys[request.source_flow_id],targets)
    except ValueError:
        return unknown("target_must_follow_source_and_have_internal_payer")
    money_fields={"amount","capacity","min","max","fifo","source_amount","external_total","retained_total"}
    money_maps={"event_shares","closing_shares"}
    def wire(value):
        if isinstance(value,list): return [wire(item) for item in value]
        if isinstance(value,dict):
            return {key:principal_ledger.money(item) if key in money_fields and type(item) is int else
                    {str(k):principal_ledger.money(v) for k,v in item.items()} if key in money_maps else wire(item)
                    for key,item in value.items()}
        return value
    result=wire(result)
    for target in result.get("targets",[]):
        event=events[target["id"]]
        target.update(flow_ids=event_rows[target["id"]],payer=event["payer"],payee=event["payee"])
    if trial_originals and transfers and result.get("status") in {"ok", "determined"}:
        output.update(internal_transfers=_transfer_evidence(case_id, transfers[:_TRANSFER_REVIEW_LIMIT], event_rows,
                                                               locations, settlements),
                      more_internal_transfers=len(transfers) > _TRANSFER_REVIEW_LIMIT)
    # What the range rests on beside the originals' own references: pairs the case joined by a rule or the user's answer.
    paired = {pair[0]: pair[3] for pair in joined.values() if pair and pair[0] in events}
    if paired:
        output["joined_transfers"] = [{"flow_ids": event_rows[key], "basis": basis} for key, basis in sorted(paired.items())]
    return {**output,**result,"ledger_count":len(rows),"event_count":len(events),
            "reasons": [result["reason"]] if result.get("reason") else [],
            "source_flow_id":request.source_flow_id,
            "amount_semantics": {"amount": "account_debit", "min_max": "conditional_feasible_source_share",
                                 "fifo": "rule_allocation_not_proof", "scores": "not_used"},
            "boundary_note":"来源标签在首次离开分析账户时停止，外部再入账按其他资金处理；不证明现实无回流或资金终止。",
            "joint_warning":"沿途交易份额可重复经过多条边；独立上界不可相加。本金仅按期末存量与终止流出联合核对。"}
